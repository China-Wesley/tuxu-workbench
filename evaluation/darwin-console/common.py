import contextlib
import datetime as dt
import difflib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import uuid

ROOT = Path(__file__).resolve().parents[1]
CONSOLE = ROOT / "darwin-console"
BASE = ROOT / "xhs-reference-to-post"
VAULT = Path(os.environ.get("DARWIN_XHS_WIKI", ROOT / "xhs-knowledge")).resolve()
TOOLS = ROOT / "xhs-knowledge/.vendor/claude-obsidian/scripts"
KNOWLEDGE = ROOT / "xhs-knowledge/.agents/skills/xhs-reference-to-post"
DARWIN = ROOT / "darwin-skill/scripts/darwin.py"
LOCK = threading.RLock()


class Problem(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def need(condition, message, status=400):
    if not condition:
        raise Problem(message, status)


def uid():
    return uuid.uuid4().hex


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def read(path, default=None):
    if path.exists():
        return json.loads(path.read_bytes())
    return default


def atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, prefix=".tmp-"
    ) as f:
        tmp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, indent=2).encode() + b"\n")


def ident(s):
    need(
        isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,100}", s),
        "无效标识符",
    )
    return s


def text_field(obj, name, limit=60000):
    value = obj.get(name)
    need(
        isinstance(value, str) and value.strip() and len(value) <= limit,
        f"请填写有效的 {name}",
    )
    return value.strip()


def diff(old, new):
    return "".join(
        difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), "原版", "候选版"
        )
    )


def command(*args, cwd=None, timeout=120):
    p = subprocess.run(
        list(map(str, args)), cwd=cwd, capture_output=True, text=True, timeout=timeout
    )
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout or f"exit {p.returncode}")[-2000:])
    return p.stdout


def py(script, *args):
    return command(sys.executable, "-B", script, *args)


@contextlib.contextmanager
def filelock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield
