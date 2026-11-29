import React, { useEffect, useRef, useState } from "react";
import { Modal } from "./Console.jsx";
import { RouteLink, useRuntime } from "./runtime.jsx";
import { familyPath, skillTitle } from "./SkillLibrary.jsx";
import { providers, modelName } from "./ProductionConfig.jsx";

const votes = { A: "选 A", B: "选 B", tie: "持平", neither: "均不通过" };
const dimensions = { image: "封面", title: "标题", body: "正文", tags: "标签" };
const groupNames = { control: "对照组", experiment: "实验组" };
const renderer = "tuxu-render-note";
const stageNames = {
  queued: "排队中", starting: "启动会话", planning: "选类目与模板", drafting: "备稿中",
  imaging: "制作封面", finishing: "校验成图", review: "待评审", needs_info: "待复核",
  running: "执行中", failed: "执行失败", no_match: "未匹配到模板", interrupted: "执行中断", reviewed: "已提交评审",
};

function dateLabel(value, timeOnly=false) {
  if (!value) return "";
  const options = timeOnly
    ? { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }
    : { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false };
  return new Date(value).toLocaleString("zh-CN", options);
}

function FieldValue({value}) {
  if (Array.isArray(value)) return value.map(v=>typeof v==="object"?JSON.stringify(v):v).join("、");
  if (value && typeof value==="object") return Object.entries(value).map(([k,v])=><div key={k}>{k}　<FieldValue value={v}/></div>);
  return String(value ?? "");
}

function RawInput({data}) {
  const customer=data.customer;
  const facts=Object.entries(customer?.facts||{}).filter(([,v])=>v!==null && v!=="" && v!==undefined);
  const highlighted=facts.filter(([key])=>["目标受众","核心卖点"].includes(key));
  const assets=Object.entries(customer?.assets||{});
  return <div className="pe-raw">
    <section className="pe-raw-column">
      <h3>客户档案</h3>
      <strong className="pe-customer-name">{customer?.name||data.source}</strong>
      <p className="pe-metadata">{data.category?.join(" / ")}</p>
      {customer?.product && customer.product!==customer.name && <p>{customer.product}</p>}
      {highlighted.length>0&&<dl className="pe-fact-preview">{highlighted.map(([k,v])=><React.Fragment key={k}><dt>{k}</dt><dd><FieldValue value={v}/></dd></React.Fragment>)}</dl>}
      {facts.length>0&&<details className="pe-details"><summary>查看档案字段（{facts.length}）</summary>
        <dl className="pe-fields">{facts.map(([key,v])=><React.Fragment key={key}><dt>{key}</dt><dd><FieldValue value={v}/></dd></React.Fragment>)}</dl>
      </details>}
      {assets.length>0&&<details className="pe-details"><summary>客户素材（{assets.length}）</summary>
        {assets.map(([key,v])=><p key={key}>{key}　{typeof v==="string" && v.startsWith("/api/media/")?<a href={v} target="_blank" rel="noreferrer">查看原图</a>:<FieldValue value={v}/>}</p>)}
      </details>}
    </section>
    <section className="pe-raw-column"><h3>创作要求</h3><p className="pe-copy">{data.brief||"未填写"}</p>
      <dl className="pe-inline-field"><dt>用例预设模板</dt><dd>{data.template||"发起评测时选择"}</dd></dl>
    </section>
  </div>;
}

export function CaseDetail({summary,runCount,onLaunch}) {
  const {api}=useRuntime();
  const [data,setData]=useState(null),[error,setError]=useState("");
  useEffect(()=>{
    let alive=true;
    setData(null);setError("");
    api("production/cases/"+summary.id).then(d=>{if(alive)setData(d)}).catch(e=>{if(alive)setError(e.message)});
    return ()=>{alive=false};
  },[api,summary.id]);
  return <div className="pe-case-detail">
    <RouteLink className="pe-back" to="cases/content">‹ 全部内容用例</RouteLink>
    <div className="pe-heading"><div><h2>{summary.title}</h2><small>录入于 {dateLabel(summary.created)}</small></div>
      <div className="pe-actions"><RouteLink to={"runs/by-case/"+summary.id}>执行记录（{runCount}）</RouteLink>
      <button className="primary" onClick={()=>onLaunch(summary)}>执行评测</button></div></div>
    <section className="pe-section"><header><h2>原始输入</h2></header><RawInput data={data||summary}/></section>
    {error&&<p role="alert">{error}</p>}
  </div>;
}

