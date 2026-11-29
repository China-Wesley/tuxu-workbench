import React, { useEffect, useRef, useState } from "react";
import { RouteLink, useRuntime } from "./runtime.jsx";
import { skillTitle, familyPath } from "./SkillLibrary.jsx";
import { AttributionDiff, readHunks } from "./AttributionDiff.jsx";
import css from "./attribution.css?inline";

const stages={queued:"等待分析",analyzing:"正在分析证据",publishing:"正在归档新版本",done:"已完成",failed:"失败",interrupted:"已中断",conflict:"知识版本已变化"};
const active = job => ["queued","analyzing","publishing"].includes(job.status);
const dateLabel = value => value ? new Date(value).toLocaleString("zh-CN",{hour12:false}) : "";
const choiceName = value => ({A:"选 A",B:"选 B",tie:"持平",neither:"均不通过"}[value] || value);
const fields = {image:"封面",title:"标题",body:"正文",tags:"标签"};
function Decision({record}){
  const choices=Object.entries(record.fieldChoices||{});
  return <div className="att-decision">
    <span>{choiceName(record.choice)||record.verdict}</span>
    {choices.length>0&&<small>{choices.map(([k,v])=>(fields[k]||k)+" "+choiceName(v)).join(" · ")}</small>}
    {record.reason&&<p>{record.reason}</p>}
  </div>;
}

function sentences(text){
  return (text||"").match(/[^。！？!?\n]+[。！？!?]?/g)?.map(s=>s.trim()).filter(Boolean)||[];
}

function conclusion(job){
  const lines=sentences(job.summary);
  if(!lines.length)return "";
  if(job.summary.length<=140)return job.summary;
  // Quote the actual diagnosis. Keep an explicit attribution limit with it when the report has one.
  const limit=lines.find(s=>/(?:无法|不能|难以|不足以).{0,10}归因/.test(s));
  const finding=job.revisions?.flatMap(r=>r.changes||[])[0]?.finding;
  const observation=sentences(finding).at(1);
  const lead=observation||lines.find(s=>/主要原因|核心问题|问题在于|原因是/.test(s))||lines[0];
  return [...new Set([lead,limit].filter(Boolean))].join("");
}

