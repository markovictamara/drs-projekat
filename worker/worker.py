import os
import time
import subprocess
import requests

MASTER_URL = os.environ.get("MASTER_URL", "http://master:8000")
WORKER_ID = os.environ.get("WORKER_ID", "worker-unknown")

def register():
    requests.post(f"{MASTER_URL}/workers/register", params={"worker_id": WORKER_ID})

def get_task():
    resp = requests.get(f"{MASTER_URL}/workers/{WORKER_ID}/task")
    return resp.json()

def run_hashcat(handshake_path, wordlist_path, skip, limit):
    # -m 22000 = format za WPA-PBKDF2-PMKID+EAPOL (.hc22000 fajl)
    cmd = [
        "hashcat", "-m", "22000", "-a", "0",
        handshake_path, wordlist_path,
        "--skip", str(skip), "--limit", str(int(skip) + int(limit)),
        "--potfile-disable", "-o", "/tmp/found.txt",
    ]
    subprocess.run(cmd, check=False)
    if os.path.exists("/tmp/found.txt"):
        with open("/tmp/found.txt") as f:
            line = f.read().strip()
        os.remove("/tmp/found.txt")
        if line:
            password = line.split(":")[-1]
            return True, password
    return False, None

def submit_result(chunk_id, found, password):
    requests.post(
        f"{MASTER_URL}/workers/{WORKER_ID}/result",
        json={"chunk_id": chunk_id, "found": found, "password": password},
    )

if __name__ == "__main__":
    register()
    print(f"[{WORKER_ID}] registrovan, čekam poslove...")
    while True:
        task = get_task()
        if task.get("task") is None and "chunk_id" not in task:
            time.sleep(10)  # nema posla, pitaj ponovo za 10 sekundi (i ovo je heartbeat)
            continue
        print(f"[{WORKER_ID}] dobio komad {task['chunk_id']}, opseg {task['skip']}-{task['limit']}")
        found, password = run_hashcat(
            task["handshake_path"], task["wordlist_path"], task["skip"], task["limit"]
        )
        submit_result(task["chunk_id"], found, password)
        if found:
            print(f"[{WORKER_ID}] LOZINKA PRONADJENA: {password}")
