"""Offline regression for the clone seed: capture WAL, nested history and immutable media together."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch


path = Path(__file__).resolve().parents[2] / "scripts/export_snapshot.py"
spec = importlib.util.spec_from_file_location("snapshot_exporter", path)
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


def put(path, data=b"fixture"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def run():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        project = root / "app"
        data = project / "data"
        for name in ("server/serve.py", "tools/start_workbench.py", "web/app.js", ".agents/skills/test/SKILL.md",
                     "evaluation/frontend/dist/test.js", ".runtime/fake", "evaluation/frontend/node_modules/fake"):
            put(project / name)
        media = b"immutable fake fixture bytes only"
        digest = hashlib.sha256(media).hexdigest()
        put(data / f"media/{digest}.png", media)
        hidden = "evaluation/vault/.vault-meta/transactions/test/journal.json"
        put(data / hidden, b"{}")
        put(data / "evaluation/active.json", b'{"content":"old"}')
        put(data / "evaluation/runs/.studio/source.json", b"{}")
        put(data / "private/model-keys.json")
        put(data / ".history-recovery/old/fixture")
        db = sqlite3.connect(data / "workspace.sqlite3")
        try:
            db.executescript("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;"
                             "CREATE TABLE objects(kind,id,data); CREATE TABLE jobs(status);")
            db.execute("INSERT INTO objects VALUES('materials',1,?)", (json.dumps({"image": "/api/media/" + digest + ".png"}),))
            db.commit()
            assert (data / "workspace.sqlite3-wal").stat().st_size > 0
            dest = root / "portable"
            manifest = exporter.export_once(project, data, dest)
            assert manifest["tables"]["objects"] == 1 and hidden in manifest["files"]
            assert (dest / "tools/start_workbench.py").is_file()
            for rel in ("data", ".runtime", "evaluation/frontend/node_modules", "seed/workspace.sqlite3-wal",
                        "seed/private", "seed/.history-recovery", "seed/evaluation/runs/.studio/source.json"):
                assert not (dest / rel).exists(), rel
            for name in manifest["files"]:
                content = (dest / "seed" / name).read_bytes()
                assert hashlib.sha256(content).hexdigest() == manifest["files"][name]
            assert (dest / "seed/evaluation/active.json").read_bytes() == b'{"content":"old"}'

            db.execute("INSERT INTO jobs VALUES('imaging')")
            db.commit()
            incomplete = root / "incomplete"
            try:
                exporter.export_once(project, data, incomplete)
                raise AssertionError("accepted a live job")
            except exporter.Busy:
                assert not incomplete.exists()
            db.execute("DELETE FROM jobs")
            db.commit()
            copy = exporter.shutil.copy2
            def mutate(source, target):
                copy(source, target)
                if source.name == "serve.py":
                    db.execute("INSERT INTO objects VALUES('materials',2,'{}')")
                    db.commit()
            with patch.object(exporter.shutil, "copy2", mutate):
                try:
                    exporter.export_once(project, data, incomplete)
                    raise AssertionError("accepted a changing database")
                except exporter.Busy:
                    assert not incomplete.exists()
            put(data / f"media/{digest}.png", b"wrong")
            try:
                exporter.export_once(project, data, incomplete)
                raise AssertionError("accepted changed immutable media")
            except ValueError:
                assert not incomplete.exists()
            put(data / f"media/{digest}.png", media)
            put(data / "analysis/test.json", b'{"test":"sk-' + b'0' * 33 + b'"}')
            try:
                exporter.export_once(project, data, incomplete)
                raise AssertionError("accepted a model secret")
            except ValueError:
                assert not incomplete.exists()
        finally:
            db.close()


if __name__ == "__main__":
    run()
    print("快照回归通过：WAL、隐藏资料、媒体哈希、排队任务、并发写入、凭据和启动文件。")
