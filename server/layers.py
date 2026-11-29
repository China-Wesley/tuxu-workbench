import html
import json
import math
import re
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from providers import service_key, ocr
from recognition_cache import locked, publish_json
from store import DATA, Problem, image_path, png, require, work_image


def extract(source, lines, note, provider, *, canvas=None):
    im = work_image(source) if canvas is None else canvas
    w,h = im.size
    arr = np.asarray(im)
    assigned = np.zeros((h,w), dtype=bool)
    base = arr.copy()
    layers = []
    for i,row in enumerate(lines):
        x,y,r,b = row["box"]
        x,y = max(0,math.floor(x)),max(0,math.floor(y))
        r,b = min(w,math.ceil(r)),min(h,math.ceil(b))
        if x>=r or y>=b:
            continue
        layers.append({"id":row.get("id",f"L{i+1:02}"),"kind":row.get("kind","text"),"text":str(row.get("text",""))[:1000],
                       "replaceable":False,"x":x,"y":y,"width":r-x,"height":b-y})
    for l in sorted(layers, key=lambda v:v["width"]*v["height"]):
        x,y,ww,hh = (l[k] for k in ("x","y","width","height"))
        region = np.s_[y:y+hh,x:x+ww]
        crop = arr[region]
        edge = arr[max(0,y-2):min(h,y+hh+2),x:x+ww]
        color = np.median(np.concatenate((edge[:2],edge[-2:]),axis=0).reshape(-1,3),axis=0)
        mask = np.max(np.abs(crop.astype(float)-color),axis=2)>42
        method = "ink"
        if l["kind"]!="text" or mask.mean()<0.018 or mask.mean()>0.65:
            mask = np.ones_like(mask)
            method = "crop"
        else:
            mask = np.asarray(Image.fromarray(mask.astype("uint8")*255).filter(ImageFilter.MaxFilter(3)))>0
        mask = mask & ~assigned[region]
        assigned[region] |= mask
        base[region][mask] = color.astype(np.uint8)
        rgba = Image.fromarray(crop).convert("RGBA")
        rgba.putalpha(Image.fromarray(mask.astype("uint8")*255))
        l.update(image=png(rgba), method=method, maxChars=max(1,len(l["text"])), maxLines=1, required=False, customerField="")
    bg = Image.fromarray(base)
    background = {"id":"BG","kind":"background","text":"背景","x":0,"y":0,"width":w,"height":h,"replaceable":False,"image":png(bg)}
    for l in layers:
        with Image.open(image_path(l["image"])) as tile:
            bg.paste(tile,(l["x"],l["y"]),tile)
    diff = int(np.any(np.asarray(bg)!=arr,axis=2).sum())
    require(diff==0,"图层回放像素校验失败",500)
    return {"source":png(im),"size":[w,h],"note":note,"layers":[background]+layers,"replayChangedPixels":diff,"provider":provider}


def valid_box(box):
    return (isinstance(box,(list,tuple)) and len(box)==4
            and all(type(v) is int or isinstance(v,float) and math.isfinite(v) for v in box))


def cached_ocr(ref,im,engine):
    cache=DATA/"analysis"/(Path(ref).stem+"-"+engine+".json")
    def valid(lines,provider):
        return (isinstance(provider,dict) and isinstance(provider.get("provider"),str) and isinstance(lines,list)
                and all(isinstance(item,dict) and valid_box(item.get("box")) and isinstance(item.get("text"),str) for item in lines))
    with locked(cache):
        if cache.is_file():
            try:
                data=json.loads(cache.read_bytes())
                if valid(data["lines"],data["provider"]):return data["lines"],data["provider"]
            except (ValueError,TypeError,KeyError):
                pass
        lines,provider=ocr(png(im),im.size,engine)
        require(valid(lines,provider),"OCR 未返回有效的文字与位置回执",502)
        provider={k:v for k,v in provider.items() if k!="raw"}
        publish_json(cache,{"lines":lines,"provider":provider})
        return lines,provider