function changedInstruction(before,after){
  const old=sentences(before), revised=sentences(after);
  const prior=new Set(old);
  const addition=revised.find(s=>!prior.has(s)&&!/^#{1,6}\s/.test(s));
  if(addition)return addition.replace(/^[-*]\s+/,"");
  const removed=old.find(s=>!revised.includes(s));
  return removed?"删除「"+removed+"」":revised[0];
}

function knowledgeEdits(diff){
  const lines=readHunks(diff||"").flatMap(h=>h.lines);
  const text=mark=>lines.filter(l=>l.mark===mark).map(l=>l.text).join("\n");
  return changedInstruction(text("-"),text("+"));
}

function VoteLine({records}){
  if(records.length!==1)return null;
  const record=records[0];
  const groups=new Map();
  function add(label,v){
    if(!v)return;
    if(!groups.has(v))groups.set(v,[]);
    groups.get(v).push(label);
  }
  add("整体",record.choice||record.verdict);
  for(const [key,label] of Object.entries(fields))add(label,record.fieldChoices?.[key]);
  return <div className="att-votes">{[...groups].map(([v,labels])=><span key={v}>
    <b className={v==="A"?"att-a":v==="B"?"att-b":""}>{choiceName(v)}</b>{labels.join("、")}
  </span>)}</div>;
}

function RecordLinks({ids=[],records}){
  return ids.map((id,i)=><React.Fragment key={id}>{i>0?" · ":""}<RouteLink to={"runs/"+id}>{records.find(r=>r.id===id)?.title||id}</RouteLink></React.Fragment>);
}

function ChangeGroup({kind,title,actions,status,children}){
  return <details className="att-change">
    <summary>
      <span className="att-target"><small>{kind}</small><strong>{title}</strong></span>
      <span className="att-steps">{actions.map((text,i)=><span key={i}>{text}</span>)}</span>
      <span className="att-row-end"><small>{status}</small><span className="att-disclose">详情</span></span>
    </summary>
    <div className="att-change-detail">{children}</div>
  </details>;
}

function SkillChange({revision,result,records}){
  const r=revision;
  return <ChangeGroup kind="Skill" title={skillTitle(r.name)} actions={r.changes.map(c=>changedInstruction(c.before,c.after)||c.finding)}
    status={result?"已归档":"待归档"}>
    <AttributionDiff file={r.name+"/SKILL.md"} text={r.diff}/>
    <details className="att-evidence"><summary>查看修改依据</summary>
      {r.changes.map((c,i)=><div className="att-edit" key={i}><strong>{c.finding}</strong>
        <dl>{!r.diff&&<><dt>原指令</dt><dd>{c.before}</dd><dt>改为</dt><dd>{c.after}</dd></>}
        <dt>依据</dt><dd>{c.evidence} <RecordLinks ids={c.records} records={records}/></dd></dl>
      </div>)}
    </details>
    <div className="att-version-links"><RouteLink to={familyPath(r.name)+"/"+r.parent}>原版本</RouteLink>
      {result&&<RouteLink to={familyPath(r.name)+"/"+result.id}>查看新版本</RouteLink>}</div>
  </ChangeGroup>;
}

function KnowledgeChange({card:k,applied,records}){
  return <ChangeGroup kind={k.action==="create"?"新增知识卡":"修订知识卡"} title={k.title}
    actions={[knowledgeEdits(k.diff)||k.scope||k.reason]} status={applied?"已发布":"待发布"}>
    <AttributionDiff file={k.title} text={k.diff}/>
    <details className="att-evidence"><summary>查看修改依据</summary><div className="att-edit"><dl><dt>修改原因</dt><dd>{k.reason}</dd>
      <dt>适用范围</dt><dd>{k.scope}</dd><dt>依据</dt><dd>{k.quote} <RecordLinks ids={k.records} records={records}/></dd></dl></div></details>
    <div className="att-version-links"><code>{[k.parent,k.revision].filter(Boolean).map(v=>v.slice(0,10)).join(" → ")}</code>
      {applied&&<RouteLink to={"knowledge/card/"+encodeURIComponent(k.id)}>查看知识卡</RouteLink>}</div>
  </ChangeGroup>;
}

function Job({job,retry,busy}){
  const revisions=job.revisions||[], cards=job.knowledgeRevisions||[], records=job.records||[];
  const count=revisions.reduce((n,r)=>n+r.changes.length,0)+cards.length;
  const brief=conclusion(job);
  return <div className="att-content">
    <div className="att-toolbar"><RouteLink to="attribution">‹ 返回归因优化</RouteLink>
      <span>{dateLabel(job.created)} · {records.length} 条评测记录</span>
      <b className={"att-status "+(job.status==="done"?"done":"")}>{stages[job.status]||job.status}</b>
    </div>
    {job.error&&<p role="alert">{job.error}</p>}
    {["failed","interrupted","conflict"].includes(job.status)&&<button disabled={busy} onClick={retry}>{job.status==="conflict"?"基于最新知识重新分析":"继续本次归因"}</button>}
    <section className="att-conclusion"><h2>分析结论</h2>
      {brief?<p>{brief}</p>:<p>{active(job)?"分析完成后会在这里显示结论。":"暂无分析结论。"}</p>}
      <VoteLine records={records}/>
      {job.summary&&job.summary!==brief&&<details className="att-report"><summary>完整分析</summary><p>{job.summary}</p></details>}
    </section>
    {(count>0||job.status==="done")&&<section className="att-actions"><div className="att-section-title"><h2>具体改动</h2><span>{count} 处</span></div>
      {count>0?<><div className="att-columns" aria-hidden="true"><span>改哪里</span><span>怎么改</span><span>状态</span></div>
        {revisions.map(r=><SkillChange key={r.parent} revision={r} result={job.versions?.find(v=>v.parent===r.parent)} records={records}/>)}
        {cards.map(k=><KnowledgeChange key={k.id} card={k} applied={job.knowledgeApplied} records={records}/>)}</>
        :<p>本次没有修改 Skill 或知识卡。</p>}
    </section>}
    {records.length>0&&<details className="att-records"><summary>原始评测与评语（{records.length}）</summary>
      {records.map(record=><article className="att-record" key={record.id}><div>
        <RouteLink to={"runs/"+record.id}>{record.title}</RouteLink><small>{dateLabel(record.reviewedAt)}</small>
      </div><Decision record={record}/></article>)}
    </details>}
  </div>;
}

function JobsList({jobs}){
  return <section className="att-list">
    <div className="att-list-head"><h2>归因记录 <small>{jobs.length}</small></h2>
      <RouteLink className="att-create" to="attribution/new">新建归因</RouteLink></div>
    <div className="att-table-wrap"><table className="att-table att-jobs" aria-label="归因记录">
      <thead><tr><th scope="col">归因任务</th><th scope="col">评测数</th><th scope="col">归因产出</th><th scope="col">状态</th><th scope="col">创建时间</th></tr></thead>
      <tbody>{jobs.map(j=>{
        const records=j.records||[], nSkill=j.versions?.length||0, nCards=j.knowledgeCount||0;
        const results=[nSkill&&nSkill+" 个 Skill 版本",nCards&&nCards+" 张知识卡"].filter(Boolean);
        const output=results.join(" · ")||(j.status==="done"?"无改动":"—");
        return <tr key={j.id}>
          <th scope="row"><RouteLink to={"attribution/"+j.id}>{records[0]?.title||"归因任务"}{records.length>1?" 等 "+records.length+" 条":""}</RouteLink></th>
          <td className="att-numeric">{records.length}</td><td>{output}</td>
          <td><span className={"att-state "+j.status}>{stages[j.status]||j.status}</span></td>
          <td className="att-time">{dateLabel(j.created)}</td>
        </tr>;
      })}</tbody>
    </table></div>
    {!jobs.length&&<p className="att-empty">暂无归因记录。点击「新建归因」选择已评审的内容评测。</p>}
  </section>;
}

function RecordPicker({records,busy,onSubmit}){
  const {href}=useRuntime();
  const [checked,setChecked]=useState(new Set()),[query,setQuery]=useState("");
  const filter=query.trim().toLocaleLowerCase();
  const shown=records.filter(r=>(r.title||"").toLocaleLowerCase().includes(filter));
  const selectedIds=records.filter(r=>checked.has(r.id)).map(r=>r.id);
  const selectedShown=shown.filter(r=>checked.has(r.id)).length;
  function changeSelection(ids,on){
    setChecked(prior=>{
      const next=new Set(prior);
      for(const id of ids){if(on)next.add(id);else next.delete(id)}
      return next;
    });
  }
  return <div className="att-pick">
    <RouteLink to="attribution">‹ 返回归因记录</RouteLink>
    <section className="att-list"><div className="att-list-head"><h2>选择评测记录 <small>{records.length}</small></h2>
      <input type="search" aria-label="搜索评测用例" placeholder="搜索评测用例" value={query} onChange={e=>setQuery(e.target.value)}/></div>
      <div className="att-table-wrap"><table className="att-table att-candidates" aria-label="选择评测记录">
        <thead><tr><th scope="col" className="att-check"><input type="checkbox" aria-label="选择当前列表全部记录"
          disabled={!shown.length||busy} checked={shown.length>0&&selectedShown===shown.length}
          ref={node=>{if(node)node.indeterminate=selectedShown>0&&selectedShown<shown.length}}
          onChange={e=>changeSelection(shown.map(r=>r.id),e.target.checked)}/></th>
          <th scope="col">评测用例</th><th scope="col">评审结论</th><th scope="col">人工评语</th><th scope="col">评审时间</th></tr></thead>
        <tbody>{shown.map(r=><tr key={r.id} className={checked.has(r.id)?"chosen":""}>
          <td className="att-check"><input type="checkbox" aria-label={"选择 "+r.title+" "+r.id} disabled={busy} checked={checked.has(r.id)}
            onChange={e=>changeSelection([r.id],e.target.checked)}/></td>
          <th scope="row"><a href={href("runs/"+r.id)} target="_blank" rel="noreferrer" title="在新窗口查看评测">{r.title}</a></th>
          <td>{choiceName(r.choice)||r.verdict||"—"}
            {Object.keys(r.fieldChoices||{}).length>0&&<small className="att-breakdown">{Object.entries(fields)
              .filter(([k])=>r.fieldChoices[k]).map(([k,label])=>label+" "+({A:"A",B:"B"}[r.fieldChoices[k]]||choiceName(r.fieldChoices[k]))).join(" · ")}</small>}
          </td>
          <td><span className="att-comment" title={r.reason||undefined}>{r.reason||"—"}</span></td>
          <td className="att-time">{dateLabel(r.reviewedAt)}</td>
        </tr>)}</tbody>
      </table></div>
      {!shown.length&&<p className="att-empty">{records.length?"没有匹配的评测用例。":<>暂无已评审的内容评测。 <RouteLink to="runs">查看评测任务</RouteLink></>}</p>}
      <div className="att-list-foot"><span aria-live="polite">已选 <strong>{selectedIds.length}</strong> 条评测记录</span>
        <button className="primary" disabled={busy||!selectedIds.length} onClick={()=>onSubmit(selectedIds)}>{busy?"正在提交…":"开始归因"}</button></div>
    </section>
  </div>;
}

export function Attribution({id}){
  const {api,go}=useRuntime();
  const detailId=id&&id!=="new"?id:null;
  const [data,setData]=useState(null),[error,setError]=useState("");
  const [busy,setBusy]=useState(false),[refresh,bump]=useState(0);
  const submitting=useRef(false);
  useEffect(()=>{
    let live=true,timer;
    async function load(){
      try{
        const value=await api(detailId?"attribution/jobs/"+detailId:"attribution/state");
        if(!live)return;
        setData(value);setError("");
        if(detailId?active(value):!id&&value.jobs.some(active))timer=setTimeout(load,2200);
      }catch(e){if(live)setError(e.message)}
    }
    load();
    return ()=>{live=false;clearTimeout(timer)};
  },[api,id,detailId,refresh]);
  async function submit(runIds){
    if(submitting.current)return;
    submitting.current=true;setBusy(true);setError("");
    try{
      const next=detailId?await api("attribution/jobs/"+detailId+"/retry",{}):await api("attribution/jobs",{runIds});
      if(next.id===detailId)bump(x=>x+1);else go("attribution/"+next.id);
    }catch(e){setError(e.message)}finally{setBusy(false);submitting.current=false}
  }
  return <div className="attribution"><style>{css}</style>
    {error&&<p className="error" role="alert">{error} <button onClick={()=>bump(x=>x+1)}>重新读取</button></p>}
    {!data&&!error&&<p>正在读取…</p>}
    {data&&detailId&&<Job job={data} retry={()=>submit()} busy={busy}/>}
    {data&&id==="new"&&<RecordPicker records={data.records} onSubmit={submit} busy={busy}/>}
    {data&&!id&&<JobsList jobs={data.jobs}/>}
  </div>;
}