export function defaultEvaluationModel(config) {
  return {provider:"codex",model:config?.provider==="codex" ? config.model : "default"};
}

export function ModelFields({value,onChange,disabled=false,prefix=""}) {
  return <>
    <label>服务<select aria-label={prefix+"模型服务"} disabled={disabled} value={value.provider}
      onChange={e=>{const provider=e.target.value;onChange({provider,model:provider==="codex"?"default":"qwen-plus"})}}>
      <option value="codex">Codex CLI</option><option value="bailian">百炼</option>
    </select></label>
    <label>模型<input aria-label={prefix+"模型标识"} disabled={disabled} value={value.model} maxLength={120}
      onChange={e=>onChange({...value,model:e.target.value})}/></label>
  </>;
}
export function SkillChoice({family,value,onChange,prefix="",disabled=false}) {
  return <label><span>{family.title} Skill</span><select disabled={disabled} aria-label={prefix+family.title}
    value={value} onChange={e=>onChange(e.target.value)}>
    {family.versions.map(v=><option key={v.id} value={v.id}>{v.label}{v.id===family.latest?" · 最新":""}</option>)}
  </select></label>;
}
export function LaunchComparison({item,close,onStarted}) {
  const {api}=useRuntime();
  const [families,setFamilies]=useState(null),[groups,setGroups]=useState(null);
  const [mode,setMode]=useState("manual"),[templates,setTemplates]=useState(null),[templateId,setTemplateId]=useState("");
  const [renderVersions,setRenderVersions]=useState({});
  const [error,setError]=useState(""),[busy,setBusy]=useState(false);
  const request=useRef(crypto.randomUUID()),submitted=useRef(false);
  useEffect(()=>{
    let alive=true;
    const choices=api("production/cases/"+item.id+"/templates").catch(e=>{
      if(e.status===404 && e.message==="评测接口不存在")return null;
      throw e;
    });
    Promise.all([api("production/inputs"),choices]).then(([inputs,options])=>{
      if(!alive)return;
      const fs=inputs.skillFamilies;
      const make=()=>({skills:Object.fromEntries(fs.map(f=>[f.name,f.latest])),modelConfig:defaultEvaluationModel(inputs.modelDefaults.content)});
      const family=fs.find(f=>f.name===renderer);
      if(family){
        const previous=family.versions.find(v=>v.id!==family.latest&&v.id!=="builtin");
        setRenderVersions({control:previous?.id||family.latest,experiment:family.latest});
      }
      setTemplates(options?.templates??null);setTemplateId(options?.defaultTemplateId||"");
      setGroups({control:make(),experiment:make()});setFamilies(fs);
    }).catch(e=>{if(alive)setError(e.message)});
    return ()=>{alive=false};
  },[api,item.id]);
  const fixed=templates!==null && mode==="manual";
  const selected=templates?.find(t=>t.id===templateId);
  function resetRequest(){request.current=crypto.randomUUID();setError("")}
  function change(role,patch){
    setGroups(prev=>({...prev,[role]:{...prev[role],...patch}}));
    resetRequest();
  }
  async function start(){
    if(submitted.current||!groups||(fixed&&!selected))return;
    submitted.current=true;setBusy(true);setError("");
    try{
      const arms=fixed ? Object.fromEntries(Object.keys(groups).map(role=>[role,{
        skills:{[renderer]:renderVersions[role]},modelConfig:groups.control.modelConfig,
      }])) : groups;
      const templateSelection=fixed ? {mode,templateId,revision:selected.revision} : {mode};
      const run=await api("production/runs",{caseId:item.id,requestId:request.current,arms,...(templates!==null&&{templateSelection})});
      onStarted(run);
    }catch(e){setError(e.message);submitted.current=false;setBusy(false)}
  }
  return <Modal title="执行内容生产评测" className="pe-wide-modal" close={()=>{if(!submitted.current)close()}}>
    <div className="pe-launch"><h3>{item.title}</h3>
      {groups?<>{templates!==null?<fieldset className="pe-settings pe-template-mode" disabled={busy}><legend>本次评测范围</legend>
        <label><span>模板选择方式</span><select value={mode} onChange={e=>{setMode(e.target.value);resetRequest()}}>
          <option value="manual">人工固定模板 · 只评内容生成</option>
          <option value="auto">Jev 自动选模 · 评完整流程</option></select></label>
        {fixed?<><label><span>两组共用模板</span><select value={templateId} onChange={e=>{setTemplateId(e.target.value);resetRequest()}}>
          <option value="">请选择模板</option>
          {templates.map(t=><option key={t.id} value={t.id}>{t.name}{t.revision!=null?" · V"+t.revision:""}{t.category?.length?" · "+t.category.join(" / "):""}</option>)}
        </select></label>
        {selected?.cover&&<a className="pe-chosen-template" href={selected.cover} target="_blank" rel="noreferrer">
          <img src={selected.cover} alt="所选模板封面"/><span>查看封面原图 · 模板共 {selected.pages} 页</span></a>}
        {!templates.length&&<p role="status">这个客户的类目下暂无可用模板。</p>}
        <ModelFields prefix="两组共用 · " value={groups.control.modelConfig} onChange={modelConfig=>change("control",{modelConfig})}/>
        <p className="pe-launch-summary">两组共用模板、创作要求和模型，各用下面选定的 Skill 生成图文。</p></>:
        <p className="pe-launch-summary">两组各自选类目、选模板，再生成图文。</p>}
      </fieldset>:<p className="pe-launch-summary">本次沿用用例的模板设置 · {item.template||"Jev 自动选模"}。主服务更新后可在此选择两组共用的模板。</p>}
      <div className="pe-settings-grid">{Object.entries(groupNames).map(([role,title])=>
        <fieldset className="pe-settings" key={role} disabled={busy}><legend>{title}</legend>
          {families.filter(f=>!fixed||f.name===renderer).map(f=><SkillChoice key={f.name} family={f} prefix={title+" · "}
             value={fixed?renderVersions[role]:groups[role].skills[f.name]} onChange={id=>{
               if(fixed){setRenderVersions(prev=>({...prev,[role]:id}));resetRequest()}
               else change(role,{skills:{...groups[role].skills,[f.name]:id}});
             }}/>)}
          {!fixed&&<ModelFields prefix={title+" · "} value={groups[role].modelConfig} onChange={modelConfig=>change(role,{modelConfig})}/>}
        </fieldset>)}</div>
        {fixed&&renderVersions.control===renderVersions.experiment&&<p className="pe-launch-summary">两组当前使用同一版生成 Skill。</p>}
      </>:!error&&<p>正在读取版本和可用模板…</p>}
      {error&&<p className="pe-error" role="alert">{error}</p>}
      <div className="pe-footer"><button disabled={busy} onClick={close}>取消</button>
        <button className="primary" onClick={start} disabled={busy||!groups||(fixed?(!selected||!groups.control.modelConfig.model.trim()):Object.values(groups).some(g=>!g.modelConfig.model.trim()))}>
          {busy?"正在提交":"开始 A/B 评测"}</button></div>
    </div>
  </Modal>;
}

