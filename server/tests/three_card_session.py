"""Legacy queued three-card draws retain one native direction turn and valid refusals."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def check():
    import eval_pairs
    import workflow
    from codex_session import reply_object
    from store import Problem,db,dump,get,init,now,put,rows

    init()
    customer=dict(id="customer",name="数学",product="习题",category="教育",sub="数学",facts={})
    template=dict(id="math",name="算术",category="教育",sub="数学",renderSpec={"note":{"title":"练习","body":"读题"},"source":"img"})
    with db(True) as c:
        put(c,"customers",customer)
        put(c,"templates",template)
    sid=str(uuid4())
    with patch.object(workflow,"start_production_thread",return_value=sid) as start:
        first=workflow.submit(dict(customerId="customer",brief="做三份练习",requestId="batch"),True)
        start.assert_called_once()
    keys=first["jobIds"]
    assert len(keys)==3
    # Old draws were queued before the native subagent mode existed.
    with db(True) as c:
        legacy = get(c, "draws", first["drawId"])
        legacy.pop("cardExecution", None)
        legacy["planTogether"] = True
        put(c, "draws", legacy)
        assert [s["id"] for s in rows(c,"sessions")]==[sid]
        first_job=workflow.job(c,keys[0])
    results=[(template,{"choice":"T001"}),(None,{"choice":"UNSUITABLE","options":{"T001":"算术","UNSUITABLE":"无合适模板"}}),
             (template,{"choice":"T001"})]
    directions={"A":"条件","B":"课程","C":"提问"}
    combined="已收到，我会结合模板规划三个方向。\n\n"+dump(directions)
    with patch.object(workflow,"cli",return_value=(sid,combined,None)) as cli, \
         patch.object(workflow,"select_category",return_value={"choice":"C001","path":["教育","数学"]}) as cat, \
         patch.object(workflow,"service_key",return_value=True),patch.object(workflow,"select",side_effect=results) as select, \
         patch.object(workflow,"generate_card") as render:
        workflow.produce(first_job)
        assert cat.call_count==1 and select.call_count==3 and cli.call_count==1
        assert cli.call_args.args[:2]==(sid,"directions:"+first["drawId"])
        with db() as c:
            cards=[workflow.job(c,key) for key in keys]
        assert [c["sessionId"] for c in cards]==[sid]*3
        assert [(c.get("templateName"),c["status"]) for c in cards]==[("算术","planning"),(None,"no_match"),("算术","queued")]
        assert [c["directive"]["focus"] for c in cards]==["条件","课程","提问"]
        workflow.produce(cards[2])
        assert cli.call_count==cat.call_count==1 and select.call_count==3
        assert [call.args[0]["id"] for call in render.call_args_list]==[keys[0],keys[2]]
    assert reply_object("正在校对。\n```json\n"+dump(directions)+"\n```")==directions
    for invalid in ('', '等待完成', '[{}]', '{}\n{}','{"outer":\n{"A":"中断"}'):
        try:reply_object(invalid)
        except ValueError:pass
        else:raise AssertionError("accepted incomplete or ambiguous output")
    with db() as c:draw=get(c,"draws",first["drawId"])
    draw.pop("directions")
    task="directions:"+draw["id"]
    with db(True) as c:
        put(c,"draws",draw)
        c.execute("INSERT INTO cli_turns(session,task,reply,created) VALUES(?,?,?,?)",(sid,task,combined,now()))
    with patch.object(workflow,"cli",side_effect=AssertionError("existing planning turn was repeated")):
        workflow.plan_batch_directions(draw)
    with db() as c:assert get(c,"draws",draw["id"])["directions"]["A"]["focus"]==directions["A"]
    with patch.object(workflow,"cli",return_value=(sid,'进度说明\n{"card":"B"}',None)):
        try:workflow.prepare_direction(sid,"fresh",0,draw,[])
        except Problem as err:assert err.status==502 and "回执" in str(err)
        else:raise AssertionError("wrong card accepted")
    completed=cards[0]
    completed["plan"]={"note":{"title":"题目","body":"正文","tags":["高中"]}}
    completed["result"]={"image":"image","checks":[]}
    workflow.save_job(completed,"review")
    record={"id":"comparison","mode":"paired","case_id":"case","type":"content","created":"today","title":"测试",
            "arms":{k:{"jobIds":[key],"stage":"tracking","sessionId":sid} for k,key in zip("AB",keys)}}
    with db(True) as c:
        put(c,eval_pairs.RUNS,record)
        view=eval_pairs.view(c,record,True)
        assert view["stage"]=="review" and view["arms"][1]["stage"]=="no_match"
        assert view["arms"][1]["selectionOutcome"]=={"category":["教育","数学"],"candidateCount":1}
        assert all("role" not in arm and "modelConfig" not in arm for arm in view["arms"])
        for body in ({"choice":"B"},{"choice":"tie"},{"choice":"A","fieldChoices":{"image":"A"}}):
            try:eval_pairs.review(c,record,body)
            except Problem as exc:assert exc.status==422
            else:raise AssertionError("invalid vote accepted")
        eval_pairs.review(c,record,{"choice":"A","note":"A 出了完整图文"})
        assert get(c,eval_pairs.RUNS,record["id"])["choice"]=="A"
    print("三卡同一会话及同一规划回合、三张先选模、拒选不影响其他卡、单边拒选的盲评约束通过。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as d:
        os.environ["TUXU_DATA_DIR"]=d
        check()
