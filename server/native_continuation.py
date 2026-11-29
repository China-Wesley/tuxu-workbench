"""Continue an idle, writer-locked evaluation arm through a real Codex history fork."""
import json
import logging
from itertools import count
from pathlib import Path
import threading
from uuid import UUID

from codex_session import agent
from store import DATA, Problem, db, now, put

_fork_lock = threading.Lock()


def _object(c, kind, key):
    row = c.execute("SELECT data FROM objects WHERE kind=? AND id=?", (kind,key)).fetchone()
    return json.loads(row[0]) if row else {}


def _is_arm(c, session):
    run_id = session.get("evaluationRunId")
    if not run_id:
        return False
    run = _object(c, "production_eval_runs", run_id)
    return run.get("mode") == "paired" and any(
        arm.get("sessionId") == session["id"] for arm in run.get("arms", {}).values()
    )


def native_for(logical):
    if not logical:
        return logical
    with db() as c:
        session = _object(c, "sessions", logical)
        if session.get("nativeThreadId") and _is_arm(c, session):
            return session["nativeThreadId"]
    return logical


def _idle_tip(call, sid, cwd):
    thread = call("thread/read", {"threadId":sid,"includeTurns":False})["thread"]
    if (thread.get("id") != sid or Path(thread.get("cwd") or "/").resolve() != cwd
            or (thread.get("status") or {}).get("type") not in ("idle","notLoaded")):
        return None
    # A thread loaded in another client appears notLoaded here. Its persisted
    # turn states, including the latest turn, establish whether it is idle.
    cursor = None
    tip = None
    while True:
        params = dict(threadId=sid, sortDirection="desc", limit=100, itemsView="notLoaded")
        if cursor:
            params["cursor"] = cursor
        page = call("thread/turns/list", params)
        turns = page["data"]
        if not tip and turns:
            tip = turns[0].get("id")
        if any(t.get("status") not in ("completed","interrupted","failed") for t in turns):
            return None
        cursor = page.get("nextCursor")
        if not cursor:
            return tip


def fork_idle_evaluation(logical, expected_native):
    """Return a durable child ID, or None if ownership/idle history cannot be confirmed."""
    if not logical or not expected_native:
        return None
    with _fork_lock:
        with db() as c:
            session = _object(c, "sessions", logical)
            if not _is_arm(c, session):
                return None
            current = session.get("nativeThreadId") or logical
            if current != expected_native:
                ancestors = {logical, *(link["parentId"] for link in session.get("nativeContinuations", []))}
                return current if expected_native in ancestors else None

        cwd = (DATA/"cli-workspace").resolve()
        try:
            with agent() as (rpc, _, __):
                requests = count(2)
                def call(method, params):
                    return rpc(next(requests), method, params)

                tip = _idle_tip(call, current, cwd)
                if not tip:
                    return None
                fork = call("thread/fork", dict(threadId=current, lastTurnId=tip, cwd=str(cwd),
                            approvalPolicy="never",sandbox="read-only",ephemeral=False,excludeTurns=True))["thread"]
                child = str(UUID(fork["id"]))
                if child == current or fork.get("forkedFromId") != current:
                    return None
                saved = False
                try:
                    # Do not bind an obsolete snapshot if the owning client started another
                    # turn while Codex was forking. No model turn has been requested.
                    if Path(fork.get("cwd") or "/").resolve() != cwd or _idle_tip(call,current,cwd) != tip:
                        return None
                    with db(True) as c:
                        session = _object(c, "sessions", logical)
                        if not _is_arm(c, session) or (session.get("nativeThreadId") or logical) != current:
                            return None
                        session.setdefault("nativeContinuations", []).append(dict(
                            parentId=current, threadId=child, throughTurnId=tip, createdAt=now(),
                            reason="原会话写锁由其他客户端持有，已从最后一个结束的回合续接"
                        ))
                        session["nativeThreadId"] = child
                        put(c, "sessions", session)
                    saved = True
                    return child
                finally:
                    if not saved:
                        # Only clean up the newly-created, unused child.
                        call("thread/archive", {"threadId":child})
        except (Problem, OSError, ValueError, KeyError, TypeError) as error:
            logging.getLogger(__name__).warning("无法核验评测会话续接（%s）", type(error).__name__)
            return None
