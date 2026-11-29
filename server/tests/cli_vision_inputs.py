"""Verify visual analysis and ImageGen use different attachment/receipt semantics."""
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STUB = """#!/usr/bin/env python3
import json,os,pathlib,sys,shutil
root=pathlib.Path(os.environ['TUXU_DATA_DIR'])
args=sys.argv[1:]
task=sys.stdin.read()
with (root/'argv.jsonl').open('a') as f:
    f.write(json.dumps(args)+'\\n')
sid=os.environ['TEST_SID']
if 'resume' in args and task!='wrong-thread':
    sid=args[args.index('resume')+1]
def event(kind,**payload):print(json.dumps(dict(type=kind,**payload)),flush=True)
event('thread.started',thread_id=sid)
event('turn.started')
event('item.completed',item={'type':'agent_message','id':'a','phase':'commentary','text':'正在识别'})
if task=='generate':
    out=pathlib.Path(os.environ['CODEX_HOME'])/'generated_images'/sid/'generated.png'
    out.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(args[args.index('-i')+1],out)
    event('item.completed',item={'type':'image_generation','id':'im','output_path':str(out)})
answer={'type':'agent_message','id':'b','text':'{"layers":[]}'}
if task=='hidden':
    answer.update(phase='final_answer',moderation={'display':{'mode':'hide'}})
elif task!='legacy':
    answer['phase']='final_answer'
event('item.completed',item=answer)
event('turn.completed')
"""


def verify():
    from PIL import Image
    from store import DATA, Problem, db, init, put
    from providers import cli

    init()
    binary = Path(os.environ["TUXU_CODEX_BIN"])
    binary.write_text(STUB)
    binary.chmod(0o700)
    front, detail = DATA/"original.png", DATA/"layer crop.png"
    for p in (front, detail):
        Image.new("RGB",(32,32),"white").save(p)
    schema = DATA/"layers.json"
    schema.write_text('{"type":"object","properties":{"layers":{"type":"array","items":{"type":"string"}}},'
                      '"required":["layers"],"additionalProperties":false}')
    new_sid = os.environ["TEST_SID"]
    sid, answer, receipt = cli(None, "layers", "inspect", vision_inputs=(front, detail), schema=schema)
    assert sid == new_sid and json.loads(answer) == {"layers":[]} and receipt is None
    resumed = str(uuid4())
    assert cli(resumed, "layers", "inspect", vision_inputs=(front,), schema=schema)[0] == resumed

    def rejected(expected, run):
        try:
            run()
        except Problem as exc:
            assert exc.status == expected, str(exc)
        else:
            raise AssertionError("call should have been rejected")

    rejected(502, lambda:cli(resumed, "layers", "wrong-thread", vision_inputs=(front,), schema=schema))
    rejected(400, lambda:cli(resumed, "layers", "invalid", images=(front,), vision_inputs=(front,)))
    rejected(400, lambda:cli(None, "image", "generate", images=(front,)))
    rejected(400, lambda:cli(None, "layers", "missing", vision_inputs=(DATA/"absent.png",)))
    rejected(502, lambda:cli(resumed, "image", "missing-receipt", images=(front,)))
    _, _, receipt = cli(resumed, "image", "generate", images=(front,))
    assert receipt["threadId"] == resumed and receipt["filename"] == "generated.png"
    rejected(502, lambda:cli(resumed, "image", "generate", images=(front,)))  # stale output
    commands = [json.loads(line) for line in (DATA/"argv.jsonl").read_text().splitlines()]
    inspect, resume = commands[:2]
    assert "resume" not in inspect and inspect[-2:] == ["--","-"]
    assert inspect[inspect.index("image_generation")-1] == "--disable"
    assert inspect[inspect.index("--output-schema")+1] == str(schema)
    assert [inspect[i+1] for i,key in enumerate(inspect) if key=="-i"] == [str(front),str(detail)]
    assert resume[resume.index("resume")+1] == resumed
    assert commands[-1][commands[-1].index("image_generation")-1] == "--enable"
    with db() as c:
        assert c.execute("SELECT count(*) FROM cli_turns").fetchone()[0] == 3
    with db(True) as c:put(c,"sessions",{"id":resumed})
    for prompt,options in (("text",dict(schema=schema)),("legacy",dict(schema=schema)),("draft",dict(final_only=True))):
        _,reply,_=cli(resumed,"directions:test",prompt,**options)
        assert json.loads(reply)=={"layers":[]}
        with db() as c:
            stored=c.execute("SELECT reply FROM cli_turns WHERE session=? AND task=? ORDER BY seq DESC LIMIT 1",(resumed,"directions:test")).fetchone()[0]
            assert stored==reply
            assert c.execute("SELECT count(*) FROM cli_events WHERE session=? AND task=? AND text=?",(resumed,"directions:test","正在识别")).fetchone()[0]>=1
    assert cli(resumed,"directions:test","hidden",schema=schema)[1]==""
    print("通过：新建与续接识别会话读取原图、只返回结构化正文；生图仍验证同一会话、本轮唯一新 PNG。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        os.environ.update(TUXU_DATA_DIR=str(root/"data"),CODEX_HOME=str(root/"home"),
                          TUXU_CODEX_BIN=str(root/"cli"),TEST_SID=str(uuid4()))
        verify()
