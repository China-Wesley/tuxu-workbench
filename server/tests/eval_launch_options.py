"""Latest catalog defaults, transient group settings and a frozen multi-page template."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def check():
    import eval_pairs
    import native_evaluation as evaluation
    import serve
    import workflow
    from PIL import Image, ImageDraw
    from stage_settings import TEMPLATE_SKILL
    from store import DATA,Problem,db,get,init,png,put

    init()
    directory=DATA/"evaluation/runs/.versions"
    (directory/"production").mkdir(parents=True)
    rows=[]
    def register(family,number):
        content=f"---\nname: {family}\n---\n本版编号 {number}"
        key="skill-"+hashlib.sha256(content.encode()).hexdigest()
        f=directory/"skills"/key/"SKILL.md"
        f.parent.mkdir(parents=True)
        f.write_text(content)
        rows.append(dict(id=key,name=family,note=f"版本 {number}",number=number))
        return key
    latest={name:register(name,2) for name in [*eval_pairs.FAMILIES,TEMPLATE_SKILL]}
    older={name:register(name,1) for name in latest}
    (directory/"imports.json").write_text(json.dumps({"skills":rows}))
    cfg=lambda n,model:dict(id="config-"+str(n)*64,number=n,
        config=dict(provider="codex",model=model,skill_id=latest[eval_pairs.production.RENDERER],stage="content"))
    configs=directory/"production/content.json"
    cfg1,cfg2=cfg(1,"older-model"),cfg(2,"newest-model")
    newer_bailian=cfg(3,"qwen-plus")
    newer_bailian["config"]["provider"]="bailian"
    configs.write_text(json.dumps([newer_bailian,cfg2,cfg1]))
    template_cfg=dict(id="config-"+("4"*64),number=4,config=dict(stage="template",provider="bailian",model="qwen-plus"))
    (directory/"production/template.json").write_text(json.dumps([template_cfg]))
    (DATA/"evaluation/active.json").write_text(json.dumps({"content":cfg1["id"],"selection":older[eval_pairs.SELECTOR]}))
    def route(path,body=None):
        return serve.production_evaluation("/api/evaluation/production/"+path,body)
    options=route("inputs")
    assert {r["name"]:r["latest"] for r in options["skillFamilies"]}=={n:latest[n] for n in eval_pairs.FAMILIES}
    assert options["templateSkillFamily"]["latest"]==latest[TEMPLATE_SKILL]
    assert options["modelDefaults"]["content"]["id"]==cfg2["id"]
    assert options["modelDefaults"]["content"]["provider"]=="codex"
    assert (options["modelDefaults"]["template"]["provider"],options["modelDefaults"]["template"]["model"])==("codex","default")
    with db(True) as c:
        put(c,"customers",dict(id="math",name="数学客户",category="教育",sub="高中",facts={}))
        put(c,"templates",dict(id="t",name="笔记模板",category="教育",sub="高中",renderSpec={"note":{"title":"数学原文"}}))
    case=route("cases",dict(type="content",customerId="math",brief="给家长的笔记"))
    request=dict(caseId=case["id"],requestId="transient",arms={"control":{},
                 "experiment":{"skills":{eval_pairs.SELECTOR:older[eval_pairs.SELECTOR]},
                               "modelConfig":{"provider":"bailian","model":"example-model"}}})
    before=configs.read_bytes()
    with patch.object(eval_pairs,"schedule"):
        run=route("runs",request)
    with patch.object(workflow,"start_production_thread",side_effect=lambda _:str(uuid4())):
        for label in "AB":
            eval_pairs.launch(run["id"],label)
    with db() as c:
        stored=get(c,evaluation.RUNS,run["id"])
        specs=get(c,eval_pairs.SPECS,run["id"])["arms"]
        assert len({a["sessionId"] for a in stored["arms"].values()})==2
        for label,arm in stored["arms"].items():
            assert len(arm["jobIds"])==1
            config=specs[label]["renderConfig"]
            expected="newest-model" if specs[label]["role"]=="control" else "example-model"
            assert config["model"]==expected
            assert get(c,"draws",arm["drawId"])["productionSettings"]["model"]==expected
    assert before==configs.read_bytes()
    with db(True) as c:
        original=get(c,"templates","t")
        put(c,"templates",{**original,"id":"shared","name":"共用数学模板","sub":"高中 / 数学","detailRevision":3})
        put(c,"templates",{**original,"id":"unrelated","category":"家居","sub":"装饰"})
    preset=route("cases",dict(type="content",customerId="math",brief="给家长的笔记",templateId="t"))
    choices=route("cases/"+preset["id"]+"/templates")
    assert choices["defaultTemplateId"]=="t" and {t["id"] for t in choices["templates"]}=={"t","shared"}
    renderer=eval_pairs.production.RENDERER
    fixed=dict(caseId=preset["id"],requestId="fixed-template",templateSelection={"mode":"manual","templateId":"shared","revision":3},
               arms={"control":{"skills":{renderer:latest[renderer]}},"experiment":{"skills":{renderer:older[renderer]}}})
    def rejected(payload,status):
        try:route("runs",payload)
        except Problem as e:assert e.status==status,str(e)
        else:raise AssertionError("expected rejection")
    with patch.object(eval_pairs,"schedule"):
        rejected(dict(fixed,templateSelection={"mode":"manual","templateId":"unrelated"}),422)
        rejected(dict(fixed,templateSelection={"mode":"manual","templateId":"shared","revision":2}),409)
        rejected(dict(fixed,arms={"control":{},"experiment":{"modelConfig":{"provider":"codex","model":"different"}}}),400)
        manual=route("runs",fixed)["id"]
        rejected(dict(fixed,templateSelection={"mode":"auto"}),409)
        auto=route("runs",dict(request,caseId=preset["id"],requestId="auto-override",templateSelection={"mode":"auto"}))["id"]
    with db(True) as c:
        t=get(c,"templates","shared")
        put(c,"templates",{**t,"name":"后续修订","detailRevision":4})
    assert route("runs",fixed)["id"]==manual
    with patch.object(workflow,"start_production_thread",side_effect=lambda _:str(uuid4())), \
         patch.object(workflow,"select_category",side_effect=AssertionError("manual category selection")), \
         patch.object(workflow,"select",side_effect=AssertionError("manual template selection")), \
         patch.object(workflow,"prepare_direction",side_effect=AssertionError("manual direction generation")):
        for label in "AB":
            eval_pairs.launch(manual,label)
            eval_pairs.launch(auto,label)
            with db() as c:
                arm=get(c,evaluation.RUNS,manual)["arms"][label]
                draw=get(c,"draws",arm["drawId"])
                j=workflow.job(c,arm["jobIds"][0])
                automatic=get(c,evaluation.RUNS,auto)["arms"][label]
                auto_draw=get(c,"draws",automatic["drawId"])
            assert not auto_draw["manual"] and len(auto_draw["candidates"])>1
            assert [s["name"] for s in draw["skills"]]==[renderer]
            workflow.produce(j,select_only=True)
            assert j["template"]==t and j["directive"]["focus"]=="给家长的笔记"
    detail=route("runs/"+manual)
    assert detail["templateSelection"]=={"mode":"manual","templateId":"shared","name":"共用数学模板","revision":3}
    assert all(a["templateName"]=="共用数学模板" and "role" not in a for a in detail["arms"])
    with db() as c:
        specs=get(c,eval_pairs.SPECS,manual)["arms"]
        assert {s["snapshots"][renderer][1]["version"] for s in specs.values()}=={latest[renderer],older[renderer]}
        finished=[workflow.job(c,a["jobIds"][0]) for a in get(c,evaluation.RUNS,manual)["arms"].values()]
    for j in finished:
        version=j["skills"][0]["version"]
        j.update(plan={"note":{"title":"数学笔记","body":"版本 "+version,"tags":[]}},result={"image":"/example.png"})
        workflow.save_job(j,"review")
    reviewed=route("runs/"+manual+"/review",dict(choice="tie",fieldChoices={"body":"tie"}))
    assert all(a["templateName"]=="共用数学模板" and len(a["skills"])==1
               and a["note"]["body"]=="版本 "+a["skills"][0]["version"] for a in reviewed["arms"])
    images=[]
    for color in ("red","green","white"):
        page_image=Image.new("RGB",(90,60),color)
        ImageDraw.Draw(page_image).text((15,14),"Math",fill="black")
        images.append(png(page_image))
    material=serve.material(dict(title="模板原文",body="共享原文",tags=["数学"],category="教育",sub="高中",images=images))
    template_case=route("cases",dict(type="template",materialId=material["id"],pages=[2,0]))
    assert template_case["pages"]==[2,0]
    with patch.object(evaluation.executor,"submit"):
        trial=route("runs",dict(caseId=template_case["id"],requestId="template-default"))
    calls=[]
    rule_order=[]
    both_started=threading.Barrier(2)
    def analyze(p,snapshot,config_snapshot):
        calls.append((p["engine"],p["page"],config_snapshot["skill_id"]))
        if len(calls)<=2:
            both_started.wait(timeout=4)
        if p["page"]==2 and sum(1 for _,page,_ in calls if page==2)==1:
            raise RuntimeError("可重试的测试故障")
        return serve.analyze_material(dict(p,engine="manual",boxes=[dict(text="示例",box=[10,10,70,35])]),snapshot=snapshot)
    def rules(p,config_snapshot):
        with db() as c:
            assert set(get(c,evaluation.RUNS,trial["id"])["analysisPages"])=={"0","2"}
        rule_order.append(len(rule_order)+1)
        return dict(cover=f"更新 @P{rule_order[-1]}.L01",note="匹配 @P2.L01",ruleSkill={"name":TEMPLATE_SKILL,"version":config_snapshot["skill_id"]})
    evaluation.execute(trial["id"],analyze,rules,serve.save)
    failed=route("runs/"+trial["id"])
    assert failed["stage"]=="failed" and "原图 3" in failed["error"] and not rule_order
    with patch.object(evaluation.executor,"submit"):
        route("runs/"+trial["id"]+"/retry",{})
    evaluation.execute(trial["id"],analyze,rules,serve.save)
    completed=route("runs/"+trial["id"])
    assert completed["stage"]=="review",completed.get("error")
    assert sorted(p for _,p,_ in calls)==[0,2,2] and rule_order==[1,2]
    assert all(engine=="codex" and version==latest[TEMPLATE_SKILL] for engine,_,version in calls)
    assert [p["sourcePage"] for p in completed["product"]["pages"]]==[2,0]
    assert all(completed["checks"].values()),completed["checks"]
    print("通过：固定同版模板、跳过选模、共用模型与要求、A/B 生成版本与揭盲、自动选模覆盖预设、多页制版。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as directory:
        os.environ["TUXU_DATA_DIR"]=directory
        check()
