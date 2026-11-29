import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def check():
    import layers
    import production
    import workflow
    from store import init,png

    init()
    source=Image.new("RGB",(240,120),"white")
    ImageDraw.Draw(source).rectangle((20,25,70,40),fill="#222222")
    raw=png(source)
    spec=layers.extract(raw,[{"id":"L01","text":"示例","box":[15,18,145,55]}],{}, {})
    layer=spec["layers"][1]
    layer["replaceable"]=True
    ops={"BG":{"id":"BG","action":"keep"},"L01":{"id":"L01","action":"text","text":"函数"}}
    note={"title":"复习","body":"函数练习","tags":["高中数学"]}
    entry={"plan":{"note":note,"layers":list(ops.values())},"imageReceipt":{"image":raw},"result":{"image":raw,"typesetLayers":[]}}
    client={"facts":{"禁用词":["保证"]}}
    logs=[]
    def ocr(ref,*_):
        return ([{"text":"保证" if ref==raw else "函数","box":[25,25,80,40]}],{})
    with patch.object(production,"ocr",ocr),patch.object(workflow,"checks",return_value=([],{})), \
         patch.object(workflow,"save_job",side_effect=lambda j,s:logs.append(j.get("progress"))):
        workflow.finish_sensitive_check(entry,client,spec,ops)
        assert entry["result"]["sensitiveCheck"]["status"]=="未命中"
        assert entry["result"]["typesetLayers"]==["L01"] and entry["result"]["image"]!=raw
        assert entry["imageReceipt"]["image"]==raw and any(x and "重排" in x for x in logs)
        before=entry["result"].copy()
        workflow.finish_sensitive_check(entry,client,spec,ops)
        assert before==entry["result"]

    crossing=[{"text":"保","box":[25,25,80,40]},{"text":"证","box":[25,43,70,50]}]
    assert production.ocr_sensitive_hits(["保证"],crossing,spec)==[{"field":"成图 OCR 跨行","word":"保证","layers":["L01"]}]
    with patch.object(layers,"fit_layer_text",side_effect=layers.TextDoesNotFit("排版过长")), \
         patch.object(workflow,"checks",return_value=([],{})):
        fallback=workflow.typeset_cover(entry,spec,ops,["L01"])
        assert fallback["layoutIssues"][0]["field"]=="L01" and fallback["image"] and not fallback["typesetLayers"]

    layer["replaceable"]=False
    assert production.ocr_sensitive_hits(["保证"],crossing,spec)[0]["layers"]==[]
    entry["result"]={"image":raw,"typesetLayers":[]}
    with patch.object(production,"ocr",ocr),patch.object(workflow,"save_job"),patch.object(workflow,"typeset_cover") as typeset:
        workflow.finish_sensitive_check(entry,client,spec,ops)
        typeset.assert_not_called()
        assert entry["result"]["sensitiveCheck"]["status"]=="命中" and entry["result"]["image"]==raw
    print("成图敏感词定位、局部重排复扫、不可排字时成品保留、锁定层待复核及重复执行验证通过。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TUXU_DATA_DIR"]=tmp
        check()
