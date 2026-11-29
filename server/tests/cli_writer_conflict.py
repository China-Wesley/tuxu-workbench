"""Two real local clients contend for one isolated thread; no model turn is started."""
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def verify():
    import providers
    from codex_session import agent
    from store import DATA, Problem, db, init, now, put
    from PIL import Image

    init()
    picture = DATA/"example.png"
    Image.new("RGB",(32,32),"white").save(picture)
    options = dict(cwd=str(DATA/"cli-workspace"),approvalPolicy="never",sandbox="read-only")
    with agent() as (owner, _, __):
        sid = owner(2, "thread/start", options)["thread"]["id"]
        seed = {"type":"message","role":"user","content":[{"type":"input_text","text":"测试种子"}]}
        owner(3, "thread/inject_items", {"threadId":sid,"items":[seed]})
        with db(True) as c:
            put(c, "sessions", {"id":sid,"created":now()})
        try:
            providers.cli(sid, "image:test", "测试图片", [picture]*12)
            raise AssertionError("the writer should still own this thread")
        except Problem as exc:
            assert exc.status == 409 and "写锁" in str(exc), str(exc)
        with db() as c:
            events = c.execute("SELECT kind,text FROM cli_events WHERE session=? ORDER BY id", (sid,)).fetchall()
            assert [kind for kind,text in events] == ["start","error"]
            assert "退出码 1" in events[-1][1] and sid not in events[-1][1]
            assert not c.execute("SELECT 1 FROM cli_turns WHERE session=?", (sid,)).fetchone()
        # A pair of native operations on the owning client releases the lock
        # and keeps the same thread. Production never archives a user's thread.
        owner(4, "thread/archive", {"threadId":sid})
        owner(5, "thread/unarchive", {"threadId":sid})
        with agent() as (another, _, __):
            restored = another(2,"thread/resume",dict(options,threadId=sid))["thread"]
            assert restored["id"] == sid
    print("通过：真实 CLI 图片恢复在另一客户端持锁时识别到写锁冲突，未开始模型回合；释放后独立客户端可续接原会话。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)/"home"
        home.mkdir()
        os.environ.update(CODEX_HOME=str(home),TUXU_DATA_DIR=str(Path(directory)/"work"),
                          OPENAI_BASE_URL="http://127.0.0.1:9/v1")
        for name in ("OPENAI_API_KEY","CODEX_API_KEY","CHATGPT_API_KEY"):
            os.environ.pop(name, None)
        verify()
