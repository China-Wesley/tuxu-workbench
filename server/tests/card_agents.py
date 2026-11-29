"""Exercise real native subagents against a local deterministic Responses API fixture."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import time
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


class Model(BaseHTTPRequestHandler):
    dispatches=[]
    release=threading.Barrier(3)
    partial=True

    def log_message(self,*args):pass

    def do_POST(self):
        doc=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        inputs=doc["input"]
        last=next((k for k in reversed(range(len(inputs))) if inputs[k].get("role")=="user"),0)
        body=" ".join(x.get("text","") for x in inputs[last].get("content",[]) if isinstance(x,dict))
        since=inputs[last+1:]
        already=any(v.get("type")=="function_call" for v in since)
        run=uuid4().hex
        output=[]
        text="已就绪"
        if "这是图序制卡分派回合" in body and not already:
            names=re.findall(r"card_[abc]_[a-f0-9]{32}",body)
            if self.partial and not self.dispatches:names=names[:2]
            self.dispatches.append(names)
            for name in names:
                assert "gpt-6.2-astra" in body
                args=dict(task_name=name,message="此轮仅回复已就绪并结束。",fork_turns="none",model="gpt-6.2-astra")
                output.append(dict(type="function_call",namespace="collaboration",name="spawn_agent",
                                   id="f_"+name,call_id="call_"+name,arguments=json.dumps(args),status="completed"))
        elif "图序工作台步骤分派" in body and not already:
            for entry in json.loads(body.split("本次清单：")[-1]):
                ticket=entry["ticket"]
                args=dict(target=entry["target"],message="领取本卡步骤 "+ticket)
                output.append(dict(type="function_call",namespace="collaboration",name="followup_task",id="f_"+ticket,
                                   call_id="dispatch_"+ticket,arguments=json.dumps(args),status="completed"))
        else:
            frame=[json.dumps(v,ensure_ascii=False) for v in inputs]
            delegated=[(i,re.search(r"领取本卡步骤 (txstep_[a-f0-9]{48})",row)) for i,row in enumerate(frame)
                       if ("NEW_TASK" in row or "<task>" in row or inputs[i].get("role")=="user") and "function_call" not in row]
            delegated=[(i,m.group(1)) for i,m in delegated if m]
            if delegated:
                index,ticket=delegated[-1]
                marker="read_"+ticket
                prev=[v for v in inputs[index:] if v.get("type") in ("function_call_output","custom_tool_call_output") and v.get("call_id")==marker]
                if not prev:
                    script="const r=await tools.mcp__tuxu_card__read_step({ticket:"+json.dumps(ticket)+"}); for(const c of r.content){if(c.type==='text')text(c.text);else if(c.type==='image')image(c)}"
                    output.append(dict(type="custom_tool_call",namespace="functions",name="exec",id="f_"+marker,call_id=marker,input=script,status="completed"))
                else:
                    match=re.search(r"fixture-production-([ABC])",json.dumps(prev,ensure_ascii=False))
                    assert match, str(prev)[:240]
                    assert doc["model"]=="gpt-6.2-astra"
                    self.release.wait(timeout=22)
                    text="fixture-result-"+match.group(1)
        if not output:
            output=[dict(type="message",id="m_"+run,role="assistant",status="completed",
                         content=[dict(type="output_text",text=text,annotations=[])])]
        response=dict(id="r_"+run,object="response",created_at=int(time.time()),model="gpt-6.2-sol",status="completed",
                      output=output,usage=dict(input_tokens=5,output_tokens=3,total_tokens=8))
        events=[dict(type="response.created",response={**response,"status":"in_progress","output":[]})]
        for i,item in enumerate(output):
            events.append(dict(type="response.output_item.added",output_index=i,item={**item,"status":"in_progress"}))
            events.append(dict(type="response.output_item.done",output_index=i,item=item))
        events.append(dict(type="response.completed",response=response))
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        for event in events:self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())


def check(root,port):
    import card_agents
    from codex_session import agent,start_production_thread
    from providers import cli
    from store import DATA,Problem,db,init,put
    init()
    binary=shutil.which("codex")
    endpoint=f"http://127.0.0.1:{port}/v1"
    command=[binary,"-c",'model_provider="fixture"',"-c",'model_providers.fixture.name="Fixture"',
             "-c","model_providers.fixture.base_url="+json.dumps(endpoint),"-c",'model_providers.fixture.wire_api="responses"',
             "-c","model_providers.fixture.supports_websockets=false","-c","model_providers.fixture.request_max_retries=0",
             "-c","model_providers.fixture.stream_max_retries=0"]
    wrapper=root/"wrapper"
    wrapper.write_text(f"#!{sys.executable}\nimport os,sys\nos.execv({binary!r},{command!r}+sys.argv[1:])\n")
    wrapper.chmod(0o700)
    os.environ["TUXU_CODEX_BIN"]=str(wrapper)
    parent=start_production_thread("制作三张卡")
    draw=dict(id=str(uuid4()),sessionId=parent,jobIds=[str(uuid4()) for _ in range(3)],
              productionSettings=dict(provider="codex",model="gpt-6.2-astra"))
    jobs=[dict(id=key,slot=i,drawId=draw["id"],sessionId=parent) for i,key in enumerate(draw["jobIds"])]
    with db(True) as c:
        put(c,"sessions",{"id":parent})
        put(c,"draws",draw)
    try:card_agents.ensure_card_agents(draw,jobs)
    except Problem as error:
        assert set(error.verified_agents)==set(draw["jobIds"][:2]),(str(error),Model.dispatches)
    else:raise AssertionError("expected a partial dispatch")
    with ThreadPoolExecutor(2) as workers:
        one,two=workers.map(lambda _:card_agents.ensure_card_agents(draw,jobs),range(2))
    assert one==two and len({v["threadId"] for v in one.values()})==3 and all(v["parentThreadId"]==parent for v in one.values())
    assert [len(v) for v in Model.dispatches]==[2,1]
    with db(True) as c:c.execute("DELETE FROM objects WHERE kind=? AND id=?",(card_agents.KIND,draw["jobIds"][1]))
    recovered=card_agents.ensure_card_agent(jobs[1])
    assert recovered["threadId"]==one[jobs[1]["id"]]["threadId"] and len(Model.dispatches)==2
    with agent(experimental=True) as (rpc,_,__):
        children=rpc(2,"thread/list",dict(parentThreadId=parent,sourceKinds=["subAgentThreadSpawn"],limit=10))["data"]
        assert {t["id"] for t in children}=={v["threadId"] for v in one.values()}
        assert all(t["cwd"]==str(DATA/"cli-workspace") and t["source"]["subAgent"]["thread_spawn"]["parent_thread_id"]==parent for t in children)
    def run(job):
        tag="ABC"[job["slot"]]
        child=one[job["id"]]["threadId"]
        sid,reply,image=cli(child,"draft:"+job["id"],"fixture-production-"+tag,parent_session=parent,
                            final_only=True,model="gpt-6.2-astra")
        assert sid==child and reply=="fixture-result-"+tag and image is None
    with ThreadPoolExecutor(3) as workers:list(workers.map(run,jobs))
    import card_agent_runtime
    assert not card_agent_runtime._hosts
    # A second round must reacquire the parent writer and the same three children.
    with ThreadPoolExecutor(3) as workers:list(workers.map(run,jobs))
    Model.release=threading.Barrier(2)
    def wrong_model():
        job=jobs[0]
        try:cli(one[job["id"]]["threadId"],"draft:"+job["id"],"错误的冻结模型",model="gpt-6.2-sol",parent_session=parent)
        except Problem as error:assert error.status==409 and "模型" in str(error)
        else:raise AssertionError("mismatched child model accepted")
    with ThreadPoolExecutor(3) as workers:
        bad=workers.submit(wrong_model)
        list(workers.map(run,jobs[1:]))
        bad.result()
    with agent(experimental=True) as (rpc,_,__):
        info=rpc(2,"thread/resume",dict(threadId=parent,excludeTurns=True,approvalPolicy="never",sandbox="read-only"))["thread"]
        assert info["id"]==parent and info["status"]["type"]=="idle"
    try:cli(one[jobs[0]["id"]]["threadId"],"draft:"+jobs[1]["id"],"wrong card",parent_session=parent)
    except Problem as err:assert err.status==409
    else:raise AssertionError("cross-card execution accepted")
    with db() as c:
        assert c.execute("SELECT count(*) FROM objects WHERE kind='sessions'").fetchone()[0]==1
        assert c.execute("SELECT DISTINCT session FROM cli_turns").fetchall()==[(parent,)]
        assert c.execute("SELECT count(*) FROM cli_turns WHERE task LIKE 'draft:%' AND session=?",(parent,)).fetchone()[0]==8
        assert c.execute("SELECT count(*) FROM cli_events WHERE task LIKE 'draft:%' AND session=? AND kind='finish'",(parent,)).fetchone()[0]==8
    print("真实 CLI：主会话原生 spawn 两次补齐 3 名子 Agent、断点发现、3 个独立子线程同时续接、日志归入同一主会话、跨卡调用拒绝。")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        (root/"home").mkdir()
        os.environ.update(CODEX_HOME=str(root/"home"),TUXU_DATA_DIR=str(root/"data"))
        for k in ("OPENAI_API_KEY","CODEX_API_KEY","CHATGPT_API_KEY","DASHSCOPE_API_KEY","QINIU_AI_API_KEY"):
            os.environ.pop(k,None)
        with ThreadingHTTPServer(("127.0.0.1",0),Model) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:check(root,server.server_port)
            finally:server.shutdown()
