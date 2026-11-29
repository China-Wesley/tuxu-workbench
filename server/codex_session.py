"""Local Codex CLI thread lifecycle shared by streaming chat and headless production."""
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import uuid
from collections import deque
from contextlib import contextmanager

from store import DATA, Problem, dump, require


TOOL_NAMES = {
    "imagegeneration": "ImageGen 生图", "imagegenerationcall": "ImageGen 生图",
    "commandexecution": "执行本地命令", "filechange": "修改文件",
    "mcptoolcall": "调用 MCP 工具", "dynamictoolcall": "调用工具",
    "websearch": "搜索网页", "websearchcall": "搜索网页",
    "imageview": "查看图片", "viewimage": "查看图片",
    "contextcompaction": "压缩上下文", "collabtoolcall": "调用协作工具",
}


def visible_agent_message(item):
    if item.get("phase") not in (None, "commentary", "partial_answer", "final_answer"):
        return False
    moderation = item.get("moderation") or {}
    display = moderation.get("display") or {}
    return display.get("mode", "hide" if moderation.get("moderated") else "show") == "show"


def reply_object(text):
    """Read the final JSON object, including historical replies with a progress preamble."""
    if isinstance(text,str):
        body=text.strip().removesuffix("```").rstrip()
        # A stored old CLI turn can contain public status lines before the
        # document. Decode one complete document, never an inner JSON fragment.
        start=re.search(r"(?m)^[ \t]*(?=[{\[])",body)
        if start:
            try:
                value=json.loads(body[start.start():])
                if isinstance(value,dict):return value
            except ValueError:
                pass
    raise ValueError("模型未返回完整的 JSON 对象")


def public_cli_text(text, prompt=None):
    """Only for public agent-message text; media paths and prompt echoes stay local."""
    if not isinstance(text, str):
        return ""
    if prompt:
        text = text.replace(prompt, "〔工作台输入已省略〕")
        for line in prompt.splitlines():
            if len(line.strip()) >= 40:
                text = text.replace(line.strip(), "〔工作台输入已省略〕")
    text = re.sub(r"<(think|analysis)>.*?(?:</\1>|$)", "〔已省略〕", text,
                  flags=re.IGNORECASE | re.DOTALL)
    return re.sub(r"/(?:Users|home|private|var|tmp|Volumes)/[^\n\"'<>]*?/([^/\n\"'<>]+?\.(?:png|jpe?g|webp|gif))\b",
                  r"〔本地图片〕/\1", text, flags=re.IGNORECASE)


def failure_reason(detail):
    value = str(detail).lower()
    for patterns, reason in (
        (("429", "rate limit", "rate_limit", "quota", "usage limit"), "使用额度或请求速率受限"),
        (("401", "403", "unauthorized", "authentication", "invalid_api_key"), "本机授权被拒绝"),
        (("timed out", "timeout", "没有响应"), "等待 CLI 响应超时"),
        (("network", "connection", "connecterror", "disconnected"), "网络连接中断"),
        (("imagegen", "png"), "未收到本轮可核验的图片回执"),
        (("不同的会话", "其他会话"), "返回的会话 ID 与请求不一致"),
        (("未找到本机", "请安装", "filenotfound"), "未找到本机 Codex CLI"),
        (("未完成本轮", "中断", "interrupted", "cancelled"), "本轮执行中断"),
    ):
        if any(fragment in value for fragment in patterns):
            return reason
    return "本轮执行失败"


