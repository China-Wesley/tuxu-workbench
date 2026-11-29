"""Dispatch work through the native parent's followup_task and consume each child's own turn."""
import atexit
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

from card_agent_inputs import delivered_images, received_step, task_input
from codex_session import visible_agent_message
from store import DATA, ROOT, Problem, db, dump, now, require


def mcp_options():
    params=["-B",str(ROOT/"server/card_agent_inputs.py"),"--queue",str(DATA/"card-inputs")]
    return ["-c","mcp_servers.tuxu_card.command="+json.dumps(sys.executable),
            "-c","mcp_servers.tuxu_card.args="+json.dumps(params)]


class Host:
    """One app-server owns the parent writer and routes notifications by native thread and turn."""
    def __init__(self,parent):
        self.parent=parent
        self.lock=threading.Lock()
        self.calls={}
        self.steps={}
        self.root_events=queue.Queue()
        self.pending=queue.Queue()
        self.users=0
        self.sequence=0
        self.dead=False
        self.parent_turn=None
        self.parents_idle=threading.Event()
        self.parents_idle.set()
        self.dispatcher=None
        binary=os.getenv("TUXU_CODEX_BIN") or shutil.which("codex")
        require(binary,"请安装并登录 Codex CLI",503)
        args=[binary,"app-server","--listen","stdio://","-c",'web_search="disabled"',
              "-c","agents.max_depth=1","--enable","multi_agent","--enable","multi_agent_v2",
              "--enable","image_generation",*mcp_options()]
        for feature in ("shell_tool","unified_exec","apps","plugins"):args+=["--disable",feature]
        env={k:v for k,v in os.environ.items() if k not in ("DASHSCOPE_API_KEY","QINIU_AI_API_KEY","XHS_PARSE_TOKEN")}
        self.proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                   text=True,encoding="utf-8",env=env,cwd=DATA/"cli-workspace",bufsize=1)
        self.reader=threading.Thread(target=self.read,daemon=True)
        self.reader.start()
        try:
            self.call("initialize",dict(clientInfo={"name":"tuxu-workbench","version":"1.0"},capabilities={"experimentalApi":True}))
            with self.lock:self.send({"method":"initialized"})
            info=self.resume(parent)
            require(not info.get("parentThreadId"),"子 Agent 的主会话无效",409)
            self.dispatcher=threading.Thread(target=self.dispatch,daemon=True)
            self.dispatcher.start()
        except BaseException:
            self.close()
            raise

    def send(self,message):
        self.proc.stdin.write(dump(message)+"\n")
        self.proc.stdin.flush()

    def read(self):
        try:
            for line in self.proc.stdout:
                event=json.loads(line)
                with self.lock:
                    if "method" in event and "id" in event:
                        self.send({"id":event["id"],"error":{"code":-32601,"message":"Unsupported workbench request"}})
                    elif "id" in event:
                        response=self.calls.get(event["id"])
                        if response is not None:response.put(event)
                    else:
                        params=event.get("params") or {}
                        sid=params.get("threadId")
                        if sid==self.parent and event["method"]=="turn/completed":self.root_events.put(params["turn"])
                        step=self.steps.get(sid)
                        if step and event["method"] in ("turn/started","turn/completed","item/started","item/completed","thread/tokenUsage/updated"):
                            # Avoid duplicating raw prompt/image payloads from MCP, or private reasoning, in queues.
                            item=params.get("item")
                            if item and item["type"] not in ("agentMessage","mcpToolCall","imageGeneration"):continue
                            if item and item["type"]=="mcpToolCall":
                                keep=("type","id","server","tool","arguments","status")
                                params["item"]={k:item[k] for k in keep if k in item}
                                params["item"]["succeeded"]=not item.get("error") and not (item.get("result") or {}).get("isError")
                            step["events"].put(event)
        except (OSError,ValueError):pass
        finally:
            with self.lock:
                self.dead=True
                for inbox in self.calls.values():inbox.put(None)
                for step in self.steps.values():step["events"].put(None)
                self.root_events.put(None)

    def call(self,method,params):
        inbox=queue.Queue()
        with self.lock:
            require(not self.dead,"子 Agent 的 Codex 进程已断开",503)
            self.sequence+=1
            key=self.sequence
            self.calls[key]=inbox
            self.send({"id":key,"method":method,"params":params})
        try:
            response=inbox.get(timeout=50)
            require(response is not None,"子 Agent 的 Codex 进程已断开",503)
            require("result" in response,"Codex 子 Agent 未完成 "+method+" 请求",502)
            return response["result"]
        except queue.Empty as err:raise Problem("等待子 Agent 的 "+method+" 回执超时",504) from err
        finally:
            with self.lock:self.calls.pop(key,None)

    def resume(self,sid):
        response=self.call("thread/resume",dict(threadId=sid,excludeTurns=True,cwd=str(DATA/"cli-workspace"),
                           approvalPolicy="never",sandbox="read-only"))
        info=response["thread"]
        info["activeModel"]=response.get("model")
        require(info.get("id")==sid and Path(info.get("cwd") or "/").resolve()==(DATA/"cli-workspace").resolve(),
                "Codex 子 Agent 工作目录不符",409)
        return info

    def dispatch(self):
        while True:
            first=self.pending.get()
            if first is None:return
            batch=[first]
            # Capture worker steps that reached the same dispatch point together.
            end=time.monotonic()+.15
            while len(batch)<3:
                try:step=self.pending.get(timeout=max(0,end-time.monotonic()))
                except queue.Empty:break
                if step is None:return
                batch.append(step)
            self.parents_idle.clear()
            try:
                assignments=[]
                accepted=[]
                for step in batch:
                    link=step["link"]
                    try:
                        info=self.resume(link["threadId"])
                        require(info.get("parentThreadId")==self.parent,"Codex 子 Agent 与父会话不符",409)
                        if step["model"] and step["model"]!="default":
                            require(info["activeModel"]==step["model"],"子 Agent 的实际模型与本轮内容生产配置不符",409)
                    except Problem as error:
                        step["events"].put(error)
                        continue
                    assignments.append(dict(target=link["agentPath"],ticket=step["ticket"],
                                            output="image" if step["image"] else "text"))
                    accepted.append(step)
                if not accepted:continue
                prompt=("图序工作台步骤分派。立即对清单中的每个 target 调用一次 collaboration.followup_task，"
                        "给对应子 Agent 的 message 写明：先调用工作台 MCP tuxu_card 的 read_step，ticket 参数逐字使用该项的 ticket；"
                        "若工具通过 functions.exec 暴露，调用 tools.mcp__tuxu_card__read_step({ticket})，"
                        "遍历返回的 content，文本用 text(c.text)，图片用 image(c)，让每张原图进入视觉上下文。"
                        "严格完成完整原始指令。把清单的 output 同时告知对应子 Agent：image 必须调用 ImageGen，text 禁止调用 ImageGen。"
                        "凭据只给它对应的 target。你本人只分派，不领取、不代办；发完直接简短确认。"
                        "本次清单："+dump(assignments))
                turn=self.call("turn/start",dict(threadId=self.parent,input=[dict(type="text",text=prompt)],effort="low"))["turn"]
                self.parent_turn=turn["id"]
                deadline=time.monotonic()+550
                while True:
                    result=self.root_events.get(timeout=max(0,deadline-time.monotonic()))
                    require(result is not None,"分派子 Agent 的主会话中断",503)
                    if result["id"]==turn["id"]:
                        require(result["status"]=="completed","主会话未完成子 Agent 分派",502)
                        break
                for step in accepted:step["events"].put({"method":"workbench/dispatched","params":{}})
            except (Problem,KeyError,OSError,ValueError,queue.Empty) as err:
                for step in batch:step["events"].put(err if isinstance(err,Problem) else Problem("子 Agent 分派中断",503))
            finally:
                self.parent_turn=None
                self.parents_idle.set()

    def close(self):
        if not self.parents_idle.wait(6) and self.parent_turn and not self.dead:
            try:self.call("turn/interrupt",dict(threadId=self.parent,turnId=self.parent_turn))
            except (OSError,Problem):pass
            self.parents_idle.wait(3)
        self.pending.put(None)
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
        self.reader.join(timeout=2)
        if self.dispatcher:self.dispatcher.join(timeout=2)
        self.proc.stdin.close()
        self.proc.stdout.close()


