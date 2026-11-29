"""Parallel page analyses through the workbench routes, using an isolated media store."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def result(label):
    return [{"text":label,"box":[5,5,95,45]}],{"provider":"fixture OCR","requestId":label}


def child():
    import layers, serve
    from store import DATA
    identity=str(os.getpid())
    def once(*args):
        (DATA/("call-"+identity)).touch()
        time.sleep(.25)
        return result(identity)
    (DATA/("ready-"+identity)).touch()
    for _ in range(500):
        if (DATA/"go").is_file():break
        time.sleep(.02)
    else:raise AssertionError("coordinator timed out")
    with patch.object(layers,"ocr",side_effect=once):
        response=serve.route("/api/workspace/analyze-material",dict(materialId="book",page=0,engine="bailian"))
    print(response["analysisId"],response["renderSpec"]["provider"]["requestId"])


def run(use_http):
    import layers, providers, serve
    from store import DATA, Problem, db, get, init, png, put
    init()
    images=[]
    for width in (480,640):
        page=Image.new("RGB",(width,140),"white")
        ImageDraw.Draw(page).rectangle((10,10,90,34),fill="blue")
        images.append(png(page))
    with db(True) as c:
        put(c,"materials",dict(id="book",title="模板",body="原文",tags=[],images=images))
    server=None
    if use_http:
        server=ThreadingHTTPServer(("127.0.0.1",0),serve.Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
    def analyze(page,**options):
        args=dict(materialId="book",page=page,engine="local",**options)
        if not server:return serve.route("/api/template/analyze",args)
        url=f"http://127.0.0.1:{server.server_port}/api/template/analyze"
        req=urllib.request.Request(url,json.dumps(args).encode(),{"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=12) as stream:return json.load(stream)
    together=threading.Barrier(2)
    started=threading.Event()
    release=threading.Event()
    def independent(ref,size,engine):
        together.wait(timeout=6)
        started.set()
        assert release.wait(6)
        return result(str(size[0]))
    try:
        with ThreadPoolExecutor(3) as pool,patch.object(layers,"ocr",side_effect=independent):
            pending=[pool.submit(analyze,page) for page in (0,1)]
            try:
                assert started.wait(5)
                manual=pool.submit(analyze,1,boxes=[dict(box=[610,75,640,140],text="人工")]).result(timeout=3)
            finally:release.set()
            analyses=[p.result(timeout=5) for p in pending]
        for i,r in enumerate(analyses):
            spec=r["renderSpec"]
            assert spec["source"]==images[i] and spec["layers"][1]["text"]==str(spec["size"][0]) and spec["replayChangedPixels"]==0
            with db() as c:assert get(c,"analyses",r["analysisId"])["page"]==i
        assert manual["renderSpec"]["layers"][1]["text"]=="人工" and manual["analysisId"]!=analyses[1]["analysisId"]
        with patch.object(layers,"ocr",side_effect=AssertionError("valid cache missed")):
            assert analyze(0)==analyses[0]
    finally:
        if server:
            server.shutdown()
            server.server_close()
    for boxes in ([None],[dict(box=[3,4,640,100])],[dict(box=[0,10,40,10])],
                  [dict(id="L01",box=[0,0,40,30])]*2):
        try:serve.route("/api/template/analyze",dict(materialId="book",page=0,engine="local",boxes=boxes))
        except Problem as error:assert error.status==400
        else:raise AssertionError("invalid manual box accepted")

    processes=[subprocess.Popen([sys.executable,"-B",__file__,"child"],stdout=subprocess.PIPE,text=True) for _ in range(2)]
    try:
        for _ in range(500):
            if len(list(DATA.glob("ready-*")))==2:break
            time.sleep(.02)
        else:raise AssertionError("children did not start")
        (DATA/"go").touch()
        outputs=[p.communicate(timeout=15)[0].strip() for p in processes]
        assert all(p.returncode==0 for p in processes) and outputs[0]==outputs[1]
        assert len(list(DATA.glob("call-*")))==1
        key,receipt=outputs[0].split()
        with db() as c:assert get(c,"analyses",key)["spec"]["provider"]["requestId"]==receipt
    finally:
        for p in processes:
            if p.poll() is None:p.kill()
            p.wait()
    cache=DATA/"analysis"/(Path(images[0]).stem+"-local.json")
    cache.write_text("{")
    with patch.object(layers,"ocr",return_value=result("recovered")):
        restored=serve.route("/api/template/analyze",dict(materialId="book",page=0,engine="local"))
    assert restored["renderSpec"]["provider"]["requestId"]=="recovered" and json.loads(cache.read_bytes())["lines"][0]["text"]=="recovered"

    binary=DATA/"vision-ocr"
    compiled=[]
    def build(cmd,**kwargs):
        if cmd[0]=="swiftc":
            stage=Path(cmd[-1])
            assert stage!=binary and not binary.exists()
            stage.write_bytes(b"test binary")
            compiled.append(stage)
            time.sleep(.05)
            return subprocess.CompletedProcess(cmd,1 if len(compiled)==1 else 0)
        assert Path(cmd[0])==binary and binary.read_bytes()==b"test binary"
        return subprocess.CompletedProcess(cmd,0,stdout=b"[]")
    with patch.object(providers.subprocess,"run",side_effect=build),patch.object(providers.shutil,"which",return_value="swiftc"):
        try:providers.ocr(images[0],(480,140),"vision")
        except Problem as error:assert error.status==503 and not binary.exists()
        else:raise AssertionError("incomplete compile was published")
        with ThreadPoolExecutor(2) as pool:
            assert all(r[0]==[] for r in pool.map(lambda ref:providers.ocr(ref,(480,140),"vision"),images))
        assert len(compiled)==2 and not any(path.exists() for path in compiled)
    print("通过不同原图并行识别、人工重框与 OCR 同时完成、同一原图跨进程去重、SQLite 图页对应、缓存损坏修复、Vision 编译失败恢复。")


if __name__=="__main__":
    if "child" in sys.argv:child()
    else:
        with tempfile.TemporaryDirectory() as folder:
            os.environ["TUXU_DATA_DIR"]=folder
            run("--http" in sys.argv)
