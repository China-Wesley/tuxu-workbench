"""Exercise Codex layer recognition, immutable artwork and caching without model usage."""
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def run():
    import serve
    import template_recognition as tr
    from layers import analyze
    from store import DATA, Problem, db, get, image_path, init, media, png, put, work_image

    init()
    first=png(Image.new("RGB",(40,70),"white"))
    photo=Image.new("RGB",(120,80),"beige")
    ImageDraw.Draw(photo).rectangle((10,8,100,37),fill="navy")
    raw=io.BytesIO();exif=photo.getexif();exif[274]=6
    photo.save(raw,format="JPEG",exif=exif)
    original=raw.getvalue()
    selected=media(original)
    material=dict(id="material",title="原始标题",body="原始正文",tags=["数学"],images=[first,selected],
                  category="教育",sub="高中",noteId="source-note",sourceUrl="")
    with db(True) as c:put(c,"materials",material)
    config=dict(id="cfg-v1",provider="codex",model="visual-test",skill_id="skill-test",
                skill_sha256="f"*64,instructions="测试档案中的拆层规则。")
    mock_doc={"coordinateSpace":"normalized_1000","layers":[
        dict(kind="text",text="函数\n练习",box=[125,100,875,300]),
        dict(kind="image",text="示意图",box=[200,400,800,950]),
        dict(kind="text",text="函数\n练习",box=[125,100,875,300]),
        dict(kind="text",text="重复近框",box=[125,100,875,300]),
        dict(kind="text",text="函数\n练习",box=[126,101,872,299]),
        dict(kind="image",text="整张封面",box=[0,0,1000,1000]),
        dict(kind="text",text="越界",box=[-1,0,99,50]),
        dict(kind="text",text="反向",box=[200,50,100,80])]}
    calls=[]
    def model(sid,task,prompt,**opts):
        assert sid is None and task=="template-layers" and opts["vision_inputs"]==(image_path(selected),)
        assert opts["schema"]==tr.SCHEMA and opts["model"]==config["model"]
        assert config["instructions"] in prompt and "80 × 120" in prompt and material["body"] not in prompt
        thread=str(uuid.uuid4());calls.append(thread)
        time.sleep(.04)
        return thread,"附件检查完毕。\n```json\n"+json.dumps(mock_doc)+"\n```",None
    request=dict(materialId=material["id"],page=1,engine="codex")
    with patch.object(tr,"cli",side_effect=model):
        resp=serve.analyze_material(request,config_snapshot=config)
        spec=resp["renderSpec"];receipt=spec["provider"]
        assert spec["note"]["title"]==material["title"] and spec["size"]==[80,120] and spec["replayChangedPixels"]==0
        assert receipt["source"]==selected and receipt["accepted"]==2 and receipt["threadId"]==calls[0]
        assert receipt["discarded"]=={"duplicate":3,"wholeCanvas":1,"invalidBox":2}
        assert receipt["skill"]["version"]==config["skill_id"] and receipt["configVersion"]==config["id"]
        assert receipt["requestedModel"]==config["model"] and receipt["sourceSize"]==[80,120]
        assert [l["kind"] for l in spec["layers"]]==["background","text","image"]
        layer=spec["layers"][1]
        assert (layer["x"],layer["y"],layer["width"],layer["height"])==(10,12,60,24)
        assert layer["replaceable"] and layer["maxLines"]==2
        for l in spec["layers"]:
            assert image_path(l["image"]).is_file()
        assert not ImageChops.difference(work_image(spec["source"]),work_image(selected)).getbbox()
        assert image_path(selected).read_bytes()==original
        assert serve.analyze_material(request,config_snapshot=config)==resp and len(calls)==1
        extra=dict(material,title="另一份笔记",body="另一段正文")
        assert analyze(extra,1,"codex",config=config)["note"]["body"]==extra["body"] and len(calls)==1
        item=dict(name="制作模板",category="教育",sub="高中",analysisId=resp["analysisId"],
                  layers={l["id"]:l for l in spec["layers"]},replacementRules={"cover":"参考 @L01","note":"参考原文"})
        saved=serve.save(dict(kind="templates",item=item))
        assert saved["renderSpec"]["provider"]==receipt and saved["renderSpec"]["layers"][1]["replaceable"]
        config=dict(config,id="cfg-v2",model="another-model")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:analyze(material,1,"codex",config=config),range(2)))
        assert results[0]==results[1] and len(calls)==2 and results[0]["provider"]["threadId"]==calls[1]
        config=dict(config,instructions="拆层规则已更新。")
        assert analyze(material,1,"codex",config=config)["provider"]["threadId"]!=calls[1] and len(calls)==3
        boxes=[{"kind":"text","text":"人工层","box":[4,5,50,30]}]
        assert analyze(material,1,"codex",boxes,config=config)["provider"]["provider"]=="手工划层" and len(calls)==3

    assert tr.scaled_layers({"coordinateSpace":"pixels","layers":[{"kind":"text","text":"T","box":[40,100,400,800]}]},
                            (800,1600),(400,800))[0][0]["box"]==[20,50,200,400]
    for data in [dict(coordinateSpace="pixels",layers=[]),dict(coordinateSpace="forgot",layers=[]),
                 dict(coordinateSpace="normalized",layers=[dict(kind="text",text="x",box=[0,0,1.01,1])])]:
        with patch.object(tr,"cli",return_value=(str(uuid.uuid4()),json.dumps(data),None)):
            try:analyze(material,0,"codex",config=config);raise AssertionError("expected invalid model result")
            except Problem as err:assert err.status in (422,502)
    with patch.object(tr,"cli",side_effect=Problem("模型暂不可用",503)):
        try:analyze(material,0,"codex",config=config);raise AssertionError("expected dependency failure")
        except Problem as err:assert err.status==503
    with patch.object(tr,"cli",return_value=(str(uuid.uuid4()),"mixed invalid response",None)):
        try:analyze(material,0,"codex",config=config);raise AssertionError("expected invalid JSON")
        except Problem as err:assert err.status==502

    concurrent=[dict(material,id="parallel-first",images=[first]),dict(material,id="parallel-second",images=[selected])]
    with db(True) as c:
        for entry in concurrent:put(c,"materials",entry)
    by_path={image_path(entry["images"][0]):entry["id"] for entry in concurrent}
    together=threading.Barrier(len(concurrent))
    def independent_model(_sid,_task,_prompt,**opts):
        marker=by_path[opts["vision_inputs"][0]]
        together.wait(timeout=5)
        response=dict(coordinateSpace="normalized_1000",layers=[dict(kind="text",text=marker,box=[100,100,700,450])])
        return str(uuid.uuid4()),json.dumps(response),None
    def gateway(entry):
        return serve.analyze_material(dict(materialId=entry["id"],page=0,engine="codex"),
                                      config_snapshot=dict(config,model="parallel-model"))
    with patch.object(tr,"cli",side_effect=independent_model),ThreadPoolExecutor(max_workers=2) as pool:
        separate=list(pool.map(gateway,concurrent))
    assert separate[0]["analysisId"]!=separate[1]["analysisId"]
    with db() as c:
        for entry,result in zip(concurrent,separate):
            spec=result["renderSpec"]
            assert spec["provider"]["source"]==entry["images"][0] and spec["replayChangedPixels"]==0
            assert spec["layers"][1]["text"]==entry["id"]
            saved=get(c,"analyses",result["analysisId"])
            assert saved["materialId"]==entry["id"] and saved["spec"]==spec
            for layer in spec["layers"]:
                asset=image_path(layer["image"])
                assert hashlib.sha256(asset.read_bytes()).hexdigest()==asset.stem

    image_path(selected).write_bytes(image_path(first).read_bytes())
    with patch.object(tr,"cli",side_effect=AssertionError("should fail before model")):
        try:analyze(material,1,"codex",config=config);raise AssertionError("wrong original hash accepted")
        except Problem as err:assert err.status==409
    print("通过 Codex 原图拆层：选中页和 SHA、旋转坐标、文字和图片、像素回放、模板存盘、跨笔记复用、同键并发、配置换版、错误和手工重框。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as root:
        os.environ["TUXU_DATA_DIR"]=root
        run()
