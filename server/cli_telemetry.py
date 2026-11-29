"""Read-only studio view of the public events emitted by local Codex sessions."""
import os
import re
import logging
import threading
import time

from key_store import read_keys
from store import db, get, now, require

KINDS = {"start", "progress", "tool", "assistant", "delta", "finish", "error"}
PAGE_SIZE = 100
_changed = threading.Condition()
_history_lock = threading.Lock()
_insert = "INSERT INTO cli_events(session,at,task,run,kind,text,item) VALUES(?,?,?,?,?,?,?)"
_inline_media = re.compile(r"data:[\w.+/-]+(?:;[\w=+.-]+)*;base64,[A-Za-z0-9+/=\r\n]+", re.I)
_base64 = re.compile(r"[A-Za-z0-9+/_-]{320,}={0,2}")
_secret_field = re.compile(r"""(?i)(["']?(?:[\w-]*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password)|authorization)["']?\s*[:=]\s*["']?)(?:Bearer\s+)?[^\s"',;}]+""")
_token = re.compile(r"(?i)\b(?:Bearer\s+[\w.+/=-]{8,}|sk-[\w-]{12,})")
_step_ticket = re.compile(r"txstep_[0-9a-f]{48}")
_media_path = re.compile(r"(?:/Users/[^/\s]+|/[^\s\"']*)/\.codex/generated_images/[^\s\"'<>]+")


def public_text(value):
    """Only apply to publicly visible text already selected by the protocol reader."""
    if not isinstance(value, str):
        return ""
    text = _inline_media.sub("[内嵌媒体]", value)
    text = _media_path.sub("[本地生成图片]", text)
    text = _secret_field.sub(r"\1[已隐藏]", text)
    text = _token.sub("[已隐藏]", text)
    text = _step_ticket.sub("[制卡步骤]", text)
    text = _base64.sub("[编码数据]", text)
    secrets = list(read_keys().values())
    secrets += [os.getenv(key) for key in ("DASHSCOPE_API_KEY","QINIU_AI_API_KEY","XHS_PARSE_TOKEN","OPENAI_API_KEY")]
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 8:
            text = text.replace(secret, "[已隐藏]")
    return text


def visible_session(c, sid):
    session = get(c, "sessions", sid)
    if session.get("evaluationRunId"):
        evaluation = get(c, "production_eval_runs", session["evaluationRunId"])
        require(evaluation.get("mode") != "paired" or evaluation.get("choice"), "找不到指定会话", 404)


def import_history(sid):
    with db() as c:
        pending = c.execute("SELECT cutoff FROM cli_history_pending WHERE session=?", (sid,)).fetchone()
    if not pending:
        return
    from cli_history import history_events
    with _history_lock:
        with db() as c:
            pending = c.execute("SELECT cutoff FROM cli_history_pending WHERE session=?", (sid,)).fetchone()
            if not pending:
                return
            events = history_events(c, sid, pending[0])
        values = [(sid,e["at"],e["task"],e["run"],e["kind"],public_text(e["text"]),e.get("itemId",""))
                  for e in events if e["kind"] in KINDS]
        with db(True) as c:
            if c.execute("DELETE FROM cli_history_pending WHERE session=?", (sid,)).rowcount:
                c.executemany(_insert, values)


def record_event(sid, task, kind, text, *, run="", item_id=""):
    if not sid or kind not in KINDS or not text:
        return
    try:
        import_history(sid)
        text = public_text(text)
        with db(True) as c:
            # Legacy chat assigns its native thread ID before committing the first reply/session.
            legacy_chat = task == "chat" and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid)
            if not legacy_chat and not c.execute("SELECT 1 FROM objects WHERE kind='sessions' AND id=?", (sid,)).fetchone():
                return
            c.execute(_insert, (sid,now(),task,run,kind,text,item_id))
        with _changed:
            _changed.notify_all()
    except Exception as error:
        # The activity viewer is observational. Production owns its own receipts.
        logging.getLogger(__name__).warning("Codex event was not recorded (%s)", type(error).__name__)


def close_open_runs():
    # Invoked once, under the sole worker lock, before any new CLI worker starts.
    # Historical imports may have incomplete native logs; keep their known history intact.
    with db(True) as c:
        open_runs = c.execute("""SELECT e.session,e.task,e.run FROM cli_events e
                    JOIN (SELECT max(id) AS id FROM cli_events WHERE run NOT LIKE 'history-%'
                          GROUP BY session,run) last ON e.id=last.id
                    WHERE e.kind NOT IN ('finish','error') AND e.task NOT LIKE 'workflow:%'""").fetchall()
        at = now()
        c.executemany(_insert,[(sid,at,task,run,"error","服务已重启，本轮日志记录中断","") for sid,task,run in open_runs])


def page(sid, query):
    try:
        after = int(query.get("after", ["0"])[0])
        wait = int(query.get("wait", ["0"])[0])
    except (ValueError, TypeError):
        raise ValueError("日志游标或等待时间无效")
    require(0 <= after < 2**63 and 0 <= wait <= 25, "日志游标或等待时间无效")
    with db() as c:
        visible_session(c, sid)
    import_history(sid)
    deadline = time.monotonic() + wait
    with _changed:
        while True:
            with db() as c:
                rows = c.execute("""SELECT id,at,task,run,kind,text,item FROM cli_events
                                 WHERE session=? AND id>? ORDER BY id LIMIT ?""",
                                 (sid, after, PAGE_SIZE + 1)).fetchall()
            remaining = deadline - time.monotonic()
            if rows or remaining <= 0:
                break
            _changed.wait(remaining)
    keys = ("id","at","task","run","kind","text","itemId")
    events = [dict(zip(keys, row)) for row in rows[:PAGE_SIZE]]
    return dict(events=events,next=events[-1]["id"] if events else after,hasMore=len(rows)>PAGE_SIZE)
