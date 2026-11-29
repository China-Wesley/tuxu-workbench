"""Same-origin transport for the workbench-owned evaluation worker."""

import fcntl
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from store import DATA, ROOT, Problem

SCRIPT = ROOT / "evaluation" / "workbench_service.py"
MODULE = ROOT / "evaluation/darwin-console/frontend/dist/evaluation-module.js"


def worker_port(directory, origin):
    try:
        port = json.loads((directory / "endpoint.json").read_bytes())["port"]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/api/workbench")
            info = json.loads(conn.getresponse().read())
            if info == dict(project=str(ROOT), workspace=str(DATA), origin=origin):
                return port
        finally:
            conn.close()
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        pass


def endpoint(port):
    directory = DATA / "evaluation"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    origin = f"http://127.0.0.1:{port}"
    with (directory / "startup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        found = worker_port(directory, origin)
        if found:
            return found
        with (directory / "service.log").open("ab") as log:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT),
                    "--data",
                    str(DATA),
                    "--workbench-port",
                    str(port),
                    "--parent",
                    str(os.getpid()),
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        for _ in range(160):
            if child.poll() is not None:
                break
            found = worker_port(directory, origin)
            if found:
                return found
            time.sleep(0.1)
    raise Problem("评测服务启动失败，请检查当前资料库 evaluation/service.log", 503)


def forward(handler, path, payload=None):
    port = endpoint(handler.server.server_port)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=920)
    try:
        conn.request(
            "POST" if payload is not None else "GET",
            "/api/" + path,
            body=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        return handler.reply(
            response.status, response.read(), response.getheader("Content-Type")
        )
    finally:
        conn.close()