function Events({arm}){
  const events=(arm.events||[]).filter((event,index,all)=>
    event.stage!=="no_match"||all[index-1]?.stage!=="no_match"||event.label!==all[index-1]?.label);
  const recent=events.slice(-3),past=events.slice(0,-3);
  const lines=(list)=><ol className="pe-events">{list.map((e,i)=><li key={(e.time||"")+i}>
    <time dateTime={e.time}>{dateLabel(e.time,true)}</time><span>{e.label}</span>
  </li>)}</ol>;
  return <div className="pe-progress"><h4>执行过程</h4>
    {past.length>0&&<details className="pe-earlier"><summary>查看较早的 {past.length} 条记录</summary>{lines(past)}</details>}
    {events.length>0?lines(recent):<p>{arm.progress||stageNames[arm.stage]||"等待执行"}</p>}
  </div>;
}

function IssueList({title,issues}){
  if(!issues?.length)return null;
  function fieldName(key){
    if(/^tag-\d+$/.test(key))return "标签 "+(Number(key.slice(4))+1);
    return dimensions[key]||key;
  }
  return <section className="pe-review-issues"><h4>{title} · {issues.length} 项</h4>
    <ul>{issues.map(({field,reason,preview},i)=><li key={field+i}><b>{fieldName(field)}</b> · {reason} {preview&&<a href={preview} target="_blank" rel="noopener">查看局部</a>}</li>)}</ul>
  </section>;
}
export function ReviewIssues({result}){
  const repair=result.sensitiveRepair;
  return <><IssueList title="文稿待复核" issues={result.reviewIssues}/>
    <IssueList title="图层排版待复核" issues={result.layoutIssues}/>
    {repair?.layers?.length>0&&<p>成图文字重排 · {repair.layers.join("、")} · 复查{repair.status}</p>}
  </>;
}

