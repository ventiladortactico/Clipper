"""
Jobs en background para la webapp. Un job = procesar N VODs.
Estado en memoria (dict + lock), suficiente para uso local/single-user.
"""
import threading
import time
import uuid
from pathlib import Path

_jobs = {}
_lock = threading.Lock()


def new_job():
    job_id = uuid.uuid4().hex[:8]
    with _lock:
        _jobs[job_id] = {
            "id": job_id,
            "status": "queued",   # queued|running|done|error
            "log": [],
            "clips": [],          # [{vod_idx, index, path, start, end, score, text}]
            "created_at": time.time(),
        }
    return job_id


def log(job_id, msg):
    with _lock:
        if job_id in _jobs:
            _jobs[job_id]["log"].append(f"{time.strftime('%H:%M:%S')}  {msg}")


def set_status(job_id, status):
    with _lock:
        if job_id in _jobs:
            _jobs[job_id]["status"] = status


def add_clip(job_id, clip):
    with _lock:
        if job_id in _jobs:
            _jobs[job_id]["clips"].append(clip)


def get_job(job_id):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return None
        return {
            "id": job["id"],
            "status": job["status"],
            "log": list(job["log"]),
            "clips": [dict(c) for c in job["clips"]],
            "created_at": job["created_at"],
        }
