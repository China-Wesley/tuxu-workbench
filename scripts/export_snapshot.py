"""Export the workbench source and one consistent, portable copy of the current workspace."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time


PROJECT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = (".agents", ".github", "server", "web", "evaluation", "importers", "scripts", "tools")
SEED_DIRS = ("media", "analysis", "evaluation/runs", "evaluation/vault")
IGNORED_DIRS = {".git", ".venv", "node_modules", ".runtime", "__pycache__", ".pytest_cache",
                ".codex", ".ssh", ".aws", ".history-recovery", ".ruff_cache"}
PRIVATE_FILES = {"model-keys.json", "auth.json", "credentials.json", ".npmrc", ".pypirc",
                 ".git-credentials", ".netrc", "id_rsa", "id_ed25519", "cookies.txt", "cookies.json"}
MEDIA_NAME = re.compile(r"[0-9a-f]{64}\.(?:png|jpg|webp)")
MEDIA_REF = re.compile(r"/api/media/([0-9a-f]{64}\.(?:png|jpg|webp))")
SECRET = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
                    rb"(?<![\w-])(?:sk-|github_pat_|gh[pousr]_)[A-Za-z0-9_-]{20,}|"
                    rb"(?i:\bBearer [A-Za-z0-9_.+/-]{20,})|txstep_[0-9a-f]{48}")
ACTIVE = {"queued", "planning", "drafting", "imaging", "finishing", "starting", "rules",
          "running", "analyzing", "publishing", "generating", "judging", "confirming"}


class Busy(Exception):
    pass


def ignored(name):
    return (name in PRIVATE_FILES or name == ".env" or name.startswith(".env.") or
            name == ".DS_Store" or name.endswith((".lock", ".pyc", ".pyo", ".pem", ".p12", ".key",
                                                  ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal")))


def stamp(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode):
        raise ValueError(f"导出遇到链接或非常规文件，请先检查 {path}")
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def files_in(root):
    if root.resolve() != root:
        raise ValueError(f"导出目录不能是符号链接 {root}")
    if not root.exists():
        return
    def fail(err):
        raise err
    for directory, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        for d in dirs:
            if (Path(directory) / d).is_symlink():
                raise ValueError(f"导出遇到符号链接目录 {Path(directory) / d}")
        for f in sorted(files):
            if not ignored(f):
                yield Path(directory) / f


def inventory(project, data):
    sources = {}
    for name in SOURCE_DIRS:
        for p in files_in(project / name):
            sources[p.relative_to(project)] = (p, stamp(p))
    for p in project.iterdir():
        if (p.suffix in {".md", ".sh", ".command"} or p.name.startswith("requirements") and p.suffix == ".txt"
                or p.name in {".gitignore", ".gitattributes", "LICENSE", "pyproject.toml"}):
            sources[Path(p.name)] = (p, stamp(p))
    for name in SEED_DIRS:
        for p in files_in(data / name):
            rel = p.relative_to(data)
            if name == "media" and not MEDIA_NAME.fullmatch(rel.name):
                continue  # Only committed content-addressed media are part of the workspace.
            if rel == Path("evaluation/runs/.studio/source.json"):
                continue  # The host registers its own absolute data path on startup.
            sources[Path("seed") / rel] = (p, stamp(p))
    active_versions = data / "evaluation/active.json"
    if active_versions.exists():
        sources[Path("seed/evaluation/active.json")] = (active_versions, stamp(active_versions))
    return sources


def check_idle(db, inventory_map):
    if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','planning','drafting','imaging','finishing') LIMIT 1").fetchone():
        raise Busy("有内容生产任务正在运行")
    for kind, raw in db.execute("SELECT kind,data FROM objects WHERE kind IN ('chat_messages','records','production_eval_runs')"):
        row = json.loads(raw)
        waiting_arms = any(arm.get("stage") in {"queued", "starting"} and not arm.get("jobIds")
                           for arm in row.get("arms", {}).values()) if kind == "production_eval_runs" else False
        if ((kind == "chat_messages" and row.get("status") == "streaming") or
                (kind == "records" and row.get("sessionSync") in {"pending", "syncing"}) or
                (kind == "production_eval_runs" and (row.get("stage") in ACTIVE or row.get("status") in ACTIVE
                                                     or waiting_arms))):
            raise Busy("会话、评测或成品回写正在运行")
    for rel, (file, _) in inventory_map.items():
        if rel.parts[:2] != ("seed", "evaluation") or file.name not in {
                "state.json", "job.json", "feedback-request.json", "judge-state.json", "optimization-state.json"}:
            continue
        state = json.loads(file.read_bytes())
        if state.get("stage") in ACTIVE or state.get("status") in ACTIVE:
            raise Busy("评测或知识库任务正在运行")


def hash_and_check(file, rel):
    digest = hashlib.sha256()
    overlap = b""
    with file.open("rb") as reader:
        for chunk in iter(lambda: reader.read(1024 * 1024), b""):
            digest.update(chunk)
            if SECRET.search(overlap + chunk):
                raise ValueError(f"{rel} 含疑似凭据，请在核对后重新导出")
            overlap = chunk[-160:]
    return digest.hexdigest()


def backup(db, filename):
    with closing(sqlite3.connect(filename)) as dest:
        db.backup(dest)
        # Make the distributed file self-contained and omit unused old pages.
        dest.execute("PRAGMA journal_mode=DELETE")
        dest.execute("VACUUM")
        if dest.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite 备份完整性检查失败")
        counts = {}
        refs = set()
        for table, in dest.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            identifier = '"' + table.replace('"', '""') + '"'
            counts[table] = 0
            for row in dest.execute("SELECT * FROM " + identifier):
                counts[table] += 1
                for value in row:
                    if isinstance(value, str) and "/api/media/" in value:
                        refs.update(MEDIA_REF.findall(value))
        object_counts = dict(dest.execute("SELECT kind,count(*) FROM objects GROUP BY kind"))
    return counts, object_counts, refs


def export_once(project, data, target):
    project, data = project.resolve(), data.resolve()
    database = data / "workspace.sqlite3"
    stamp(database)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".tuxu-export-") as temp:
        staging = Path(temp) / "repo"
        seed = staging / "seed"
        seed.mkdir(parents=True)
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            version = db.execute("PRAGMA data_version").fetchone()
            listing = inventory(project, data)
            db.execute("BEGIN")
            check_idle(db, listing)
            counts, objects, refs = backup(db, seed / "workspace.sqlite3")
            db.commit()
            hashes = {"workspace.sqlite3": hash_and_check(seed / "workspace.sqlite3", "seed/workspace.sqlite3")}
            for rel, (source, _) in listing.items():
                dest = staging / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
                digest = hash_and_check(dest, rel)
                if rel.parts[0] == "seed":
                    hashes[rel.relative_to("seed").as_posix()] = digest
                    if rel.parent == Path("seed/media") and digest != rel.stem:
                        raise ValueError(f"原图哈希与文件名不符 {rel}")
            if db.execute("PRAGMA data_version").fetchone() != version or inventory(project, data) != listing:
                raise Busy("导出期间资料发生变化")
        missing = [name for name in sorted(refs) if "media/" + name not in hashes]
        if missing:
            raise ValueError(f"数据库引用的 {len(missing)} 个媒体文件缺失，首个为 {missing[0]}")
        manifest = {"version": 1, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "tables": counts, "objects": objects, "files": hashes}
        (staging / "snapshot-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                                       encoding="utf-8")
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"目标已存在 {target}")
        staging.rename(target)
        return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="全新仓库目录（应位于源项目与数据目录之外）")
    parser.add_argument("--project", type=Path, default=PROJECT)
    parser.add_argument("--data", type=Path, help="默认为 TUXU_DATA_DIR 或源项目的 data/")
    parser.add_argument("--wait", type=int, default=900, help="等待在途任务或资料写入的最长秒数（默认 900）")
    args = parser.parse_args()
    project = args.project.expanduser().resolve()
    data = Path(args.data or os.getenv("TUXU_DATA_DIR") or project / "data").expanduser().resolve()
    target = args.output.expanduser().absolute()
    if args.wait < 0 or target.is_symlink() or target.exists():
        parser.error("请指定不存在的目标目录和非负的等待秒数")
    target = target.resolve()
    if any(root == target or root in target.parents for root in (project, data)):
        parser.error("目标目录应位于源项目和数据目录之外")
    if not (project / "server/serve.py").is_file() or not (data / "workspace.sqlite3").is_file():
        parser.error("找不到项目入口或现有资料库")
    target.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.wait
    why = None
    while True:
        try:
            manifest = export_once(project, data, target)
            print(f"已导出 {len(manifest['files'])} 个种子文件至 {target}", flush=True)
            break
        except Busy as err:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                parser.exit(1, f"{err}，尚未导出。稍后可重试。\n")
            if str(err) != why:
                print(f"{err}，正在等待", flush=True)
                why = str(err)
            time.sleep(min(remaining, 3))
        except (OSError, ValueError, sqlite3.Error) as err:
            parser.exit(1, f"导出未完成：{err}\n")


if __name__ == "__main__":
    main()
