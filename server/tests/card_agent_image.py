"""Use real PNG bytes and native item shapes to verify child ImageGen receipts."""
import base64
import hashlib
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run():
    from card_agent_image import begin_card_image, collect_card_image
    from store import DATA, Problem, image_path, init, png

    init()
    child = str(uuid4())
    root = DATA / "generated_images"
    out = root / child
    out.mkdir(parents=True)
    sibling = root / str(uuid4())
    sibling.mkdir()
    (out / "before.png").write_bytes(b"preexisting")
    refs = [image_path(png(Image.new("RGB", (8, 8), color))) for color in ("red", "blue")]
    snap = begin_card_image(root, child, refs)
    inputs = [dict(path=str(p), sha256=p.stem) for p in refs]
    file = out / "produced.png"
    Image.new("RGB", (9, 7), "green").save(file)
    raw = file.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    native = dict(id="tool-item", type="imageGeneration", status="completed", inputImages=inputs,
                  savedPath=str(file), result=base64.b64encode(raw).decode())
    turn = dict(id="turn", threadId=child, status="completed", items=[native])
    task = "image:job:p2"

    def rejected(current, phrase):
        try:
            collect_card_image(snap, current, task)
        except Problem as error:
            assert phrase in str(error), (phrase, error)
        else:
            raise AssertionError("unexpected image receipt: "+phrase)

    receipt = collect_card_image(snap, turn, task)
    assert (receipt["task"], receipt["threadId"], receipt["turnId"], receipt["itemId"]) == (task, child, "turn", "tool-item")
    assert receipt["filename"] == file.name and receipt["sha256"] == digest
    assert image_path(receipt["image"]).read_bytes() == raw and receipt["inputImages"] == inputs
    rejected(dict(turn, threadId=str(uuid4())), "本卡子 Agent")
    rejected(dict(turn, status="failed"), "已完成")
    # An assistant claiming to have written a valid file cannot attest generation.
    rejected(dict(turn, items=[{"type":"agentMessage", "text":str(file)}]), "原生 ImageGen")
    rejected(dict(turn, items=[dict(native, status="failed")]), "成功")
    rejected(dict(turn, items=[dict(native, failure={"type":"usageLimitExceeded"})]), "成功")
    rejected(dict(turn, items=[native, native]), "唯一")
    rejected(dict(turn, items=[dict(native, inputImages=inputs[1:])]), "附件或 SHA")
    rejected(dict(turn, items=[dict(native, inputImages=[dict(inputs[0], sha256=digest), inputs[1]])]), "附件或 SHA")
    rejected(dict(turn, items=[dict(native, savedPath=str(out / "before.png"))]), "新增")
    rejected(dict(turn, items=[dict(native, savedPath=str(sibling / file.name))]), "不属于本卡")
    rejected(dict(turn, items=[dict(native, result=base64.b64encode(b"other").decode())]), "保存 PNG")

    by_index = dict(native, inputImages=[{"imageIndex":0}, {"imageIndex":1}], savedPath=None, result="", fileId="blob")
    rejected(dict(turn, items=[by_index]), "已领取")
    delivery = dict(turn, items=[by_index], deliveredImages=inputs)
    assert collect_card_image(snap, delivery, task)["inputEvidence"] == "childTurn.deliveredImages"
    omitted = dict(native)
    del omitted["inputImages"]
    rejected(dict(turn, items=[omitted]), "已领取")
    assert collect_card_image(snap, dict(delivery, items=[omitted]), task)["sha256"] == digest
    rejected(dict(delivery, deliveredImages=inputs[::-1]), "已领取")
    rejected(dict(delivery, items=[dict(by_index, inputImages=[{"imageIndex":1}, {"imageIndex":1}])]), "索引")
    Image.new("RGB", (3, 3)).save(out / "ambiguous.png")
    rejected(delivery, "唯一的新")
    newer=out/"ambiguous.png"
    second=dict(native,id="second",savedPath=str(newer),result=base64.b64encode(newer.read_bytes()).decode())
    variants=dict(turn,items=[native,second],finalAnswer="最终 PNG 路径\n"+chr(96)+str(newer)+chr(96))
    selected=collect_card_image(snap,variants,task)
    assert selected["filename"]==newer.name and selected["itemId"]=="second" and selected["generationCount"]==2
    assert selected["selectionEvidence"]=="finalAnswer.savedPath" and image_path(selected["image"]).read_bytes()==newer.read_bytes()
    for answer in (None,{},newer.name,str(sibling/newer.name),str(newer)+".tmp",str(file)+" 或 "+str(newer)):
        rejected(dict(variants,finalAnswer=answer),"唯一")
    rejected(dict(variants,items=[native,dict(second,result=native["result"])]),"保存 PNG")
    rejected(dict(variants,items=[native,dict(second,inputImages=inputs[:1])]),"附件或 SHA")
    (out / "sibling.png").symlink_to(file)
    rejected(dict(turn, items=[dict(native, savedPath=str(out/"sibling.png"))]), "无法读取")
    print("通过：原生回合和图像状态、子线程目录、文件新鲜度、输入路径与 SHA、领取字节与索引、原图存储及文件拒收。")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as workspace:
        os.environ["TUXU_DATA_DIR"] = workspace
        run()
