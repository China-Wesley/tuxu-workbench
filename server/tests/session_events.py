"""Exercise the public activity feed, its cursor, and the blind review boundary."""
import os
from pathlib import Path
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import urlopen
import json

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def check():
    from cli_telemetry import PAGE_SIZE, record_event
    from key_store import save_key
    from serve import Handler, ThreadingHTTPServer
    from store import db, init, put

    init()
    with db(True) as c:
        for sid in ("alice","bob","blind"):
            put(c,"sessions",{"id":sid,**({"evaluationRunId":"trial"} if sid=="blind" else {})})
        put(c,"production_eval_runs",{"id":"trial","mode":"paired"})
    save_key("QINIU_AI_API_KEY","local-test-key")
    with ThreadingHTTPServer(("127.0.0.1",0), Handler) as http:
        thread=threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        base=f"http://127.0.0.1:{http.server_port}/api/workspace/sessions/"
        def get(path):
            with urlopen(base+path, timeout=5) as response:
                return json.load(response)
        try:
            assert get("alice/events")=={"events":[],"next":0,"hasMore":False}
            record_event("bob","chat","assistant","other session",run="b")
            record_event("alice","image","tool","ImageGen 开始",run="a")
            record_event("alice","image","assistant","结果含 local-test-key 和 data:image/png;base64,AAAA",run="a",item_id="image")
            first=get("alice/events")
            assert [e["kind"] for e in first["events"]]==["tool","assistant"]
            assert first["events"][1]["text"]=="结果含 [已隐藏] 和 [内嵌媒体]"
            assert first==get("alice/events")
            for i in range(PAGE_SIZE+2):record_event("alice","chat","progress",str(i),run="c")
            second=get("alice/events?after="+str(first["next"]))
            assert second["hasMore"] and len(second["events"])==PAGE_SIZE
            third=get("alice/events?after="+str(second["next"]))
            assert len(third["events"])==2 and not third["hasMore"]
            ready=threading.Timer(.15,record_event,args=("alice","chat","finish","完成"),kwargs={"run":"c"})
            ready.start()
            waiting=get("alice/events?wait=3&after="+str(third["next"]))
            ready.join()
            assert [e["text"] for e in waiting["events"]]==["完成"]
            record_event("blind","chat","start","隐藏评测",run="d")
            for path,status in (("blind/events",404),("blind/turns",404),("missing/events",404),("alice/events?after=-1",400)):
                try:
                    get(path)
                    raise AssertionError(path)
                except HTTPError as e:
                    assert e.code==status
            with db(True) as c:put(c,"production_eval_runs",{"id":"trial","mode":"paired","choice":"A"})
            assert len(get("blind/events")["events"])==1
        finally:
            http.shutdown()
            thread.join()
    print("日志回放、增量唤醒、翻页、会话隔离、脱敏及盲评边界验证通过。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TUXU_DATA_DIR"]=tmp
        check()
