import React, { useEffect, useRef, useState } from "react";
import { CaseDetail, LaunchComparison, ModelFields, SkillChoice, PairedRun, ReviewIssues, defaultEvaluationModel } from "./ContentEvaluation.jsx";
import { Modal } from "./Console.jsx";
import { RouteLink, useRuntime } from "./runtime.jsx";

export const typeName = {content:"内容生产评测", template:"模板制作评测"};
const stageNames = {
  running:"执行中", queued:"已排队", starting:"启动会话", analyzing:"拆分图层", rules:"起草替换规则",
  planning:"选择模板", drafting:"备稿中", imaging:"生成封面", finishing:"校验成图",
  no_match:"无匹配模板", review:"待评审", needs_info:"待复核", reviewed:"已评审", failed:"执行失败", interrupted:"执行中断",
};
export const productionStatus = (r) => r.verdict || stageNames[r.stage] || r.stage;

function CaseForm({type, close, onSave}){
  const {api}=useRuntime();
  const [options,setOptions]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [source,setSource]=useState(""),[title,setTitle]=useState(""),[brief,setBrief]=useState("");
  const [template,setTemplate]=useState(""),[pages,setPages]=useState([]);
  const content=type==="content";
  useEffect(()=>{
    let live=true;
    api("production/inputs").then(x=>{if(live)setOptions(x)}).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[api]);
  const sources=(content?options?.customers:options?.materials)||[];
  const current=sources.find(x=>x.id===source);
  async function submit(event){
    event.preventDefault(); if(busy)return;
    setBusy(true);setError("");
    try{
      const payload=content?{customerId:source,templateId:template,brief}:{materialId:source,pages};
      const c=await api("production/cases",{type,title,...payload});
      onSave(c);
    }catch(e){setError(e.message);setBusy(false)}
  }
  return <Modal title={"新建"+typeName[type]+"用例"} close={close}>
    <form onSubmit={submit}>
      <label>用例名称<input maxLength={160} value={title} onChange={e=>setTitle(e.target.value)} placeholder="可沿用档案或素材名称"/></label>
      <label>{content?"客户档案":"参考素材"}<select required value={source} onChange={e=>{setSource(e.target.value);setPages(Array.from({length:sources.find(x=>x.id===e.target.value)?.pages||0},(_,i)=>i));setTemplate("")}}>
        <option value="">请选择</option>{sources.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}
      </select></label>
      {content?<>
        <label>素材模板<select value={template} onChange={e=>setTemplate(e.target.value)}>
          <option value="">由 Jev 按客户档案选择</option>
          {current?.templates.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}
        </select></label>
        <label>创作要求<textarea required maxLength={10000} rows={4} value={brief} onChange={e=>setBrief(e.target.value)}/></label>
      </>:<fieldset className="pe-pages"><legend>制版原图</legend>
        {Array.from({length:current?.pages||0},(_,i)=><label key={i}><input type="checkbox" checked={pages.includes(i)}
          onChange={e=>setPages(prev=>e.target.checked?[...prev,i].sort((a,b)=>a-b):prev.filter(x=>x!==i))}/>第 {i+1} 页</label>)}
      </fieldset>}
      {error&&<p role="alert">{error}</p>}
      <button className="primary" disabled={busy||!source||(content?!brief.trim():!pages.length)}>保存用例</button>
    </form>
  </Modal>
}

function pageNumbers(c){return c.pages?.length?c.pages:[c.page??0]}
function when(value){return value?new Date(value).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false}):"—"}
function TemplateDetail({item,count,open}){
  const {api}=useRuntime(),[detail,setDetail]=useState(null),[error,setError]=useState("");
  useEffect(()=>{
    let live=true;
    api("production/cases/"+item.id).then(v=>{if(live)setDetail(v)}).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[api,item.id]);
  return <section className="pe-case-detail"><RouteLink to="cases/template">‹ 全部模板用例</RouteLink>
    <div className="pe-heading"><div><h2>{item.title}</h2><small>{item.category.join(" / ")} · {when(item.created)}</small></div>
      <div className="pe-actions"><RouteLink to={"runs/by-case/"+item.id}>执行记录（{count}）</RouteLink>
        <button className="primary" onClick={()=>open(item)}>执行评测</button></div></div>
    {detail&&<article className="pe-section"><h3>原始素材</h3><strong>{detail.material.title}</strong>
      <p className="pe-copy">{detail.material.body}</p><p>{detail.material.tags.map(t=>"#"+t).join(" ")}</p>
      <div className="pe-source-pages">{pageNumbers(detail).map(i=><figure key={i}><a target="_blank" rel="noreferrer" href={detail.material.images[i]}>
        <img src={detail.material.images[i]} alt={"原始素材第 "+(i+1)+" 页"}/></a><figcaption>第 {i+1} 页</figcaption></figure>)}</div>
    </article>}{error&&<p role="alert">{error}</p>}</section>;
}
function TemplateLaunch({item,close,onStarted}){
  const {api}=useRuntime();
  const [family,setFamily]=useState(null),[version,setVersion]=useState(""),[model,setModel]=useState(null);
  const [engine,setEngine]=useState("codex"),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const request=useRef(crypto.randomUUID()),submitted=useRef(false);
  useEffect(()=>{
    let live=true;
    api("production/inputs").then(x=>{
      if(!live)return;
      setModel(defaultEvaluationModel(x.modelDefaults.template));setVersion(x.templateSkillFamily.latest);setFamily(x.templateSkillFamily);
    }).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[api]);
  function change(fn,value){request.current=crypto.randomUUID();fn(value);setError("")}
  async function start(){
    if(submitted.current||!family)return;
    submitted.current=true;setBusy(true);setError("");
    try{
      const run=await api("production/runs",{requestId:request.current,caseId:item.id,engine,
        skill:{name:family.name,id:version},modelConfig:model});
      onStarted(run);
    }catch(e){setBusy(false);submitted.current=false;setError(e.message)}
  }
  return <Modal title="执行模板制作评测" close={()=>{if(!busy)close()}}>
    <h3>{item.title}</h3><p>{pageNumbers(item).length} 张原图</p>
    {family&&model?<fieldset className="pe-settings" disabled={busy}><legend>本次执行</legend>
      <SkillChoice family={family} value={version} onChange={v=>change(setVersion,v)}/>
      <label>拆层引擎<select value={engine} onChange={e=>change(setEngine,e.target.value)}>
        <option value="codex">Codex 视觉识别</option><option value="local">本机 OCR</option></select></label>
      <ModelFields prefix="替换规则 · " value={model} onChange={v=>change(setModel,v)}/>
    </fieldset>:!error&&<p>正在读取最新版本…</p>}
    {error&&<p role="alert">{error}</p>}
    <div className="pe-footer"><button disabled={busy} onClick={close}>取消</button><button className="primary" disabled={busy||!family||!model?.model.trim()}
      onClick={start}>{busy?"正在提交":"开始执行"}</button></div>
  </Modal>;
}

export function ProductionCases({cases,runs,id,act}){
  const {go}=useRuntime(),focused=cases.find(c=>c.id===id);
  const type=focused?.type||(id==="template"||id==="content"?id:"");
  const [adding,setAdding]=useState(null),[launch,setLaunch]=useState(null),[query,setQuery]=useState("");
  const count=key=>runs.filter(r=>r.case_id===key).length;
  const needle=query.trim().toLocaleLowerCase();
  const list=cases.filter(c=>(!type||c.type===type)&&[c.title,c.source,c.brief,c.category.join(" / ")].some(x=>x?.toLocaleLowerCase().includes(needle)));
  function onStarted(run){setLaunch(null);go("runs/"+run.id);act(async()=>{})}
  return <div className="pe-workspace">
    {focused?(focused.type==="content"?<CaseDetail summary={focused} runCount={count(focused.id)} onLaunch={setLaunch}/>:
      <TemplateDetail key={focused.id} item={focused} count={count(focused.id)} open={setLaunch}/>):<section className="panel pe-table-panel">
      <div className="pe-heading"><h2>评测用例 <small>{list.length}</small></h2><div className="pe-actions">
        {!type?<><button onClick={()=>setAdding("template")}>新建模板用例</button><button className="primary" onClick={()=>setAdding("content")}>新建内容用例</button></>:
          <button className="primary" onClick={()=>setAdding(type)}>新建用例</button>}</div></div>
      <div className="toolbar"><input aria-label="搜索评测用例" placeholder="搜索用例、档案、素材或要求" value={query} onChange={e=>setQuery(e.target.value)}/>
        <select value={type} aria-label="用例类型" onChange={e=>go(e.target.value?"cases/"+e.target.value:"cases")}>
          <option value="">全部类型</option>{Object.entries(typeName).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></div>
      <div className="pe-table-wrap"><table className="pe-list-table"><thead><tr>
        {["用例名称","评测类型","原始输入","执行记录","创建时间","操作"].map(h=><th key={h} scope="col">{h}</th>)}</tr></thead><tbody>
        {list.map(c=><tr key={c.id}><td><RouteLink className="pe-title-link" to={"cases/"+c.id}>{c.title}</RouteLink>
            <small className="pe-table-sub">{c.category.join(" / ")}</small></td><td>{typeName[c.type]}</td>
          <td><span className="pe-table-snippet" title={c.source}>{c.source}</span>
            <small className="pe-table-sub pe-table-snippet" title={c.brief||undefined}>{c.type==="content"?c.brief:pageNumbers(c).length+" 张原图"}</small></td>
          <td><RouteLink to={"runs/by-case/"+c.id}>{count(c.id)} 次</RouteLink></td><td><time dateTime={c.created}>{when(c.created)}</time></td>
          <td><button className="link" onClick={()=>setLaunch(c)}>执行评测</button></td></tr>)}
        {!list.length&&<tr><td colSpan={6}>没有符合条件的用例。</td></tr>}
      </tbody></table></div>
    </section>}
    {adding&&<CaseForm type={adding} close={()=>setAdding(null)} onSave={c=>{setAdding(null);act(async()=>go("cases/"+c.id))}}/>}
    {launch&&(launch.type==="content"?<LaunchComparison item={launch} close={()=>setLaunch(null)} onStarted={onStarted}/>:
      <TemplateLaunch item={launch} close={()=>setLaunch(null)} onStarted={onStarted}/>)}
  </div>;
}

export function ProductionRun({id,act}){
  const {api}=useRuntime();
  const [r,setRun]=useState(null),[error,setError]=useState(""),[note,setNote]=useState(""),[busy,setBusy]=useState(false);
  const [revision,setRevision]=useState(0);
  const [previewPage,setPreviewPage]=useState(0);
  useEffect(()=>{
    let alive=true,timer;
    async function load(){
      try{
        const next=await api("production/runs/"+id);
        if(!alive)return;
        setRun(next);setError("");
        if(!["review","needs_info","reviewed","failed","interrupted","no_match"].includes(next.stage))timer=setTimeout(load,2500);
      }catch(e){if(alive){setError(e.message);timer=setTimeout(load,4500)}}
    }
    load();return ()=>{alive=false;clearTimeout(timer)};
  },[id,api,revision]);
  async function review(verdict){
    if(busy)return;
    setBusy(true);
    await act(async()=>setRun(await api("production/runs/"+id+"/review",typeof verdict==="string"?{verdict,note}:verdict)));
    setBusy(false);
  }
  async function retry(label){
    setBusy(true);
    await act(async()=>{await api("production/runs/"+id+"/retry",typeof label==="string"?{label}:{});setRun(x=>({...x,stage:"queued",error:null}));setRevision(v=>v+1)});
    setBusy(false);
  }
  if(!r)return <p>{error||"正在读取执行记录…"}</p>;
  if(r.mode==="paired")return <PairedRun run={r} error={error} busy={busy} onReview={review} onRetry={retry}/>;
  const pages=r.product?.pages||[];
  const page=pages[previewPage]||r.product;
  const spec=page?.renderSpec;
  const skills=r.skills?.length?r.skills:r.ruleReceipt?.ruleSkill?[r.ruleReceipt.ruleSkill]:[];
  return <section className="panel native-eval"><RouteLink to={"cases/"+r.case_id}>‹ 返回用例</RouteLink>
    <div className="line"><h2>{r.title}</h2><em>{productionStatus(r)}</em></div>
    <p>{typeName[r.type]} · {r.configLabel&&r.configLabel+" · "}{r.case.source} · {r.case.category.join(" / ")}</p>
    {r.case.brief&&<p className="native-brief">{r.case.brief}</p>}
    <p>{r.progress}{r.type==="template"&&" · "+(r.engine==="codex"?"Codex 视觉识别":"本机 OCR")}{r.category?.length?" · "+r.category.join(" / "):""}{r.templateName?" · "+r.templateName:""}</p>
    {r.sessionId&&<a href={"#studio/"+r.sessionId+"/"+r.drawId}>打开本次创作会话</a>}
    {skills.length>0&&<div className="native-skills">{skills.map(s=><code key={s.name}>{s.name} · {(s.sha256||s.version||"").slice(0,8)}</code>)}</div>}
    {(error||r.error)&&<p role="alert">{error||r.error}</p>}
    {["failed","interrupted"].includes(r.stage)&&<button onClick={retry} disabled={busy}>继续执行</button>}
    {pages.length>1&&<label>模板页<select value={previewPage} onChange={e=>setPreviewPage(Number(e.target.value))}>
      {pages.map((p,i)=><option key={p.sourcePage} value={i}>第 {i+1} 页 · 原素材第 {p.sourcePage+1} 张</option>)}</select></label>}
    {(r.note||spec)&&<div className="native-product">
      {(r.image||spec?.source)&&<img src={r.image||spec.source} alt={spec?"拆层后封面":"本次生成封面"}/>}
      <div><h3>{(r.note||spec.note).title}</h3><p>{(r.note||spec.note).body}</p><small>{(r.note||spec.note).tags.map(t=>"#"+t).join(" ")}</small></div>
    </div>}
    {spec&&<><details><summary>图层（{spec.layers.length}）</summary><ul>{spec.layers.map(l=><li key={l.id}>{l.id} · {l.text} · ({l.x}, {l.y}) · {l.width} × {l.height}</li>)}</ul></details>
      {spec.layerQuality&&<details><summary>空字底图 · {spec.layerQuality.issues.length?spec.layerQuality.issues.length+" 项待复核":"检查通过"}</summary>
        <a href={spec.layerQuality.blank} target="_blank" rel="noopener">查看原尺寸底图</a>
        {spec.layerQuality.issues.map(i=><p key={i.field+i.reason}>{i.field} · {i.reason}</p>)}</details>}
      <h3>图片替换要求</h3><p className="native-brief">{page.replacementRules.cover}</p>
      <h3>笔记替换要求</h3><p className="native-brief">{r.product.replacementRules.note}</p></>}
    <ReviewIssues result={r}/>
    {r.checks&&<><h3>产物检查</h3><ul>{Object.entries(r.checks).map(([k,v])=><li key={k}>{v?"通过":"待复核"} · {k}</li>)}</ul></>}
    {r.mismatches?.length>0&&<details open><summary>封面文字待核对（{r.mismatches.length}）</summary>
      {r.mismatches.map(x=><p key={x.id}>{x.id} · 排稿「{x.expected}」 · 识别「{x.actual||"未识别"}」</p>)}</details>}
    {r.sensitive&&<p>禁用词 {r.sensitive.words.length} 个 · {r.sensitive.status}</p>}
    {["review","needs_info"].includes(r.stage)&&<><label>评审意见<textarea rows={2} value={note} onChange={e=>setNote(e.target.value)}/></label>
      <div className="buttons"><button className="primary" disabled={busy} onClick={()=>review("通过")}>通过</button>
      <button disabled={busy||!note.trim()} onClick={()=>review("需改进")}>需改进</button></div></>}
    {r.verdict&&<p>评审结论 · {r.verdict}{r.reviewNote&&" · "+r.reviewNote}</p>}
  </section>
}
