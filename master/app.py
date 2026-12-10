from fastapi import FastAPI
from pydantic import BaseModel
from contextlib import asynccontextmanager
from fastapi.staticfiles import StaticFiles
import redis
import math
import time
import uuid
import asyncio

r = redis.Redis(host="redis", port=6379, decode_responses=True)
HEARTBEAT_TIMEOUT = 30  # sekundi
REAP_INTERVAL = 5  # sekundi

async def reap_dead_workers():
    while True:
        await asyncio.sleep(REAP_INTERVAL)
        now = time.time()
        for chunk_key in r.scan_iter("chunk:*"):
            chunk = r.hgetall(chunk_key)
            if chunk.get("status") != "assigned":
                continue
            worker_id = chunk.get("assigned_to")
            worker = r.hgetall(f"worker:{worker_id}")
            last_seen = float(worker.get("last_seen", 0))
            if now - last_seen > HEARTBEAT_TIMEOUT:
                chunk_id = chunk_key.split(":", 1)[1]
                job_id = chunk["job_id"]
                print(f"[master] radnik {worker_id} nije javljao > {HEARTBEAT_TIMEOUT}s, "
                      f"vraćam komad {chunk_id} u red čekanja")
                r.hset(chunk_key, mapping={"status": "pending"})
                r.rpush(f"queue:{job_id}", chunk_id)

@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(reap_dead_workers())
    yield
    task.cancel()

app = FastAPI(lifespan=lifespan)

class NewJob(BaseModel):
    task_type: str = "wpa_crack"       # "wpa_crack" ili "port_scan"
    input_list_path: str               # generička lista stavki (wordlist ili lista meta)
    target_path: str | None = None     # npr. handshake fajl za wpa_crack; nije potreban za port_scan
    chunk_size: int = 50000

@app.post("/jobs")
def create_job(job: NewJob):
    job_id = str(uuid.uuid4())
    with open(job.input_list_path) as f:
        total_lines = sum(1 for _ in f)
    num_chunks = math.ceil(total_lines / job.chunk_size)
    for i in range(num_chunks):
        chunk_id = f"{job_id}:{i}"
        r.hset(f"chunk:{chunk_id}", mapping={
            "job_id": job_id,
            "task_type": job.task_type,
            "target_path": job.target_path or "",
            "input_list_path": job.input_list_path,
            "skip": i * job.chunk_size,
            "limit": job.chunk_size,
            "status": "pending",
        })
        r.rpush(f"queue:{job_id}", chunk_id)
    r.hset(f"job:{job_id}", mapping={
        "status": "running", "task_type": job.task_type,
        "num_chunks": num_chunks, "done_chunks": 0,
    })
    return {"job_id": job_id, "num_chunks": num_chunks}

@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = r.hgetall(f"job:{job_id}")
    if job.get("task_type") == "port_scan":
        job["findings"] = r.lrange(f"job:{job_id}:findings", 0, -1)
    return job

@app.get("/jobs")
def list_jobs():
    jobs = []
    for job_key in r.scan_iter("job:*"):
        job_id = job_key.split(":", 1)[1]
        job = r.hgetall(job_key)
        job["job_id"] = job_id
        jobs.append(job)
    return jobs


@app.get("/workers")
def list_workers():
    workers = []
    for worker_key in r.scan_iter("worker:*"):
        worker_id = worker_key.split(":", 1)[1]
        worker = r.hgetall(worker_key)
        last_seen = float(worker.get("last_seen", 0))
        worker["worker_id"] = worker_id
        worker["alive"] = (time.time() - last_seen) < HEARTBEAT_TIMEOUT
        workers.append(worker)
    return workers

@app.post("/workers/register")
def register_worker(worker_id: str):
    r.hset(f"worker:{worker_id}", mapping={"last_seen": time.time(), "status": "idle"})
    return {"ok": True}

@app.get("/workers/{worker_id}/task")
def get_task(worker_id: str):
    r.hset(f"worker:{worker_id}", "last_seen", time.time())  # heartbeat
    for job_key in r.scan_iter("queue:*"):
        job_id = job_key.split(":", 1)[1]
        chunk_id = r.lpop(job_key)
        if chunk_id:
            chunk = r.hgetall(f"chunk:{chunk_id}")
            chunk["status"] = "assigned"
            chunk["assigned_to"] = worker_id
            chunk["assigned_at"] = time.time()
            r.hset(f"chunk:{chunk_id}", mapping=chunk)
            return {
                "chunk_id": chunk_id,
                "task_type": chunk["task_type"],
                "target_path": chunk["target_path"],
                "input_list_path": chunk["input_list_path"],
                "skip": chunk["skip"],
                "limit": chunk["limit"],
            }
    return {"task": None}

class Result(BaseModel):
    chunk_id: str
    found: bool
    details: str | None = None

@app.post("/workers/{worker_id}/result")
def submit_result(worker_id: str, result: Result):
    chunk = r.hgetall(f"chunk:{result.chunk_id}")
    claimed = r.hsetnx(f"chunk:{result.chunk_id}", "claimed", "1")
    if not claimed:
        return {"ok": True, "note": "already recorded, ignored"}
    job_id = chunk["job_id"]
    task_type = chunk.get("task_type", "wpa_crack")
    r.hset(f"chunk:{result.chunk_id}", "status", "done")
    r.hincrby(f"job:{job_id}", "done_chunks", 1)
    if task_type == "wpa_crack":
        if result.found:
            r.hset(f"job:{job_id}", mapping={"status": "found", "password": result.details})
    elif task_type == "port_scan":
        if result.found and result.details:
            r.rpush(f"job:{job_id}:findings", result.details)
        job = r.hgetall(f"job:{job_id}")
        if int(job.get("done_chunks", 0)) >= int(job.get("num_chunks", 0)):
            r.hset(f"job:{job_id}", "status", "done")
    return {"ok": True}

app.mount("/dashboard", StaticFiles(directory="static", html=True), name="dashboard")