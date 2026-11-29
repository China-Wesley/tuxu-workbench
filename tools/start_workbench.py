"""Prepare the local environment and restore the published snapshot on first launch."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]


def environment():
    directory = ROOT / ".venv"
    directory.mkdir(exist_ok=True)
    python = directory / "bin" / "python"
    with (directory / ".setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not python.is_file():
            print("正在创建本地 Python 环境…", flush=True)
            venv.EnvBuilder(with_pip=True).create(directory)
        subprocess.run([str(python), "-m", "pip", "--disable-pip-version-check", "install",
                        "--no-input", "--quiet", "--only-binary=:all:", "-r", str(ROOT / "requirements.txt")],
                       check=True)
    return python


def restore(data):
    seed = ROOT / "seed"
    if seed == data or seed in data.parents or data in seed.parents:
        raise ValueError("请将运行资料库放在 seed 快照目录之外。")
    data.parent.mkdir(parents=True, exist_ok=True)
    with (data.parent / (".tuxu-restore-" + data.name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (data / "workspace.sqlite3").is_file():
            return
        if data.exists() and (not data.is_dir() or any(data.iterdir())):
            raise ValueError(f"{data} 已有内容，但没有工作台数据库。请检查 TUXU_DATA_DIR 的位置。")
        manifest = json.loads((ROOT / "snapshot-manifest.json").read_text(encoding="utf-8"))
        files = manifest["files"]
        if manifest.get("version") != 1 or not isinstance(files, dict) or "workspace.sqlite3" not in files:
            raise ValueError("快照清单缺少工作台数据库或使用了未知版本。")
        print(f"正在从仓库恢复 {len(files)} 个数据文件到 {data}…", flush=True)
        with tempfile.TemporaryDirectory(prefix=".tuxu-restore-", dir=data.parent) as tmp:
            staged = Path(tmp) / "data"
            for name, digest in files.items():
                rel = Path(name)
                source = seed / rel
                if rel.is_absolute() or ".." in rel.parts or source.resolve() != source or not source.is_file():
                    raise ValueError(f"快照文件不存在或路径无效：{name}")
                target = staged / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                check = hashlib.sha256()
                with source.open("rb") as src, target.open("xb") as dst:
                    while chunk := src.read(1024 * 1024):
                        check.update(chunk)
                        dst.write(chunk)
                if check.hexdigest() != digest:
                    raise ValueError(f"快照文件校验失败：{name}。请重新取得完整仓库文件。")
            db = sqlite3.connect((staged / "workspace.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)
            try:
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("快照的 SQLite 完整性检查未通过。")
                db.execute("SELECT 1 FROM objects LIMIT 1")
            finally:
                db.close()
            staged.rename(data)


def main():
    parser = argparse.ArgumentParser(description="启动图序工作台并在首次启动时恢复仓库快照。")
    parser.add_argument("--port", type=int, default=8743)
    args = parser.parse_args()
    os.umask(0o077)
    data = Path(os.environ.get("TUXU_DATA_DIR", ROOT / "data")).expanduser().resolve()
    restore(data)
    python = environment()
    os.execv(python, [str(python), "-B", str(ROOT / "server" / "serve.py"), "--port", str(args.port)])


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"启动工作台失败：{error}")