class CliTrace:
    """One public activity stream for an invocation, including each separate retry."""

    def __init__(self, sid, task, prompt):
        self.sid = sid
        self.task = task
        self.prompt = prompt
        self.run = str(uuid.uuid4())
        self.failure = ""
        self.exit_code = None
        self.started = False

    def write(self, kind, text, item_id=""):
        if not self.sid or not text:
            return
        if not isinstance(item_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,140}", item_id):
            item_id = ""
        try:
            from cli_telemetry import record_event
            record_event(self.sid, self.task, kind, text, run=self.run, item_id=item_id)
        except Exception:
            # Observability must never break a generation or duplicate a completed turn.
            pass

    def begin(self, sid):
        if not self.started and sid:
            self.sid = sid
            self.started = True
            self.write("start", "开始本次 Codex CLI 调用")

    def __enter__(self):
        self.begin(self.sid)
        return self

    def __exit__(self, exc_type, error, traceback):
        if error:
            detail = self.failure or failure_reason(error)
            code = f"（退出码 {self.exit_code}）" if self.exit_code else ""
            self.write("error", detail + code)

    def item(self, phase, item):
        if not isinstance(item, dict):
            return
        kind = str(item.get("type", "")).replace("_", "").lower()
        item_id = item.get("id", "")
        if kind == "agentmessage" and phase == "completed":
            if visible_agent_message(item):
                self.write("assistant", public_cli_text(item.get("text"), self.prompt), item_id)
        elif kind in TOOL_NAMES and phase in ("started", "completed"):
            failed = str(item.get("status", "")).lower() in ("failed", "error", "declined")
            exit_code = item.get("exitCode", item.get("exit_code"))
            if item.get("success") is False or (type(exit_code) is int and exit_code != 0):
                failed = True
            action = "开始" if phase == "started" else "失败" if failed else "完成"
            if phase == "completed" and type(exit_code) is int:
                action += f"（退出码 {exit_code}）"
            name = TOOL_NAMES[kind]
            if kind in ("mcptoolcall", "dynamictoolcall"):
                names = (item.get("server") or item.get("namespace"), item.get("tool"))
                components = [v for v in names if isinstance(v, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,95}", v)]
                if components:
                    name += " " + ".".join(components)
            self.write("tool", name + " · " + action, item_id)
        elif kind in ("plan", "todolist") and phase == "completed":
            self.write("progress", "已更新执行计划", item_id)

    def usage(self, usage):
        if not isinstance(usage, dict):
            return
        counts = []
        for label, camel, snake in (("输入", "inputTokens", "input_tokens"),
                                   ("缓存", "cachedInputTokens", "cached_input_tokens"),
                                   ("输出", "outputTokens", "output_tokens")):
            value = usage.get(camel, usage.get(snake))
            if type(value) is int and value >= 0:
                counts.append(f"{label} {value}")
        if counts:
            self.write("progress", "Token 用量 · " + "，".join(counts))


@contextmanager
def agent(*, experimental=False):
    binary=os.getenv('TUXU_CODEX_BIN') or shutil.which('codex')
    require(binary,'未找到本机 Codex CLI',503)
    args=[binary,'app-server','--listen','stdio://','-c','web_search="disabled"']
    for flag in ('shell_tool','unified_exec','apps','plugins','multi_agent','image_generation'):
        args+=['--disable',flag]
    env={k:v for k,v in os.environ.items() if k not in ('DASHSCOPE_API_KEY','QINIU_AI_API_KEY','XHS_PARSE_TOKEN')}
    proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          cwd=DATA/'cli-workspace',env=env,text=True,encoding='utf-8',bufsize=1)
    inbox=queue.Queue()
    def read():
        try:
            for line in proc.stdout:
                try:inbox.put(json.loads(line))
                except ValueError:continue
        finally:inbox.put(None)
    threading.Thread(target=read,daemon=True).start()
    def send(obj):
        proc.stdin.write(dump(obj)+'\n');proc.stdin.flush()
    deferred = deque()
    def next_message():
        try:msg=inbox.get(timeout=100)
        except queue.Empty:raise Problem('模型长时间没有响应，请重试',504)
        require(msg is not None,'本机 Codex 会话已中断',502)
        return msg
    def receive():
        return deferred.popleft() if deferred else next_message()
    def rpc(i,method,params):
        send(dict(id=i,method=method,params=params))
        while True:
            event=next_message()
            if event.get('id')==i and 'method' not in event:
                require('result' in event,str(event.get('error',{}).get('message','Codex 请求失败'))[:260],502)
                return event['result']
            # Some implementations publish the first turn items before the turn/start
            # response. Deliver them to the streaming loop after the turn ID is known.
            if method == "turn/start" and "method" in event:
                deferred.append(event)
    try:
        rpc(1,'initialize',{'clientInfo':{'name':'tuxu-workbench','version':'1.0'},
                            'capabilities':{'experimentalApi':True} if experimental else {}})
        send({'method':'initialized'})
        yield rpc,receive,send
    finally:
        proc.terminate()
        try:proc.wait(timeout=4)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
        proc.stdin.close();proc.stdout.close()


def start_production_thread(message):
    """Make a resumable CLI thread without spending a model turn on acknowledgement."""
    with agent() as (rpc, _, __):
        thread=rpc(2,"thread/start",dict(cwd=str(DATA/"cli-workspace"),approvalPolicy="never",
                                         sandbox="read-only",ephemeral=False))["thread"]
        sid=str(uuid.UUID(thread["id"]))
        # A thread with no history may not yet have a rollout after app-server exits.
        # Append the real user input through the CLI protocol before publishing its ID.
        item={"type":"message","role":"user","content":[{"type":"input_text","text":message}]}
        rpc(3,"thread/inject_items",dict(threadId=sid,items=[item]))
        return sid
