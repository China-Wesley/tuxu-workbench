"""Run both evaluation types through the workbench with isolated data and model responses."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check():
    from PIL import Image, ImageDraw, ImageFont
    import serve
    import workflow
    from store import db, get, init, png, put, rows, Problem

    init()
    route=lambda path,body=None:serve.production_evaluation("/api/evaluation/production/"+path,body)
    def wait(key,predicate):
        end=time.monotonic()+35
        while time.monotonic()<end:
            r=route("runs/"+key)
            if r["stage"]=="failed":raise AssertionError(r.get("error"))
            if predicate(r):return r
            time.sleep(.1)
        raise AssertionError("execution timed out")

    picture=Image.new("RGB",(480,260),"white")
    font=ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc",60)
    ImageDraw.Draw(picture).text((45,75),"ALGEBRA",font=font,fill="black")
    material=serve.material(dict(title="数学练习",body="先判断条件，再画草图。",tags=["数学"],
                                 category="教育",sub="高中",images=[png(picture)]))
    request=dict(type="template",materialId=material["id"])
    case=route("cases",request)
    assert route("cases",request)==case and case["page"]==0
    with db(True) as c:put(c,"materials",{**material,"body":"更新后的参考文案"})
    with patch.object(serve,"qwen",return_value=({"cover":"改写 @L01","note":"@标题 与 @L01 呼应"},"test-rules")) as model:
        start={"caseId":case["id"],"requestId":"template-check","engine":"local",
               "modelConfig":{"provider":"bailian","model":"qwen-plus"}}
        run=route("runs",start)
        assert route("runs",start)["id"]==run["id"]
        result=wait(run["id"],lambda r:r["stage"]=="review")
        model.assert_called_once()
        assert "图文模板制作" in model.call_args.args[0]
    template=result["product"]
    assert template["renderSpec"]["note"]["body"]==material["body"]
    assert all(result["checks"].values()) and result["ruleReceipt"]["ruleSkill"]["name"]=="tuxu-produce-template"
    assert route("runs/"+run["id"]+"/review",dict(verdict="通过"))["stage"]=="reviewed"
    with db(True) as c:
        assert not rows(c,"templates")
        put(c,"templates",template)
        put(c,"customers",dict(id="customer",name="客户",product="数学课程",category="教育",sub="高中",facts={},assets={}))
    from uuid import uuid4
    import json
    import native_evaluation, eval_pairs
    import production
    from store import DATA
    selector_version="skill-"+("b"*64)
    home=DATA/"evaluation/runs/.versions"
    folder=home/"skills"/selector_version
    folder.mkdir(parents=True)
    selector_source="---\nname: tuxu-select-template\n---\n更侧重可替换的数学场景。"
    (folder/"SKILL.md").write_text(selector_source)
    (home/"imports.json").write_text(json.dumps({"skills":[{"id":selector_version,"note":"试验选模规则"}]}))
    families=route("inputs")["skillFamilies"]
    assert {r["name"] for r in families}==set(eval_pairs.FAMILIES)
    assert any(v["id"]==selector_version for f in families for v in f["versions"])
    content=route("cases",dict(type="content",customerId="customer",brief="写一份数学笔记"))
    with db(True) as c:put(c,"customers",dict(get(c,"customers","customer"),name="新名称"))
    assert route("cases/"+content["id"])["customer"]["name"]=="客户"

    pair=dict(caseId=content["id"],requestId="content-check",arms={
        "control":{"skills":{eval_pairs.SELECTOR:"builtin"}},
        "experiment":{"skills":{eval_pairs.SELECTOR:selector_version}}})
    with patch.object(workflow,"start_production_thread",side_effect=lambda _:str(uuid4())):
        run=route("runs",pair)
        key=run["id"]
        assert route("runs",pair)["id"]==key
        r=wait(key,lambda r:all(x["stage"]=="queued" and any(e["label"]=="已排队" for e in x["events"]) for x in r["arms"]))
    assert not any("role" in x or "skills" in x or "drawId" in x or "sessionId" in x for x in r["arms"])
    def rejected(op,status):
        try:op();raise AssertionError("request should have failed")
        except Problem as err:assert err.status==status, str(err)
    rejected(lambda:route("runs",dict(caseId=case["id"],requestId="content-check")),409)
    rejected(lambda:route("runs",dict(pair,arms={"control":{},"experiment":{}})),409)
    rejected(lambda:route("runs/"+key+"/review",dict(choice="A")),409)
    rejected(lambda:route("runs/"+key+"/evidence"),409)
    with db(True) as c:
        private=get(c,native_evaluation.RUNS,key)
        specs=get(c,eval_pairs.SPECS,key)["arms"]
        groups=[get(c,"draws",arm["drawId"]) for arm in private["arms"].values()]
        assert all(draw["customer"]["name"]=="客户" for draw in groups)
        assert len({x["sessionId"] for x in groups})==2 and groups[0]["candidates"]==groups[1]["candidates"]
        assert {d["selectionInstructions"] for d in groups}=={"更侧重可替换的数学场景。",production.skill(eval_pairs.SELECTOR)[0]}
        assert all(d["skills"][1]["name"]==eval_pairs.SELECTOR for d in groups)
    arm_b=private["arms"]["B"]
    with db() as c:failed=workflow.job(c,arm_b["jobIds"][0])
    failed["error"]="服务暂时离线"
    workflow.save_job(failed,"failed")
    assert route("runs/"+key+"/retry",{"label":"B"})["id"]==key
    with db() as c:assert workflow.job(c,arm_b["jobIds"][0])["status"]=="queued"
    for label in "AB":
        arm=private["arms"][label]
        with db() as c:
            draw=get(c,"draws",arm["drawId"])
            j=workflow.job(c,arm["jobIds"][0])
        j.update(template=template,templateName=template["name"],skills=draw["skills"],categorySelection={"path":["教育","高中"]})
        note={"title":"数学"+label,"body":"例题解析","tags":["数学"]}
        if label=="A":
            from cli_telemetry import record_event
            j["copyRevision"]={"round":1,"status":"repairing","fields":["body"],"passed":[],"pending":["body"]}
            j["draftCheckpoint"]={"plan":{"note":note}}
            record_event(j["sessionId"],"repair-copy:"+j["id"],"start","GROUP_PRIVATE_MODEL",run="private-run")
            record_event(j["sessionId"],"repair-copy:"+j["id"],"assistant","GROUP_PRIVATE_REPLY",run="private-run")
        workflow.save_job(j,"drafting")
        if label=="A":
            interim=next(a for a in route("runs/"+key)["arms"] if a["label"]==label)
            assert interim["draftPreview"] and interim["copyRevision"]["status"]=="repairing" and interim["note"]==note
            assert any(e["label"]=="定向修订 · 开始" for e in interim["events"])
            assert "GROUP_PRIVATE" not in str(interim) and j["sessionId"] not in str(interim)
            j.pop("draftCheckpoint")
            j["copyRevision"].update(status="checked",passed=["body"],pending=[])
        j["plan"]={"note":note}
        if label=="A":j["plan"]["reviewIssues"]=[dict(field="title",reason="缺少事实依据")]
        workflow.save_job(j,"imaging")
        j["result"]={"image":material["images"][0],"checks":[],"missing":[],"sensitiveCheck":{"status":"无词表"}}
        if label=="A":j["result"]["layoutIssues"]=[dict(field="L02",reason="文字超出图层")]
        workflow.save_job(j,"needs_info" if label=="A" else "review")
    pending=route("runs/"+key)
    assert pending["stage"]=="review" and pending["arms"][0]["templateImage"]
    assert "drafting" in [e["stage"] for e in pending["arms"][0]["events"]]
    flagged=next(a for a in pending["arms"] if a["label"]=="A")
    assert flagged["stage"]=="needs_info" and flagged["reviewIssues"][0]["field"]=="title" and flagged["image"]
    assert flagged["layoutIssues"][0]["field"]=="L02" and not flagged["checks"]["图层排版核验"]
    assert not flagged["checks"]["文稿字段核验"] and not flagged["draftPreview"]
    rejected(lambda:route("runs/"+key+"/review",dict(choice="neither")),400)
    vote=dict(choice="neither",note="两个版本都没说明适用年级",fieldChoices={"image":"A","body":"neither"})
    voted=route("runs/"+key+"/review",vote)
    assert voted["stage"]=="reviewed" and voted["fieldChoices"]==vote["fieldChoices"]
    assert {arm["role"] for arm in voted["arms"]}=={"control","experiment"}
    assert route("runs/"+key+"/review",vote)["reviewedAt"]==voted["reviewedAt"]
    rejected(lambda:route("runs/"+key+"/review",dict(choice="B")),409)
    evidence=route("runs/"+key+"/evidence")
    for arm in evidence["arms"]:
        assert arm["image"] and arm["note"] and len(arm["skills"])==3
        if arm["role"]=="experiment":assert arm["skills"][1]["version"]==selector_version
    print("通过：素材制版、原始客户档案冻结、两组独立会话和版本、同一候选池、持续进度、单组重试、盲评与揭盲、分项选择、拒绝原因、幂等和归因证据。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        os.environ["TUXU_DATA_DIR"]=folder
        check()
