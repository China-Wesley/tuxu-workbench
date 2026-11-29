
"use strict";
const $ = (sel, at=document) => at.querySelector(sel);
const $$ = (sel, at=document) => [...at.querySelectorAll(sel)];
const esc = (s="") => String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const img = (src,alt="",cls="") => `<img src="${esc(src)}" alt="${esc(alt)}" class="${cls}">`;
const btn = (action,label,cls="",data="") => `<button type="button" class="${cls}" data-action="${action}" ${data}>${esc(label)}</button>`;
const idAttr = id => `data-id="${esc(id)}"`;
const op = (value,title,current) => `<option value="${esc(value)}" ${value===current?"selected":""}>${esc(title)}</option>`;
const field = (id,label,value="",type="text") => `<label>${esc(label)}<input id="${id}" type="${type}" value="${esc(value)}"></label>`;
const area = (id,label,value="",rows=4) => `<label>${esc(label)}<textarea id="${id}" rows="${rows}">${esc(value)}</textarea></label>`;
const val = id => $("#"+id)?.value.trim()||"";
const pageHead = (title,actions="",sub="") => `<div class="page-head"><div><h1>${esc(title)}</h1>${sub?`<p class="muted">${esc(sub)}</p>`:""}</div><div class="tools">${actions}</div></div>`;
const empty = (title,detail,action="") => `<div class="empty"><div class="empty-symbol">▧</div><h3>${esc(title)}</h3><p class="muted">${esc(detail)}</p>${action}</div>`;
const asTags = s => s.split(/[\s，,、#]+/).filter(Boolean);
const fmtTags = tags => (tags||[]).map(v=>String(v).trim().replace(/^#+/,"")).filter(Boolean).map(v=>"#"+v).join(" ");
const statusNames = {queued:"排队中",planning:"选择模板",drafting:"备稿中",imaging:"制作封面",finishing:"校验与回写",review:"待校对",no_match:"未匹配到模板",needs_info:"待补资料",failed:"失败",interrupted:"已中断",pending:"等待回写",syncing:"回写中",done:"已回写"};
const sections=[["素材生产",[["materials","素材库"],["templates","模板库"]]],["内容生产",[["customers","客户档案"],["studio","新内容生产"]]]];
let keyStorageOrigin="",savedKeys={},S={},eng={},editor=null,templatePath=null,studio={sid:"",cid:"",did:"",tid:"",brief:"",mix:{}},epoch=0,busy=false,timer;
function flash(msg){const el=$("#toast");el.textContent=msg;el.classList.add("show");clearTimeout(timer);timer=setTimeout(()=>el.classList.remove("show"),5200)}
function modal(title,content){$("#modalBody").innerHTML=`<div class="dialog-head"><h2 id="dialogTitle">${esc(title)}</h2>${btn("close","关闭","small")}</div>${content}`;if(!$("#modal").open)$("#modal").showModal()}
function close(){if($("#modal").open)$("#modal").close()}
async function api(route,p){const res=await fetch((route.startsWith("/")||route.startsWith("http://127.0.0.1:8745/api/"))?route:"/api/workspace/"+route,p===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(p)});const data=await res.json();if(!res.ok){
  if(route==="/api/production/draws"&&res.status===404&&data.error==="接口不存在")throw Error("新版制卡服务正在等待切换，请在「本地工作区」保存百炼和 Jev 的密钥。");
  throw Error(data.error||"服务请求失败")
 }return data}
async function refresh(){const n=++epoch;const data=await api("state");if(n===epoch)S=data}
function route(){const parts=(location.hash.slice(1)||"materials").split("/");if(parts[0]==="records")return ["studio"];return parts[0]==="catalog"||(parts[0]==="intake"&&!parts[1])?["materials"]:parts}
function go(hash){if(location.hash==="#"+hash)render();else location.hash=hash}
function by(kind,id){const item=S[kind]?.find(v=>v.id===id);if(!item)throw Error("此记录不存在，请回到列表刷新");return item}
function cats(item={}){
 const all=[...(S.customers||[]),...(S.materials||[]),...(S.templates||[])];
 return `<div class="fieldpair"><label>一级类目<input id="category" list="cats" value="${esc(item.category)}" placeholder="例如：数学" required></label><label>二级类目<input id="sub" list="subs" value="${esc(item.sub)}" placeholder="例如：数学综合课程" required></label></div><datalist id="cats">${[...new Set(["数学","语文","英语","综合教育",...all.map(a=>a.category)])].map(v=>op(v,v)).join("")}</datalist><datalist id="subs">${[...new Set(["数学综合课程","语文综合课程","英语综合课程",...all.map(a=>a.sub)])].map(v=>op(v,v)).join("")}</datalist>`}
const systemPages = [["connections","模型连接"],["skills","Skills 与规则"]];
const workbenchAreas = [["evaluate/cases","评测"],["knowledge","知识库"],["system/skills","系统配置"]];
const menuGroups = [...sections, ["评测与管理", workbenchAreas]];
const menuIcons = {
 materials:"M3 7.5h6l1.7 2H21v9.2a1.3 1.3 0 0 1-1.3 1.3H4.3A1.3 1.3 0 0 1 3 18.7z M4.5 7V4.5h7l1.6 2H20v3",
 templates:"M3.5 4.5h17v15h-17z M3.5 10h17 M10 10v9.5",
 customers:"M4 4h16v16H4z M2.5 8h3 M2.5 12h3 M2.5 16h3 M14.5 9a2 2 0 1 1-4 0 2 2 0 0 1 4 0z M8.5 16c.6-3.4 7.4-3.4 8 0",
 studio:"M13 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7 M10 14l1-4 7-7 3 3-7 7z",
 evaluate:"M5 5h14v16H5z M9 5V3h6v2 M8 10l1.5 1.5 3-3 M8 16h8",
 knowledge:"M12 6c-3-2-6-2-9-1v14c3-1 6-1 9 1 3-2 6-2 9-1V5c-3-1-6-1-9 1z M12 6v14",
 system:"M3 7h4m4 0h10 M3 17h10m4 0h4 M11 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0z M17 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z"
};
const narrowMenu=matchMedia("(max-width: 790px)");
const drawer=$("#navDrawer"),toggleNav=$("#toggleNav");
let compactNav=false;
try{compactNav=localStorage.getItem("tuxu.compactMenu")==="1"}catch{}
function syncMenu(){
 const narrow=narrowMenu.matches;
 if(narrow && $("#sidebar").parentElement!==drawer)drawer.append($("#sidebar"));
 if(!narrow && drawer.contains($("#sidebar"))){
   if(drawer.open)drawer.close();
   document.body.insertBefore($("#sidebar"),$("#workspace"));
 }
 document.body.classList.toggle("compact-menu",!narrow && compactNav);
 const expanded=narrow?drawer.open:!compactNav;
 toggleNav.setAttribute("aria-expanded",String(expanded));
 toggleNav.title=expanded?"收起主菜单":"打开主菜单";
 toggleNav.setAttribute("aria-label",toggleNav.title);
}
toggleNav.addEventListener("click",()=>{
 if(narrowMenu.matches)drawer.showModal();
 else {
   compactNav=!compactNav;
   try{localStorage.setItem("tuxu.compactMenu",compactNav?"1":"0")}catch{}
 }
 syncMenu();
});
drawer.addEventListener("close",syncMenu);
drawer.addEventListener("click",ev=>{
 if(ev.target===drawer || ev.target.closest("a,button"))drawer.close();
});
narrowMenu.addEventListener("change",syncMenu);
syncMenu();
function renderMenu(active){
 const nav=$("#nav");
 if(!nav.childElementCount)nav.innerHTML=menuGroups.map(([group,items])=>
   '<div class="nav-group">'+esc(group)+'</div>'+items.map(([path,title])=>{
     const key=path.split("/")[0];
     return `<a class="nav-link" href="#${path}" data-menu="${key}" title="${title}" aria-label="${title}"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="${menuIcons[key]}"></path></svg><span>${title}</span></a>`;
   }).join("")).join("");
 for(const link of nav.querySelectorAll("a")){
   const selected=link.dataset.menu===active;
   link.classList.toggle("active",selected);
   if(selected)link.setAttribute("aria-current","page");else link.removeAttribute("aria-current");
 }
}
const systemRoutes = new Set([...systemPages.map(([key])=>key),"template-config","content-config","judges"]);
let evaluationLoad, evaluationView, evaluationRender=0;
function workspaceRoute(path){
 const [page,...rest]=path.split("/");
 if(page==="knowledge")return ["knowledge",...rest].join("/");
 if(systemRoutes.has(page))return "system/"+path;
 return "evaluate/"+path;
}
function systemNav(active){
 return pageHead("系统配置")+'<nav class="system-tabs" aria-label="系统配置页签">'+systemPages.map(([key,label])=>
   `<a href="#system/${key}" ${key===active?'aria-current="page"':''}>${label}</a>`).join("")+"</nav>";
}
async function evaluationConnection(){
 if(!evaluationLoad)evaluationLoad=(async()=>{
  let base="/api/evaluation", moduleURL="/evaluation-module.js";
  const probe=await fetch(base+"/workbench");
  if(!probe.ok){
   if(probe.status!==404||!["127.0.0.1","localhost"].includes(location.hostname)||location.port!=="8743")throw Error("工作台评测服务尚未就绪");
   const companion="http://127.0.0.1:8745";
   base=companion+"/api";moduleURL=companion+"/evaluation-module.js";
   const check=await fetch(base+"/workbench");
   if(!check.ok||(await check.json()).origin!=="http://127.0.0.1:8743")throw Error("无法连接当前工作台的评测服务");
  }
  return {base,module:await import(moduleURL)};
 })().catch(err=>{evaluationLoad=null;throw err});
 return evaluationLoad;
}
async function evaluationApi(path,payload){
 const {base}=await evaluationConnection();
 return api(base+"/"+path,payload);
}
async function renderEvaluation(path){
 const token=++evaluationRender;
 if(!$("#evaluationSlot"))$("#view").innerHTML='<div id="systemTabs"></div><div id="evaluationSlot"></div>';
 const config=systemRoutes.has(path.split("/")[0]);
 $("#systemTabs").innerHTML=config?systemNav("skills"):"";
 try{
   const {base,module}=await evaluationConnection();
   if(token!==evaluationRender||!$("#evaluationSlot"))return;
   if(evaluationView)evaluationView.navigate(path);
   else evaluationView=module.mountEvaluation($("#evaluationSlot"),{initialRoute:path,apiBase:base,hostSystemTabs:true,
     routeHref:r=>"#"+workspaceRoute(r),onNavigate:(r,{replace=false}={})=>{
       const hash="#"+workspaceRoute(r);
       if(location.hash===hash)return;
       if(replace)history.replaceState(history.state,"",hash);
       else location.hash=hash;
     }});
 }catch(err){if(token===evaluationRender)$("#evaluationSlot").textContent=err.message}
}
function render(){
 const [tab,id]=route();
 if(tab!=="studio")leaveSessionTrace();
 const area=({settings:"system",system:"system",evaluate:"evaluate",knowledge:"knowledge"})[tab];
 const active=({collect:"materials",import:"materials",intake:"materials",template:"templates",customer:"customers",record:"studio",records:"studio"})[tab]||tab;
 renderMenu(area||active);
 const parent=sections.flatMap(x=>x[1]).find(([key])=>key===active);
 const child=({intake:"制作模板",template:"模板详情",collect:"链接入库",import:"文件导入",customer:"档案详情",record:"组合稿"})[tab];
 $("#crumb").innerHTML=parent&&child?`<a href="#${parent[0]}">${parent[1]}</a><b aria-hidden="true">/</b>${child}`:esc(parent?.[1]||"素材库");
 const parts=route();
 const connections=tab==="settings"||(tab==="system"&&id==="connections");
 if(area){
   const title=workbenchAreas.find(([key])=>key.split("/")[0]===area)[1];
   $("#crumb").textContent=title;
   if(!connections){
     const path=tab==="knowledge"?parts.join("/"):(parts.slice(1).join("/")||(tab==="system"?"skills":"cases"));
     renderEvaluation(path);return;
   }
 }
 ++evaluationRender;
 if(evaluationView){
   evaluationView.unmount();evaluationView=null;
   if(tab==="record"||tab==="studio"){
     const target=location.hash;$("#view").textContent="正在读取创作记录…";
     refresh().then(()=>{if(location.hash===target)render()}).catch(e=>flash(e.message));return;
   }
 }
 if(connections){$("#view").innerHTML=systemNav("connections")+settingsPage();keyStorageStatus().catch(e=>flash(e.message));return}
 try{
 const prior=tab==="studio"?$(".production-studio"):null;
 const log=prior?.querySelector(".messages"),top=log?.scrollTop||0;
 const follow=!log||log.scrollHeight-top-log.clientHeight<80;
 const resultsTop=prior?.querySelector(".output-column").scrollTop||0;
 const listTop=prior?.querySelector(".session-list").scrollTop||0;
 const pages={collect:collectPage,settings:settingsPage,materials,import:importPage,templates,customers,customer:customerPage,record:recordPage,studio:studioPage,intake:editorPage,template:editorPage};
 $("#view").innerHTML=(pages[tab]||materials)(id);
 if(tab==="record"){evaluationApi("studio/record/"+encodeURIComponent(id)).then(r=>{
   if(r.batch_id&&route()[0]==="record"&&route()[1]===id){
     const a=document.createElement("a");a.href="#evaluate/studio/"+r.batch_id;a.textContent="查看来源评审";$("#view .page-head .tools").append(a)
   }
 }).catch(()=>{})}
 if(tab==="intake"||tab==="template")bindCanvas();
 if(tab==="settings")keyStorageStatus().catch(e=>flash(e.message));
 if(tab==="studio"){
  const next=$(".messages"),same=prior?.dataset.session===studio.sid;
  mountSessionTrace(studio.sid,next);
  next.scrollTop=same&&!follow?top:next.scrollHeight;
  if(same)$(".output-column").scrollTop=resultsTop;
  $(".session-list").scrollTop=listTop;
 }
 }catch(e){$("#view").innerHTML=empty("页面暂时无法载入",e.message,btn("home","返回素材库"))}
}
async function keyStorageStatus(){
 const opts={method:"POST",headers:{"Content-Type":"application/json"},body:"{}"};
 let res=await fetch("/api/engines/storage",opts);keyStorageOrigin="";
 if(res.status===404&&location.origin==="http://127.0.0.1:8743"){
  keyStorageOrigin="http://127.0.0.1:8744";res=await fetch(keyStorageOrigin+"/api/engines/storage",opts);
 }
 if(!res.ok)throw Error("本机密钥存储未就绪");
 savedKeys=await res.json();
 for(const id of ["bailian","jev"]){const el=$("#result-"+id);if(el)el.textContent=savedKeys[id]?"已保存到本机，重启自动读取":eng[id]?"仅当前进程可用，重新填写即可保存":"待填写";}
}
function settingsPage(){
 const services=[{id:"bailian",name:"百炼 · 北京",model:"qwen-plus",url:"https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key"},{id:"jev",name:"七牛 · AI 大模型推理",model:"jev-1.14",url:"https://portal.qiniu.com/ai-inference/api-key"}];
 return `<div class="connection-grid">${services.map(s=>`<section class="panel fields"><div class="split-head"><h2>${s.name}</h2><a href="${s.url}" target="_blank" rel="noreferrer">密钥管理 ↗</a></div><label>API Key<input id="key-${s.id}" type="password" autocomplete="off" spellcheck="false" autocapitalize="none" placeholder="${eng[s.id]?"已配置，可验证新密钥":"粘贴此服务的 API Key"}"></label><div class="connection-actions"><small id="result-${s.id}" role="status">${esc(s.model)} · ${eng[s.id]?"已配置":"待连接"}</small>${btn("connect","验证并保存到本机","primary",idAttr(s.id))}</div></section>`).join("")}<p class="muted">每次验证会向对应模型发送一条测试请求。验证通过后，密钥保存在当前 macOS 用户的专用配置文件中，重启后自动读取。</p></div>`;
}
async function connectFromInput(id){
 const field=$("#key-"+id),key=field.value.trim(),status=$("#result-"+id);
 if(!key){field.focus();throw Error("请先填入服务的 API Key")}
 status.textContent="正在验证模型调用…";
 try{
 await keyStorageStatus();
 const res=await fetch(keyStorageOrigin+"/api/engines/store",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({provider:id,key})});
 const receipt=await res.json();if(!res.ok)throw Error(receipt.error||"保存失败");
 savedKeys[id]=true;
 eng[id]=true;field.value="";status.textContent=receipt.model+" · 已保存到本机 · 请求 "+receipt.requestId;
 }catch(e){status.textContent=e.message;throw e}
}
let materialPath=null, shelfError="";
const countText=n=>Number(n).toLocaleString("zh-CN");
const beginsWithPath=(path,prefix)=>prefix.every((part,index)=>path[index]===part);
function pathOfMaterial(m){
 return m.categoryPath?.length?m.categoryPath:[m.category,...(m.sub||"").split(" / ")].filter(Boolean);
}
function materialTable(items,path){
 const metric=(name,value)=>`<td class="number-cell" data-label="${name}">${value==null?"—":esc(countText(value))}</td>`;
 const rows=items.map(m=>{
   const id=idAttr(m.id),ready=m.images.length>0,category=pathOfMaterial(m);
   const cover=ready?img(m.images[0],""):'<span aria-hidden="true" class="no-thumb">无图</span>';
   const state=ready?m.images.length+" 张":m.mediaStatus==="source_unavailable"?"来源缺图":"待取原图";
   const context=(category.length>path.length?category.join(" / ")+" · ":"")+(m.body||m.contentSource||"");
   return `<tr><td class="rank-cell">${m.catalogRank??"—"}</td><td class="entry-cell"><button type="button" class="media-entry" data-action="source" ${id} title="${esc(m.title)}">${cover}<span><strong>${esc(m.title)}</strong><small>${esc(context.slice(0,150))}</small></span></button></td>
     ${metric("点赞",m.likes)}${metric("评论",m.comments)}${metric("互动",m.score??m.engagement)}
     <td class="media-state"><span class="${ready?"has-media":"missing-media"}">${state}</span></td>
     <td class="actions-cell"><div class="row-actions">${ready?btn("intake","制作模板","quiet",id):btn("fillNote","补原图","quiet",id)}${btn("source","查看原文","quiet",id)}${ready?btn("evaluateMaterial","用于评测","quiet",id):""}</div></td></tr>`;
 });
 return `<div class="table-surface"><table class="work-table material-table" aria-label="素材列表"><thead><tr>${["排名","图文素材","点赞","评论","互动","原图","操作"].map(t=>'<th scope="col">'+t+'</th>').join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}
const collapsedShelves=new Set(matchMedia("(max-width: 600px)").matches?["素材","模板"]:[]);
document.addEventListener("toggle",ev=>{
 const shelf=ev.target;
 if(!shelf.isConnected||!shelf.matches?.("details[data-shelf]"))return;
 if(shelf.open)collapsedShelves.delete(shelf.dataset.shelf);else collapsedShelves.add(shelf.dataset.shelf);
},true);
function shelfCategories(summary,path,items,noun){
 const catalogPaths=[...(summary?.tree||[]).map(t=>t.path),...S.materials.map(pathOfMaterial),...S.templates.map(pathOfMaterial)];
 const cardPaths=items.map(pathOfMaterial);
 const levels=["一级类目","二级类目","三级类目"];
 const rows=[];
 for(let depth=0;depth<=Math.min(path.length,2);depth++){
  const parent=path.slice(0,depth),choices=new Map();
  const cardsInParent=cardPaths.filter(parts=>beginsWithPath(parts,parent));
  for(const parts of catalogPaths){
   if(parts.length>depth&&beginsWithPath(parts,parent))choices.set(parts[depth],0);
  }
  for(const parts of cardsInParent){
   if(parts.length<=depth)continue;
   const name=parts[depth];choices.set(name,(choices.get(name)||0)+1);
  }
  if(!choices.size)break;
  function choice(label,next,count){
   const selected=next.length===depth?!path[depth]:path[depth]===next[depth];
   return `<button type="button" class="facet-choice" data-action="shelfCategory" ${idAttr(JSON.stringify(next))} aria-pressed="${selected}"><span>${esc(label)}</span>${count!=null?`<small>${countText(count)}</small>`:""}</button>`;
  }
  const options=[...choices].sort((a,b)=>(a[0]==="待判")-(b[0]==="待判")||b[1]-a[1]||a[0].localeCompare(b[0],"zh-CN"));
  rows.push(`<div class="facet-row"><h3>${levels[depth]}</h3><div>${choice("全部",parent,cardsInParent.length)}${options.map(([name,n])=>choice(name,[...parent,name],n)).join("")}</div></div>`);
 }
 return `<details class="panel shelf-facets" data-shelf="${noun}" ${collapsedShelves.has(noun)?"":"open"}><summary><strong>${noun}分类</strong><small>共 ${countText(cardPaths.length)} ${noun==="素材"?"篇":"个"}</small></summary>${rows.join("")}</details>`;
}
function materials(){
 const summary=catalogState.summary;
 const path=materialPath??summary?.largest?.path??[];
 const filtered=S.materials.filter(m=>beginsWithPath(pathOfMaterial(m),path)).sort((a,b)=>(a.catalogRank||999)-(b.catalogRank||999));
 const captured=filtered.filter(m=>m.images.length).length;
 const buttons=btn("import","文件导入")+btn("collect","小红书链接入库","primary");
 const heading=pageHead("素材库",buttons);
 const facets=shelfCategories(summary,path,S.materials,"素材")+(shelfError?`<p class="muted">${esc(shelfError)} ${btn("shelfRetry","重试分类","small")}</p>`:"");
 const details=`已选素材 ${filtered.length} 篇 · 有正文 ${filtered.filter(m=>m.body?.trim()).length} 篇 · 有原图 ${captured} 篇`;
 const missingTop=filtered.filter(m=>m.catalogRank&&!m.images.length);
 const repair=missingTop.length?btn("shelfRepair","补齐 Top 10 原图","small"):"";
 const title=path.length?path.join(" / "):"全部类目";
 const content=filtered.length?materialTable(filtered,path):empty("此类目暂无已选素材","选择其他类目可查看已入库的素材。");
 return heading+facets+`<div class="split-head shelf-heading"><div><h2>${esc(title)}</h2><small>${details}</small></div><div class="tools">${repair}</div></div>`+content;
}
async function loadMaterialShelf(){
 try{
  shelfError="";
  if(!catalogState.summary)catalogState.summary=await catalogCall("overview");
  if(!["materials","templates"].includes(route()[0]))return;
  render();
 }catch(e){shelfError="读取分类目录失败："+e.message;if(["materials","templates"].includes(route()[0]))render()}
}
function importPage(){return pageHead("导入图文素材",btn("home","返回素材库"))+`<form id="importForm" class="panel fields form">${field("title","原标题")}${area("body","原始正文")}${field("tags","标签（空格分隔）")}${cats()}<div class="fieldpair">${field("sourceUrl","原文链接")}${field("noteId","来源笔记 ID")}</div><label>原图文件（按所选顺序保存）<input id="files" type="file" multiple accept="image/png,image/jpeg,image/webp" required></label><div class="preview-strip" id="fileList"></div><div class="tools"><button class="primary">保存素材</button>${btn("jsonImport","导入笔记 JSON","small")}</div></form>`}
async function dataURL(file){if(file.size>32*1024*1024)throw Error("单图超过 32 MB");return new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=reject;r.readAsDataURL(file)})}
function templates(){
 const summary=catalogState.summary,path=templatePath??summary?.largest?.path??[];
 const filtered=S.templates.filter(t=>beginsWithPath(pathOfMaterial(t),path));
 const cards=filtered.map(t=>`<article class="tile template-tile"><a class="template-cover" aria-label="打开 ${esc(t.name)}" href="#template/${encodeURIComponent(t.id)}">${img(t.renderSpec.source,t.name)}</a><div><div class="category">${esc(pathOfMaterial(t).join(" / "))}</div><h3>${esc(t.name)}</h3><small>${t.renderSpec.layers.length} 层（封面） · ${templatePages(t).length} 页</small>${sourceExcerpt(t.renderSpec.note?.title,t.renderSpec.note?.body?.slice(0,100),t.name)}<div class="tools">${btn("templatePreview","预览图文","small",idAttr(t.id))}${btn("template","模板详情","small quiet",idAttr(t.id))}</div></div></article>`).join("");
 return pageHead("模板库")+shelfCategories(summary,path,S.templates,"模板")+`<div class="shelf-heading"><h2>${esc(path.join(" / ")||"全部类目")}</h2><small>共 ${filtered.length} 个模板</small></div>`+(cards?`<div class="template-shelf">${cards}</div>`:empty("此类目暂无模板","在素材库选择原图，保存图层和替换规则后即可在此引用。",btn("home","前往素材库")));
}
function customers(){
 const rows=S.customers.map(c=>`<tr><td><a class="entry-name" href="#customer/${encodeURIComponent(c.id)}">${esc(c.name)}</a></td><td>${esc(pathOfMaterial(c).join(" / "))}</td><td class="profile-description"><span>${esc(c.facts?.["产品描述"]||"—")}</span></td><td class="actions-cell"><div class="row-actions"><a href="#customer/${encodeURIComponent(c.id)}">查看档案</a>${btn("startCustomer","开始创作","quiet",idAttr(c.id))}</div></td></tr>`);
 return pageHead("客户档案","","共 "+rows.length+" 份档案")+(rows.length?`<div class="table-surface"><table class="work-table customer-table" aria-label="客户档案列表"><thead><tr>${["客户名称","所属类目","产品描述","操作"].map(t=>'<th scope="col">'+t+'</th>').join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`:empty("暂无客户档案","已迁入的画境档案会显示在这里。"));
}
function customerPage(id){
 if(!id)return customers();
 const c=by("customers",id);
 const source=c.sourceSystem==="画境"&&/^http:\/\/47\.97\.193\.54\/studio\/spu-detail\/\d+$/.test(c.source);
 const facts=Object.entries(c.facts||{}).filter(([,v])=>v);
 return pageHead(c.name,btn("customers","返回档案")+btn("startCustomer","引用到会话","primary",idAttr(c.id)),pathOfMaterial(c).join(" / "))+ `<section class="panel profile"><div class="split-head"><h2>产品档案</h2>${source?`<a href="${esc(c.source)}" target="_blank" rel="noreferrer">在画境查看原档案</a>`:""}</div><dl>${facts.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(Array.isArray(v)?v.join("、"):v)}</dd>`).join("")}</dl>${(c.sourceAssets||[]).length?`<h3>产品素材</h3><div class="preview-strip">${c.sourceAssets.map(a=>`<a href="${esc(a.image)}" target="_blank" rel="noreferrer">${img(a.image,a.label||"产品素材")}</a>`).join("")}</div>`:""}</section>`;
}

function wizardSteps(step){
 return `<ol class="make-steps" aria-label="制版进度"><li class="${step===1?"current":"done"}"><b>${step===1?"1":"✓"}</b>选择参考素材</li><li class="${step===2?"current":""}"><b>2</b>编辑图文模板</li></ol>`;
}
function templatePages(template){
 return template?.pages?.length?template.pages:template?[template]:[];
}
function makePageDraft(page,saved){
 const spec=saved?structuredClone(saved.renderSpec):null,receipt=spec?.provider;
 for(const layer of spec?.layers||[])layer.extractionBox??=[layer.x,layer.y,layer.x+layer.width,layer.y+layer.height];
 const engine=!spec||receipt?.engine==="codex"?"codex":receipt?.provider==="百炼 OCR"?"bailian":receipt?.provider==="手工划层"?"manual":"local";
 return {page,spec,analysis:saved?.analysisId||null,engine,analysisEngine:spec?engine:null,sel:spec?.layers.find(l=>l.kind!=="background")?.id||"BG",
  view:"layers",hidden:new Set(),undoLayers:[],drawing:false,pendingBox:null,analysisError:"",analysisPending:"",
  cover:saved?.replacementRules?.cover||"",ruleSkill:saved?.ruleSkill||null,ruleConfigVersion:saved?.ruleConfigVersion||null,ruleSource:saved?.ruleSource||"本地建议"};
}
function keepPageDraft(e){
 const draft=e.drafts[e.page];
 for(const key of Object.keys(draft))draft[key]=e[key];
}
function showEditorPage(e,page){
 keepPageDraft(e);
 Object.assign(e,e.drafts[page]);
}
// Recognition keeps writing to its own material's drafts if the operator visits another page.
const recognitionEditors=new Map();
function activeDraft(e,page){return page===e.page?e:e.drafts[page]}
function pageIsReady(e,page){const d=activeDraft(e,page);return Boolean(d.analysis&&d.spec)}
function detectionState(e,page){
 if(pageIsReady(e,page))return "done";
 if(e.batch?.active.has(page))return "running";
 if(e.batch?.waiting.has(page))return "queued";
 return activeDraft(e,page).analysisError?"failed":"waiting";
}
const detectionLabels={done:"已拆层",running:"识别中",queued:"已排队",failed:"失败",waiting:"待拆层"};
function remainingPages(e){return e.order.filter(page=>!pageIsReady(e,page))}
function batchButton(e){
 const pending=remainingPages(e);
 let label;
 if(e.batch)label="正在拆分所选图片…";
 else if(!e.order.length)label="请先选择原图";
 else if(!pending.length)label="进入模板编辑器";
 else if(pending.some(i=>activeDraft(e,i).analysisError))label="重试未完成的 "+pending.length+" 页";
 else if(e.order.length===1)label="拆分图层并编辑模板";
 else label=(pending.length===e.order.length?"拆分所选 ":"拆分余下 ")+pending.length+" 页并编辑模板";
 return btn("analyze",label,"primary",e.batch||!e.order.length?"disabled":"");
}
function recognitionReport(e){
 const counts={done:0,running:0,queued:0,failed:0,waiting:0},failures=[];
 for(const [i,page] of e.order.entries()){
  const state=detectionState(e,page);counts[state]++;
  if(state==="failed")failures.push("P"+(i+1)+"（原图 "+(page+1)+"） · "+activeDraft(e,page).analysisError);
 }
 const summary=["已完成 "+counts.done+" / "+e.order.length+" 页"];
 if(counts.running)summary.push(counts.running+" 页识别中");
 if(counts.queued)summary.push(counts.queued+" 页排队中");
 if(counts.failed)summary.push(counts.failed+" 页失败");
 return {summary:summary.join(" · "),failures};
}
function progressPanel(e){
 const {summary,failures}=recognitionReport(e);
 const visible=e.batch||failures.length||e.batchAttempted;
 return `<section id="recognitionProgress" ${visible?"":"hidden"}><div data-recognition-message role="status">${esc(summary)}</div><ul data-recognition-errors>${failures.map(msg=>"<li>"+esc(msg)+"</li>").join("")}</ul></section>`;
}
function refreshBatchProgress(e){
 if(editor!==e||route().join("/")!==e.key)return;
 const panel=$("#recognitionProgress");if(!panel)return;
 panel.hidden=false;
 const {summary,failures}=recognitionReport(e);
 $("[data-recognition-message]",panel).textContent=summary;
 $("[data-recognition-errors]",panel).innerHTML=failures.map(msg=>"<li>"+esc(msg)+"</li>").join("");
 for(const li of $$(".template-page-picker li[data-source-page]")){
  const page=Number(li.dataset.sourcePage),pos=e.order.indexOf(page);
  const el=$("[data-page-state]",li),state=detectionState(e,page);
  el.dataset.pageState=state;el.textContent=pos<0?"未选":"P"+(pos+1)+" · "+detectionLabels[state];
 }
}
function editorPage(id){
 if(!id)return materials();
 const saved=route()[0]==="template"?by("templates",id):null;
 const m=by("materials",saved?saved.materialId:id);
 if(!m.images?.length)return empty("此素材缺少原图","补齐原图后即可开始制版。",btn("home","返回素材库"));
 const key=route().join("/");
 if(editor?.key!==key&&recognitionEditors.has(key))editor=recognitionEditors.get(key);
 if(!editor||editor.key!==key){
  const stored=templatePages(saved);
  const order=saved?stored.map(p=>p.sourcePage??0):m.images.map((_,i)=>i);
  const indexed=new Map(stored.map(p=>[p.sourcePage??0,p]));
  const drafts=m.images.map((_,i)=>makePageDraft(i,indexed.get(i)));
  editor={key,m,saved,drafts,order,batchEngine:"codex",...drafts[order[0]],step:saved?2:1,noteView:"source",
   name:saved?.name||m.title,category:saved?.category||m.category,sub:saved?.sub||m.sub,note:saved?.replacementRules?.note||""};
 }
 return editor.step===1||!editor.spec?sourceStep(editor):platePage(editor);
}
function pagePicker(e){
 if(e.m.images.length===1)return "";
 const display=[...e.order,...e.m.images.map((_,i)=>i).filter(i=>!e.order.includes(i))];
 const cells=display.map(i=>{
  const src=e.m.images[i];
  const position=e.order.indexOf(i),selected=position>=0,active=i===e.page;
  const state=detectionState(e,i);
  return `<li class="${active?"active":""}" data-source-page="${i}"><button type="button" data-action="sourceThumb" ${idAttr(i)} ${e.analysisPending?"disabled":""} aria-pressed="${active}" aria-label="编辑原图 ${i+1}">${img(src,"")}<span>原图 ${i+1}</span></button><label><input type="checkbox" data-template-page="${i}" aria-label="纳入原图 ${i+1}" ${selected?"checked":""} ${e.batch?"disabled":""}><span data-page-state="${state}">${selected?"P"+(position+1)+" · "+detectionLabels[state]:"未选"}</span></label></li>`;
 }).join("");
 const n=e.order.indexOf(e.page);
 const sort=n<0?"":btn("movePage","前移","small quiet",'data-id="-1" aria-label="当前页前移" '+(n===0?"disabled":""))+btn("movePage","后移","small quiet",'data-id="1" aria-label="当前页后移" '+(n===e.order.length-1?"disabled":""));
 return `<section class="template-page-picker" aria-label="模板图片与页序"><div><b>模板图片</b><small>已选 ${e.order.length} / ${e.m.images.length} 页 · P1 为封面</small><span>${sort}</span></div><ol>${cells}</ol></section>`;
}
function changeTemplateOrder(e,order){
 const old=e.order;
 const refs=/[@＠](?:P(\d+)\.)?(L\d+|BG)(?![\w.])(?:【[^】]*】)?/g;
 let blocked=false;
 const note=e.note.replace(refs,(token,page,id)=>{
  const previous=old[(Number(page)||1)-1];
  if(previous===undefined)return token;
  const index=order.indexOf(previous);
  if(index===-1){blocked=true;return token}
  if(!page&&index===0)return token;
  return token.replace(/^([@＠])(?:P\d+\.)?/,"$1P"+(index+1)+".");
 });
 if(blocked){flash("笔记替换要求仍引用这张图片，请先移除对应的图层引用。");return}
 // Page-local rules normally use @L01. Keep imported explicit page references valid, too.
 for(const [oldIndex,sourcePage] of old.entries()){
  const draft=sourcePage===e.page?e:e.drafts[sourcePage],newIndex=order.indexOf(sourcePage);
  draft.cover=draft.cover.replace(/([@＠])P(\d+)\.(?=L\d+|BG)/g,(whole,at,n)=>
   Number(n)!==oldIndex+1?whole:at+(newIndex<0?"":"P"+(newIndex+1)+"."));
 }
 e.note=note;e.order=order;
}
function templateHeader(e,actions){
 const title=e.saved?e.name:e.step===1?"制作模板":"编辑图文模板";
 return `<div class="template-header"><h1 class="sr-only">${esc(title)}</h1>
 <div class="template-meta" role="group" aria-label="模板信息">${field("tname","模板名称",e.name)}${field("category","一级类目",e.category)}${field("sub","下级类目路径",e.sub)}</div>
 <div class="tools">${actions}</div></div>`;
}
function sourceStep(e){
 const m=e.m,selected=e.order.includes(e.page);
 return templateHeader(e,wizardSteps(e.step))+pagePicker(e)+progressPanel(e)+`<div class="source-step"><section class="plate-panel"><div class="plate-bar"><h2>原图 ${e.page+1}</h2><small>${m.images.length} 张原图</small></div><div class="source-stage">${img(m.images[e.page],"当前原图")}</div></section>
 <section class="plate-panel"><div class="plate-bar"><h2>参考笔记</h2>${btn("home","返回素材库","small quiet")}</div><div class="source-info"><small>${esc(pathOfMaterial(m).join(" / "))}</small><h2>${esc(m.title)}</h2><p>${esc(m.body)}</p><div class="tags">${(m.tags||[]).map(t=>`<span class="tag">#${esc(t)}</span>`).join("")}</div></div></section></div>
 <div class="make-footer"><small>${selected?"当前为模板 P"+(e.order.indexOf(e.page)+1):"勾选当前原图后可以拆分图层"}</small><div class="tools">${engineMenu(e,true)}${batchButton(e)}</div></div>`;
}
function engineMenu(e,batch=false){
 const engine=batch?e.batchEngine:e.engine;
 const message=e.analysisError||e.analysisPending||
  (e.spec?.provider?.engine==="codex"?"Codex 已识别 "+(e.spec.provider.accepted??e.spec.layers.filter(l=>l.kind!=="background").length)+" 个图层":"");
 return `<label class="engine-choice">识别方式<select id="engine" data-scope="${batch?"batch":"page"}" ${e.analysisPending||e.batch?"disabled":""}>${[["local","本机 OCR"],["codex","Codex 视觉识别"],["manual","手工框选"],...(eng.bailian||engine==="bailian"?[["bailian","百炼 OCR"]]:[])].map(([v,n])=>op(v,n,engine)).join("")}</select></label><small id="analysisStatus" role="${e.analysisError?"alert":"status"}" ${message?"":"hidden"}>${esc(message)}</small>`;
}
const layerName=l=>l.kind==="background"?"背景底图":l.text||"图片素材";
const layerRect=(l,s)=>`left:${100*l.x/s.size[0]}%;top:${100*l.y/s.size[1]}%;width:${100*l.width/s.size[0]}%;height:${100*l.height/s.size[1]}%`;
function plateCanvas(e){
 const s=e.spec;
 const pictures=s.layers.map(l=>`<img class="plate-pixel" data-pixel="${esc(l.id)}" src="${esc(l.image)}" alt="" draggable="false" style="${layerRect(l,s)}" ${e.hidden.has(l.id)?"hidden":""}>`).join("");
 const targets=s.layers.filter(l=>l.kind!=="background"&&!e.hidden.has(l.id)).map(l=>`<button type="button" class="plate-hit ${l.id===e.sel?"selected":""}" data-hit="${esc(l.id)}" aria-label="选择图层 ${esc(l.id+" "+layerName(l))}" style="${layerRect(l,s)}"><span>${esc(l.id)}</span></button>`).join("");
 return `<div class="plate-stage"><div class="plate-canvas ${s.layers.some(l=>l.kind==="background")?"":"paper-only"}" style="--ratio:${s.size[0]}/${s.size[1]};--fit:${s.size[0]/s.size[1]}">${e.view==="original"?img(e.m.images[e.page],"来源原图","plate-original"):pictures+`<div class="plate-overlay ${e.drawing?"drawing":""}" id="overlay">${e.drawing?"":targets}</div>`}</div></div>`;
}
function switchButton(action,key,label,current){
 return `<button type="button" class="switch-btn" data-action="${action}" ${idAttr(key)} aria-pressed="${key===current}">${esc(label)}</button>`;
}
function layerList(e){
 return e.spec.layers.map(l=>`<div class="plate-layer ${l.id===e.sel?"selected":""}" data-row="${esc(l.id)}">
 <button class="layer-name" data-action="layer" ${idAttr(l.id)} title="${esc(layerName(l))}" aria-pressed="${l.id===e.sel}"><small>${esc(l.id)}</small><span>${esc(layerName(l))}</span></button>
 <button class="eye" data-action="layerEye" ${idAttr(l.id)} aria-label="${e.hidden.has(l.id)?"显示":"隐藏"} ${esc(l.id)}" aria-pressed="${!e.hidden.has(l.id)}">${e.hidden.has(l.id)?"◌":"◉"}</button>
 <input type="checkbox" aria-label="${esc(l.id)} 可替换" data-layer="${esc(l.id)}" ${l.replaceable?"checked":""} ${l.kind==="background"?"disabled":""}></div>`).join("");
}
function layerProperties(l){
 if(!l)return "";
 const locked=l.kind==="background";
 const constraints=locked?"":`<div class="layer-constraints">
 ${field("maxChars","最多字数",l.maxChars,"number")}${field("maxLines","最多行数",l.maxLines,"number")}
 ${field("bind","绑定客户字段",l.customerField)}<label class="check"><input id="required" type="checkbox" ${l.required?"checked":""}>必留槽位</label></div>`;
 return `<section class="plate-coords layer-properties" aria-label="图层属性"><div class="plate-caption"><b>图层属性</b><small>${esc(l.id+" · "+layerName(l))}</small><small>位置与尺寸 · px</small></div><div class="coord-grid">${[["x","X"],["y","Y"],["width","宽"],["height","高"]].map(([k,label])=>`<label>${label}<input type="number" data-coordinate="${k}" aria-label="图层${label}" value="${l[k]}" min="${["width","height"].includes(k)?1:0}" ${locked?"disabled":""}></label>`).join("")}</div>${constraints}</section>`;
}

function ruleChoices(cover){
 const e=editor;
 const choices=(spec,prefix)=>spec?.layers.map(l=>({key:prefix+l.id,label:prefix+l.id+"【"+layerName(l)+"】",type:"图层"}))||[];
 if(cover)return choices(e.spec,"");
 const layers=e.order.flatMap((page,i)=>choices(page===e.page?e.spec:e.drafts[page].spec,e.order.length>1?"P"+(i+1)+".":""));
 return [...layers,...["标题","正文","标签"].map(k=>({key:k,label:k,type:"笔记字段"}))];
}
function ruleBlock(e,cover){
 const title=cover?"图片替换要求":"笔记替换要求",id=cover?"coverRule":"noteRule";
 return `<div class="plate-rule"><div class="plate-caption"><label for="${id}"><b>${title}</b></label><small>${esc(e.ruleSource)}</small></div><textarea id="${id}" maxlength="6000" aria-controls="${id}-options" aria-label="${title}">${esc(cover?e.cover:e.note)}</textarea><button type="button" class="rule-trigger" data-rule-trigger="${id}" aria-label="${title}引用图层">@ 引用</button><div class="rule-options" id="${id}-options" role="listbox" aria-label="${title}引用" hidden></div></div>`;
}
let activeRuleMenu=null;
function closeRuleMenu(){
 if(activeRuleMenu){activeRuleMenu.menu.hidden=true;activeRuleMenu.input.removeAttribute("aria-activedescendant")}
 activeRuleMenu=null;
}
function showRuleMenu(input,all=false){
 closeRuleMenu();
 const stop=input.selectionStart,match=input.value.slice(0,stop).match(/[@＠]([^\s@＠【】、，。]{0,70})$/u);
 if(!all&&!match)return;
 const start=match?stop-match[0].length:stop,key=all?"":match[1].toLowerCase();
 const choices=ruleChoices(input.id==="coverRule").filter(o=>(o.label+o.type).toLowerCase().includes(key));
 const menu=$("#"+input.id+"-options");menu.hidden=false;
 activeRuleMenu={input,menu,choices,start,end:input.selectionEnd,index:0};
 menu.innerHTML=choices.map((v,i)=>`<button type="button" role="option" id="${input.id}-option-${i}" aria-selected="${i===0}" data-rule-choice="${i}"><small>${v.type}</small> @${esc(v.label)}</button>`).join("")||"<small>没有匹配的图层或字段</small>";
 if(choices.length)input.setAttribute("aria-activedescendant",input.id+"-option-0");
}
function insertRuleChoice(index){
 const state=activeRuleMenu;if(!state||!state.choices[index])return;
 const {input,start,end,choices}=state,text="@"+choices[index].label+" ";
 if(input.value.length-end+start+text.length>input.maxLength){flash("替换要求最多 6000 字");return}
 input.setRangeText(text,start,end,"end");input.focus();closeRuleMenu();editor.ruleSource="手工编辑";syncEditor();
}
function isRuleInput(el){return el?.id==="noteRule"||el?.id==="coverRule"}
document.addEventListener("input",ev=>{if(isRuleInput(ev.target)&&!ev.isComposing)showRuleMenu(ev.target)});
document.addEventListener("compositionend",ev=>{if(isRuleInput(ev.target))showRuleMenu(ev.target)});
document.addEventListener("mousedown",ev=>{if(ev.target.closest("[data-rule-choice],[data-rule-trigger]"))ev.preventDefault()});
document.addEventListener("click",ev=>{
 const opt=ev.target.closest("[data-rule-choice]"),button=ev.target.closest("[data-rule-trigger]");
 if(opt)return insertRuleChoice(+opt.dataset.ruleChoice);
 if(button){const input=$("#"+button.dataset.ruleTrigger);input.focus();return showRuleMenu(input,true)}
 if(!isRuleInput(ev.target))closeRuleMenu();
 else showRuleMenu(ev.target);
});
document.addEventListener("keydown",ev=>{
 const state=activeRuleMenu;if(!state||ev.target!==state.input||ev.isComposing||ev.keyCode===229)return;
 if(ev.key==="Escape"||ev.key==="Tab"){if(ev.key==="Escape")ev.preventDefault();closeRuleMenu();return}
 if(!state.choices.length)return;
 if(ev.key==="Enter"){ev.preventDefault();insertRuleChoice(state.index);return}
 if(!["ArrowDown","ArrowUp"].includes(ev.key))return;
 ev.preventDefault();state.index=(state.index+(ev.key==="ArrowDown"?1:-1)+state.choices.length)%state.choices.length;
 const options=$$("[data-rule-choice]",state.menu);
 options.forEach((el,i)=>el.setAttribute("aria-selected",i===state.index));
 state.input.setAttribute("aria-activedescendant",options[state.index].id);options[state.index].scrollIntoView({block:"nearest"});
});
function notePanel(e){
 const n=e.spec.note;
 const fields=e.noteView==="source"?`<div class="note-field"><h3>标题</h3><p>${esc(n.title)}</p></div><div class="note-field body"><h3>正文</h3><p tabindex="0">${esc(n.body)}</p></div><div class="note-field"><h3>标签</h3><p>${esc(fmtTags(n.tags)||"无标签")}</p></div>`:`<div class="note-format"><h3>生成格式</h3><pre>${esc(JSON.stringify({title:n.title,body:n.body,tags:n.tags},null,2))}</pre></div>`;
 return `<section class="plate-panel note-panel"><div class="plate-bar"><h2>笔记</h2><div class="switches">${switchButton("noteMode","source","参考原文",e.noteView)+switchButton("noteMode","format","生成格式",e.noteView)}</div></div><div class="preview-note">${fields}</div>${ruleBlock(e,false)}</section>`;
}
function plateSettings(e){
 return `<details class="plate-settings" ${e.settingsOpen?"open":""}><summary>制版设置</summary><div class="fields">${e.ruleSkill?`<small>规则起草 Skill　<a href="#system/skills/${encodeURIComponent(e.ruleSkill.name)}${e.ruleSkill.version?"/"+encodeURIComponent(e.ruleSkill.version):""}">${esc(e.ruleSkill.name)}</a> · ${esc(e.ruleSkill.sha256?.slice(0,8))}</small>`:""}<div class="tools">${engineMenu(e)}${btn("reanalyze","重新拆层","small",e.batch?"disabled":"")}</div></div></details>`;
}
function platePage(e){
 const s=e.spec,l=s.layers.find(l=>l.id===e.sel)||s.layers[0];
 const pending=remainingPages(e).length;
 const saveLabel=e.order.length>1?"保存 "+e.order.length+" 页模板":e.saved?"保存修改":"保存入库";
 const actions=btn("backEditor",studioReturn()?"返回创作会话":"返回"+(e.saved?"模板库":"上一步"),"small")+btn("aiRules","AI 起草规则","small")+(pending?batchButton(e):"")+btn("saveTemplate",saveLabel,e.saved?"":"primary",e.order.length&&!pending&&!e.batch?"":"disabled")+(e.saved?btn("useTemplate","使用模板","primary",idAttr(e.saved.id)):"");
 return `<p id="templateSaveStatus" role="status" hidden></p><div class="plate-workspace">${templateHeader(e,actions)}${e.saved?"":wizardSteps(2)}${pagePicker(e)}${progressPanel(e)}
 <div class="plate-columns"><section class="plate-panel cover-panel"><div class="plate-bar"><h2>${e.order.indexOf(e.page)===0?"封面":"内页"} · 原图 ${e.page+1}</h2><small id="layerCount">${s.layers.filter(l=>l.replaceable).length} 层可替换 / 共 ${s.layers.length} 层</small>${btn("emptyPlate","空字底图","quiet small")}${btn("replay","分层 HTML","quiet small")}</div>
 <div class="plate-inspector"><div class="plate-preview"><div class="inspect-heading"><b>图片预览</b><div class="switches">${switchButton("coverMode","layers","图层",e.view)+switchButton("coverMode","original","原图",e.view)}</div></div>${plateCanvas(e)}</div><div class="layer-pane"><div class="inspect-heading"><b>图层 <small>${s.layers.length}</small></b><small>可替换</small></div><div class="plate-layerlist">${layerList(e)}</div><div class="layer-foot">${btn("drawLayer",e.drawing?"取消框选":"＋ 框选图层","small quiet")}${l?btn("deleteLayer","删除图层","small delete-layer",idAttr(l.id)):""}${e.undoLayers.length?btn("undoLayer","撤销删除","small quiet"):""}</div></div></div>
 ${layerProperties(l)}${ruleBlock(e,true)}</section>${notePanel(e)}</div>${plateSettings(e)}</div>`;
}
function syncEditor(){
 if(!editor)return;
 const fields={tname:"name",category:"category",sub:"sub",coverRule:"cover",noteRule:"note"};
 const engine=$("#engine");if(engine)editor[engine.dataset.scope==="batch"?"batchEngine":"engine"]=engine.value;
 for(const [id,key] of Object.entries(fields))if($("#"+id))editor[key]=val(id);
 if($(".plate-settings"))editor.settingsOpen=$(".plate-settings").open;
 const l=editor.spec?.layers.find(l=>l.id===editor.sel);
 if(l&&$("#bind"))Object.assign(l,{customerField:val("bind"),maxChars:Number(val("maxChars")),maxLines:Number(val("maxLines")),required:$("#required").checked});
}

function deleteEditorLayer(id){
 const e=editor;syncEditor();
 const index=e.spec.layers.findIndex(l=>l.id===id);if(index<0)return;
 const [layer]=e.spec.layers.splice(index,1);
 (e.spec.removedLayers??=[]).push(layer);
 const refs=new RegExp("[@＠]"+id+"(?![A-Za-z0-9_])(?:【[^】]*】)?","g");
 const previous={cover:e.cover,note:e.note};
 e.cover=e.cover.replace(refs,"");
 const position=e.order.indexOf(e.page)+1;
 if(position){
  const qualified=new RegExp("[@＠]P"+position+"\\."+id+"(?![A-Za-z0-9_])(?:【[^】]*】)?","g");
  e.note=e.note.replace(qualified,"");
  if(position===1)e.note=e.note.replace(refs,"");
 }
 e.undoLayers.push({layer,index,previous,after:{cover:e.cover,note:e.note}});
 e.sel=(e.spec.layers[index]||e.spec.layers.at(-1))?.id||"";
 e.view="layers";e.drawing=false;repaintPlate();
}
function undoEditorLayer(){
 const e=editor;syncEditor();const entry=e.undoLayers.pop();if(!entry)return;
 const {layer,index}=entry;
 e.spec.removedLayers=e.spec.removedLayers.filter(l=>l.id!==layer.id);
 e.spec.layers.splice(index,0,layer);e.sel=layer.id;
 for(const k of ["cover","note"])if(e[k]===entry.after[k])e[k]=entry.previous[k];
 repaintPlate();
}
function repaintPlate(){
 const scroll=$(".plate-layerlist")?.scrollTop||0;
 render();if($(".plate-layerlist"))$(".plate-layerlist").scrollTop=scroll;
}
function dragLayer(e,l,x,y){
 const [w,h]=e.spec.size;
 l.x=Math.min(w-l.width,Math.max(0,Math.round(x)));
 l.y=Math.min(h-l.height,Math.max(0,Math.round(y)));
}
function updateCanvasLayer(e,l){
 for(const el of $$("[data-pixel],[data-hit]")){
  if((el.dataset.pixel||el.dataset.hit)===l.id)el.style.cssText=layerRect(l,e.spec);
 }
}
function bindCanvas(){
 const e=editor,overlay=$("#overlay");
 if(!e?.spec||!overlay)return;
 const point=ev=>{
  const r=overlay.getBoundingClientRect();
  return [(ev.clientX-r.left)*e.spec.size[0]/r.width,(ev.clientY-r.top)*e.spec.size[1]/r.height];
 };
 let drag=null;
 overlay.onpointerdown=ev=>{
  if(ev.button!==0)return;
  const start=point(ev);
  if(e.drawing){
   const box=document.createElement("div");box.className="plate-marquee";overlay.append(box);
   drag={start,box};overlay.setPointerCapture(ev.pointerId);ev.preventDefault();return;
  }
  const hit=ev.target.closest("[data-hit]");if(!hit)return;
  syncEditor();const l=e.spec.layers.find(l=>l.id===hit.dataset.hit);
  drag={start,layer:l,x:l.x,y:l.y};overlay.setPointerCapture(ev.pointerId);ev.preventDefault();
 };
 const marquee=(start,end)=>{
  const [w,h]=e.spec.size;
  return [Math.min(w,Math.max(0,Math.min(start[0],end[0]))),Math.min(h,Math.max(0,Math.min(start[1],end[1]))),Math.min(w,Math.max(0,Math.max(start[0],end[0]))),Math.min(h,Math.max(0,Math.max(start[1],end[1])))];
 };
 overlay.onpointermove=ev=>{
  if(!drag)return;
  const end=point(ev);
  if(drag.layer){
   dragLayer(e,drag.layer,drag.x+end[0]-drag.start[0],drag.y+end[1]-drag.start[1]);updateCanvasLayer(e,drag.layer);
  }else{
   const [x,y,r,b]=marquee(drag.start,end);drag.box.style.cssText=layerRect({x,y,width:r-x,height:b-y},e.spec);
  }
 };
 overlay.onpointercancel=()=>{
  if(drag?.layer){Object.assign(drag.layer,{x:drag.x,y:drag.y});updateCanvasLayer(e,drag.layer)}
  drag?.box?.remove();drag=null;
 };
 overlay.onpointerup=ev=>{
  if(!drag)return;
  const d=drag;drag=null;
  if(d.layer){e.sel=d.layer.id;repaintPlate();return}
  const rect=marquee(d.start,point(ev));d.box.remove();
  if(rect[2]-rect[0]<3||rect[3]-rect[1]<3)return;
  e.pendingBox=rect;
  modal("新建图层",`<div class="fields">${field("boxText","原字或素材名称")}<label>图层类型<select id="boxKind"><option value="text">文字</option><option value="image">图片 / 人像</option></select></label>${btn("confirmBox","添加图层","primary")}</div>`);
 };
 overlay.onkeydown=ev=>{
  if(!ev.target.dataset.hit||!["Enter"," "].includes(ev.key))return;
  ev.preventDefault();syncEditor();e.sel=ev.target.dataset.hit;repaintPlate();
  $("[data-hit].selected")?.focus();
 };
}
async function templateApi(op,payload){
 const path="/api/template/"+op,opts={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)};
 let r=await fetch(path,opts);
 if(r.status===404&&location.origin==="http://127.0.0.1:8743")r=await fetch("http://127.0.0.1:8744"+path,opts);
 const data=await r.json();if(!r.ok)throw Error(data.error||"制版请求失败");return data;
}
async function recognizeTemplatePage(e,draft,boxes){
 const engine=boxes?"local":draft.engine;
 const payload={materialId:e.m.id,page:draft.page,engine,...(boxes?{boxes}:{})};
 const out=["local","codex"].includes(engine)?await templateApi("analyze",payload):await api("analyze-material",payload);
 const spec=out.renderSpec;
 if(!out.analysisId||!Array.isArray(spec?.layers))throw Error("未收到完整的图层识别结果");
 for(const l of spec.layers){
  if(l.kind==="background")continue;
  l.extractionBox=[l.x,l.y,l.x+l.width,l.y+l.height];
  l.replaceable=l.kind==="text";
  if(boxes){
   const old=draft.spec.layers.find(o=>o.id===l.id);
   if(old)for(const k of ["replaceable","required","customerField","maxChars","maxLines","x","y","width","height"])l[k]=old[k];
  }
 }
 draft.cover ||= "保持背景、构图和固定元素。按客户档案替换已勾选的图层，沿用原字的字号、颜色和对齐方式。";
 e.note ||= "@标题 延续参考标题的句式和切入角度。\n@正文 沿用参考笔记的段落结构，产品、价格和效果只引用客户已确认的资料。\n@标签 按客户的学段、学科和实际服务选择。";
 if(boxes&&draft.spec.removedLayers?.length){
  spec.removedLayers=draft.spec.removedLayers;
  const removed=new Set(spec.removedLayers.map(l=>l.id));
  spec.layers=spec.layers.filter(l=>!removed.has(l.id));
 }
 draft.undoLayers=[];
 if(!boxes)draft.analysisEngine=engine;
 Object.assign(draft,{spec,analysis:out.analysisId,sel:(boxes?spec.layers.at(-1):spec.layers.find(l=>l.kind!=="background"))?.id||spec.layers[0]?.id||"",view:"layers",hidden:new Set(),drawing:draft.engine==="manual"&&spec.layers.length===1});
}
async function recognizeSelectedPages(){
 const e=editor;
 if(!e||e.batch||e.analysisPending)return;
 syncEditor();keepPageDraft(e);
 const targets=remainingPages(e);
 if(!e.order.length)return;
 if(!targets.length){
  if(!e.order.includes(e.page))showEditorPage(e,e.order[0]);
  e.step=2;render();return;
 }
 const batch={waiting:new Set(targets),active:new Set(),engine:e.batchEngine};
 e.batch=batch;e.batchAttempted=true;recognitionEditors.set(e.key,e);
 for(const page of targets){
  const d=e.drafts[page];d.analysisError="";d.engine=batch.engine;
  if(page===e.page){e.analysisError="";e.engine=batch.engine}
 }
 render();
 async function worker(){
  // Removing before awaiting reserves each source page once, independent of display order.
  while(batch.waiting.size){
   const page=batch.waiting.values().next().value,d=e.drafts[page];
   batch.waiting.delete(page);batch.active.add(page);refreshBatchProgress(e);
   try{
    await recognizeTemplatePage(e,d);
    d.analysisError="";
   }catch(error){d.analysisError=error.message||"识别失败"}
   finally{
    batch.active.delete(page);
    if(page===e.page)Object.assign(e,d);
    refreshBatchProgress(e);
   }
  }
 }
 try{
  await Promise.all(Array.from({length:Math.min(3,targets.length)},worker));
 }finally{
  e.batch=null;
  const visible=editor===e&&route().join("/")===e.key;
  if(visible)syncEditor();
  if(!remainingPages(e).length){
   if(!e.order.includes(e.page))showEditorPage(e,e.order[0]);
   e.step=2;
  }
  if(visible)render();
 }
}
async function analyzePage(boxes){
 syncEditor();const e=editor,page=e.page;
 if(e.analysisPending||e.batch)return;
 keepPageDraft(e);
 const draft=e.drafts[page];
 const visible=()=>editor===e&&e.key===route().join("/")&&e.page===page;
 const status=$("#analysisStatus");
 const controls=$$(".plate-workspace :is(button,input,select,textarea):enabled");
 const pending=draft.engine==="codex"&&!boxes?"Codex 正在识别第 "+(page+1)+" 页的文字与图片图层…":"正在拆分第 "+(page+1)+" 页…";
 draft.analysisError=e.analysisError="";
 draft.analysisPending=e.analysisPending=pending;
 if(status){status.hidden=false;status.setAttribute("role","status");status.textContent=pending}
 controls.forEach(el=>{el.disabled=true});
 let problem;
 try{
  await recognizeTemplatePage(e,draft,boxes);
 }catch(error){
  problem=error;
  draft.analysisError=(draft.engine==="codex"&&!boxes?"Codex 视觉识别失败 · ":"拆层失败 · ")+error.message;
 }finally{
  draft.analysisPending="";
  if(e.page===page)Object.assign(e,draft);
  controls.forEach(el=>{el.disabled=false});
 }
 if(!visible())return;
 if(problem){
  if(status){status.setAttribute("role","alert");status.textContent=draft.analysisError}
  if($("#modal").open)throw problem;
  return;
 }
 e.step=2;close();render();
 if(draft.spec.layers.length===1&&!draft.drawing)flash("未识别到文字，可用「框选图层」标记图片或文字。");
}
function pageSaveInput(draft){
 const fields=["x","y","width","height","replaceable","required","customerField","maxChars","maxLines"];
 const layers=Object.fromEntries(draft.spec.layers.map(l=>[l.id,Object.fromEntries(fields.map(k=>[k,l[k]]))]));
 return {sourcePage:draft.page,analysisId:draft.analysis,layers,deletedLayerIds:(draft.spec.removedLayers||[]).map(l=>l.id),
  replacementRules:{cover:draft.cover},ruleConfigVersion:draft.ruleConfigVersion,ruleSkill:draft.ruleSkill,ruleSource:draft.ruleSource};
}
async function saveEditorTemplate(){
 syncEditor();const e=editor;
 if(!e.order.length)throw Error("请至少选择一页模板图片");
 keepPageDraft(e);
 const order=[...e.order],status=$("#templateSaveStatus"),work=$(".plate-workspace");
 if(work)work.inert=true;
 const current=()=>editor===e&&route().join("/")===e.key;
 try{
  if(e.batch||remainingPages(e).length)throw Error("请先完成所有选中页的识别");
  if(!current())return;
  if(status){status.hidden=false;status.textContent="正在保存 "+order.length+" 页模板…"}
  const pages=order.map(page=>pageSaveInput(e.drafts[page]));
  const t=await templateApi("save",{kind:"templates",expectedRevision:e.saved?.detailRevision,item:{id:e.saved?.id,
   name:e.name,category:e.category,sub:e.sub,pages,replacementRules:{cover:pages[0].replacementRules.cover,note:e.note}}});
  await refresh();
  recognitionEditors.delete(e.key);
  if(current()){const target=studioReturn()?e.key:"template/"+t.id;editor=null;go(target);flash("已保存 "+pages.length+" 页模板")}
 }finally{
  if(work)work.inert=false;
  if(status)status.hidden=true;
 }
}
function replayDoc(e,assets){
 const s=e.spec;
 const rows=s.layers.map((l,i)=>`  <img data-layer="${esc(l.id)}" alt="${esc(layerName(l))}" src="${esc(assets?assets[i]:new URL(l.image,location.origin).href)}" style="${layerRect(l,s)}">`);
 return [`<!doctype html>`,`<html lang="zh-CN">`,`<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">`,`<title>${esc(e.name)} · 分层 HTML</title>`,
 `<style>body{margin:0;background:#f2f2f6;display:grid;min-height:100vh;place-items:center}.cover{background:white;position:relative;width:min(100%,${s.size[0]}px,calc(98vh * ${s.size[0]/s.size[1]}));aspect-ratio:${s.size[0]}/${s.size[1]}}img{position:absolute;display:block}</style></head>`,
 `<body><main class="cover" aria-label="封面图层">`,...rows,"</main></body>","</html>"].join("\n");
}
function openReplay(mode="preview"){
 const e=editor,doc=replayDoc(e);
 modal("分层 HTML",`<div class="html-toolbar"><div class="switches">${switchButton("htmlMode","preview","预览",mode)+switchButton("htmlMode","code","HTML 源码",mode)}</div><small>${e.spec.layers.length} 层 · ${e.spec.size.join(" × ")} px</small>${btn("downloadReplay","下载 HTML","small")}</div>${mode==="preview"?'<iframe class="html-preview" title="分层 HTML 预览" sandbox></iframe>':`<pre class="html-code" tabindex="0"><code>${esc(doc)}</code></pre>`}`);
 if(mode==="preview")$(".html-preview").srcdoc=doc;
}
async function exportReplay(e){
 const urls=await Promise.all(e.spec.layers.map(async l=>{
  const r=await fetch(l.image);if(!r.ok)throw Error("读取图层失败："+l.id);
  return dataURL(await r.blob());
 }));
 const url=URL.createObjectURL(new Blob([replayDoc(e,urls)],{type:"text/html;charset=utf-8"}));
 const link=document.createElement("a");link.href=url;link.download=e.name+"-分层.html";link.click();
 setTimeout(()=>URL.revokeObjectURL(url),10000);
}
const studioDrafts=new Map();
let mentionMenu=null;
function studioDraft(sid="",cid="",tid=""){
 return {sid,cid,tid,did:"",brief:"",mix:{},pending:null};
}
function restoreStudio(sid){
 const saved=S.sessions.find(v=>v.id===sid);
 if(!saved)return studioDraft();
 return studioDrafts.get(sid)||studioDraft(sid,saved.customerId||"",saved.templateId||"");
}
function setStudio(sid="",cid="",tid=""){
 if(studio.sid)studioDrafts.set(studio.sid,studio);
 mentionMenu=null;studio=sid?restoreStudio(sid):studioDraft("",cid,tid);
 go(sid?"studio/"+sid:"studio");
}

function shortTime(value){
 if(!value)return "";
 const d=new Date(value);if(Number.isNaN(d.getTime()))return "";
 const two=n=>String(n).padStart(2,"0");
 return (d.getMonth()+1)+"/"+two(d.getDate())+" "+two(d.getHours())+":"+two(d.getMinutes());
}
function assistantText(text){
 const html=esc(text).replace(/\*\*([^*\n]+)\*\*/g,"<strong>$1</strong>").replace(/^#{1,4} ([^\n]+)$/gm,"<strong>$1</strong>");
 return html.split(/\n{2,}/).map(paragraph=>"<p>"+paragraph+"</p>").join("");
}
function messageHtml(role,content,error="",created="",live=false){
 const user=role==="user";
 return `<article class="message ${user?"user":"assistant"}" data-at="${esc(created)}">${user?"":'<span class="assistant-mark" aria-hidden="true">◈</span>'}<div class="message-copy"><small>${user?"我":"创作助手"}${created?" · "+esc(shortTime(created)):""}</small><div ${live?'id="liveReply"':""}>${user?esc(content):assistantText(content)}</div>${error?`<p class="notice">${esc(error)}</p>`:""}</div></article>`;
}
function canSendStudio(client,text){
 return Boolean(client.cid||text.trim())&&!client.pending&&!client.starting&&
   !S.jobs.some(j=>j.sessionId===client.sid&&isWorking(j));
}
// One cursor per displayed session. Keep the transcript DOM when the studio repaints its panels.
let sessionTrace=null;
const traceTasks={
 chat:"会话回复","draw-open":"启动制卡会话",directions:"三卡方向规划",agents:"分派子 Agent","card-agents":"分派子 Agent",
 directive:"制卡指令",draft:"单卡备稿",
 "repair-copy":"定向修订文案",audit:"核对客户事实",image:"生成封面",result:"校样回写",
 compose:"组合稿回写",workflow:"制卡流程",session:"会话连接",cli:"会话执行","template-rules":"模板替换规则"
};
function traceElement(tag,cls,text){
 const el=document.createElement(tag);
 if(cls)el.className=cls;
 if(text!==undefined)el.textContent=text;
 return el;
}
function traceClock(value){
 const t=new Date(value);
 return Number.isNaN(t.getTime())?"":t.toLocaleTimeString("zh-CN",{hour12:false,hour:"2-digit",minute:"2-digit",second:"2-digit"});
}
function identifyTraceTurn(turn){
 const [kind,key,page]=turn.task.split(":");
 const job=S.jobs?.find(j=>j.id===(turn.jobId||key));
 const imagePage=kind==="image"&&/^p[1-9]\d*$/.test(page);
 const label=imagePage?"生成配图 · 第 "+page.slice(1)+" 页":(traceTasks[kind]||kind||"执行");
 turn.title.textContent=(job?cardName(job)+" · ":"")+label;
 if(job)turn.element.dataset.job=job.id;
 if(job?.cardAgent?.threadId && !turn.workbench){
  const child=turn.threadId?turn.threadId===job.cardAgent.threadId:["draft","repair-copy","audit","image","result"].includes(kind);
  if(child)turn.identity.textContent="子 Agent";
 }
}
function traceScroll(log,append){
 const follow=log.scrollHeight-log.clientHeight-log.scrollTop<65;
 const bounds=log.getBoundingClientRect();
 const anchor=follow?null:document.elementFromPoint(bounds.left+bounds.width/2,bounds.top+8)
   ?.closest(".cli-entry,.cli-turn-head,.message,.conversation-progress");
 const before=anchor?.getBoundingClientRect().top;
 append(follow);
 if(follow)log.scrollTop=log.scrollHeight;
 else if(anchor && log.contains(anchor))log.scrollTop+=anchor.getBoundingClientRect().top-before;
}
function placeTraceTurn(trace,turn){
 const slot=trace.slots.findLast(s=>s.since<=turn.startTime)||trace.slots[0];
 if(slot && turn.element.parentElement!==slot.element)slot.element.append(turn.element);
}
function makeTraceTurn(trace,event){
 const task=String(event.task||""),kind=task.split(":")[0];
 const workbench=kind==="workflow"||kind==="session";
 const element=traceElement("details","cli-turn"+(workbench?" workspace-turn":""));
 element.dataset.run=event.run;
 const head=traceElement("summary","cli-turn-head");
 const identity=traceElement("span","cli-turn-origin",workbench?"工作台":"Codex CLI");
 const title=traceElement("b","cli-turn-title");
 const historic=event.run.startsWith("history-");
 const state=traceElement("span","cli-turn-status",historic?"历史记录":"执行中");
 const time=traceElement("time","cli-turn-time",traceClock(event.at));
 time.dateTime=event.at;
 head.append(identity,title,state,time);
 const entries=traceElement("ol","cli-turn-entries");
 element.append(head,entries);
 const turn={task,kind,element,head,title,state,time,identity,workbench,jobId:event.cardJobId,threadId:event.threadId,entries,items:new Map(),
             startTime:Date.parse(event.at)||0,touched:false,ended:false,historic};
 identifyTraceTurn(turn);
 // Only turn headers control the automatic expansion. Nested output can be opened independently.
 head.addEventListener("click",()=>{turn.touched=true});
 element.open=true;
 trace.turns.set(event.run,turn);
 placeTraceTurn(trace,turn);
 return turn;
}
function traceSummary(text,final){
 if(/^\s*(?:\x60\x60\x60(?:json)?\s*)?[{[]/.test(text)){
  if(final){
   try{
    const doc=JSON.parse(text.trim().replace(/^\x60\x60\x60(?:json)?\s*/i,"").replace(/\s*\x60\x60\x60$/,""));
    if(doc.note?.title)return "生成文稿 · "+doc.note.title;
    if(doc.focus)return "制卡方向 · "+doc.focus;
    if(typeof doc.ok==="boolean")return doc.ok?"审稿通过":"审稿发现待核对项";
   }catch{}
  }
  return (final?"结构化输出":"正在接收结构化输出")+" · "+text.length+" 字";
 }
 return text.replace(/\s+/g," ").slice(0,100)+"…";
}
function traceEntry(turn,key,kind,at){
 let entry=turn.items.get(key);
 if(entry)return entry;
 const el=traceElement("li","cli-entry");
 const time=traceElement("time","cli-entry-time",traceClock(at));time.dateTime=at;
 const label=traceElement("span","cli-entry-label",kind);
 const content=traceElement("div","cli-entry-content");
 el.append(time,label,content);turn.entries.append(el);
 entry={content,text:"",plain:null,full:null,summary:null};
 turn.items.set(key,entry);
 return entry;
}
function setTraceText(entry,text,final){
 entry.text=text;
 if(text.length<=240 && !entry.full){
  if(!entry.plain){entry.plain=traceElement("span","cli-entry-text");entry.content.replaceChildren(entry.plain)}
  entry.plain.textContent=text;return;
 }
 if(!entry.full){
  const detail=traceElement("details","cli-full-output");
  entry.summary=traceElement("summary");entry.full=traceElement("pre");
  detail.append(entry.summary,entry.full);entry.content.replaceChildren(detail);
 }
 entry.summary.textContent=traceSummary(text,final);
 entry.full.textContent=text;
}
function appendTraceEvent(trace,event){
 if(!event.run || !["start","progress","tool","assistant","delta","finish","error"].includes(event.kind))return;
 const turn=trace.turns.get(event.run)||makeTraceTurn(trace,event);
 const {kind}=event,text=String(event.text||"");
 // A resumed chat can start its CLI before the server records the new user message.
 if(turn.kind==="chat" && !turn.messageAnchored && kind!=="start"){
  turn.startTime=Date.parse(event.at)||turn.startTime;
  turn.messageAnchored=true;
  placeTraceTurn(trace,turn);
 }
 turn.time.textContent=traceClock(event.at);turn.time.dateTime=event.at;
 if(kind==="start" || (turn.kind==="workflow" && kind==="progress" && turn.ended)){
  turn.ended=false;turn.state.textContent=turn.historic?"历史记录":"执行中";
  delete turn.element.dataset.status;
  if(!turn.touched)turn.element.open=true;
 }
 if(kind==="finish" || kind==="error"){
  turn.ended=true;turn.state.textContent=kind==="finish"?"已完成":"失败";
  turn.element.dataset.status=kind;
 }
 if(turn.kind==="workflow"&&(kind==="progress"||kind==="finish")){
  if(/产物待复核|终稿需复核|仍需复核/.test(text))turn.state.textContent="待复核";
  else if(kind==="progress"){
   if(/定向修订第|正在修订|正在用已校验的排稿重排/.test(text))turn.state.textContent="修订中";
   else if(/字段修订与事实核对已通过|成图文字已修订/.test(text))turn.state.textContent="已修订";
   else turn.state.textContent=turn.historic?"历史记录":"执行中";
  }
 }
 // Existing chat bubbles already stream and retain assistant text.
 if(turn.kind==="chat"&&(kind==="assistant"||kind==="delta"))return;
 if(!text)return;
 if(kind==="assistant"||kind==="delta"){
  const key="model:"+(event.itemId||"reply");
  const entry=traceEntry(turn,key,"模型",event.at);
  setTraceText(entry,kind==="delta"?entry.text+text:text,kind==="assistant");
 }else{
  const labels={start:"启动",progress:"进度",tool:"工具",finish:"完成",error:"错误"};
  const entry=traceEntry(turn,"event:"+event.id,labels[kind],event.at);
  setTraceText(entry,text,true);
 }
}
function collapsePastTraceTurns(trace){
 const newest=[...trace.turns.values()].at(-1);
 for(const turn of trace.turns.values()){
  if(!turn.touched && turn.ended)turn.element.open=turn===newest||turn.element.dataset.status==="error";
 }
}
function stopTracePoll(trace){
 if(!trace)return;
 trace.controller?.abort();
 trace.controller=null;
 clearTimeout(trace.timer);trace.timer=0;
}
function leaveSessionTrace(){
 stopTracePoll(sessionTrace);sessionTrace=null;
}
function traceConnection(trace,message){
 const node=trace.connection;
 if(node && node.textContent!==message){node.textContent=message;node.hidden=!message}
}
async function readSessionTrace(trace,catchUp){
 if(sessionTrace!==trace||document.hidden||trace.controller||!trace.log?.isConnected)return;
 clearTimeout(trace.timer);
 const controller=new AbortController();
 trace.controller=controller;
 let failed=false,hasMore=false;
 try{
  const url="/api/workspace/sessions/"+encodeURIComponent(trace.sid)+"/events?after="+trace.cursor+"&wait="+(catchUp?0:15);
  const res=await fetch(url,{signal:controller.signal,cache:"no-store"});
  if(!res.ok)throw Error("日志暂未连接");
  const data=await res.json();
  if(sessionTrace!==trace || trace.controller!==controller || !trace.log?.isConnected)return;
  if(!Array.isArray(data.events)||!Number.isSafeInteger(data.next))throw Error("日志回执无效");
  hasMore=Boolean(data.hasMore);trace.retry=0;traceConnection(trace,"");
  if(data.events.length){
   traceScroll(trace.log,follow=>{
    for(const e of data.events){
     if(!Number.isSafeInteger(e.id)||e.id<=trace.cursor)continue;
     appendTraceEvent(trace,e);trace.cursor=e.id;
    }
    if(follow)collapsePastTraceTurns(trace);
   });
  }
  trace.cursor=Math.max(trace.cursor,data.next);
 }catch(error){
  if(sessionTrace!==trace||controller.signal.aborted)return;
  failed=true;trace.retry=Math.min((trace.retry||0)+1,4);
  traceConnection(trace,"执行日志连接中断，正在重连…");
 }finally{
  if(sessionTrace===trace&&trace.controller===controller){
   trace.controller=null;
   const delay=failed?1000*Math.pow(2,trace.retry):hasMore?0:250;
   trace.timer=setTimeout(()=>readSessionTrace(trace,hasMore||failed),delay);
  }
 }
}
function mountSessionTrace(sid,log){
 if(!sid){leaveSessionTrace();return}
 if(!sessionTrace||sessionTrace.sid!==sid){
  leaveSessionTrace();
  sessionTrace={sid,cursor:0,turns:new Map(),slots:[],retry:0,controller:null,timer:0};
 }
 const trace=sessionTrace;
 trace.log=log;trace.slots=[];
 // Place each run with its nearest user message; later messages stay below earlier activity.
 const users=[...log.querySelectorAll(".message.user")],progress=log.querySelector(".conversation-progress");
 for(let i=0;i<Math.max(1,users.length);i++){
  const element=traceElement("section","cli-transcript");
  element.setAttribute("aria-label","会话执行日志");
  log.insertBefore(element,users[i+1]||progress||null);
  trace.slots.push({element,since:Date.parse(users[i]?.dataset.at)||0});
 }
 trace.connection=traceElement("small","cli-log-connection");
 trace.connection.hidden=true;log.insertBefore(trace.connection,progress||null);
 if(trace.retry)traceConnection(trace,"执行日志连接中断，正在重连…");
 for(const turn of trace.turns.values()){
  identifyTraceTurn(turn);
  placeTraceTurn(trace,turn);
 }
 if(!trace.controller&&!trace.timer)readSessionTrace(trace,!trace.cursor);
}
document.addEventListener("visibilitychange",()=>{
 const trace=sessionTrace;
 if(!trace)return;
 if(document.hidden)stopTracePoll(trace);
 else readSessionTrace(trace,true);
});
window.addEventListener("pagehide",leaveSessionTrace);
window.addEventListener("pageshow",e=>{if(e.persisted&&route()[0]==="studio")render()});

function studioConversation(s,session,messages,jobs){
 const pending=s.pending,c=S.customers.find(v=>v.id===s.cid),t=S.templates.find(v=>v.id===s.tid);
 const chips=[c&&["客户",c,"cid"],t&&["模板",t,"tid"]].filter(Boolean).map(([type,item,key])=>`<span class="reference-chip" title="${esc(type+" · "+item.name)}">${key==="tid"?btn("templatePreview","@ "+item.name,"small quiet",idAttr(item.id)+' aria-label="预览引用的模板图文"'):"@ "+esc(item.name)}${key==="cid"&&session?.customerId?"":btn("unref","×","quiet small",idAttr(key)+' aria-label="移除'+type+'"')}</span>`).join("");
 const history=messages.filter(m=>!pending||(![pending.messageId,pending.userId].includes(m.id))).map(m=>messageHtml(m.role,m.content,m.error,m.created)).join("");
 const live=pending?messageHtml("user",pending.brief,"",pending.at)+messageHtml("assistant",pending.text||"正在连接会话…","","",true):
   s.starting?messageHtml("user",s.sendingBrief,"",s.sendingAt)+messageHtml("assistant",s.sid?"正在接续 Codex CLI 会话…":"正在启动 Codex CLI 会话…"):"";
 const scope=c||t;
 const progress=jobs.length?`<div class="conversation-progress"><b>本轮制卡</b>${jobs.map(j=>`<div><span>${cardName(j)} · ${esc(cardProgress(j))}</span>${j.id?btn(hasProduct(j)?"proof":"job",hasProduct(j)?"查看内容":"详情","small quiet",idAttr(j.id)):""}</div>`).join("")}</div>`:"";
 const sendButton=btn("send","发送","primary small",canSendStudio(s,s.brief)?"":"disabled");
 return `<section class="panel chat-panel"><div class="studio-head"><h2><span aria-hidden="true">T</span>创作会话</h2>${scope?`<small title="${esc(pathOfMaterial(scope).join(" / "))}">${esc(pathOfMaterial(scope).join(" / "))}</small>`:""}</div><div class="messages" role="log" aria-label="会话消息">${history}${live}${progress}</div><div class="compose-frame"><div class="chat-compose"><div class="reference-chips">${chips}</div><label class="sr-only" for="brief">创作要求</label><textarea id="brief" aria-controls="mentionList" placeholder="输入创作要求，输入 @ 引用客户或模板…" rows="3">${esc(s.brief)}</textarea><div id="mentionList" class="mention-list" role="listbox" hidden></div><div class="compose-tools"><small>默认生成三份 · Shift+Enter 换行</small>${sendButton}</div></div></div></section>`;
}
function mentionOptions(){
 const input=$("#brief"),end=input?.selectionStart;
 if(!input||end==null)return closeMentions();
 const match=input.value.slice(0,end).match(/[@＠]([^\s@＠]{0,70})$/u);
 if(!match)return closeMentions();
 const key=match[1].toLocaleLowerCase(),bound=S.sessions.find(s=>s.id===studio.sid)?.customerId;
 const choices=[];
 for(const [kind,label,items] of [["cid","客户",S.customers],["tid","模板",S.templates]]){
  for(const item of items){
   if(kind==="cid"&&bound&&item.id!==bound)continue;
   if(![item.name,label,...pathOfMaterial(item)].join(" ").toLocaleLowerCase().includes(key))continue;
   choices.push({kind,label,item});
  }
 }
 const menu=$("#mentionList");mentionMenu={start:end-match[0].length,end,choices,index:0};
 menu.hidden=false;
 menu.innerHTML=(choices.map(({kind,label,item},i)=>`<button type="button" role="option" aria-selected="${i===0}" data-mention="${i}" class="${kind==="tid"?"template-option":""}">${kind==="tid"?img(item.renderSpec.source,""):""}<span><small>${label}</small> ${esc(item.name)}${kind==="tid"?sourceExcerpt(item.renderSpec.note?.title,item.renderSpec.note?.body?.slice(0,100),item.name):""}</span></button>`).join("")||'<small>没有匹配的客户或模板</small>')+(!S.templates.length?'<small class="mention-empty">模板库暂无可引用的模板</small>':"");
}
function closeMentions(){mentionMenu=null;const el=$("#mentionList");if(el)el.hidden=true}
function selectMention(i){
 const selection=mentionMenu?.choices[i],input=$("#brief");if(!selection||!input)return;
 const {kind,item}=selection,text="@"+item.name+" ",end=mentionMenu.start+text.length;
 studio[kind]=item.id;studio.brief=input.value.slice(0,mentionMenu.start)+text+input.value.slice(mentionMenu.end);
 closeMentions();render();const next=$("#brief");next.focus();next.setSelectionRange(end,end);
}
document.addEventListener("mousedown",e=>{if(e.target.closest("[data-mention]"))e.preventDefault()});
document.addEventListener("click",e=>{
 const opt=e.target.closest("[data-mention]");
 if(opt){selectMention(+opt.dataset.mention);return}
 if(!e.target.closest(".chat-compose"))closeMentions();
});
document.addEventListener("keydown",e=>{
 if(e.target.id!=="brief"||e.isComposing||e.keyCode===229)return;
 if(mentionMenu){
  const opts=mentionMenu.choices;
  if(e.key==="Escape"){e.preventDefault();return closeMentions()}
  if(opts.length&&["ArrowDown","ArrowUp"].includes(e.key)){
   e.preventDefault();mentionMenu.index=(mentionMenu.index+(e.key==="ArrowDown"?1:-1)+opts.length)%opts.length;
   $$("[data-mention]").forEach((el,i)=>el.setAttribute("aria-selected",String(i===mentionMenu.index)));
   $("#mentionList").children[mentionMenu.index]?.scrollIntoView({block:"nearest"});return;
  }
  if(opts.length&&["Enter","Tab"].includes(e.key)){e.preventDefault();return selectMention(mentionMenu.index)}
 }
 if(e.key==="Enter"&&!e.shiftKey&&!e.altKey){e.preventDefault();if(!e.repeat)sendStudio().catch(e=>flash(e.message))}
});
async function sendStudio(){
 const client=studio,text=val("brief");if(!canSendStudio(client,text))return;
 closeMentions();
 if(client.cid){
  const quantity=text.match(/(?:生成|制作|做|写|来|给我|只要|仅需|只需|只出|就要)\s*([一1三3])\s*[份篇]/);
  const count=quantity&&["一","1"].includes(quantity[1])?1:3;
  const brief=text||"请根据客户档案生成三份图文。";
  const params={count,sessionId:client.sid||undefined,customerId:client.cid,templateId:client.tid||undefined,brief};
  const signature=JSON.stringify(params);
  if(client.retryRequest?.signature!==signature)client.retryRequest={signature,id:crypto.randomUUID()};
  client.starting=count;client.sendingBrief=brief;client.sendingAt=new Date().toISOString();client.brief="";render();
  try{
   const result=await api("/api/production/draws",{...params,requestId:client.retryRequest.id});
   await refresh();
   Object.assign(client,{sid:result.sessionId,did:result.drawId});
   studioDrafts.set(client.sid,client);client.retryRequest=null;
   if(client===studio&&route()[0]==="studio")go("studio/"+client.sid+"/"+result.drawId);
  }catch(error){if(!client.brief)client.brief=text;throw error}
  finally{client.starting=0;client.sendingBrief="";if(client===studio&&route()[0]==="studio")render()}
  return;
 }
 const request={requestId:crypto.randomUUID(),message:text,sessionId:client.sid||undefined,customerId:client.cid||undefined,templateId:client.tid||undefined};
 const log=$(".messages");if(log)log.scrollTop=log.scrollHeight;
 const pending={brief:text,text:"",at:new Date().toISOString(),pieces:new Map()};client.pending=pending;client.brief="";render();
 const opts={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(request)};
 try{
  let response=await fetch("/api/studio/chat",opts);
  if(response.status===404&&location.origin==="http://127.0.0.1:8743")response=await fetch("http://127.0.0.1:8744/api/studio/chat",opts);
  if(!response.ok)throw Error((await response.json()).error||"会话请求失败");
  const reader=response.body.getReader(),decoder=new TextDecoder();let buffer="",finished=false;
  function handle(line){
   if(!line.trim())return;
   const m=JSON.parse(line);
   if(m.type==="error")throw Error(m.error);
   if(m.type==="session"){
    client.sid=m.sessionId;studioDrafts.set(client.sid,client);pending.messageId=m.messageId;pending.userId=m.userId;
    if(!S.sessions.some(v=>v.id===client.sid))S.sessions.unshift({id:client.sid,title:text.slice(0,36),customerId:client.cid,templateId:client.tid});
    if(client===studio&&route()[0]==="studio"){history.replaceState(null,"","#studio/"+client.sid);render()}
   }else if(m.type==="delta"){
    pending.pieces.set(m.itemId,(pending.pieces.get(m.itemId)||"")+m.text);pending.text=[...pending.pieces.values()].join("\n\n");
    if(client===studio&&$("#liveReply")){
     const log=$(".messages"),follow=log.scrollHeight-log.scrollTop-log.clientHeight<90;
     $("#liveReply").innerHTML=assistantText(pending.text);if(follow)log.scrollTop=log.scrollHeight;
    }
   }else if(m.type==="done")finished=true;
  }
  while(true){
   const {done,value}=await reader.read();buffer+=decoder.decode(value,{stream:!done});
   const lines=buffer.split("\n");buffer=lines.pop();lines.forEach(handle);if(done)break;
  }
  handle(buffer);if(!finished)throw Error("会话连接中断，可在历史消息中查看已保存的回复");
 }catch(e){if(!client.brief)client.brief=text;throw e}
 finally{
  client.pending=null;await refresh();
  if(client===studio&&route()[0]==="studio")render();
 }
}


function studioHistory(s){
 const list=S.sessions.map(v=>{
  const customer=S.customers.find(c=>c.id===v.customerId);
  const meta=[customer?.name,shortTime(v.created)].filter(Boolean).join(" · ");
  return `<button type="button" data-action="session" ${idAttr(v.id)} class="${v.id===s.sid?"selected":""}" aria-current="${v.id===s.sid?"true":"false"}"><b>${esc(v.title||"创作会话")}</b><small>${esc(meta)}</small></button>`;
 }).join("");
 return `<aside class="panel history-panel"><div class="studio-head"><h2><span aria-hidden="true">◷</span>会话历史</h2></div><div class="history-new">${btn("newSession","＋ 新会话","small")}</div><div class="session-list">${list||'<small class="history-empty">尚无会话</small>'}</div>${s.sid?`<div class="history-foot">${btn("turns","Codex CLI 会话回执","small quiet")}</div>`:""}</aside>`;
}
const hasSelection = j => Boolean(j.templateName || j.source);
const hasProduct = j => Boolean(j.result?.image && j.plan?.note?.title);
const stopped = j => ["failed","interrupted"].includes(j.status);
const cardName = j => "ABC"[j.slot]+" 卡";
const isWorking = j => ["starting","queued","planning","drafting","imaging","finishing"].includes(j.status);
function selectionFailure(j){
 const events=j.events||[],attempt=events.slice(events.findLastIndex(e=>e.status==="queued")+1);
 const progress=attempt.findLast(e=>e.status==="planning"&&e.progress)?.progress;
 const draw=S.draws.find(d=>d.id===j.drawId);
 const stages={"正在拟定本卡方向":draw?.planTogether?"三卡方向规划":"拟定本卡方向","正在选类目":"选择类目","正在选模板":"选择模板"};
 const stage=stages[progress]||progress||"选模准备";
 const reason=j.error||(j.status==="interrupted"?j.progress:"");
 const parseError=/^(?:Expecting |Extra data:|Unterminated string|Invalid (?:control character|\\escape))/.test(reason||"");
 const detail=parseError?"模型回执未能解析为 JSON（"+reason+"）":reason;
 return stage+(j.status==="interrupted"?"已中断":"失败")+(detail?" · "+detail:"");
}
function cardProgress(j){
 if(j.pageProgress?.total>1&&["imaging","finishing"].includes(j.status))
  return j.progress||`已完成 ${j.pageProgress.completed} / ${j.pageProgress.total} 页`;
 if(stopped(j))return !hasSelection(j)?selectionFailure(j):(j.status==="failed"?"已停止":"已中断")+(j.error?" · "+j.error:"");
 if(j.status==="starting")return "正在提交制卡请求";
 if(j.status==="drafting"&&j.copyRevision?.status==="repairing")return "文稿修订中 · 第 "+j.copyRevision.round+" 轮";
 if(["queued","planning","drafting","imaging","finishing"].includes(j.status))return j.progress||proofStatus(j);
 return proofStatus(j);
}
function taskLine(j, message, action="job", label="详情"){
 return `<div class="task-line" data-job="${esc(j.id)}"><b>${esc(cardName(j))}</b><span>${esc(message)}${cardAgentReceipt(j)}</span>${action?btn(action,label,"small quiet",idAttr(j.id)):""}</div>`;
}
function sourceExcerpt(title,body,name){
 return (title&&title!==name?'<small class="source-note-title">'+esc(title)+'</small>':"")+(body?'<small class="source-note-excerpt">'+esc(body)+'</small>':"");
}
function studioTemplateCard(id,name,cover,description,fallback=""){
 const available=S.templates.some(t=>t.id===id);
 const content=(cover?img(cover,"模板封面"):"")+`<span><b>${esc(name)}</b>${description}<span class="template-preview-link">${available?"查看模板详情":"查看本轮快照"}</span></span>`;
 if(!available)return `<button class="source-pick" ${fallback}>${content}</button>`;
 return `<a class="source-pick" href="#${esc(templateFromStudio(id))}">${content}</a>`;
}
function batchKnowledge(draw){
 const names={"tuxu-produce-content":"内容编排","tuxu-select-template":"Jev 选模","tuxu-render-note":"单卡制图文"};
 const groups=Object.entries(draw?.knowledgeRefs||{}).filter(([,cards])=>cards.length);
 if(!groups.length)return "";
 return '<details class="batch-knowledge"><summary>本批参考知识</summary>'+groups.map(([key,cards])=>
   '<div><strong>'+esc(names[key]||key)+'</strong> '+cards.map(c=>
     `<a title="本批版本 ${esc(c.revision)}" href="#knowledge/card/${encodeURIComponent(c.id)}">${esc(c.title)}</a>`).join(" · ")+'</div>').join("")+'</details>';
}
function sourcesPanel(draw,jobs,template,batchMenu){
 const groups=new Map(),category=draw?.categorySelection||jobs.find(j=>j.categorySelection)?.categorySelection;
 for(const j of jobs.filter(hasSelection)){
  const key=JSON.stringify([j.templateId,j.selection?.choice,j.source,j.templateName]);
  if(!groups.has(key))groups.set(key,[]);
  groups.get(key).push(j);
 }
 const tiles=[...groups.values()].map(group=>{
  const j=group[0],provider=j.selection?.model||j.selection?.provider||"";
  const receipt=j.selection?.requestId?" · 已回执":"";
  const description=sourceExcerpt(j.sourceNoteTitle,j.sourceNoteExcerpt,j.templateName)+`<small>${group.map(v=>"ABC"[v.slot]).join("、")} 卡使用</small><small>${esc(provider+receipt)}</small>`;
  return studioTemplateCard(j.templateId,j.templateName,j.source,description,'data-action="pickedTemplate" '+idAttr(j.id));
 }).join("");
 const unresolved=jobs.filter(j=>j.id&&!hasSelection(j)).map(j=>{
  if(j.status==="no_match")return taskLine(j,j.progress||"Jev 未识别到合适的模板","");
  if(stopped(j)){
   if(category?.path && j.error?.startsWith("所选类目尚无可用模板"))return taskLine(j,selectionFailure(j),"categoryTemplates","查看类目模板");
   const frozen=j.selection?.choice==="UNSUITABLE" || category?.choice==="UNSUITABLE";
   return taskLine(j,selectionFailure(j),"retry",frozen?"重新选模":"重试");
  }
  return taskLine(j,j.progress||(j.status==="queued"?"等待选模":category?"正在选模板":"正在选类目"));
 }).join("");
 const info=category?`<p class="selected-category"><small>选中类目</small> ${esc(category.path?.join(" / ")||"无合适类目")}</p>`:"";
 const hasReceipt=category||jobs.some(j=>j.selection?.provider);
 const emptyState=!jobs.length||jobs.every(j=>j.status==="starting")?(template?`<div class="source-picks">${studioTemplateCard(template.id,template.name,template.renderSpec.source,sourceExcerpt(template.renderSpec.note.title,template.renderSpec.note.body,template.name)+"<small>待使用</small>")}</div>`:'<p class="source-empty">生成时自动选模，也可以在输入框用 @ 指定模板。</p>'):"";
 return `<section class="results-box selected-templates"><div class="studio-head"><h2><span aria-hidden="true">◈</span>选用的素材模板</h2><div class="batch-tools">${batchMenu}<small>${groups.size} 个</small></div></div>${info}${tiles?'<div class="source-picks">'+tiles+'</div>':""}${unresolved?'<div class="task-lines">'+unresolved+'</div>':""}${emptyState}${hasReceipt?btn("selectionReceipt","查看选模回执","small quiet receipt-link"):""}${batchKnowledge(draw)}</section>`;
}
function proofStatus(j){
 const plan=j.plan,revision=j.copyRevision||plan?.copyRevisions?.at(-1),issues=plan?.reviewIssues||[];
 const labels=[];
 if(j.status==="drafting"&&revision?.status==="repairing")labels.push("文稿修订中 · 第 "+revision.round+" 轮");
 else if(j.status!=="needs_info")labels.push(statusNames[j.status]||j.status);
 if(issues.length)labels.push("文稿 "+issues.length+" 项待复核");
 else if(revision?.status==="checked"&&(plan?.audit?.ok||revision.passed?.length&&!revision.pending?.length))labels.push("文稿已修订");
 const repair=j.result?.sensitiveRepair;
 if(repair?.layers?.length&&repair.status==="未命中")labels.push("成图文字已修订");
 if(j.result?.layoutIssues?.length)labels.push("排版 "+j.result.layoutIssues.length+" 项待复核");
 if(j.status==="needs_info"){
  if(j.result?.checks?.some(row=>row.match!==true))labels.push("封面待复核");
  if(["命中","待复核"].includes(j.result?.sensitiveCheck?.status))labels.push("禁用词待复核");
  if(j.result?.missing?.length)labels.push("待补资料");
 }
 return labels.join(" · ")||"待复核";
}
function reviewIssueList(j){
 const field=key=>({title:"标题",body:"正文",tags:"标签"})[key]||(/^tag-\d+$/.test(key)?"标签 "+(Number(key.slice(4))+1):key);
 const issues=(label,items)=>items?.length?'<section class="review-issues"><b>'+label+'</b><ul>'+items.map(x=>`<li>${esc(field(x.field))} · ${esc(x.reason)}${x.preview?`　<a href="${esc(x.preview)}" target="_blank" rel="noopener">查看局部</a>`:""}</li>`).join("")+"</ul></section>":"";
 const repair=j.result?.sensitiveRepair;
 const report=repair?.layers?.length?"<p>成图文字重排 · "+esc(repair.layers.join("、"))+" · 复查"+esc(repair.status)+"</p>":"";
 return issues("文稿待复核",j.plan?.reviewIssues)+issues("图层排版待复核",j.result?.layoutIssues)+report;
}
function cardStages(j){
 const steps=["选模","备稿","制图","校验"];
 const index=({drafting:1,imaging:2,finishing:3})[j.status]??(j.imageReceipt?3:j.plan?2:hasSelection(j)?1:0);
 return '<ol class="card-stages" aria-label="制卡进度">'+steps.map((label,i)=>{
  const state=i<index?"done":i===index?"current":"waiting";
  return `<li class="${state}" aria-label="${label} · ${i<index?"已完成":i===index?esc(cardProgress(j).split(" · ")[0]):"等待"}">${label}</li>`;
 }).join("")+'</ol>';
}
function cardAgentReceipt(j,full=false){
 const thread=j.cardAgent?.threadId;
 if(!thread)return "";
 const shown=full||thread.length<=10?thread:"…"+thread.slice(-8);
 return `<small class="card-agent-receipt" title="${esc("子 Agent 线程 "+thread)}">子 Agent <code>${esc(shown)}</code></small>`;
}
function cardAgentHistory(j){
 if(!j.cardAgent?.threadId)return "";
 const parent=j.cardAgent.parentThreadId;
 const lineage=parent?`<small class="card-agent-receipt">父会话 <code>${esc(parent)}</code></small>`:"";
 const rows=(j.events||[]).map(e=>`<li><time datetime="${esc(e.at)}">${esc(traceClock(e.at))}</time><span>${esc(e.progress||statusNames[e.status]||e.status)}</span></li>`);
 return `<section class="card-agent-history"><h3>本卡执行过程</h3>${cardAgentReceipt(j,true)}${lineage}${rows.length?'<ol>'+rows.join("")+'</ol>':""}</section>`;
}
function resultCard(j){
 const status=cardProgress(j),agent=cardAgentReceipt(j);
 if(!hasProduct(j)){
  const note=j.plan?.note||j.draftNote||j.draftCheckpoint?.plan?.note;
  const stage=stopped(j)?"等待继续":({queued:"已排队",drafting:"备稿中",imaging:"制作配图中",finishing:"核对成图中"})[j.status]||"等待封面";
  return `<article class="card proof-card in-production" data-job="${esc(j.id)}"><div class="proof-cover"><b>${"ABC"[j.slot]}</b><span>${stage}</span></div><div class="proof-copy">${agent||"<small>"+cardName(j)+"</small>"}<h3>${esc(note?.title||status)}</h3>${note?`<p class="draft-excerpt">${esc(note.body)}</p><small>${esc(status)}</small>`:""}${cardStages(j)}<div>${note?btn("proof",j.plan?"预览文稿":"预览草稿","small quiet",idAttr(j.id)):""}${stopped(j)?btn("retry","继续本卡","small",idAttr(j.id)):""}${j.id?btn("job","制卡详情","small quiet",idAttr(j.id)):""}</div></div></article>`;
 }
 return `<article class="card proof-card" data-job="${esc(j.id)}"><button class="proof-cover" data-action="proof" ${idAttr(j.id)} aria-label="预览 ${cardName(j)}"><b>${"ABC"[j.slot]}</b>${img(j.result.image,"生成封面")}</button><div class="proof-copy">${agent}<small>${esc(status)} · ${j.result.images?.length>1?j.result.images.length+" 页图文":"校样"}</small><h3>${esc(j.plan.note.title)}</h3><p class="draft-excerpt">${esc(j.plan.note.body)}</p>${btn("proof","查看内容","small quiet",idAttr(j.id))}${stopped(j)?btn("retry","继续本卡","small",idAttr(j.id)):""}</div></article>`;
}
const showingNewSelection=new Set();
function presentNewSelections(previous){
 const newlySelected=S.jobs.filter(j=>j.drawId===studio.did&&hasSelection(j)&&previous.has(j.id)&&!hasProduct(j));
 if(!newlySelected.length)return;
 const drawId=studio.did;
 for(const j of newlySelected)showingNewSelection.add(j.id);
 // One poll can include both selection and drafting. Paint the template preview first.
 setTimeout(()=>{
  for(const j of newlySelected)showingNewSelection.delete(j.id);
  if(route()[0]!=="studio"||studio.did!==drawId)return;
  const panel=$(".generated-products"),draw=S.draws.find(d=>d.id===drawId);
  if(panel&&draw)panel.outerHTML=productsPanel(draw,draw.jobIds.map(id=>by("jobs",id)));
 },800);
}
function productsPanel(draw,jobs){
 const selected=jobs.filter(j=>hasSelection(j)&&!showingNewSelection.has(j.id)&&(j.status!=="starting"));
 const products=selected.filter(hasProduct);
 const review=jobs.filter(j=>hasProduct(j)&&j.status==="review").length>=2?btn("evaluateDraw","评审本批","small",idAttr(draw.id)):"";
 const grid=selected.length?`<div class="cards ${jobs.length===1?"single-card":""}">${selected.map(resultCard).join("")}</div>`:"";
 const waiting=jobs.length&&jobs.every(j=>j.status==="no_match")?"本轮未匹配到模板。":jobs.some(stopped)?"选模已中断，可在上方继续选模。":"选定模板后，在这里查看备稿和成图进度。";
 const empty=selected.length?"":'<div class="products-empty"><small>'+waiting+'</small></div>';
 return `<section class="results-box generated-products"><div class="studio-head"><h2><span aria-hidden="true">▧</span>生成产物</h2>${review||'<small>本轮作品</small>'}</div>${grid}${empty}${composer(products)}</section>`;
}
function studioPage(id){
 if(id&&studio.sid!==id)studio=restoreStudio(id);
 const requestedDraw=route()[2];if(requestedDraw&&S.draws.some(d=>d.id===requestedDraw&&d.sessionId===id))studio.did=requestedDraw;
 const s=studio,session=S.sessions.find(v=>v.id===s.sid);
 const batches=S.draws.filter(d=>d.sessionId===s.sid),draw=batches.find(d=>d.id===s.did)||batches[0];s.did=draw?.id||"";
 const jobs=s.starting?Array.from({length:s.starting},(_,slot)=>({slot,status:"starting"})):(draw?.jobIds||[]).map(key=>by("jobs",key)),messages=S.messages.filter(m=>m.sessionId===s.sid);
 const template=S.templates.find(t=>t.id===s.tid);

 const batchMenu=batches.length>1?`<select id="batch" aria-label="切换制卡轮次">${batches.map((d,i)=>op(d.id,"第 "+(batches.length-i)+" 轮",s.did)).join("")}</select>`:"";
 const records=S.records.filter(r=>r.sessionId===s.sid);
 const saved=records.length?'<details class="results-box saved-drafts"><summary>已保存的组合稿（'+records.length+'）</summary>'+records.map(r=>'<p><a href="#record/'+encodeURIComponent(r.id)+'">'+esc(r.title)+'</a></p>').join("")+'</details>':"";
 return pageHead("新内容生产")+`<div class="studio production-studio" data-session="${esc(s.sid)}">${studioHistory(s)}${studioConversation(s,session,messages,jobs)}<div class="panel output-column">${sourcesPanel(s.starting?null:draw,jobs,template,batchMenu)}${productsPanel(draw,jobs)}${saved}</div></div>`;
}
function composer(jobs){
 const done=jobs.filter(j=>["review","needs_info"].includes(j.status));if(!done.length)return "";
 return `<div class="mix-panel"><h3>组合成稿</h3><div class="mix-fields">${Object.entries({title:"标题",body:"正文",tags:"标签",image:"封面"}).map(([k,v])=>`<label>${v}<select data-mix="${k}">${done.map(j=>op(j.id,"ABC"[j.slot]+" 卡",studio.mix[k])).join("")}</select></label>`).join("")}</div><div class="mix-save">${btn("compose","保存组合稿","primary small")}</div></div>`;
}
function checkSummary(check){
 if(!check)return "";
 const hits=(check.hits||[]).map(h=>h.field+" · "+h.word);
 return `<section class="word-check"><b>敏感词检查 · ${esc(check.status)}</b><small>客户禁用词 ${check.words.length} 个 · 封面 OCR ${esc(check.coverOCR)}</small>${hits.length?`<ul>${hits.map(v=>`<li>${esc(v)}</li>`).join("")}</ul>`:""}${check.words.length?`<details><summary>查看检查清单</summary><p>${esc(check.words.join("、"))}</p></details>`:""}</section>`;
}
function receiptDetails(r){
 if(!r)return "";
 const choices=Object.entries(r.options||{}),probability=r.probabilities?.[r.choice];
 const facts=[r.provider,r.model,Number.isFinite(probability)?"选中概率 "+(probability*100).toFixed(1)+"%":"",Number.isFinite(r.confidence)?"置信度 "+(r.confidence*100).toFixed(1)+"%":""].filter(Boolean);
 const options=choices.length?`<details><summary>候选与概率</summary><ul>${choices.map(([key,name])=>{const p=r.probabilities?.[key];return "<li>"+esc(name)+(Number.isFinite(p)?" · "+(p*100).toFixed(1)+"%":"")+(key===r.choice?" · 已选":"")+"</li>"}).join("")}</ul></details>`:"";
 const prompt=r.input?'<details><summary>实际发送给 Jev 的请求</summary><pre>'+esc(JSON.stringify(r.input,null,2))+'</pre></details>':"";
 const skill=r.skill?'<small>选模 Skill · <a href="#system/skills/tuxu-select-template'+(r.skill.version?'/'+encodeURIComponent(r.skill.version):'')+'">'+esc(r.skill.name)+'</a> · '+esc(r.skill.sha256.slice(0,8))+'</small>':"";
 return `<p>${esc(facts.join(" · "))}</p>${skill}${prompt}${r.requestId?'<small>请求编号 '+esc(r.requestId)+'</small>':""}${options}`;
}
async function selectionReceipt(){
 const {jobs,category:cat,categoryHistory}=await api("draws/"+encodeURIComponent(studio.did)+"/selections");
 const category=cat?`<section><b>类目 · ${esc(cat.path?.join(" / ")||"无合适类目")}</b>${receiptDetails(cat)}</section>`:"";
 const cards=jobs.map(j=>`<section><b>${cardName(j)} · ${esc(j.templateName||(j.status==="no_match"||stopped(j)?"未选中模板":"等待选模"))}</b>${receiptDetails(j.selection)}${!hasSelection(j)&&j.error?"<p>"+esc(j.error)+"</p>":""}${(j.selectionHistory||[]).map(r=>"<details><summary>此前的选模回执</summary>"+receiptDetails(r)+"</details>").join("")}</section>`).join("");
 modal("本轮选模回执",'<div class="receipt-rows">'+category+(categoryHistory||[]).map(r=>'<details><summary>此前的类目回执</summary>'+receiptDetails(r)+'</details>').join('')+cards+'</div>');
}
function templateFromStudio(templateId,sid=studio.sid,did=studio.did){
 return ["template",templateId,"studio",sid,did].filter(Boolean).map(encodeURIComponent).join("/");
}
function studioReturn(){
 const [, ,from,sid,did]=route();
 if(from!=="studio")return "";
 if(!sid)return "studio";
 return did&&S.draws.some(d=>d.id===did&&d.sessionId===sid)?"studio/"+sid+"/"+did:"studio/"+sid;
}
function notePreview(cover,note,caption,extra=""){
 const images=(Array.isArray(cover)?cover:[cover]).filter(Boolean);
 const thumbs=images.map((url,i)=>`<button type="button" data-preview-image="${i}" aria-label="查看第 ${i+1} 张图片" aria-pressed="${i===0}">${img(url,"")}<span>${i+1}</span></button>`).join("");
 const sheet=images.length>1?`<div class="proof-sheet proof-gallery"><div class="proof-gallery-main">${img(images[0],caption+" · 第 1 页")}</div><div class="proof-gallery-nav" aria-label="预览图片页序">${thumbs}</div><small class="proof-page-number" aria-live="polite">第 1 / ${images.length} 页</small></div>`:
  `<div class="proof-sheet">${images.length?img(images[0],caption):"<span>暂无图片</span>"}</div>`;
 return `<div class="proof-dialog">${sheet}<div class="proof-text"><small>${esc(caption)}</small><h3>${esc(note?.title||"")}</h3><p>${esc(note?.body||"")}</p><div class="category">${esc(fmtTags(note?.tags))}</div>${extra}</div></div>`;
}
document.addEventListener("click",ev=>{
 const next=ev.target.closest("[data-preview-image]");
 if(!next)return;
 const gallery=next.closest(".proof-gallery"),thumbs=$$("[data-preview-image]",gallery),i=Number(next.dataset.previewImage);
 const main=$(".proof-gallery-main img",gallery);
 main.src=$("img",next).src;main.alt="第 "+(i+1)+" 页";
 thumbs.forEach(button=>button.setAttribute("aria-pressed",String(button===next)));
 $(".proof-page-number",gallery).textContent="第 "+(i+1)+" / "+thumbs.length+" 页";
});
function templatePreview(template,j){
 const pages=templatePages(template),note=pages[0]?.renderSpec.note;
 const current=S.templates.some(t=>t.id===template.id);
 const href=j?templateFromStudio(template.id,j.sessionId,j.drawId):"template/"+encodeURIComponent(template.id);
 const details=current?`<div class="proof-links"><a href="#${esc(href)}">查看分层模板详情</a></div>`:"";
 modal("模板图文预览",notePreview(pages.map(p=>p.renderSpec.source),note,template.name+(j?" · 本轮选用的快照":""))+details);
}
async function proofDialog(id,source=false){
 const j=await api("jobs/"+id);
 if(source&&j.template)return templatePreview(j.template,j);
 const caption=cardName(j)+" · "+proofStatus(j);
 const remaining=j.result?.checks?.filter(row=>row.match!==true)||[];
 const coverCheck=remaining.length?`<details><summary>封面文字待复核 · ${remaining.length} 处</summary>${remaining.map(row=>"<p>"+esc(row.id+" · 排稿："+(row.expected||"移除")+"；识别："+(row.actual||"未读出"))+"</p>").join("")}</details>`:"";
 const extra=reviewIssueList(j)+coverCheck+checkSummary(j.result?.sensitiveCheck)+(j.error?'<p class="notice">'+esc(j.error)+'</p>':"");
 const draft=j.draftCheckpoint?.plan?.note;
 modal("图文预览",notePreview(j.result?.images||j.result?.image,j.plan?.note||draft,caption+(!j.plan?.note&&draft?" · 草稿":""),extra)+'<div class="proof-links">'+btn("job","查看制卡详情","small",idAttr(j.id))+'</div>');
}
function recordPage(id){const r=by("records",id),images=r.images||[r.image];return pageHead("组合稿",btn("session","返回创作会话","small",idAttr(r.sessionId)))+`<article class="panel stack"><div class="two"><div>${images.map((image,i)=>`<figure>${img(image,r.title+" · 第 "+(i+1)+" 页","thumb")}<figcaption><a download href="${esc(image)}">下载第 ${i+1} 页</a></figcaption></figure>`).join("")}</div><div class="stack"><h2>${esc(r.title)}</h2><p class="wrap">${esc(r.body)}</p><p class="category">${esc(fmtTags(r.tags))}</p></div></div><div class="tags">${Object.entries(r.sources).map(([k,id])=>`<span class="tag">${({title:"标题",body:"正文",tags:"标签",image:"封面"})[k]} · ${"ABC"[by("jobs",id).slot]} 卡</span>`).join("")}</div>${r.missing.length?`<div class="notice">待补资料：${esc(r.missing.map(o=>o.reason).join("、"))}</div>`:""}<div>会话回写 · ${esc(statusNames[r.sessionSync])} ${r.sessionSync==="failed"?btn("syncRecord","重试回写","small",idAttr(id)):""}</div></article>`}
async function action(a,id,node){
 if(a==="close")return close();
 if(a==="evaluateMaterial"){const result=await evaluationApi("production/cases",{type:"template",materialId:id});return go("evaluate/cases/"+result.id)}
 if(a==="evaluateDraw"){const result=await evaluationApi("studio/imports",{draw_id:id});return go("evaluate/studio/"+result.id)}
 if(a==="home")return go("materials");
 if(a==="shelfRepair"){
   autoFillTop=true;lastImport="等待连接复刻页，连接后自动补齐 Top 10 原图。";return go("collect");
 }
 if(a==="shelfRetry")return loadMaterialShelf();
 if(a==="shelfCategory"){
   const depth=[...node.closest(".shelf-facets").querySelectorAll(".facet-row")].indexOf(node.closest(".facet-row"));
   if(route()[0]==="templates")templatePath=JSON.parse(id);else materialPath=JSON.parse(id);
   render();
   $$(".facet-row")[depth]?.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
   return;
 }
 if(a==="collect"){linkInput="";capturePath=[];return go("collect")}
 if(a==="openSource"){sourceWindow=window.open(SOURCE_PAGE+"#tuxu-connect","tuxu_source");return}
 if(a==="fillNote"){const n=by("materials",id);linkInput=n.url||n.sourceUrl;capturePath=n.path||n.categoryPath;return go("collect")}
 if(a==="parseLink"||a==="parseTop")return importLinks(a==="parseTop");
 if(["import","customers","records","record","customer","intake","template"].includes(a)){editor=null;return go(a+(id?"/"+id:""))}
 if(a==="connect")return connectFromInput(id);
 if(a==="engines"){eng=await api("/api/engines");return go("system/connections")}
 if(a==="source"){const m=by("materials",id);return modal(m.title,`<div class="stack"><div class="category">${esc(pathOfMaterial(m).join(" / "))}</div><small>${esc(m.contentSource||"本机素材")} · ${m.images.length?m.images.length+" 张原图":"原图待取"}</small>${!m.images.length&&m.mediaMessage?`<p class="notice">${esc(m.mediaMessage)}</p>`:""}<p class="wrap">${esc(m.body)}</p><div class="category">${esc(fmtTags(m.tags))}</div><div class="preview-strip">${m.images.map((r,i)=>`<a href="${esc(r)}" download>原图 ${i+1}${img(r)}</a>`).join("")}</div><small>${esc(m.sourceUrl||m.noteId)}</small></div>`)}
 if(a==="jsonImport")return modal("导入笔记 JSON",`<div class="fields">${area("captureJSON","粘贴标题、正文、标签、类目和有序 images（原图 data URL 或已保存媒体引用）","",8)}${btn("capture","确认导入","primary")}</div>`);
 if(a==="capture"){await api("capture",JSON.parse(val("captureJSON")));await refresh();close();return go("materials")}

 if(a==="backEditor"){
  if(!editor.saved&&editor.step===2){syncEditor();editor.step=1;return render()}
  return go(studioReturn()||(editor.saved?"templates":"materials"));
 }
 if(a==="sourceThumb"){
  if(editor.analysisPending)return;
  syncEditor();if(editor.page!==+id)showEditorPage(editor,+id);
  if(editor.batchAttempted&&editor.order.includes(+id)&&pageIsReady(editor,+id))editor.step=2;
  return render();
 }
 if(a==="movePage"){
  if(editor.analysisPending)return;
  syncEditor();const order=[...editor.order],index=order.indexOf(editor.page),to=index+Number(id);
  if(index<0||to<0||to>=order.length)return;
  [order[index],order[to]]=[order[to],order[index]];
  changeTemplateOrder(editor,order);return render();
 }
 if(a==="reanalyze")return analyzePage();
 if(a==="layer"){syncEditor();editor.sel=id;editor.view="layers";return repaintPlate()}
 if(a==="deleteLayer")return deleteEditorLayer(id);
 if(a==="undoLayer")return undoEditorLayer();
 if(a==="layerEye"){syncEditor();editor.view="layers";if(editor.hidden.has(id))editor.hidden.delete(id);else editor.hidden.add(id);return repaintPlate()}
 if(a==="coverMode"||a==="noteMode"){syncEditor();editor[a==="coverMode"?"view":"noteView"]=id;editor.drawing=false;return repaintPlate()}
 if(a==="emptyPlate"){
  syncEditor();const current=editor,page=current.page,locationKey=location.hash;
  const q=await templateApi("quality",pageSaveInput(current));
  if(editor!==current||page!==current.page||location.hash!==locationKey)return;
  const findings=q.issues.length?`<ul>${q.issues.map(i=>`<li>${esc(i.field)} · ${esc(i.reason)}</li>`).join("")}</ul>`:"<p>空字底图检查通过</p>";
  return modal("空字底图 · 第 "+(current.order.indexOf(page)+1)+" 页",findings+`<a href="${esc(q.blank)}" target="_blank" rel="noopener">${img(q.blank,"移除可替换文字后的底图，点击查看原尺寸","empty-plate-proof")}</a>`);
 }
 if(a==="drawLayer"){syncEditor();editor.view="layers";editor.drawing=!editor.drawing;if(editor.drawing)flash("在封面上拖动，框选要拆出的区域");return repaintPlate()}
 if(a==="confirmBox"){
  if(!val("boxText"))throw Error("请输入原字或素材名称");
  const all=[...editor.spec.layers,...(editor.spec.removedLayers||[])].filter(l=>l.kind!=="background");
  const boxes=all.sort((a,b)=>Number(a.id.slice(1))-Number(b.id.slice(1))).map(l=>({id:l.id,kind:l.kind,text:l.text,box:l.extractionBox||[l.x,l.y,l.x+l.width,l.y+l.height]}));
  const next=Number(boxes.at(-1)?.id.slice(1)||0)+1;
  boxes.push({id:"L"+String(next).padStart(2,"0"),kind:val("boxKind"),text:val("boxText"),box:editor.pendingBox});
  return analyzePage(boxes);
 }
 if(a==="aiRules"){
  syncEditor();const e=editor,page=e.page,spec=e.spec,cover=e.cover,note=e.note;
  const r=await api("/api/template-rules",{layers:spec.layers,note:spec.note});
  if(editor!==e||route().join("/")!==e.key||e.page!==page||e.spec!==spec)return;
  syncEditor();
  if(e.cover!==cover||e.note!==note)return flash("已保留起草期间手工编辑的规则");
  const pos=e.order.indexOf(page)+1;
  const shared=e.order.length>1&&pos?r.note.replace(/([@＠])(L\d+|BG)(?![\w.])/g,"$1P"+pos+".$2"):r.note;
  Object.assign(e,{cover:r.cover,note:shared,ruleConfigVersion:r.configVersion||null,ruleSkill:r.ruleSkill||null,ruleSource:"AI 草稿"});
  keepPageDraft(e);return repaintPlate();
 }
 if(a==="replay"||a==="htmlMode"){syncEditor();return openReplay(a==="htmlMode"?id:"preview")}
 if(a==="downloadReplay")return exportReplay(editor);
 if(a==="saveTemplate")return saveEditorTemplate();
 if(a==="useTemplate")return setStudio("","",id);
 if(a==="startCustomer")return setStudio("",id);
 if(a==="newSession")return setStudio();
 if(a==="session")return setStudio(id,by("sessions",id).customerId||"");
 if(a==="turns"){const turns=await api("sessions/"+studio.sid+"/turns");return modal("会话回执",`<small>${esc(studio.sid)}</small><pre>${esc(JSON.stringify(turns,null,2))}</pre>`)}
 if(a==="unref"){if(id==="cid"&&S.sessions.find(v=>v.id===studio.sid)?.customerId)return;studio[id]="";return render()}
 if(a==="retry"){await api("jobs/"+id+"/retry",{});await refresh();render();return flash("原任务已重新排队")}
 if(a==="categoryTemplates"){
  const j=by("jobs",id),draw=S.draws.find(d=>d.id===j.drawId);
  templatePath=(draw?.categorySelection||j.categorySelection)?.path||[];
  return go("templates");
 }
 if(a==="selectionReceipt")return selectionReceipt();
 if(a==="templatePreview")return templatePreview(by("templates",id));
 if(a==="pickedTemplate"||a==="proof")return proofDialog(id,a==="pickedTemplate");
 if(a==="job"){const j=await api("jobs/"+id);
  const failure=stopped(j)&&!hasSelection(j)?selectionFailure(j):j.error;
  return modal(cardName(j)+" · "+proofStatus(j),`<div class="stack">${failure?`<p class="notice">${esc(failure)}</p>`:""}${cardAgentHistory(j)}<h3>${esc(j.templateName||(stopped(j)?"尚未选定模板":"等待选模"))}</h3>${j.template?`<div class="compare"><figure>${img(j.template.renderSpec.source)}<figcaption>原模板</figcaption></figure><figure>${j.result?img(j.result.image):""}<figcaption>最终校样</figcaption></figure></div>`:""}${j.plan?`<div class="ref-note">${esc(j.plan.note.title)}\n${esc(j.plan.note.body)}\n${esc(fmtTags(j.plan.note.tags))}</div>`:""}${reviewIssueList(j)}${j.imageReceipt?`<a href="${esc(j.imageReceipt.image)}" download>下载直出图 / 原图回执</a>`:""}${["skills","categorySelection","directive","selection","plan","result","imageReceipt"].filter(k=>j[k]).map(k=>`<details><summary>${({skills:"执行的 Skills",categorySelection:"类目回执",directive:"制卡指令",selection:"选模回执",plan:"备稿与图层操作",result:"像素检查、OCR 与待补资料",imageReceipt:"出图回执"})[k]}</summary><pre>${esc(JSON.stringify(j[k],null,2))}</pre></details>`).join("")}</div>`)}
 if(a==="compose"){const r=await api("compose",{customerId:studio.cid,sessionId:studio.sid,sources:Object.fromEntries($$("[data-mix]").map(el=>[el.dataset.mix,el.value]))});await refresh();return go("record/"+r.id)}
 if(a==="syncRecord"){await api("records/"+id+"/retry",{});await refresh();return render()}
}
let dialogTrigger;
$("#modal").addEventListener("close",()=>{
 if(dialogTrigger?.isConnected)dialogTrigger.focus({preventScroll:true});
 dialogTrigger=null;
});
async function run(event,node,fn){
 if(busy)return;busy=true;const text=node?.childElementCount===0?node.textContent:null;
 const modalWasOpen=$("#modal").open;
 if(node){node.disabled=true;if(text&&node.tagName==="BUTTON")node.textContent="处理中…"}
 try{await fn()}catch(e){flash(e.message);if($("#modal").open){let el=$("#dialogError");if(!el){el=document.createElement("p");el.id="dialogError";el.className="notice";$("#modalBody").append(el)}el.textContent=e.message}}
 finally{
   busy=false;
   if(node?.isConnected){
     node.disabled=false;
     if(text&&node.tagName==="BUTTON")node.textContent=text;
     if(!modalWasOpen&&$("#modal").open)dialogTrigger=node;
   }
 }
}
document.addEventListener("click",ev=>{
 if(ev.target.matches("input[data-layer]"))return;
 const node=ev.target.closest("[data-action]");if(!node)return;
 if(node.dataset.action==="analyze"){ev.preventDefault();if(!busy)recognizeSelectedPages().catch(e=>flash(e.message));return}
 if(node.dataset.action==="send"){ev.preventDefault();sendStudio().catch(e=>flash(e.message));return}
 const fn=()=>action(node.dataset.action,node.dataset.id||"",node);
 return run(ev,node.tagName==="BUTTON"?node:null,fn);
});
document.addEventListener("submit",ev=>{
 ev.preventDefault();const form=ev.target;
 run(ev,form.querySelector('button:not([type="button"])'),async()=>{
 if(form.id==="importForm"){
 const files=[...$("#files").files];let images=[];for(const f of files)images.push(await dataURL(f));
 await api("materials",{title:val("title"),body:val("body"),tags:asTags(val("tags")),category:val("category"),sub:val("sub"),sourceUrl:val("sourceUrl"),noteId:val("noteId"),images});await refresh();go("materials");flash("原文与原图已入库");

 }
 });
});
document.addEventListener("change",ev=>{
 const el=ev.target;
 if(el.dataset.templatePage!==undefined&&editor){
  const e=editor,page=Number(el.dataset.templatePage);syncEditor();
  if(!e.analysisPending&&!e.batch){
   const order=el.checked?[...e.order,page]:e.order.filter(n=>n!==page);
   changeTemplateOrder(e,order);
  }
  return render();
 }
 if(el.id==="engine"&&editor){
  if(!editor.batch){
   if(el.dataset.scope==="batch")editor.batchEngine=el.value;
   else{editor.engine=el.value;editor.analysisError=""}
   const status=$("#analysisStatus");if(status)status.hidden=true;
  }
 }
 if(el.id==="files")$("#fileList").textContent=[...el.files].map((f,i)=>(i+1)+". "+f.name).join("　");
 if(el.dataset.coordinate&&editor){
  const k=el.dataset.coordinate,l=editor.spec.layers.find(l=>l.id===editor.sel),num=el.valueAsNumber;
  if(!Number.isFinite(num)){el.value=l[k];return}
  const [w,h]=editor.spec.size;
  const max={x:w-l.width,y:h-l.height,width:w-l.x,height:h-l.y}[k];
  l[k]=Math.max(k==="width"||k==="height"?1:0,Math.min(max,Math.round(num)));
  el.value=l[k];updateCanvasLayer(editor,l);
 }
 if(el.dataset.layer){
  const layer=editor.spec.layers.find(l=>l.id===el.dataset.layer);layer.replaceable=el.checked;
  $("#layerCount").textContent=editor.spec.layers.filter(l=>l.replaceable).length+" 层可替换 / 共 "+editor.spec.layers.length+" 层";
 }
 if(el.id==="batch"){studio.did=el.value;studio.mix={};go("studio/"+studio.sid+"/"+studio.did)}
 if(el.dataset.mix)studio.mix[el.dataset.mix]=el.value;
});
document.addEventListener("input",ev=>{
 if(ev.target.id==="brief"){
  studio.brief=ev.target.value;
  $('.chat-compose [data-action="send"]').disabled=!canSendStudio(studio,studio.brief);
  mentionOptions();
 }
 if(["noteRule","coverRule"].includes(ev.target.id))editor.ruleSource="手工编辑";
});
window.addEventListener("hashchange",ev=>{
 epoch++;close();
 if(drawer.open)drawer.close();
 if(new URL(ev.oldURL).hash.split("/")[0]!==location.hash.split("/")[0])window.scrollTo(0,0);
 render();
});
let composingBrief=null,waitingStudioPaint="";
document.addEventListener("compositionstart",ev=>{if(ev.target.id==="brief")composingBrief=ev.target});
document.addEventListener("compositionend",ev=>{
 if(ev.target.id!=="brief")return;
 composingBrief=null;
 const routeToPaint=waitingStudioPaint;waitingStudioPaint="";
 if(routeToPaint)setTimeout(()=>{if(location.hash===routeToPaint)paintPolledStudio()},0);
});
function paintPolledStudio(){
 if(composingBrief?.isConnected){waitingStudioPaint=location.hash;return}
 const input=document.activeElement;
 const focused=input.id==="brief",choice=mentionMenu?.choices[mentionMenu.index];
 const reopen=focused&&Boolean(mentionMenu);
 const start=input.selectionStart,end=input.selectionEnd,direction=input.selectionDirection;
 render();
 if(!focused)return;
 const next=$("#brief");if(!next)return;
 next.focus({preventScroll:true});next.setSelectionRange(start,end,direction);
 if(reopen){
  mentionOptions();
  const index=choice&&mentionMenu?.choices.findIndex(({kind,item})=>kind===choice.kind&&item.id===choice.item.id);
  if(index>0){
   mentionMenu.index=index;
   $$("[data-mention]").forEach((el,i)=>el.setAttribute("aria-selected",String(i===index)));
  }
 }
}
async function poll(force=false){
 const target=location.hash,[tab,id]=route();if(document.hidden||busy||studio.pending||$("#modal").open||!["studio","record"].includes(tab))return;
 const pending=(tab==="studio"&&S.jobs?.some(j=>j.sessionId===studio.sid&&["queued","planning","drafting","imaging","finishing"].includes(j.status)))||(tab==="record"&&["pending","syncing"].includes(S.records?.find(r=>r.id===id)?.sessionSync));
 const replying=tab==="studio"&&S.messages?.some(m=>m.sessionId===studio.sid&&m.status==="streaming");
 if(!force&&!pending&&!replying)return;
 const before=JSON.stringify([S.draws,S.jobs,S.records,S.messages]);
 const waiting=new Set(S.jobs.filter(j=>j.drawId===studio.did&&!hasSelection(j)).map(j=>j.id));
 await refresh();
 if(before!==JSON.stringify([S.draws,S.jobs,S.records,S.messages])&&location.hash===target){
  if(tab==="studio"){presentNewSelections(waiting);paintPolledStudio()}
  else render();
 }
}
document.addEventListener("visibilitychange",()=>{if(!document.hidden&&S.jobs)poll(true).catch(e=>flash(e.message))});
(async()=>{try{[S,eng]=await Promise.all([api("state"),api("/api/engines")]);render();if(["materials","templates"].includes(route()[0]))loadMaterialShelf();setInterval(()=>poll().catch(e=>flash(e.message)),2600)}catch(e){$("#view").textContent="无法载入工作区："+e.message}})();


let catalogState={summary:null},connector=null,waitForNote=null,batchRunning=false,catalogBase="";
const SOURCE_ORIGIN="http://47.97.193.54",SOURCE_PAGE=SOURCE_ORIGIN+"/studio/spu-workbench/590?mode=reproduce";
async function catalogCall(op,p={}){
 const path="/api/catalog/"+op,opts={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(p)};
 let r=await fetch(catalogBase+path,opts);
 if(r.status===404&&!catalogBase&&location.hostname==="127.0.0.1"&&location.port==="8743"){
   catalogBase="http://127.0.0.1:8744";r=await fetch(catalogBase+path,opts);
 }
 const data=await r.json();if(!r.ok)throw Error(data.error||"目录服务不可用");return data;
}
function metrics(m){return `赞 ${m.likes??"—"} · 评 ${m.comments??"—"} · 互动 ${m.score??m.engagement??"—"}`}
function remoteConnector(){
 const local="http://127.0.0.1:8743",remote="http://47.97.193.54";
 if(location.origin!==remote||!location.pathname.startsWith("/studio/spu-workbench/")){alert("请在画境的一键复刻页面使用此书签。");return}
 if(window.__tuxuDisconnect)window.__tuxuDisconnect();
 let target=window.opener;
 if(!target||target.closed||location.hash!=="#tuxu-connect"){target=window.open(local+"/#collect","tuxu_import_receiver")}
 if(!target){alert("请允许打开本机素材库窗口。");return}
 const session=Math.random().toString(36).slice(2)+Date.now().toString(36);
 let working=false,paired=false;
 function send(o){target.postMessage({tuxu:"v1",session,...o},local)}
 const sleep=ms=>new Promise(r=>setTimeout(r,ms));
 function visible(selector){return [...document.querySelectorAll(selector)].find(el=>el.getClientRects().length)}
 async function parse(url){
  const field=visible('input[placeholder="粘贴小红书笔记链接"],input[placeholder="粘贴小红书爆款链接"]');
  if(!field)throw Error("复刻页未显示笔记链接输入框。请登录并切到一键复刻。");
  const button=[...field.parentElement.querySelectorAll("button")].find(b=>/^(解析这条爆款|解析)$/.test(b.textContent.trim()));
  if(!button)throw Error("无法定位该输入框旁的解析按钮。");
  field.value=url;field.dispatchEvent(new Event("input",{bubbles:true}));await sleep(80);
  if(button.disabled)throw Error("解析按钮当前不可用。");
  let started=false;
  const watch=new MutationObserver(()=>{if(button.disabled||/解析中/.test(button.textContent))started=true});
  watch.observe(button,{attributes:true,childList:true,subtree:true,characterData:true});
  try{
   button.click();
   for(let i=0;i<450;i++){await sleep(200);if(!button.isConnected)throw Error("复刻页面已切换。");if(started&&!button.disabled&&!/解析中/.test(button.textContent))break;if(i===449)throw Error("解析未在 90 秒内完成。")}
  }finally{watch.disconnect()}
  const title=visible('input[placeholder="原标题"]'),body=visible('textarea[placeholder^="原文案"]');
  if(!title?.value.trim()||!body)throw Error("复刻页未返回原文，请检查笔记可用性。");
  const previews=body.parentElement.querySelectorAll('button img');
  if(!previews.length)throw Error("复刻页没有返回可导入的原图。");
  const images=[...previews].map(im=>{
   const u=new URL(im.currentSrc||im.src,location.href);
   if(u.hostname.endsWith(".aliyuncs.com")&&/^image\/resize,w_\d+\/format,webp\/quality,q_90$/.test(u.searchParams.get("x-oss-process")||""))u.searchParams.delete("x-oss-process");
   return u.href;
  });
  return {title:title.value.trim(),body:body.value.trim(),images};
 }
 async function receive(e){
  if(e.origin!==local||e.source!==target||e.data?.tuxu!=="v1"||e.data.session!==session)return;
  if(e.data.event==="ack"){paired=true;return}
  const {id,url,event}=e.data;
  if(event!=="parse"||!paired||working||typeof id!=="string"||!/^https?:\/\/(?:(?:www|m)\.)?(?:xiaohongshu\.com|xhslink\.com)\//i.test(url))return;
  working=true;
  try{send({event:"result",id,data:await parse(url)})}catch(err){send({event:"result",id,error:String(err.message||err)})}finally{working=false}
 }
 window.addEventListener("message",receive);
 const timer=setInterval(()=>{if(target.closed){window.__tuxuDisconnect();return}if(!paired)send({event:"ready"})},800);
 window.__tuxuDisconnect=()=>{clearInterval(timer);window.removeEventListener("message",receive)};
 send({event:"ready"});target.focus();
}
let linkInput="",capturePath=[],lastImport="",autoFillTop=false;
function runConnectedBatch(){
 if(autoFillTop&&route()[0]==="collect"&&connector&&!connector.win.closed&&!batchRunning){
   autoFillTop=false;
   importLinks(true).catch(e=>flash(e.message));
 }
}
function collectPage(){
 const bookmark="javascript:"+encodeURIComponent("("+remoteConnector.toString()+")()");
 const pending=S.materials.filter(m=>m.catalogRank&&!m.images.length);
 return pageHead("小红书链接入库",btn("home","返回素材库"))+`<div class="panel fields form"><div class="split-head"><h2>一键复刻</h2><span class="status" id="pairStatus">${connector&&!connector.win.closed?"已连接复刻页":"等待连接复刻页"}</span></div><p>首次使用时，把「连接图序」拖到浏览器书签栏。打开已登录的一键复刻页面，点一次该书签。解析时请保持两页打开。</p><div class="tools"><a class="button" id="bridgeBookmark" href="${esc(bookmark)}" draggable="true">连接图序</a>${btn("openSource","打开一键复刻页面")}</div><label>小红书笔记链接或分享文本<textarea id="noteLink" rows="2" placeholder="粘贴小红书链接">${esc(linkInput)}</textarea></label><details><summary>手动指定类目（默认自动分类）</summary><div class="fieldpair">${field("captureRoot","一级类目",capturePath[0])}${field("captureBranch","二级类目",capturePath[1])}</div>${field("captureLeaf","三级类目",capturePath[2]||"")}</details><div class="tools">${btn("parseLink","解析并入库","primary")}${pending.length?btn("parseTop","补齐 Top 10 原图（"+pending.length+" 篇）"):""}</div><p class="muted" id="parseProgress" role="status">${esc(lastImport)}</p></div>`;
}
function receiveSource(e){
 const msg=e.data;if(e.origin!==SOURCE_ORIGIN||msg?.tuxu!=="v1"||!e.source||typeof msg.session!=="string")return;
 if(msg.event==="ready"){
  if(e.source!==sourceWindow&&e.source!==window.opener)return;
  connector={win:e.source,session:msg.session};e.source.postMessage({tuxu:"v1",event:"ack",session:msg.session},SOURCE_ORIGIN);
  if($("#pairStatus"))$("#pairStatus").textContent="已连接复刻页";runConnectedBatch();return;
 }
 if(msg.event==="result"&&connector?.win===e.source&&connector.session===msg.session&&waitForNote?.id===msg.id){const w=waitForNote;clearTimeout(w.timer);waitForNote=null;msg.error?w.reject(Error(msg.error)):w.resolve(msg.data)}
}
window.addEventListener("message",receiveSource);
let sourceWindow=null;
function fetchFromPage(url){
 if(!connector||connector.win.closed)throw Error("请先在已登录的一键复刻页点击「连接图序」书签。");
 if(waitForNote)throw Error("已有笔记正在解析。");
 return new Promise((resolve,reject)=>{const id=crypto.randomUUID();waitForNote={id,resolve,reject,timer:setTimeout(()=>{waitForNote=null;reject(Error("复刻页响应超时，请重新连接。"))},100000)};connector.win.postMessage({tuxu:"v1",event:"parse",session:connector.session,id,url},SOURCE_ORIGIN)});
}
async function importLinks(many){
 if(batchRunning)return;
 const entered=val("noteLink").match(/https?:\/\/(?:(?:www|m)\.)?(?:xiaohongshu\.com|xhslink\.com)\/[^\s"'<>]+/i)?.[0]?.replace(/[。；;，,)）]+$/,"");
 const root=val("captureRoot"),branch=val("captureBranch"),leaf=val("captureLeaf");
 const path=[root,branch,leaf].filter(Boolean);
 if(!many&&!entered)throw Error("请填入小红书笔记链接。");
 if(!many&&path.length&&(!root||!branch))throw Error("手动分类需填写一级和二级类目。");
 const list=many?S.materials.filter(m=>m.catalogRank&&!m.images.length).sort((a,b)=>a.catalogRank-b.catalogRank).map(m=>({url:m.sourceUrl,path:m.categoryPath})): [{url:entered,path}];
 let ok=0;const failures=[];
 if(!connector||connector.win.closed)throw Error("请先连接已登录的一键复刻页。");
 batchRunning=true;
 try{
  for(const [i,n] of list.entries()){
   if($("#parseProgress"))$("#parseProgress").textContent=`正在解析第 ${i+1} / ${list.length} 篇`;
   try{const result=await fetchFromPage(n.url);await catalogCall("import",{url:n.url,path:n.path,title:result.title,body:result.body,images:result.images});ok++}
   catch(err){failures.push(`第 ${i+1} 篇：${err.message}`)}
  }
  lastImport=`已入库 ${ok} / ${list.length} 篇。`+failures.join("　");await refresh();if(route()[0]==="collect")render();
 }finally{batchRunning=false}
}


document.addEventListener("visibilitychange",async()=>{
 if(document.hidden||route()[0]!=="materials")return;
 try{await refresh();if(["materials","templates"].includes(route()[0]))render()}catch(e){flash(e.message)}
});
window.addEventListener("hashchange",()=>{if(route()[0]==="collect")runConnectedBatch();else autoFillTop=false;if(["materials","templates"].includes(route()[0]))loadMaterialShelf()});
