"""Coordinate recognition artifacts between the main server and local catalog service."""
import fcntl
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from store import dump


@contextmanager
def locked(path):
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        yield


def publish_json(path,value):
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            temp=Path(f.name)
            f.write(dump(value).encode())
        os.replace(temp,path)
    finally:
        if temp:temp.unlink(missing_ok=True)