def analyze(material, page, engine, boxes=None, *, config=None):
    require(type(page) is int and 0<=page<len(material["images"]), "页码无效")
    require(engine in ("codex","local","bailian","vision","manual"),"不支持的识别方式")
    ref = material["images"][page]
    try:
        im = work_image(ref)
    except OSError as err:
        raise Problem("素材库中的原图无法解码，请检查原图文件",409) from err
    if boxes is not None:
        require(isinstance(boxes,list) and len(boxes)<=250, "图层数量过多")
        ids = set()
        for i, line in enumerate(boxes):
            require(isinstance(line,dict) and line.get("kind","text") in ("text","image") and valid_box(line.get("box")), "框选区域无效")
            x,y,r,b=line["box"]
            require(0<=x<r<=im.width and 0<=y<b<=im.height,"框选区域超出当前原图或没有面积")
            key = line.get("id", f"L{i+1:02}")
            require(isinstance(key,str) and re.fullmatch(r"L[0-9]{1,6}",key) and key not in ids, "图层编号无效或重复")
            ids.add(key)
        lines, provider = boxes, {"provider":"手工划层"}
    elif engine=="codex":
        from template_recognition import recognize
        lines,provider=recognize(ref,im.size,config)
    else:
        lines,provider=cached_ocr(ref,im,engine)
    note = {k:material[k] for k in ("title","body","tags")}
    spec=extract(ref,lines,note,{k:v for k,v in provider.items() if k!="raw"},canvas=im)
    if provider.get("engine")=="codex":
        for layer in spec["layers"]:
            if layer["kind"]=="text":
                layer.update(replaceable=True,maxChars=min(500,layer["maxChars"]),
                             maxLines=min(50,max(1,len(layer["text"].splitlines()))))
    return spec


def apply_layout(spec, options, removed=()):
    """Build the production cover from the extracted assets at their saved positions."""
    width, height = spec["size"]
    changed = bool(removed)
    if removed:
        spec["removedLayers"] = [
            {"id":l["id"], "text":l["text"], "kind":l["kind"],
             "extractionBox":[l["x"], l["y"], l["x"]+l["width"], l["y"]+l["height"]]}
            for l in spec["layers"] if l["id"] in removed
        ]
        spec["layers"] = [l for l in spec["layers"] if l["id"] not in removed]
    for layer in spec["layers"]:
        if layer["kind"] == "background":
            continue
        rect = [options[layer["id"]].get(k, layer[k]) for k in ("x", "y", "width", "height")]
        require(all(type(n) is int for n in rect), "图层位置和尺寸须为整数")
        x, y, w, h = rect
        require(x >= 0 and y >= 0 and w > 0 and h > 0 and x+w <= width and y+h <= height, "图层超出画布")
        if rect == [layer[k] for k in ("x", "y", "width", "height")]:
            continue
        layer["extractionBox"] = [layer["x"], layer["y"], layer["x"]+layer["width"], layer["y"]+layer["height"]]
        if (w, h) != (layer["width"], layer["height"]):
            with Image.open(image_path(layer["image"])) as original:
                layer["image"] = png(original.convert("RGBA").resize((w, h), Image.Resampling.LANCZOS))
        layer.update(x=x, y=y, width=w, height=h)
        changed = True
    if changed:
        spec["originalSource"] = spec["source"]
        canvas = Image.new("RGB", (width, height), "white")
        for layer in spec["layers"]:
            with Image.open(image_path(layer["image"])) as tile:
                canvas.paste(tile, (layer["x"], layer["y"]), tile if "A" in tile.getbands() else None)
        spec["source"] = png(canvas)


def clean_text_background(source,blank,rect):
    x,y,right,bottom=rect
    tile=np.array(blank.crop(rect))
    if x>=3 and right+3<=source.width:
        left=np.median(np.asarray(source.crop((x-3,y,x,bottom))),axis=1)
        edge=np.median(np.asarray(source.crop((right,y,right+3,bottom))),axis=1)
        # Continue consistent lines of paper or highlighting through the removed glyphs.
        flat=np.max(np.abs(left-edge),axis=1)<28
        tile[flat]=((left[flat]+edge[flat])/2).astype(np.uint8)[:,None,:]
    return Image.fromarray(tile)


class TextDoesNotFit(Problem):
    pass


