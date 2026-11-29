"""Deliver one card turn's exact instructions and immutable images to its native agent."""
import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from store import DATA, require


TICKET = re.compile(r"txstep_[0-9a-f]{48}")
MEDIA_FILE = re.compile(r"[0-9a-f]{64}\.(?:png|jpg|webp)")
VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
TOOL = {
    "name": "read_step",
    "description": "Read the exact task instructions and all reference images for your assigned card step.",
    "inputSchema": {"type": "object", "properties": {"ticket": {"type": "string"}},
                    "required": ["ticket"], "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


@contextmanager
def task_input(parent, child, task, prompt, images=()):
    from card_agents import check_target
    check_target(parent, child, task)
    queue = DATA / "card-inputs"
    queue.mkdir(mode=0o700, exist_ok=True)
    ticket = "txstep_" + secrets.token_hex(24)
    entry = queue / ticket
    received = queue / (ticket + ".received")
    media = (DATA / "media").resolve()
    names = []
    for image in images:
        path = Path(image).resolve()
        require(path.parent == media and MEDIA_FILE.fullmatch(path.name) and path.is_file(),
                "子 Agent 的图片附件应来自本资料库的不可变媒体", 422)
        names.append(path.name)
    request = {"threadId": child, "prompt": prompt, "images": names}
    # Only the receiving agent gets the token, after the descriptor is fully written.
    fd = os.open(entry, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(request, file, ensure_ascii=False)
        yield ticket
        require(received.is_file(), "子 Agent 未读取本卡步骤的原始输入，未接收本轮结果", 502)
    finally:
        entry.unlink(missing_ok=True)
        received.unlink(missing_ok=True)


def read_step(queue, ticket, caller, turn_id=None):
    if not isinstance(ticket, str) or not TICKET.fullmatch(ticket):
        raise ValueError("无效的步骤凭据")
    entry = queue / ticket
    try:
        request = json.loads(entry.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("此步骤已结束或凭据无效") from None
    if request["threadId"] != caller:
        raise ValueError("此步骤属于另一张卡的子 Agent")
    content = [{"type": "text", "text": request["prompt"]}]
    media = (queue.parent / "media").resolve()
    delivered = []
    for name in request["images"]:
        if not MEDIA_FILE.fullmatch(name):
            raise ValueError("图片引用无效")
        path = (media / name).resolve()
        if path.parent != media:
            raise ValueError("图片不在本资料库")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != path.stem:
            raise ValueError("图片与不可变媒体的校验值不符")
        content.append({"type": "image", "mimeType": mimetypes.guess_type(name)[0],
                        "data": base64.b64encode(data).decode("ascii")})
        delivered.append({"path": str(path), "sha256": path.stem})
    receipt = queue / (ticket + ".received")
    with tempfile.NamedTemporaryFile(dir=queue, mode="w", encoding="utf-8", delete=False) as output:
        temporary = Path(output.name)
        json.dump({"threadId":caller,"turnId":turn_id,"images":delivered}, output)
    os.replace(temporary, receipt)
    if not entry.exists():
        receipt.unlink(missing_ok=True)
        raise ValueError("此步骤已结束")
    return content


def _receipt(ticket):
    if not isinstance(ticket, str) or not TICKET.fullmatch(ticket):
        return {}
    try:
        return json.loads((DATA / "card-inputs" / (ticket + ".received")).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def delivered_images(ticket):
    return _receipt(ticket).get("images", [])


def received_step(ticket, child, turn_id):
    receipt = _receipt(ticket)
    return bool(turn_id and receipt.get("threadId") == child and receipt.get("turnId") == turn_id)


def discard_abandoned_inputs():
    """Only the service that already owns worker.lock calls this before starting any workers."""
    queue = DATA / "card-inputs"
    if queue.is_dir():
        for path in queue.iterdir():
            if TICKET.fullmatch(path.name.removesuffix(".received")) and path.is_file():
                path.unlink(missing_ok=True)


def dispatch(queue, method, params):
    if method == "initialize":
        requested = params.get("protocolVersion")
        return {"protocolVersion": requested if requested in VERSIONS else VERSIONS[-1],
                "capabilities": {"tools": {}}, "serverInfo": {"name": "tuxu_card", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call" and params.get("name") == TOOL["name"]:
        try:
            caller = params.get("_meta") or {}
            return {"content": read_step(queue, params.get("arguments", {}).get("ticket"),
                                         caller.get("threadId"), caller.get("turnId"))}
        except (ValueError, OSError, KeyError, TypeError) as err:
            message = str(err) if isinstance(err, ValueError) else "无法读取该卡步骤的输入"
            return {"isError": True, "content": [{"type": "text", "text": message}]}
    raise LookupError()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--queue", required=True, type=Path)
    queue = parser.parse_args().queue.resolve()
    for line in sys.stdin:
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or "id" not in req:
                continue
            response = {"jsonrpc": "2.0", "id": req["id"]}
            try:
                response["result"] = dispatch(queue, req.get("method"), req.get("params") or {})
            except LookupError:
                response["error"] = {"code": -32601, "message": "Method not found"}
            print(json.dumps(response, ensure_ascii=False, separators=(",", ":")), flush=True)
        except (ValueError, TypeError):
            continue


if __name__ == "__main__":
    main()
