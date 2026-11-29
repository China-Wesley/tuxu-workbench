"""Exercise shared decoration pixels, complete artwork and the exported-image checks."""
import copy
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def check():
    import layers
    from layer_quality import continue_decoration, page_proof
    from store import image_path, init, png
    init()
    paper=(255,249,218)
    blue=(35,148,229)
    black=(16,16,16)
    red=(208,28,25)

    def pixels(ref):
        with Image.open(image_path(ref)) as im:return np.asarray(im.convert("RGB"))

    def underline(color):
        source=Image.new("RGB",(220,145),paper)
        draw=ImageDraw.Draw(source)
        draw.rectangle((16,88,198,92),fill=color)
        for x in (45,90):draw.rectangle((x,37,x+4,85),fill=black)
        spec=layers.extract(png(source),[
            dict(id="L01",text="旧字",box=[34,28,157,91]),
            dict(id="L02",kind="image",text="下划线",box=[15,80,200,96])],{}, {})
        spec["layers"][1]["replaceable"]=True
        return spec

    spec=underline(blue)
    operations={l["id"]:{"action":"remove" if l["id"]=="L01" else "keep"} for l in spec["layers"]}
    proof=page_proof(spec)
    assert proof["correctedPixels"]>0 and not proof["issues"],proof["issues"]
    with patch("layer_quality.make_proof",side_effect=AssertionError("unchanged proof rebuilt")):
        assert page_proof(spec)==proof
    report={}
    ref,diff=layers.render(spec,spec["source"],operations,report=report)
    result=pixels(ref)
    assert not diff and not report["layoutIssues"] and not np.all(result==black,axis=2).any()
    assert np.all(result[88:93,16:199]==blue) and (pixels(proof["blank"])==result).all()
    for x,y in ((15,16),(47,84),(90,85)):
        assert tuple(result[y,x])==paper
    opts={l["id"]:dict(l) for l in spec["layers"]}
    for removed in (True,False):
        edited=copy.deepcopy(spec)
        layers.apply_layout(edited,{**opts,"L01":dict(opts["L01"],y=8)},["L01"] if removed else [])
        moved=pixels(edited["source"])
        assert tuple(moved[84,47])==paper and tuple(moved[89,47])==blue
        if not removed:
            assert tuple(moved[64,47])==black and page_proof(edited)["blank"]!=edited["source"]
    real_png=layers.png
    def corrupt(image):
        if image.size==(220,145):
            image=image.copy()
            image.putpixel((47,84),black)
        return real_png(image)
    with patch.object(layers,"png",side_effect=corrupt):
        layers.render(spec,spec["source"],operations,report=report)
    assert any("成品底图" in issue["reason"] and image_path(issue["preview"]).is_file() for issue in report["layoutIssues"])
    assert page_proof(underline(black))["issues"]

    ramps=np.linspace(paper,blue,7).round().astype("uint8")
    rule=np.repeat(ramps[:,None,:],23,axis=1)
    interrupted=rule.copy()
    gaps=np.zeros((7,23),bool)
    gaps[:,9:14]=True
    interrupted[gaps]=black
    for vertical in (False,True):
        sample=interrupted.swapaxes(0,1) if vertical else interrupted
        repaired=sample.copy()
        continue_decoration(sample,repaired,gaps.T if vertical else gaps,paper,blue,vertical)
        expected=rule.swapaxes(0,1) if vertical else rule
        assert np.abs(repaired.astype(int)-expected).max()<=1

    source=Image.new("RGB",(210,140),paper)
    draw=ImageDraw.Draw(source)
    draw.rectangle((66,32,73,77),fill=black)
    draw.rectangle((112,32,120,77),fill=red)
    target=[42,25,169,91]
    spec=layers.extract(png(source),[dict(id="L01",text="标题",box=target)],{}, {})
    spec["layers"][1]["replaceable"]=True
    generated=Image.new("RGB",source.size,paper)
    pen=ImageDraw.Draw(generated)
    for x,color in ((66,black),(112,red)):
        pen.rectangle((x,42,x+6,104),fill=color)
        pen.rectangle((x,98,x+27,104),fill=color)
    operations={"BG":{"action":"keep"},"L01":{"action":"text","text":"期末"}}
    ref,diff=layers.render(spec,png(generated),operations,report=report)
    out=pixels(ref)
    assert report["displayLayers"]==["L01"] and not report["layoutIssues"] and not diff,report
    assert np.max(np.all(out[81:90]==red,axis=2).sum(axis=1))>=15
    assert np.max(np.all(out[81:90]==black,axis=2).sum(axis=1))>=15
    assert np.all(out[91:]==paper)
    spec["layers"][1]["maxLines"]=2
    operations["L01"]["text"]="数学复习安排"
    ref,_=layers.render(spec,spec["source"],operations,report=report)
    assert report["typesetLayers"]==["L01"] and not report["layoutIssues"]
    operations["L01"]["text"]="字"*500
    layers.render(spec,spec["source"],operations,report=report)
    assert report["layoutIssues"] and not report["typesetLayers"]
    print("通过异色装饰保留、旧字残留检测、移动与删除、同色交叠提示、双色标题越界笔画回收、换行与最小字号检查。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TUXU_DATA_DIR"]=tmp
        check()