def fit_layer_text(layer, text, background, centered):
    width,height=background.size
    with Image.open(image_path(layer["image"])) as tile:
        pixels=np.asarray(tile.convert("RGBA"))
    rgb=pixels[:,:,:3].astype(int)
    contrast=np.max(np.abs(rgb-np.asarray(background,dtype=int)),axis=2)
    ink=rgb[(pixels[:,:,3]>160)&(contrast>64)]
    color=(25,25,25)
    if ink.size:
        bins,counts=np.unique(ink//32,axis=0,return_counts=True)
        swatch=ink[np.all(ink//32==bins[counts.argmax()],axis=1)]
        color=tuple(int(v) for v in np.median(swatch,axis=0))
    if height<=24:
        paper=np.median(np.asarray(background),axis=(0,1))
        weights=np.array([.21,.72,.07])
        if abs(np.dot(color,weights)-np.dot(paper,weights))<95:
            color=(30,42,56) if np.dot(paper,weights)>128 else (255,255,255)
    draw=ImageDraw.Draw(background)
    face="/System/Library/Fonts/STHeiti Medium.ttc"
    size=height
    while size>0:
        font=ImageFont.truetype(face,size)
        x0,y0,x1,y1=draw.multiline_textbbox((0,0),text,font=font,spacing=1)
        if x1-x0<=max(1,width-2) and y1-y0<=max(1,height-2):
            x=(width-(x1-x0))//2 if centered else 1
            draw.multiline_text((x-x0,(height-(y1-y0))//2-y0),text,font=font,fill=color,spacing=1)
            return background
        size-=1
    raise TextDoesNotFit("图层 "+layer["id"]+" 无法容纳已确认的文字")


def render(spec, raw, operations, typeset=(), *, unfit=None):
    source = Image.open(image_path(spec["source"])).convert("RGB")
    direct = Image.open(image_path(raw)).convert("RGB").resize(source.size,Image.Resampling.LANCZOS)
    final = source.copy()
    if typeset:
        blank = Image.new("RGB",source.size,"white")
        for layer in spec["layers"]:
            if layer["id"] in typeset:
                continue
            with Image.open(image_path(layer["image"])) as tile:
                blank.paste(tile,(layer["x"],layer["y"]),tile if "A" in tile.getbands() else None)
    allowed = Image.new("L",source.size)
    for layer in spec["layers"]:
        if layer["id"]=="BG":continue
        x,y = layer["x"],layer["y"]
        rect = (x,y,x+layer["width"],y+layer["height"])
        if operations[layer["id"]]["action"] in ("text","remove","replaceImage","recolor") and layer["replaceable"]:
            if layer["id"] in typeset:
                centered=abs(x+layer["width"]/2-source.width/2)<source.width*.08
                try:
                    tile=fit_layer_text(layer,operations[layer["id"]]["text"],clean_text_background(source,blank,rect),centered)
                except TextDoesNotFit:
                    if unfit is None:raise
                    unfit.append(layer["id"])
                    tile=direct.crop(rect)
            else:
                tile=direct.crop(rect)
            final.paste(tile,rect)
            allowed.paste(255,rect)
        else:
            with Image.open(image_path(layer["image"])) as tile:
                alpha = tile.convert("RGBA").getchannel("A")
                final.paste(source.crop(rect),rect,alpha)
                allowed.paste(0,rect,alpha)
    changed = np.any(np.asarray(source)!=np.asarray(final),axis=2)
    diff = int((changed & (np.asarray(allowed)==0)).sum())
    require(diff==0,"发生固定区域像素变化",500)
    return png(final),diff


def checks(spec, final, operations, engine=None):
    targets = [l for l in spec["layers"] if operations[l["id"]]["action"] in ("text","remove")]
    if not targets:return [],None
    engine = engine or ("bailian" if service_key("DASHSCOPE_API_KEY") else "vision")
    try:
        lines,receipt = ocr(final,spec["size"],engine)
        error = None
    except Exception as exc:
        lines,error,receipt = [],str(exc),{}
    out = []
    for l in targets:
        x,y,w,h = (l[k] for k in ("x","y","width","height"))
        found = [r["text"] for r in lines if x<=(r["box"][0]+r["box"][2])/2<=x+w and y<=(r["box"][1]+r["box"][3])/2<=y+h]
        op = operations[l["id"]]
        expected = op.get("text","") if op["action"]=="text" else ""
        actual = "".join(found)
        out.append({"id":l["id"],"expected":expected,"actual":actual,"match":None if error else re.sub(r"\s","",actual)==re.sub(r"\s","",expected)})
    return out, {"engine":engine,"requestId":receipt.get("requestId"),"error":error}