function ComparisonArm({arm,onRetry,busy,fixedTemplate}) {
  const templateSelected=Boolean(arm.templateName||arm.templateImage);
  const [previewShown,setPreviewShown]=useState(templateSelected);
  useEffect(()=>{
    if(!templateSelected){setPreviewShown(false);return}
    const timer=setTimeout(()=>setPreviewShown(true),800);
    return ()=>clearTimeout(timer);
  },[templateSelected]);
  const productionStarted=Boolean(arm.image||arm.note)||(previewShown&&templateSelected&&!["starting","queued","planning"].includes(arm.stage));
  const role=groupNames[arm.role];
  const images=arm.images?.length?arm.images:(arm.image?[arm.image]:[]);
  const [page,setPage]=useState(0);
  const displayed=Math.min(page,Math.max(0,images.length-1));
  const rev=arm.copyRevision;
  const repairing=arm.stage==="drafting"&&rev?.status==="repairing";
  const repaired=rev?.status==="checked"&&!arm.reviewIssues?.length&&
    ((!arm.draftPreview&&arm.note)||(rev.passed?.length>0&&!rev.pending?.length));
  return <article className="pe-arm" aria-label={"候选 "+arm.label}>
    <header><h3><span>{arm.label}</span>{role||"候选 "+arm.label}</h3><small>
      {repairing?"文稿修订中 · 第 "+rev.round+" 轮":fixedTemplate&&arm.stage==="planning"?"读取固定模板":stageNames[arm.stage]||arm.stage}{repaired&&" · 文稿已修订"}
    </small></header>
    <Events arm={arm}/>
    {arm.stage==="no_match"&&<div className="pe-template"><div><small>选用的素材模板</small><p>{arm.progress}</p>
      {arm.selectionOutcome?.category&&<small>{arm.selectionOutcome.category.join(" / ")} · 已比较 {arm.selectionOutcome.candidateCount} 个模板</small>}
    </div></div>}
    {arm.error&&<p role="alert" className="pe-error">{arm.error}</p>}
    {["failed","interrupted"].includes(arm.stage)&&<button onClick={()=>onRetry(arm.label)} disabled={busy}>继续候选 {arm.label}</button>}
    {templateSelected&&<div className="pe-template">{arm.templateImage&&<img src={arm.templateImage} alt="所选模板封面"/>}
      <div><small>选用的素材模板</small><p>{arm.templateName}</p></div></div>}
    {productionStarted&&<div className="pe-arm-product">
      {images.length>0?<><a className="pe-cover-link" href={images[displayed]} target="_blank" rel="noreferrer"><img src={images[displayed]} alt={"候选 "+arm.label+" 第 "+(displayed+1)+" 页"}/></a>
          {images.length>1&&<nav className="pe-image-pages" aria-label={"候选 "+arm.label+" 的图文页"}>{images.map((_,i)=>
            <button type="button" key={i} aria-pressed={displayed===i} onClick={()=>setPage(i)}>第 {i+1} 页</button>)}</nav>}</>
        :<div className="pe-cover-pending">{arm.stage==="imaging"?"正在生成封面":"等待生成封面"}</div>}
      {arm.note&&<div className="pe-note">{arm.draftPreview&&<small>草稿</small>}<h4>{arm.note.title}</h4><p>{arm.note.body}</p><div className="pe-tags">{arm.note.tags?.map((t,i)=><span key={i}>#{String(t).replace(/^#+/,"")}</span>)}</div></div>}
    </div>}
    <ReviewIssues result={arm}/>
    {arm.checks&&Object.keys(arm.checks).length>0&&<details className="pe-details"><summary>查看产物检查</summary>
      <ul>{Object.entries(arm.checks).map(([k,v])=><li key={k}>{v?"通过":"待复核"} · {k}</li>)}</ul>
      {arm.mismatches?.map(x=><p key={x.id}>{x.id} · 排稿「{x.expected}」 · 识别「{x.actual||"未识别"}」</p>)}
      {arm.sensitive?.hits?.map((hit,i)=><p key={i}>{hit.field} · 命中「{hit.word}」</p>)}
    </details>}
  </article>
}

function RevealedGroups({arms}) {
  const {api}=useRuntime();
  const [catalog,setCatalog]=useState(null);
  const needsCatalog=arms.some(arm=>arm.skills?.some(s=>s.version&&s.version!=="builtin"));
  useEffect(()=>{
    if(!needsCatalog)return;
    let active=true;
    api("production/inputs").then(result=>{if(active)setCatalog(result.skillFamilies||[])})
      .catch(()=>{if(active)setCatalog([])});
    return ()=>{active=false};
  },[api,needsCatalog]);
  const names=[...new Set(arms.flatMap(arm=>(arm.skills||[]).map(skill=>skill.name)))];
  function versionCell(skill) {
    if(!skill)return "无执行记录";
    if(!skill.version||skill.version==="builtin")return "项目内置版本";
    if(!catalog)return "读取版本中…";
    const version=catalog.find(f=>f.name===skill.name)?.versions.find(v=>v.id===skill.version);
    if(!version)return <span title={skill.version}>归档编号 {skill.version.replace(/^skill-/,"").slice(0,8)}</span>;
    return <RouteLink to={familyPath(skill.name)+"/"+encodeURIComponent(version.id)}
      aria-label={skillTitle(skill.name)+" V"+version.number+" 版本详情"}>V{version.number}</RouteLink>;
  }
  return <section className="pe-section pe-reveal"><header><h2>分组揭晓</h2></header>
    <table aria-label="A、B 两组实际执行配置"><thead><tr><th scope="col">执行配置</th>
      {arms.map(arm=><th scope="col" key={arm.label}>{arm.label} 稿 · {groupNames[arm.role]||"分组未记录"}</th>)}
    </tr></thead><tbody>
      <tr><th scope="row">生成模型</th>{arms.map(({label,modelConfig})=><td key={label}>
        {[providers[modelConfig?.provider]||modelConfig?.provider,modelName(modelConfig?.model)].filter(Boolean).join(" · ")||"未记录"}
      </td>)}</tr>
      {names.map(name=><tr key={name}><th scope="row">{skillTitle(name)}</th>
        {arms.map(arm=><td key={arm.label}>{versionCell(arm.skills?.find(s=>s.name===name))}</td>)}
      </tr>)}
      {arms.some(arm=>arm.sessionId&&arm.drawId)&&<tr><th scope="row">创作会话</th>{arms.map(arm=><td key={arm.label}>
        {arm.sessionId&&arm.drawId?<a href={"#studio/"+arm.sessionId+"/"+arm.drawId}>查看 {arm.label} 稿会话</a>:"未记录"}
      </td>)}</tr>}
    </tbody></table>
  </section>;
}

function VoteReview({run,onReview,busy}) {
  const [choice,setChoice]=useState(""),[note,setNote]=useState(""),[fields,setFields]=useState({});
  if(run.stage==="reviewed")return <section className="pe-section pe-verdict"><header><h2>评审结果</h2><b>整体 · {votes[run.choice]||run.verdict}</b></header>
    {run.arms.every(arm=>arm.stage!=="no_match")&&<dl className="pe-dimensions pe-field-results">
      {Object.entries(dimensions).map(([key,label])=><div key={key}><dt>{label}</dt><dd>{votes[run.fieldChoices?.[key]]||"未评价"}</dd></div>)}
    </dl>}
    {run.reviewNote&&<p className="pe-copy">{run.reviewNote}</p>}
  </section>;
  if(run.stage!=="review")return null;
  const missing=run.arms.filter(arm=>arm.stage==="no_match").map(arm=>arm.label);
  const available=Object.entries(votes).filter(([v])=>!missing.length||(v!=="tie"&&!missing.includes(v)));
  function setField(key,value) {setFields(prev=>{const next={...prev};if(value)next[key]=value;else delete next[key];return next})}
  return <section className="pe-section pe-vote"><header><h2>人工盲评</h2></header>
    <form onSubmit={e=>{e.preventDefault();if(!busy&&choice&&(choice!=="neither"||note.trim()))onReview({choice,note:note.trim(),fieldChoices:fields})}}>
      <fieldset className="pe-vote-options"><legend>整体选择</legend>{available.map(([k,label])=>
        <label key={k}><input type="radio" name="pe-choice" value={k} checked={choice===k} onChange={()=>setChoice(k)} required/>{label}</label>)}</fieldset>
      {missing.length===0&&<fieldset className="pe-field-votes"><legend>分别评价封面、标题、正文和标签</legend><div className="pe-dimensions">
        {Object.entries(dimensions).map(([k,label])=><label key={k}>{label}<select aria-label={label} value={fields[k]||""} onChange={e=>setField(k,e.target.value)}>
          <option value="">暂不评价</option>{Object.entries(votes).map(([v,l])=><option key={v} value={v}>{l}</option>)}
        </select></label>)}
      </div></fieldset>}
      <label className="pe-reason">评审意见 / 不通过原因<textarea rows={3} maxLength={4000} required={choice==="neither"} value={note}
        onChange={e=>setNote(e.target.value)} placeholder={choice==="neither"?"请写明两份产物未通过的具体原因":"可记录具体问题或选择依据"}/></label>
      <div className="pe-footer"><button className="primary" disabled={busy||!choice||(choice==="neither"&&!note.trim())}>提交评审并揭晓分组</button></div>
    </form>
  </section>
}

export function PairedRun({run,error,busy,onReview,onRetry}) {
  return <div className="pe-workspace pe-paired">
    <RouteLink className="pe-back" to={"cases/"+run.case_id}>‹ 查看用例</RouteLink>
    <div className="pe-heading"><div><h2>{run.title}</h2><small>内容生产评测 · {dateLabel(run.created)}</small></div>
      <span className="pe-run-status">{stageNames[run.stage]||run.stage}</span></div>
    {error&&<p role="alert" className="pe-error">{error}</p>}
    {run.stage==="reviewed"&&<><VoteReview run={run}/><RevealedGroups arms={run.arms}/></>}
    {run.templateSelection&&<p className="pe-run-scope">{run.templateSelection.mode==="manual"
      ? "两组共用模板 · "+run.templateSelection.name+(run.templateSelection.revision!=null?" · V"+run.templateSelection.revision:"")
      : "本次评测包含 Jev 自动选模"}</p>}
    {run.case&&<details className="pe-section pe-run-input"><summary>原始输入 · {run.case.source}</summary><RawInput data={run.case}/></details>}
    <div className="pe-pair">{run.arms.map(arm=><ComparisonArm key={arm.label} arm={arm} busy={busy} onRetry={onRetry}
      fixedTemplate={run.templateSelection?.mode==="manual"}/>)}</div>
    {run.stage==="review"&&<VoteReview run={run} busy={busy} onReview={onReview}/>}
  </div>;
}