_lock=threading.Lock()
_hosts={}


@contextmanager
def acquire(parent):
    with _lock:
        host=_hosts.get(parent)
        if not host:
            host=Host(parent)
            _hosts[parent]=host
        host.users+=1
    try:yield host
    finally:
        with _lock:
            host.users-=1
            if not host.users:
                _hosts.pop(parent,None)
                host.close()


@atexit.register
def _close_hosts():
    for host in list(_hosts.values()):host.close()


def collect(step,trace,timeout):
    """Require a native MCP receipt for this ticket in exactly the turn whose output is consumed."""
    turn_id=None
    started_id=None
    final=None
    unphased=""
    imgs=[]
    deadline=time.monotonic()+timeout
    while True:
        try:event=step["events"].get(timeout=max(0,deadline-time.monotonic()))
        except queue.Empty as err:raise Problem("等待子 Agent 领取任务或完成本轮超时",504) from err
        require(event is not None,"子 Agent 会话中断",503)
        if isinstance(event,Exception):
            if not turn_id:raise event
            continue
        method=event["method"]
        p=event["params"]
        if method=="workbench/dispatched":
            if not started_id:deadline=min(deadline,time.monotonic()+20)
            continue
        current=p.get("turnId") or (p.get("turn") or {}).get("id")
        if current and not turn_id and received_step(step["ticket"],step["link"]["threadId"],current):
            turn_id=current
            trace.write("tool","子 Agent 已领取本卡原始指令和附件")
        if method=="turn/started":
            started_id=current
            deadline=time.monotonic()+timeout
            trace.write("progress","子 Agent 已开始本卡回合")
        item=p.get("item") or {}
        if current==started_id and item.get("type")=="imageGeneration" and not step["image"]:
            raise Problem("文字步骤检测到未要求的 ImageGen 调用，请从本卡重试",502)
        if method in ("item/started","item/completed") and item.get("type")=="mcpToolCall":
            args=item.get("arguments") or {}
            if (method=="item/completed" and item.get("server")=="tuxu_card" and item.get("tool")=="read_step"
                    and item.get("succeeded") and item.get("status")=="completed"
                    and isinstance(args,dict) and args.get("ticket")==step["ticket"]):
                if not turn_id:trace.write("tool","子 Agent 已领取本卡原始指令和附件",item.get("id",""))
                turn_id=current
            continue
        if method=="turn/completed" and current==started_id and not turn_id:
            raise Problem("子 Agent 未在本轮领取对应卡片的原始输入",502)
        if not turn_id or current!=turn_id:continue
        if method=="item/completed" and item.get("type")=="agentMessage":
            if visible_agent_message(item):
                trace.item("completed",{**item,"type":"agent_message"})
                if item.get("phase")=="final_answer":final=item.get("text","")
                elif item.get("phase") is None:unphased=item.get("text","")
            elif item.get("phase")=="final_answer":final=""
        if method in ("item/started","item/completed") and item.get("type")=="imageGeneration":
            trace.item(method.split("/")[1],dict(id=item["id"],type="image_generation",status=item.get("status")))
            if method=="item/completed":imgs.append(item)
        if method=="thread/tokenUsage/updated":trace.usage((p.get("tokenUsage") or {}).get("last") or {})
        if method=="turn/completed":
            require(p["turn"].get("status")=="completed","子 Agent 的本卡回合未完成",502)
            return (final if final is not None else unphased),dict(threadId=step["link"]["threadId"],id=turn_id,status="completed",items=imgs)


