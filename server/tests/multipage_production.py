"""Save, freeze, render, resume and assemble templates with overlapping page-local layer IDs."""
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image,ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def run():
    import serve,workflow as w
    from store import Problem,db,get,init,put,png,image_path
    from template_pages import planning_template
    from production import template_context
    init()
    sources=[]
    for i,color in enumerate(("yellow","green","blue")):
        im=Image.new("RGB",(120,110),color)
        ImageDraw.Draw(im).rectangle((10,10,60,55),fill="navy")
        sources.append(png(im))
    m=dict(id="original",title="有序笔记",body="原始正文",tags=["笔记"],noteId="source",sourceUrl="",category="教育",sub="数学",images=sources)
    customer=dict(id="client",name="教学",category="教育",sub="数学",facts={},assets={})
    other=dict(m,id="other")
    with db(True) as c:
        for material in (m,other):put(c,"materials",material)
        put(c,"customers",customer)
    def edited(i,material=m):
        box=[dict(kind="text",text="原标题",box=[8,8,72,60])]
        out=serve.analyze_material(dict(materialId=material["id"],page=i,engine="manual",boxes=box))
        opts={l["id"]:dict(l,replaceable=l["kind"]=="text") for l in out["renderSpec"]["layers"]}
        return dict(sourcePage=i,analysisId=out["analysisId"],layers=opts,replacementRules={"cover":f"原图 {i+1}：改写 @L01"})
    two,zero=edited(2),edited(0)
    item=dict(name="数学笔记",category="教育",sub="数学",replacementRules=dict(note="用 @P2.L01 呼应 @P1.L01。"),pages=[two,zero])
    template=serve.save(dict(kind="templates",item=item))
    assert [p["sourcePage"] for p in template["pages"]]==[2,0] and template["analysisId"]==two["analysisId"]
    assert template["renderSpec"]==template["pages"][0]["renderSpec"] and template["replacementRules"]["cover"]==two["replacementRules"]["cover"]
    ctx=template_context(planning_template(template))
    assert [p["layerIds"] for p in ctx["pages"]]==[["BG","L01"],["P2.BG","P2.L01"]]
    assert ctx["ruleLayerIds"]["note"]==["P2.L01","L01"]
    for bad in ([two,two],[two,dict(zero,sourcePage=1)],[two,edited(1,other)]):
        try:serve.save(dict(kind="templates",item=dict(item,pages=bad)));raise AssertionError("invalid pages accepted")
        except Problem as e:assert e.status in (400,422)
    try:serve.save(dict(kind="templates",item=dict(item,replacementRules=dict(note="@P3.L01"))));raise AssertionError("dangling page reference")
    except Problem as e:assert e.status==422
    legacy=dict(two,name="调整封面",category="教育",sub="数学",id=template["id"],replacementRules={"cover":"调整 @L01","note":"整篇共用的规则"})
    template=serve.save(dict(kind="templates",expectedRevision=template["detailRevision"],item=legacy))
    assert len(template["pages"])==2 and template["pages"][1]["replacementRules"]["note"]=="整篇共用的规则"
    plain=serve.save(dict(kind="templates",item={k:v for k,v in legacy.items() if k!="id"}))
    assert len(plain["pages"])==1 and plain["renderSpec"]==plain["pages"][0]["renderSpec"]
    sid=str(uuid.uuid4())
    cfg={"id":"cfg","skill_id":"skill-render","skill_sha256":"0"*64,"instructions":"测试制卡","provider":"bailian","model":"stub"}
    with patch.object(w,"start_production_thread",return_value=sid):
        call=w.submit(dict(requestId="frozen",customerId=customer["id"],templateId=template["id"],brief="图文",count=1),True,config_snapshot=cfg)
    with db() as c:
        draw=get(c,"draws",call["drawId"])
        job=w.job(c,call["jobIds"][0])
    job.update(template=draw["candidates"][0],templateName=template["name"],directive=dict(focus="数学"))
    def draft_model(prompt,data,**opts):
        if "focus" in data:
            assert [p["sourcePage"] for p in data["pages"]]==[2,0]
            return dict(note=dict(title="同一篇笔记",body="保留共用的正文。",tags=["数学"]),
                        layers=[dict(id="L01",action="text",text="封面"),dict(id="P2.L01",action="text",text="内页")],warnings=[]),"real-draft-fixture"
        assert "plan" in data
        return {"ok":True,"issues":[]},"audit"
    calls=[]
    def fake_cli(session,task,prompt,images=()):
        if task.startswith("result:"):return sid,"已记录",None
        assert session==sid and task.startswith("image:")
        index=2 if task.endswith(":p2") else 1
        calls.append(index)
        source=template["pages"][index-1]["renderSpec"]["source"]
        assert images[0]==image_path(source) and f'"page":{index}' in prompt
        assert ("封面" if index==1 else "内页") in prompt
        if calls==[1,2]:raise Problem("测试第二页暂不可用",503)
        return sid,"完成",{"image":png(Image.new("RGB",(120,110),"pink" if index==1 else "orange")),
                            "threadId":sid,"task":task}
    def ocr_ok(spec,ref,ops):
        return [dict(id="L01",actual=ops["L01"]["text"],expected=ops["L01"]["text"],match=True)],{"engine":"fixture"}
    with patch.object(w,"qwen",side_effect=draft_model) as drafts,patch.object(w,"cli",side_effect=fake_cli),patch.object(w,"checks",side_effect=ocr_ok):
        try:w.generate_card(job,draw,[]);raise AssertionError("expected second page dependency failure")
        except Problem as e:assert e.status==503
        with db() as c:job=w.job(c,job["id"])
        assert job["pageProgress"]["completed"]==1 and job["pageRenders"][0]["complete"]
        assert "result" not in job and job["plan"]["receipt"]=="real-draft-fixture"
        w.generate_card(job,draw,[])
        assert calls==[1,2,2] and drafts.call_count==2
    r=job["result"]
    # The image stub supplies solid colour for both display titles. Even a passing OCR
    # receipt cannot verify the missing artwork. The replacement is visible for review.
    assert job["status"]=="needs_info" and {i["field"] for i in r["layoutIssues"]}=={"L01","P2.L01"}
    assert all(image_path(i["preview"]).is_file() for i in r["layoutIssues"])
    assert r["images"]==[p["image"] for p in r["pages"]] and r["image"]==r["images"][0]
    assert len(set(r["images"]))==2 and [p["sourcePage"] for p in r["pages"]]==[2,0]
    assert [row["id"] for row in r["checks"]]==["L01","P2.L01"]
    assert all(image_path(ref).is_file() for ref in r["images"])
    combo=dict(sources={k:job["id"] for k in w.FIELDS},sessionId=sid,customerId=customer["id"])
    seen=[]
    def scan(words,note,image,spec,plan):
        seen.append((image,spec["source"],plan["layers"][-1]["text"]))
        hits=[{"field":"L01","word":"测试"}] if len(seen)==2 else []
        return dict(status="命中" if hits else "未命中",hits=hits,coverOCR="已核验",words=["测试"])
    with patch.object(w,"check_deliverable",side_effect=scan):
        try:w.compose(combo);raise AssertionError("invalid interior page was accepted")
        except Problem as e:assert e.status==422 and "第 2 页" in str(e)
    assert seen==[(r["images"][i],p["renderSpec"]["source"],["封面","内页"][i]) for i,p in enumerate(template["pages"])]
    saved=w.compose(combo)
    assert saved["images"]==r["images"] and saved["image"]==r["image"] and saved==w.compose(combo)
    print("通过多页模板原子保存、顺序与模板冻结、每页图层引用、单篇备稿、逐页生成与校验、第二页重试、组合稿内页敏感词检查和旧客户端编辑兼容。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TUXU_DATA_DIR"]=tmp
        run()
