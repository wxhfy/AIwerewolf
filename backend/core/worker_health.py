import os
from pathlib import Path


def mark_alive():
    path = os.getenv("WORKER_HEARTBEAT_FILE")
    if path:
        Path(path).touch()