def run_step(link,task,prompt,images,schema,model,trace,vision_inputs=()):
    parent=link["parentThreadId"]
    child=link["threadId"]
    if images:
        from card_agent_image import begin_card_image,collect_card_image
        snapshot=begin_card_image(Path(os.getenv("CODEX_HOME",Path.home()/".codex"))/"generated_images",child,images)
        prompt+="\n此步的终答只需给出本页最终选用 PNG 的完整绝对路径。若重画过，终答只写选定版本的路径。"
    if schema:prompt+="\n本步要求的 JSON Schema："+Path(schema).read_text()
    with task_input(parent,child,task,prompt,images or vision_inputs) as ticket,acquire(parent) as host:
        step=dict(link=link,ticket=ticket,events=queue.Queue(),model=model,image=bool(images))
        with host.lock:
            require(child not in host.steps,"此卡的子 Agent 正在执行另一个回合",409)
            host.steps[child]=step
        try:
            host.pending.put(step)
            reply,turn=collect(step,trace,550 if images else 240)
            receipt=None
            if images:
                turn["finalAnswer"]=reply
                turn["deliveredImages"]=delivered_images(ticket)
                receipt=collect_card_image(snapshot,turn,task)
        finally:
            with host.lock:host.steps.pop(child,None)
    with db(True) as c:c.execute("INSERT INTO cli_turns(session,task,reply,created) VALUES(?,?,?,?)",(parent,task,reply,now()))
    trace.exit_code=0
    return child,reply,receipt
