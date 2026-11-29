"""Read an immutable material page with Codex and map its visible elements onto the editor canvas."""
import hashlib
import json
import math
import uuid
from collections import Counter

from PIL import Image

from production import skill
from providers import cli
from recognition_cache import locked, publish_json
from stage_settings import TEMPLATE_SKILL
from store import DATA, ROOT, Problem, dump, image_path, require

SCHEMA=ROOT/"server/template-layers-schema.json"
TASK_PROMPT="""当前只执行模板制作中的「原图图层识别」。唯一视觉依据为本轮附上的素材原图。
看图并列出能独立编辑的文字区域和图片主体，按自然阅读顺序。标题、标签、按钮和独立文字段逐块框选；同一块连续文字可用换行。
文字层 kind=text，text 须按原图逐字转录，包括数字、外文字母、符号。图片层 kind=image，text 填可识别的主体名称。
矩形应贴合对应内容，保留少量边距；避免框住旁边其他模块、重复框、整张画布或背景。模糊到不能辨认时，不编造内容。
box 为 [左,上,右,下]，左上角为原点，坐标基于原图正向显示后的整体画布，不以工具缩略图的像素尺寸为准。
建议 coordinateSpace=normalized（0 到 1）；也支持 normalized_1000（0 到 1000）或 pixels（下文所给原图像素）。
无可辨认对象可返回空 layers。仅输出此次识别的结构化图层，不生成图片或替换要求。"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def document(text):
    # CLI may prefix the final structured answer with public commentary.
    require(isinstance(text,str),"Codex 未返回有效图层文本",502)
    value=text.strip().removesuffix("```").rstrip()
    for line in value.splitlines(keepends=True):
        if value.lstrip().startswith("{"):
            try:
                result=json.loads(value)
                if isinstance(result,dict):return result
            except ValueError:
                pass
        value=value[len(line):]
    raise Problem("Codex 未返回可解析的图层 JSON，可重新识别或手工框选",502)


def scaled_layers(result,original_size,canvas_size):
    space=result.get("coordinateSpace")
    scales={"pixels":original_size,"normalized":(1,1),"normalized_1000":(1000,1000)}
    require(isinstance(space,str) and space in scales,"Codex 未标明有效的图层坐标单位",502)
    raw=result.get("layers")
    require(isinstance(raw,list) and len(raw)<=250,"Codex 返回的图层列表无效，上限为 250 层",502)
    sx,sy=scales[space]
    width,height=canvas_size
    layers=[]
    used=set()
    discarded=Counter()
    for item in raw:
        if not isinstance(item,dict) or item.get("kind") not in ("text","image") or not isinstance(item.get("text"),str):
            discarded["invalidLayer"]+=1
            continue
        text=item["text"].strip()
        if not text or len(text)>1000:
            discarded["invalidLayer"]+=1
            continue
        box=item.get("box")
        if not isinstance(box,list) or len(box)!=4 or not all(type(v) is int or type(v) is float and math.isfinite(v) for v in box):
            discarded["invalidBox"]+=1
            continue
        left,top,right,bottom=box
        if not (0<=left<right<=sx and 0<=top<bottom<=sy):
            discarded["invalidBox"]+=1
            continue
        rect=(math.floor(left*width/sx),math.floor(top*height/sy),
              math.ceil(right*width/sx),math.ceil(bottom*height/sy))
        if rect==(0,0,width,height) and item["kind"]=="image":
            discarded["wholeCanvas"]+=1
            continue
        duplicate=rect in used
        if not duplicate:
            for previous in layers:
                if previous["kind"]!=item["kind"] or previous["text"]!=text:continue
                x1,y1,x2,y2=previous["box"]
                a,b,c,d=rect
                overlap=max(0,min(c,x2)-max(a,x1))*max(0,min(d,y2)-max(b,y1))
                union=(c-a)*(d-b)+(x2-x1)*(y2-y1)-overlap
                if overlap>=.9*union:
                    duplicate=True
                    break
        if duplicate:
            discarded["duplicate"]+=1
            continue
        used.add(rect)
        layers.append({"kind":item["kind"],"text":text,"box":list(rect)})
    require(layers,"Codex 未识别出有效图层（返回 "+str(len(raw))+" 个区域，重复 "+str(discarded["duplicate"])+
            "，坐标无效 "+str(discarded["invalidBox"])+
            "，空白或整图框 "+str(discarded["invalidLayer"]+discarded["wholeCanvas"])+
            "），可重新识别或在原图上手工框选",422)
    return layers,dict(discarded)


def recognize(source,canvas_size,config):
    path=image_path(source)
    original_hash=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            original_hash.update(chunk)
    require(original_hash.hexdigest()==path.stem,"原图内容与素材库的校验值不符，无法进行 Codex 识别",409)
    with Image.open(path) as im:
        original_size=im.size[::-1] if im.getexif().get(274,1) in (5,6,7,8) else im.size
    instructions,ref=skill(TEMPLATE_SKILL)
    model=None
    if config:
        if config.get("instructions"):
            instructions=config["instructions"]
            ref={"name":TEMPLATE_SKILL,"sha256":config.get("skill_sha256") or digest(instructions.encode())}
            if config.get("skill_id"):ref["version"]=config["skill_id"]
        if config.get("provider")=="codex":
            model=config.get("model")
    prompt=instructions+"\n\n"+TASK_PROMPT+f"\n原图显示尺寸：{original_size[0]} × {original_size[1]} 像素。"
    fingerprint=digest(dump([source,canvas_size,model,digest(prompt.encode()),digest(SCHEMA.read_bytes()),
                             ref,config.get("id") if config else None]).encode())
    cache=DATA/"analysis"/("codex-"+fingerprint+".json")
    with locked(cache):
        if cache.is_file():
            try:
                saved=json.loads(cache.read_bytes())
                if saved["key"]==fingerprint:
                    lines,discarded=scaled_layers(saved["result"],original_size,canvas_size)
                    thread_id=str(uuid.UUID(saved["threadId"]))
                    return lines,receipt(source,original_size,canvas_size,model,ref,config,thread_id,len(lines),discarded)
            except (KeyError,ValueError,TypeError,AttributeError,Problem):
                pass
        thread_id,reply,_=cli(None,"template-layers",prompt,schema=SCHEMA,model=model,vision_inputs=(path,))
        result=document(reply)
        lines,discarded=scaled_layers(result,original_size,canvas_size)
        try:
            thread_id=str(uuid.UUID(thread_id))
        except (ValueError,TypeError,AttributeError) as err:
            raise Problem("Codex 未返回可追溯的识别会话编号",502) from err
        publish_json(cache,{"key":fingerprint,"result":result,"threadId":thread_id})
        return lines,receipt(source,original_size,canvas_size,model,ref,config,thread_id,len(lines),discarded)


def receipt(source,original_size,canvas_size,model,ref,config,thread_id,count,discarded):
    return {"provider":"本机 Codex CLI","engine":"codex","source":source,"sourceSize":list(original_size),
            "canvasSize":list(canvas_size),"threadId":thread_id,"requestId":thread_id,"requestedModel":model or "default",
            "skill":ref,"configVersion":config.get("id") if config else None,"accepted":count,"discarded":discarded}
