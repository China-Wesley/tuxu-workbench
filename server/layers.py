import html
import json
import math
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from layer_quality import VERSION as QUALITY_VERSION, blend_distance, distance, mask_image, nearest, overlap, page_proof, rect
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


def release_moved_text(spec, options, removed):
    """Return shared ink to the lettering before a text tile is moved or deleted."""
    texts=[layer for layer in spec["layers"] if layer["kind"]=="text" and
           (layer["id"] in removed or any(options[layer["id"]].get(k,layer[k])!=layer[k]
                                           for k in ("x","y","width","height")))]
    art=[l for l in spec["layers"] if l["kind"] not in ("background","text") and l["id"] not in removed
         and any(overlap(rect(l),rect(t)) for t in texts)]
    if not art:return
    ids={l["id"] for l in texts}
    original=dict(spec,layers=[dict(l,replaceable=l["id"] in ids) for l in spec["layers"]])
    proof=page_proof(original)
    with Image.open(image_path(proof["blank"])) as im:blank=np.asarray(im.convert("RGB"))
    with Image.open(image_path(spec["source"])) as im:source=np.asarray(im.convert("RGB"))
    recovered=Image.new("L",spec["size"])
    for l in art:
        x,y,r,b=rect(l)
        with Image.open(image_path(l["image"])) as im:tile=np.array(im.convert("RGBA"))
        ink=(tile[:,:,3]>0)&(np.asarray(mask_image(proof["protected"][l["id"]]))==0)
        ink &= np.any(source[y:b,x:r]!=blank[y:b,x:r],axis=2)
        if not ink.any():continue
        tile[:,:,:3][ink]=blank[y:b,x:r][ink]
        l["image"]=png(Image.fromarray(tile))
        recovered.paste(255,(x,y),Image.fromarray(ink))
    for l in texts:
        if l["id"] in removed:continue
        returned=recovered.crop(rect(l))
        if returned.getbbox():
            with Image.open(image_path(l["image"])) as im:tile=im.convert("RGBA")
            opacity=tile.getchannel("A")
            opacity.paste(255,mask=returned)
            tile.putalpha(opacity)
            l["image"]=png(tile)
    return proof["issues"]


def apply_layout(spec, options, removed=()):
    """Build the production cover from the extracted assets at their saved positions."""
    width, height = spec["size"]
    changed = bool(removed)
    source_issues=release_moved_text(spec,options,removed)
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
    return source_issues or []


class TextDoesNotFit(Problem):
    pass


@lru_cache(maxsize=128)
def layout_font(size):
    return ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc",size)


def wrap_lines(text,font,width,max_lines):
    rows=[]
    for line in text.split("\n"):
        if font.getlength(line)<=width:
            rows.append(line)
        else:
            row=""
            for char in line:
                if row and font.getlength(row+char)>width:
                    rows.append(row)
                    if len(rows)>=max_lines:return None
                    row=""
                row+=char
            rows.append(row)
    return "\n".join(rows) if len(rows)<=max_lines else None


