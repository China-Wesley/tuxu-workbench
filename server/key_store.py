"""Private, atomic storage for the two user-configured model connections."""
import fcntl
import json
import os
import tempfile
from pathlib import Path

from store import DATA, ROOT

NAMES = {"bailian": "DASHSCOPE_API_KEY", "jev": "QINIU_AI_API_KEY"}


def key_file():
    if DATA != ROOT / "data":
        return DATA / "private" / "model-keys.json"
    return Path.home() / "Library" / "Application Support" / "图序工作台" / "model-keys.json"


def read_keys():
    try:
        return json.loads(key_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def storage_status():
    keys = read_keys()
    return {provider: bool(keys.get(name)) for provider, name in NAMES.items()}


def save_key(name, value):
    if name not in NAMES.values():
        raise ValueError("未知模型连接")
    path = key_file()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with os.fdopen(os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        keys = read_keys()
        keys[name] = value
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as f:
                tmp = Path(f.name)
                json.dump(keys, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
