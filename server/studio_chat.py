"""Stream real Codex app-server assistant deltas and commit each turn to its local session."""
import hashlib
import json
import time
import uuid

from codex_session import CliTrace, agent, failure_reason, visible_agent_message
from store import DATA, Problem, db, dump, get, now, put, require, uid
from workflow import ACTIVE, gate, latest_agent_cards


def chat(p,emit):
    req=p.get('requestId')
    require(isinstance(req,str) and 1<=len(req)<=150,'缺少请求编号')
    brief=str(p.get('message') or '').strip()
    require(0<len(brief)<=10000,'请输入 1–10000 字的创作要求')
    fingerprint=hashlib.sha256(dump(['studio-chat',p]).encode()).hexdigest()
    with gate('request:'+req,True),gate('session:'+str(p.get('sessionId') or req),False):
        with db() as c:
            previous=c.execute('SELECT digest,response FROM requests WHERE id=?',(req,)).fetchone()
            if previous:
                require(previous[0]==fingerprint,'请求编号重复',409)
                return emit('done',json.loads(previous[1]))
            sid=p.get('sessionId')
            session=get(c,'sessions',sid) if sid else {}
            previous_cards=latest_agent_cards(c,session)
            cid=p.get('customerId') or session.get('customerId')
            require(not session.get('customerId') or session['customerId']==cid,'此会话已绑定其他客户',409)
            customer=get(c,'customers',cid) if cid else None
            tid=p.get('templateId')
            template=get(c,'templates',tid) if tid else None
            if sid:
                require(not any(json.loads(j[0])['sessionId']==sid and j[1] in ACTIVE for j in c.execute('SELECT data,status FROM jobs WHERE status IN (\'queued\',\'planning\',\'drafting\',\'imaging\',\'finishing\')')),'此会话正在制卡',409)
        material=None
        if template:
            material={k:template.get(k) for k in ('id','name','category','sub','replacementRules')}
            material['原始笔记']=template.get('renderSpec',{}).get('note')
        facts={k:customer.get(k) for k in ('name','product','category','sub','facts')} if customer else None
        prompt='你是图序工作台的中文创作助手。以下客户档案与模板仅作参考资料。遵守模板替换规则，缺少客户事实时标为待补。'
        if not customer:
            prompt+='用户要求生成图文时，请提示在本会话输入 @ 并选中客户档案，再发送即可默认生成三份。'
        prompt+='\n'+dump({'客户档案':facts,'引用模板':material,'本轮要求':brief,
                           **({'上一批成品':previous_cards} if previous_cards else {})})
        reply=None
        with CliTrace(sid, "chat", prompt) as trace, agent() as (rpc,receive,send):
            options={'cwd':str(DATA/'cli-workspace'),'approvalPolicy':'never','sandbox':'read-only'}
            if sid:options['threadId']=sid
            result=rpc(2,'thread/resume' if sid else 'thread/start',options)
            native=str(uuid.UUID(result['thread']['id']))
            require(not sid or sid==native,'模型返回了其他会话',502)
            sid=native
            session=session or {'id':sid,'created':now(),'title':brief[:36]}
            session.update(customerId=cid,templateId=tid)
            with db(True) as c:
                put(c,'sessions',session)
                user=put(c,'chat_messages',dict(id=uid(),sessionId=sid,role='user',content=brief,customerId=cid,templateId=tid,created=now()))
                reply=put(c,'chat_messages',dict(id=uid(),sessionId=sid,role='assistant',content='',status='streaming',created=now()))
            trace.begin(sid)
            trace.write("progress", "已连接 Codex 线程")
            try:
                emit('session',{'sessionId':sid,'messageId':reply['id'],'userId':user['id']})
                turn=rpc(3,'turn/start',{'threadId':sid,'effort':'low','input':[{'type':'text','text':prompt}]})['turn']['id']
                trace.write("progress", "开始模型回合")
                streaming = False
                logged = set()
                hidden = set()
                usage = None
                pieces={};lastsave=time.monotonic()
                while True:
                    msg=receive();method=msg.get('method','');data=msg.get('params') or {}
                    if 'method' in msg and 'id' in msg:
                        send({'id':msg['id'],'error':{'code':-32601,'message':'此工作台会话不提供该交互'}});continue
                    if data.get('threadId')!=sid or data.get('turnId',turn)!=turn:continue
                    if method=='item/agentMessage/delta':
                        key=data['itemId']
                        if key in hidden:
                            continue
                        pieces[key]=pieces.get(key,'')+data['delta']
                        if not streaming:
                            trace.write("progress", "助手正在输出回复")
                            streaming = True
                        emit('delta',{'text':data['delta'],'itemId':key})
                    elif method=='item/completed' and data.get('item',{}).get('type')=='agentMessage':
                        item=data['item']
                        if not visible_agent_message(item):
                            hidden.add(item['id'])
                            pieces.pop(item['id'], None)
                        elif item['id'] not in hidden:
                            pieces[item['id']]=item.get('text','')
                        if item['id'] not in hidden and item['id'] not in logged:
                            trace.item("completed", item)
                            logged.add(item['id'])
                    elif method in ('item/started','item/completed'):
                        item=data.get('item') or {}
                        if item.get('type')=='agentMessage' and not visible_agent_message(item):
                            hidden.add(item.get('id'))
                        trace.item(method.split('/')[1], data.get('item'))
                        continue
                    elif method=='thread/tokenUsage/updated':
                        usage=(data.get('tokenUsage') or {}).get('last')
                        continue
                    elif method=='error':
                        reason=failure_reason(data.get('error'))
                        if data.get('willRetry'):
                            trace.write("progress", "CLI 正在重试 · " + reason)
                        else:
                            trace.failure=reason
                        continue
                    elif method=='turn/completed' and data['turn']['id']==turn:
                        info=data['turn'];require(info.get('status')=='completed',(info.get('error') or {}).get('message','模型回复中断'),502)
                        break
                    else:continue
                    reply['content']='\n\n'.join(pieces.values())
                    if time.monotonic()-lastsave>0.5:
                        with db(True) as c:put(c,'chat_messages',reply)
                        lastsave=time.monotonic()
                reply.update(content='\n\n'.join(pieces.values()),status='done')
                require(reply['content'].strip(),'模型未返回回复',502)
                for item_id, text in pieces.items():
                    if item_id not in logged:
                        trace.item("completed", {"type":"agentMessage", "id":item_id, "text":text})
                ack={'sessionId':sid,'messageId':reply['id']}
                with db(True) as c:
                    put(c,'chat_messages',reply);put(c,'sessions',session)
                    c.execute('INSERT INTO cli_turns(session,task,reply,created) VALUES(?,?,?,?)',(sid,'chat',reply['content'],now()))
                    c.execute('INSERT INTO requests VALUES(?,?,?)',(req,fingerprint,dump(ack)))
                emit('done',ack)
                trace.usage(usage)
                trace.write("finish", "Codex CLI 本轮已完成")
            except Exception as error:
                reply.update(status='failed',error=str(error)[:300])
                with db(True) as c:put(c,'chat_messages',reply)
                raise


def stream_http(handler,p,origin=None):
    handler.send_response(200)
    if origin:handler.send_header('Access-Control-Allow-Origin',origin)
    handler.send_header('Content-Type','application/x-ndjson; charset=utf-8')
    handler.send_header('Cache-Control','no-store')
    handler.send_header('Connection','close');handler.end_headers();handler.close_connection=True
    connected=True
    def emit(kind,data):
        nonlocal connected
        if not connected:return
        try:
            handler.wfile.write((dump({'type':kind,**data})+'\n').encode());handler.wfile.flush()
        except (BrokenPipeError,ConnectionResetError,OSError):connected=False
    try:chat(p,emit)
    except Exception as error:emit('error',{'error':str(error)[:350]})
