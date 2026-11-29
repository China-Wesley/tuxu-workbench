"""Round-trip prompts and immutable images across the child agent's stdio tool."""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))


def verify():
    from card_agent_inputs import delivered_images, task_input
    from cli_telemetry import public_text
    from store import DATA, Problem, db, image_path, init, png, put

    init()
    with db(True) as c:
        put(c, "card_agents", {"id":"card", "parentThreadId":"parent", "threadId":"child"})
    images = [image_path(png(Image.new("RGB", (24, 16), color))) for color in ("red","blue")]
    prompt = '请按顺序读取两张图。\n保留 "标题" 的引号。'

    def rpc(ticket, caller="child"):
        request = {"jsonrpc":"2.0", "id":2, "method":"tools/call",
                   "params":{"name":"read_step","arguments":{"ticket":ticket},"_meta":{"threadId":caller}}}
        run = subprocess.run([sys.executable, "-B", str(SERVER / "card_agent_inputs.py"),
                              "--queue", str(DATA / "card-inputs")],
                             input=json.dumps(request)+"\n", text=True, capture_output=True, check=True)
        return json.loads(run.stdout)["result"]

    with task_input("parent","child","image:card:p2",prompt,images) as ticket:
        assert ticket not in public_text(f"read_step {ticket}")
        assert not delivered_images(ticket)
        assert rpc(ticket, "other-card")["isError"] and not delivered_images(ticket)
        content = rpc(ticket)["content"]
        assert content[0] == {"type":"text","text":prompt}
        assert [base64.b64decode(item["data"]) for item in content[1:]] == [p.read_bytes() for p in images]
        assert delivered_images(ticket) == [{"path":str(p),"sha256":p.stem} for p in images]
    assert rpc(ticket)["isError"] and rpc("../file")["isError"]
    try:
        with task_input("parent","child","draft:card",prompt):pass
    except Problem as exc:
        assert exc.status == 502
    else:
        raise AssertionError("Unread input accepted")
    try:
        with task_input("parent","wrong-child","draft:card",prompt):pass
    except Problem as exc:
        assert exc.status == 409
    else:
        raise AssertionError("Wrong child accepted")
    print("通过：子 Agent 按卡领取原始提示与有序原图，逐张哈希可查，未领取、错误归属和过期凭据均不能交付。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as workspace:
        os.environ["TUXU_DATA_DIR"] = workspace
        verify()
