from fastapi import FastAPI
from pydantic import BaseModel
from contextlib import asynccontextmanager
import redis
import math
import time
import uuid
import asyncio

r = redis.Redis(host="redis", port=6379, decode_responses=True)
HEARTBEAT_TIMEOUT = 30  # sekundi
REAP_INTERVAL = 5  # sekundi, koliko često proveravamo "mrtve" radnike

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
    handshake_path: str
    wordlist_path: str
    chunk_size: int = 50000

@app.post("/jobs")
def create_job(job: NewJob):
    job_id = str(uuid.uuid4())
    with open(job.wordlist_path) as f:
        total_lines = sum(1 for _ in f)
    num_chunks = math.ceil(total_lines / job.chunk_size)
    for i in range(num_chunks):
        chunk_id = f"{job_id}:{i}"
        r.hset(f"chunk:{chunk_id}", mapping={
            "job_id": job_id,
            "handshake_path": job.handshake_path,
            "wordlist_path": job.wordlist_path,
            "skip": i * job.chunk_size,
            "limit": job.chunk_size,
            "status": "pending",
        })
        r.rpush(f"queue:{job_id}", chunk_id)
    r.hset(f"job:{job_id}", mapping={"status": "running", "num_chunks": num_chunks, "done_chunks": 0})
    return {"job_id": job_id, "num_chunks": num_chunks}

@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = r.hgetall(f"job:{job_id}")
    return job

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
                "handshake_path": chunk["handshake_path"],
                "wordlist_path": chunk["wordlist_path"],
                "skip": chunk["skip"],
                "limit": chunk["limit"],
            }
    return {"task": None}

class Result(BaseModel):
    chunk_id: str
    found: bool
    password: str | None = None

@app.post("/workers/{worker_id}/result")
def submit_result(worker_id: str, result: Result):
    chunk = r.hgetall(f"chunk:{result.chunk_id}")
    if chunk.get("status") == "done":
        return {"ok": True, "note": "already recorded, ignored"}  # idempotentnost
    job_id = chunk["job_id"]
    r.hset(f"chunk:{result.chunk_id}", "status", "done")
    r.hincrby(f"job:{job_id}", "done_chunks", 1)
    if result.found:
        r.hset(f"job:{job_id}", mapping={"status": "found", "password": result.password})
    return {"ok": True}
