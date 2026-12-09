import os
import time
import subprocess
import socket
import json
import requests

MASTER_URL = os.environ.get("MASTER_URL", "http://master:8000")
WORKER_ID = os.environ.get("WORKER_ID", "worker-unknown")

def register():
    while True:
        try:
            requests.post(f"{MASTER_URL}/workers/register", params={"worker_id": WORKER_ID}, timeout=5)
            return
        except requests.exceptions.RequestException:
            print(f"[{WORKER_ID}] registracija nije uspela, pokušavam ponovo za 5s...")
            time.sleep(5)

def get_task():
    try:
        resp = requests.get(f"{MASTER_URL}/workers/{WORKER_ID}/task", timeout=10)
        return resp.json()
    except requests.exceptions.RequestException:
        print(f"[{WORKER_ID}] greška pri traženju posla, pokušavam ponovo za 5s...")
        time.sleep(5)
        return {"task": None}

def run_hashcat(handshake_path, wordlist_path, skip, limit):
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

def run_portscan(input_list_path, skip, limit):
    with open(input_list_path) as f:
        lines = [l.strip() for l in f if l.strip()]
    my_targets = lines[int(skip):int(skip) + int(limit)]
    open_targets = []
    for target in my_targets:
        host, port_str = target.rsplit(":", 1)
        port = int(port_str)
        try:
            with socket.create_connection((host, port), timeout=3):
                open_targets.append(target)
                print(f"[{WORKER_ID}] {target} -> OTVOREN")
        except (socket.timeout, ConnectionRefusedError, OSError):
            print(f"[{WORKER_ID}] {target} -> zatvoren/nedostupan")
    found = len(open_targets) > 0
    details = json.dumps(open_targets) if found else None
    return found, details

def submit_result(chunk_id, found, details):
    try:
        requests.post(
            f"{MASTER_URL}/workers/{WORKER_ID}/result",
            json={"chunk_id": chunk_id, "found": found, "details": details},
            timeout=10,
        )
    except requests.exceptions.RequestException:
        print(f"[{WORKER_ID}] slanje rezultata nije uspelo, komad {chunk_id} će se smatrati nezavršenim")

if __name__ == "__main__":
    register()
    print(f"[{WORKER_ID}] registrovan, čekam poslove...")
    while True:
        task = get_task()
        if task.get("task") is None and "chunk_id" not in task:
            time.sleep(10)
            continue
        task_type = task.get("task_type", "wpa_crack")
        print(f"[{WORKER_ID}] dobio komad {task['chunk_id']} (tip: {task_type}), opseg {task['skip']}-{task['limit']}")
        if task_type == "port_scan":
            found, details = run_portscan(task["input_list_path"], task["skip"], task["limit"])
        else:
            found, details = run_hashcat(task["target_path"], task["input_list_path"], task["skip"], task["limit"])
        submit_result(task["chunk_id"], found, details)
        if found:
            print(f"[{WORKER_ID}] REZULTAT: {details}")