def fit_layer_text(layer,text,size,centered,color):
    """Measure the entire glyph run (including bearings) before drawing to transparency."""
    width,height=size
    target=Image.new("RGBA",size)
    draw=ImageDraw.Draw(target)
    margin=max(1,min(4,height//50))
    w,h=width-2*margin,height-2*margin
    limit=layer.get("maxLines",1)
    lo=max(6,min(12,height//3));hi=height
    best=None
    while lo<=hi:
        n=(lo+hi)//2
        font=layout_font(n)
        value=wrap_lines(text,font,w,limit)
        if value is not None:
            x0,y0,x1,y1=draw.multiline_textbbox((0,0),value,font=font,spacing=1)
            if 0<x1-x0<=w and 0<y1-y0<=h:
                best=(value,font,x0,y0,x1,y1);lo=n+1;continue
        hi=n-1
    if best is None:raise TextDoesNotFit("完整文案在可读字号下无法放入文字层")
    value,font,x0,y0,x1,y1=best
    x=(width-(x1-x0))//2 if centered else margin
    draw.multiline_text((x-x0,(height-(y1-y0))//2-y0),value,font=font,fill=tuple(color)+(255,),spacing=1)
    return target


def display_foreground(direct,box,style,size):
    """Extract a complete display line from the generated page, including overhanging strokes."""
    x,y,r,b=box
    pad=max(8,min(64,(b-y)//2))
    pad_x=max(pad,min(320,(r-x)//3))
    outer=(max(0,x-pad_x),max(0,y-pad),min(direct.width,r+pad_x),min(direct.height,b+pad))
    rgb=np.asarray(direct.crop(outer))
    if not style["inks"]:return None
    ink=(distance(rgb,style["paper"])>64) & (blend_distance(rgb,style["paper"],style["inks"])<35)
    if style["decor"]:
        ink &= nearest(rgb,style["decor"])>65
    left,top=x-outer[0],y-outer[1]
    right,bottom=r-outer[0],b-outer[1]
    if not ink[top:bottom,left:right].any():return None
    # A diagonal stroke can extend both horizontally and vertically past a corner.
    # Grow until the full perimeter is clear, or reject an open boundary below.
    while True:
        previous=(left,top,right,bottom)
        while top>0 and ink[top-1,left:right].any():top-=1
        while bottom<len(ink) and ink[bottom,left:right].any():bottom+=1
        while left>0 and ink[top:bottom,left-1].any():left-=1
        while right<ink.shape[1] and ink[top:bottom,right].any():right+=1
        if previous==(left,top,right,bottom):break
    solid=ink[top:bottom,left:right]
    if (not solid.any() or solid.mean()>.60 or
        (top==0 and solid[0].any()) or (bottom==len(ink) and solid[-1].any()) or
        (left==0 and solid[:,0].any()) or (right==ink.shape[1] and solid[:,-1].any())):return None
    # Keep the antialiased fringe next to real ink; discard the rectangular paper.
    alpha=np.asarray(Image.fromarray(solid.astype("uint8")*255).filter(ImageFilter.MaxFilter(3)))>0
    tile=rgb[top:bottom,left:right]
    alpha &= distance(tile,style["paper"])>10
    if style["decor"]:alpha &= nearest(tile,style["decor"])>65
    glyph=Image.fromarray(tile).convert("RGBA")
    glyph.putalpha(Image.fromarray(alpha.astype("uint8")*255))
    bounds=glyph.getbbox()
    if not bounds:return None
    glyph=glyph.crop(bounds)
    w,h=size
    if min(w,h)<=4:return None
    ratio=min(1,(w-4)/glyph.width,(h-4)/glyph.height)
    if ratio<.55:return None
    if ratio<1:
        glyph=glyph.resize((max(1,int(glyph.width*ratio)),max(1,int(glyph.height*ratio))),Image.Resampling.LANCZOS)
    ox=outer[0]+left+bounds[0]-x
    oy=outer[1]+top+bounds[1]-y
    result=Image.new("RGBA",size)
    result.paste(glyph,(max(2,min(w-glyph.width-2,ox)),max(2,min(h-glyph.height-2,oy))))
    return result


def protected_space(box,layers,ownership,operations):
    x,y,r,b=box
    blocked=Image.new("L",(r-x,b-y))
    for layer in layers:
        key=layer["id"]
        if key not in ownership or operations[key]["action"] in ("replaceImage","remove","recolor"):continue
        other=rect(layer);cross=overlap(box,other)
        if cross:
            mask=mask_image(ownership[key])
            crop=mask.crop((cross[0]-other[0],cross[1]-other[1],cross[2]-other[0],cross[3]-other[1]))
            blocked.paste(255,(cross[0]-x,cross[1]-y),crop)
    area=blocked.getbbox()
    if not area:return (0,0,r-x,b-y)
    # Reserve edge decorations such as underlines; interior collisions are
    # checked against the final pixels and remain visible for review.
    l,t,right,bottom=area;w,h=blocked.size
    if t>=h*.65:return (0,0,w,max(1,t-1))
    if bottom<=h*.35:return (0,min(h-1,bottom+1),w,h)
    if l>=w*.75:return (0,0,max(1,l-1),h)
    if right<=w*.25:return (min(w-1,right+1),0,w,h)
    return (0,0,w,h)


def render(spec, raw, operations, typeset=(), *, unfit=None, report=None):
    layers=[l for l in spec["layers"] if l["kind"]!="background"]
    edited=[l for l in layers if l["replaceable"] and operations[l["id"]]["action"] in ("text","remove","replaceImage","recolor")]
    if not edited:
        if report is not None:report.update(qualityVersion=QUALITY_VERSION,typesetLayers=[],displayLayers=[],layoutIssues=[])
        return spec["source"],0
    text_ids={l["id"] for l in edited if l["kind"]=="text" and operations[l["id"]]["action"] in ("text","remove")}
    proof=page_proof(spec) if text_ids else {"issues":[],"protected":{}}
    issues=[dict(i) for i in proof["issues"] if i["field"] in text_ids]
    def issue(key,reason):
        entry={"field":key,"reason":reason}
        if entry not in issues:issues.append(entry)
    with Image.open(image_path(spec["source"])) as im:source=im.convert("RGB")
    with Image.open(image_path(raw)) as im:direct=im.convert("RGB").resize(source.size,Image.Resampling.LANCZOS)
    if text_ids:
        with Image.open(image_path(proof["blank"])) as im:blank=im.convert("RGB")
    final=source.copy();allowed=Image.new("L",source.size)
    expectations=[];local_ids=[];art_ids=[]
    new_content=Image.new("L",source.size) if text_ids else None
    erasures=[]
    for layer in edited:
        key=layer["id"];box=rect(layer);pos=box[:2]
        if key in text_ids:
            clean=mask_image(proof["styles"][key]["erase"])
            final.paste(blank.crop(box),pos,clean);allowed.paste(255,pos,clean)
            erasures.append((key,box,clean))
        else:
            final.paste(direct.crop(box),box);allowed.paste(255,box)
            if new_content is not None:new_content.paste(255,box)
    for layer in edited:
        key=layer["id"]
        if key not in text_ids or operations[key]["action"]!="text":continue
        box=rect(layer);style=proof["styles"][key]
        area=protected_space(box,layers,proof["protected"],operations)
        size=(area[2]-area[0],area[3]-area[1])
        glyph=None
        if style["display"] and key not in typeset:
            glyph=display_foreground(direct,box,style,size)
            if glyph is not None:art_ids.append(key)
        if glyph is None:
            centered=abs((box[0]+box[2])/2-source.width/2)<source.width*.08
            try:
                color=(style["inks"] or [[25,25,25]])[0]
                if size[1]<=24:
                    luminance=np.array([.21,.72,.07])
                    paper_light=np.dot(style["paper"],luminance)
                    if abs(np.dot(color,luminance)-paper_light)<95:
                        color=(30,42,56) if paper_light>128 else (255,255,255)
                glyph=fit_layer_text(layer,operations[key]["text"],size,centered,color)
                local_ids.append(key)
                if style["display"]:
                    issue(key,"已用完整文案重新排版，请复核标题字形")
            except TextDoesNotFit as err:
                issue(key,str(err))
                if unfit is not None:unfit.append(key)
                continue
        pos=(box[0]+area[0],box[1]+area[1]);a=glyph.getchannel("A")
        final.paste(glyph.convert("RGB"),pos,a);allowed.paste(255,pos,a)
        new_content.paste(255,pos,a)
        placed=(*pos,pos[0]+glyph.width,pos[1]+glyph.height)
        expectations.append((key,placed,np.asarray(final.crop(placed)),np.asarray(a)>0))
    editable_keys={l["id"] for l in edited}
    for l in layers:
        key=l["id"];box=rect(l)
        if key in editable_keys or not any(overlap(box,rect(t)) for t in edited):continue
        if key in proof["protected"]:mask=mask_image(proof["protected"][key])
        else:
            with Image.open(image_path(l["image"])) as tile:mask=tile.convert("RGBA").getchannel("A")
        final.paste(source.crop(box),box,mask);allowed.paste(0,box,mask)
    ref=png(final)
    with Image.open(image_path(ref)) as exported:decoded=np.asarray(exported.convert("RGB"))
    diff=int((np.any(np.asarray(source)!=decoded,axis=2)&(np.asarray(allowed)==0)).sum())
    require(diff==0,"发生固定区域像素变化",500)
    for key,(x,y,r,b),clean in erasures:
        box=(x,y,r,b)
        visible=(np.asarray(clean)>0)&(np.asarray(new_content.crop(box))==0)
        if (np.any(decoded[y:b,x:r]!=np.asarray(blank.crop(box)),axis=2)&visible).any():
            issue(key,"成品底图被覆盖，可能残留原字，请检查局部")
    for key,(x,y,r,b),expected,mask in expectations:
        if (np.any(decoded[y:b,x:r]!=expected,axis=2)&mask).any():
            issue(key,"成品中有笔画被其他图层遮挡，请检查预览")
    if report is not None:
        previews={}
        for item in issues:
            key=item["field"]
            if key not in previews:
                x,y,r,b=rect(next(l for l in layers if l["id"]==key))
                previews[key]=png(Image.fromarray(decoded[max(0,y-12):b+12,max(0,x-12):r+12]))
            item["preview"]=previews[key]
        report.update(qualityVersion=QUALITY_VERSION,typesetLayers=local_ids,displayLayers=art_ids,layoutIssues=issues)
    elif issues and unfit is None:
        raise Problem("成图需要复核："+"、".join(dict.fromkeys(i["field"] for i in issues)),422)
    return ref,diff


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
