import React, { useEffect, useState } from "react";
import { Attribution } from "./Attribution.jsx";
import { BriefTrial } from "./BriefTrial.jsx";
import { StudioList, StudioBatch } from "./Studio.jsx";
import { SkillLibrary, familyPath, skillTitle, templateSkill, selectionSkill, useSkillFamilies } from "./SkillLibrary.jsx";
import { ProductionCases, ProductionRun, productionStatus, typeName } from "./ProductionEvaluation.jsx";
import { ProductionConfig } from "./ProductionConfig.jsx";
import { Knowledge } from "./Knowledge.jsx";
import { Modal as ArcoModal, Tabs } from "@arco-design/web-react";
import { RouteLink, useRuntime, evaluationMenus } from "./runtime.jsx";
const stages = {
  queued: "排队中",
  generating: "生成图文",
  judging: "AI 阅卷中",
  judged: "AI 已完成",
  generation_failed: "生成失败",
  judge_failed: "阅卷失败",
  generation_interrupted: "生成中断",
  judge_interrupted: "阅卷中断",
  running: "进行中",
  ready: "待确认",
  confirmed: "已确认",
  failed: "失败",
};
export function status(s) {
  return stages[s] || s;
}
export function Modal({ title, close, children, className }) {
  const { popup } = useRuntime();
  return (
    <ArcoModal
      getPopupContainer={popup}
      className={className}
      title={title}
      visible
      footer={null}
      onCancel={close}
      focusLock
      autoFocus
    >
      {children}
    </ArcoModal>
  );
}
export function Diff({ value }) {
  return value ? (
    <pre className="diff">
      {value.split("\n").map((l, i) => (
        <span
          key={i}
          className={l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : ""}
        >
          {l}
          {"\n"}
        </span>
      ))}
    </pre>
  ) : null;
}
function Versions({ kind, catalog, rows, version, name, act, hostSystemTabs }) {
  const [note, setNote] = useState("");
  const [edit, setEdit] = useState(null);
  const [judge, setJudge] = useState(null);
  const [selector,setSelector]=useState(null);
  const [orchestration,setOrchestration]=useState(null);
  const [loadError, setLoadError] = useState("");
  const [tab, show] = useState("版本内容");
  const { api, go } = useRuntime();
  const isSkill = kind === "skills";
  const page = isSkill ? familyPath(name) : "judges";
  const numbers = new Map(rows.map((row) => [row.id, row.familyVersion || row.number]));
  const active = version ? rows.find((row) => row.id === version) : rows.at(-1);
  const v = isSkill ? active : judge?.id === active?.id ? judge : null;
  useEffect(() => {
    let alive = true;
    setEdit(null);
    setNote("");
    setLoadError("");
    if (name==="tuxu-produce-content") api("orchestration-skill").then(data=>{if(alive)setOrchestration(data.builtin)}).catch(e=>{if(alive)setLoadError(e.message)});
    if (name===selectionSkill) api("selection-skill").then(data=>{if(alive)setSelector(data)}).catch(e=>{if(alive)setLoadError(e.message)});
    if (!isSkill && active) api("versions/judges/" + active.id)
      .then((data) => { if (alive) setJudge(data); })
      .catch((e) => { if (alive) setLoadError(e.message); });
    return () => { alive = false; };
  }, [api, active?.id, isSkill]);
  return (
    <>
      <section className="panel version-list">
        <div className="line">
          <h2>
            版本列表 <small>{rows.length} 个</small>
          </h2>
          <button
            className="primary"
            disabled={!v}
            onClick={() => {
              show("版本内容");
              setEdit(isSkill ? v.content : JSON.stringify(v.content, null, 2));
            }}
          >
            新建版本
          </button>
        </div>
        <table>
          <thead>
            <tr>
              {["版本", "状态", "父版本", "改动说明", "创建时间"].map((x) => (
                <th key={x}>{x}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...rows].reverse().map((x) => (
              <tr key={x.id} className={v?.id === x.id ? "selected" : ""}>
                <td>
                  <button className="link" onClick={() => go(page + "/" + x.id)}>
                    {isSkill ? "Skill" : "评委"} V{x.familyVersion || x.number}
                  </button>
                </td>
                <td>
                  {x.id === catalog[isSkill ? "default_skill" : "default_judge"]
                    ? "评测默认"
                    : "已登记"}
                </td>
                <td>
                  {x.parent
                    ? (numbers.has(x.parent) ? "V" + numbers.get(x.parent) : "跨 Skill 派生")
                    : "—"}
                </td>
                <td>{x.note}</td>
                <td>{dateLabel(x.created)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {loadError && <p role="alert">{loadError}</p>}
      {!active && <p>未找到这个版本。</p>}
      {v && (
        <section className="panel">
          <div className="line">
            <h2>
              {isSkill ? name : "AI 评委"} · V{v.familyVersion || v.number}
            </h2>
            {name==="tuxu-produce-content"&&orchestration===v.id&&<strong>当前生产编排版本</strong>}
            {name===selectionSkill&&selector&&(v.id===(selector.active||selector.builtin)
              ? <strong>当前生产选模版本</strong>
              : <button onClick={()=>act(async()=>setSelector(await api("selection-skill/activate",{id:v.id,expected:selector.active})))}>为后续内容生产启用此版</button>)}
            {!hostSystemTabs && name === templateSkill && <RouteLink to="template-config">模板生产配置</RouteLink>}
            {!hostSystemTabs && name === "tuxu-render-note" && <RouteLink to="content-config">内容生产配置</RouteLink>}
            <RouteLink to={name === templateSkill ? "cases/template" : ["tuxu-produce-content", "tuxu-render-note", selectionSkill].includes(name) ? "cases/content" : "cases"}>进入评测用例</RouteLink>
          </div>
          <p>{v.note}</p>
          {name===selectionSkill&&<p>类目请求带客户档案摘要、创作要求和有模板的叶子类目。模板请求增加本卡方向、候选模板图层与替换要求，以及同批已用模板。本页的 Skill 正文作为两次请求的 instructions；完整请求可在创作会话的选模回执中查看。</p>}
          {name === "tuxu-produce-content" && <p>工作台的生产编排先调用 <RouteLink to={familyPath(selectionSkill)}>Jev 选模 Skill</RouteLink> 确定模板，再调用 <RouteLink to={familyPath("tuxu-render-note")}>单卡图文生成 Skill</RouteLink>。{orchestration && orchestration!==v.id && <RouteLink to={familyPath(name)+"/"+orchestration}>查看当前生产编排版本</RouteLink>}</p>}
          <div className="switch">
            {["版本内容", "版本差异", "归档信息"].map((t) => (
              <button
                key={t}
                className={tab === t ? "on" : ""}
                onClick={() => show(t)}
              >
                {t}
              </button>
            ))}
          </div>
          {tab === "版本差异" &&
            (v.diff ? (
              <Diff value={v.diff} />
            ) : (
              <p>初始版本，无父版本差异。</p>
            ))}
          {tab === "归档信息" && (
            <dl className="archive">
              <dt>版本 ID</dt>
              <dd>{v.id}</dd>
              <dt>父版本</dt>
              <dd>{v.parent || "初始版本"}</dd>
              <dt>来源任务</dt>
              <dd>
                {v.source_run ? (
                  <RouteLink to={(v.source_run.startsWith("opt-")?"attribution/":"runs/") + v.source_run}>
                    {v.source_run}
                  </RouteLink>
                ) : (
                  "独立登记"
                )}
              </dd>
              <dt>创建时间</dt>
              <dd>{dateLabel(v.created)}</dd>
            </dl>
          )}
          {tab === "版本内容" && (
            <>
              {edit === null ? (
                <>
                  {isSkill ? (
                    <pre>{v.content}</pre>
                  ) : (
                    <div className="rubric">
                      <h3>评委任务</h3>
                      <p>{v.content.prompt}</p>
                      <h3>检查项</h3>
                      <ol>
                        {v.content.checks.map((c, i) => (
                          <li key={i}>{c}</li>
                        ))}
                      </ol>
                      <h3>补充判据</h3>
                      <p>{v.content.rule}</p>
                      <details>
                        <summary>事实核对与输出格式</summary>
                        <p>{v.content.fact_check_prompt}</p>
                        <pre>
                          {JSON.stringify(v.content.response_schema, null, 2)}
                        </pre>
                      </details>
                    </div>
                  )}
                  <button
                    onClick={() =>
                      setEdit(
                        isSkill
                          ? v.content
                          : JSON.stringify(v.content, null, 2),
                      )
                    }
                  >
                    编辑并另存版本
                  </button>
                </>
              ) : (
                <>
                  <textarea
                    rows="15"
                    value={edit}
                    onChange={(e) => setEdit(e.target.value)}
                  />
                  <label>
                    改动说明
                    <input
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                    />
                  </label>
                  <button
                    onClick={() =>
                      act(async () => {
                        let r = await api("versions/" + kind, {
                          parent: v.id,
                          note,
                          content: isSkill ? edit : JSON.parse(edit),
                        });
                        setEdit(null);
                        const savedName = isSkill && edit.match(/^name:[ \t]*(.+)$/m)?.[1]?.trim().replace(/^["']|["']$/g, "");
                        go((savedName ? familyPath(savedName) : page) + "/" + r.id);
                      })
                    }
                  >
                    保存新版本
                  </button>
                </>
              )}
            </>
          )}
        </section>
      )}
    </>
  );
}
function dateLabel(value) {
  return value
    ? new Date(value).toLocaleString("zh-CN", { hour12: false })
    : "—";
}
function runStatus(r) {
  if(typeName[r.type])return productionStatus(r);
  if (r.optimization_status === "confirmed") return "已进入下一轮";
  if (r.submitted) return "已提交评审";
  if (/failed|interrupted/.test(r.stage)) return status(r.stage);
  return r.has_bundle ? "等待人工评审" : status(r.stage);
}
function RunList({ runs, filter, clear, historicalReadOnly }) {
  const { go } = useRuntime();
  const [query, search] = useState(""),
    [stage, select] = useState(""), [type, setType] = useState("");
  const kind = (r) =>
    typeName[r.type] || (r.parent ? "反馈复评 · 第 " + r.round + " 轮" : "图文对照");
  const scoped = runs.filter((r) => !filter || r.case_id === filter);
  const rows = scoped.filter(
    (r) =>
      (!stage || runStatus(r) === stage) && (!type || kind(r) === type) &&
      [r.id, r.case_id, r.title, kind(r)]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  return (
    <section className="panel">
      <h2>评测记录 <small>{rows.length} 条</small></h2>
      <div className="toolbar">
        <input
          aria-label="搜索任务"
          placeholder="搜索任务编号、用例或类型"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
        <select aria-label="评测类型" value={type} onChange={e=>setType(e.target.value)}>
          <option value="">全部类型</option>
          {[...new Set(scoped.map(kind))].map(x=><option key={x}>{x}</option>)}
        </select>
        <select
          aria-label="任务状态"
          value={stage}
          onChange={(e) => select(e.target.value)}
        >
          <option value="">全部状态</option>
          {[...new Set(scoped.map(runStatus))].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
        <button
          onClick={() => {
            search("");
            select("");
            setType("");
            clear();
          }}
        >
          重置
        </button>
        {filter && (filter.startsWith("pc-") ? <RouteLink to={"cases/" + filter}>返回用例</RouteLink> : <RouteLink to="cases">返回用例列表</RouteLink>)}
      </div>
      <div className="pe-table-wrap"><table className="pe-list-table pe-records-table">
        <thead>
          <tr>
            {["评测用例", "评测类型", "执行方式", "状态", "创建时间", "操作"].map(
              (x) => (
                <th key={x}>{x}</th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>
                <RouteLink className="pe-title-link" to={"runs/" + r.id}>{r.title||r.case_id}</RouteLink>
                <small className="pe-table-sub">{r.id.slice(0,11)}</small>
              </td>
              <td>{kind(r)}</td>
              <td>{r.mode==="paired"?"A/B · 每组 1 份":r.type==="template"?"单组制版":r.type==="content"?"历史单组":"历史对照"}</td>
              <td>
                <em>{runStatus(r)}</em>
              </td>
              <td>{dateLabel(r.created)}</td>
              <td>
                <button
                  className="link"
                  onClick={() =>
                    go(
                      "runs/" +
                        r.id +
                        (r.optimization_status === "confirmed" ? "/plan" : ""),
                    )
                  }
                >
                  {r.optimization_status === "confirmed"
                    ? "查看优化记录"
                    : r.has_bundle
                      ? (historicalReadOnly && !typeName[r.type] ? "查看评审" : "打开评审")
                      : "任务详情"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table></div>
      {!rows.length && <p>没有符合条件的评测记录。</p>}
    </section>
  );
}
function Results({ r }) {
  const [view, set] = useState("分歧");
  let v = r.verdict,
    h = r.review;
  const names = [
    ...(h.pages || []).map((_, i) => (i ? "内页 " + i : "封面")),
    "发布文案",
  ];
  return (
    <section className="panel">
      <h2>评审结果</h2>
      {v && !v.pages && (
        <p>
          这次 AI 评审仅记录整套选择：{choice(v.prefer)}。{v.reason}
        </p>
      )}
      {h && !h.pages && (
        <p>
          这次人工评审仅记录整套选择：{choice(h.prefer)}。{h.reason}
        </p>
      )}
      <Tabs activeTab={view} onChange={set}>
        {["人工采纳", "AI 评委", "分歧"].map((x) => (
          <Tabs.TabPane key={x} title={x} />
        ))}
      </Tabs>
      <table>
        <thead>
          <tr>
            <th>项目</th>
            {view !== "AI 评委" && <th>人工采纳</th>}
            {view !== "人工采纳" && <th>AI 评委</th>}
            {view === "分歧" && <th>对照</th>}
          </tr>
        </thead>
        <tbody>
          {names.map((n, i) => {
            const hp = [...(h.pages || []), h.copy][i],
              ap = [...(v?.pages || []), v?.copy][i];
            return (
              <tr key={n}>
                <td>{n}</td>
                {view !== "AI 评委" && <td>{choice(hp)}</td>}
                {view !== "人工采纳" && <td>{choice(ap)}</td>}
                {view === "分歧" && (
                  <td>{ap ? (hp === ap ? "一致" : "分歧") : "待阅卷"}</td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {view !== "AI 评委" && <blockquote>{h.reason}</blockquote>}
      {view !== "人工采纳" && v && (
        <>
          <p>
            整体选择　<strong>{choice(v.prefer)}</strong>
          </p>
          {v.ballots?.map((b) => (
            <details key={b.judge}>
              <summary>
                {b.judge} · {choice(b.prefer)}　
                {b.raw?.short_reason || b.reason}
              </summary>
              <p>
                {b.mapping &&
                  "此评委原票的 A/B 对应运营的 " +
                    b.mapping.A +
                    "/" +
                    b.mapping.B +
                    "。"}
              </p>
              {b.pages?.map((p, i) => (
                <p key={i}>
                  {names[i]} · {choice(p.prefer)} · {p.reason}
                </p>
              ))}
              <p>
                {b.copy &&
                  "文案 · " + choice(b.copy.prefer) + " · " + b.copy.reason}
              </p>
              <pre>{JSON.stringify(b.raw || b, null, 2)}</pre>
            </details>
          ))}
          <details>
            <summary>Darwin 计票</summary>
            <pre>{v.tally}</pre>
          </details>
        </>
      )}
      {!v && <p>AI 阅卷完成后显示分歧。</p>}
    </section>
  );
}
export const choice = (x) =>
  ({ none: "都不用", tie: "平局", split: "意见分散" })[x] || x || "待定";
function Plan({ r, act, readOnly }) {
  const { api, go } = useRuntime();
  const p = r.optimization;
  const [note, setNote] = useState("");
  return (
    <section className="panel">
      <h2>优化确认</h2>
      <p>
        {status(r.optimization_status) || "等待诊断"}　{p?.explanation}
      </p>
      {p && (
        <>
          <blockquote>{r.review.reason}</blockquote>
          <p>
            修改范围　{p.action}　{p.baseline_reason}
          </p>
          {p.hypothesis && <p>{p.hypothesis}</p>}
          {p.evidence && <p>创作证据　{p.evidence}</p>}
          {p.skill_diff && (
            <>
              <h3>创作 Skill 差异</h3>
              <Diff value={p.skill_diff} />
            </>
          )}
          {p.judge_diff && (
            <>
              <h3>评委规则差异</h3>
              <p>{p.judge_evidence}</p>
              <Diff value={p.judge_diff} />
            </>
          )}
          {p.agreement && (
            <p>
              同一批作品复评　{p.agreement.old} → {p.agreement.new} 项一致，共{" "}
              {p.agreement.denominator} 项
            </p>
          )}
          {p.expected_effect && <p>预期变化　{p.expected_effect}</p>}
          {p.confirmation?.note && <p>确认记录　{p.confirmation.note}</p>}
          {!readOnly && !p.next_run_id && (
            <label>
              确认备注（选填）
              <input
                value={note}
                maxLength={500}
                onChange={(e) => setNote(e.target.value)}
              />
            </label>
          )}
          {p.next_run_id ? (
            <button onClick={() => go("runs/" + p.next_run_id)}>
              查看下一轮
            </button>
          ) : !readOnly && (
            <button
              className="primary"
              onClick={() =>
                act(async () => {
                  let res = await api(
                    "runs/" + r.id + "/optimization/confirm",
                    { confirmation_note: note },
                  );
                  go("runs/" + res.id);
                })
              }
            >
              确认方案并创建下一轮
            </button>
          )}
        </>
      )}
      {!readOnly && r.optimization_status === "failed" && (
        <button
          onClick={() =>
            act(() => api("runs/" + r.id + "/optimization/retry", {}))
          }
        >
          重试诊断
        </button>
      )}
    </section>
  );
}
function Review({ id, act, refresh, initialMode, readOnly }) {
  const { api, go, media } = useRuntime();
  const [zoom, enlarge] = useState(null);
  const [r, setR] = useState(null),
    [index, setIndex] = useState(0),
    [sheet, setSheet] = useState(null),
    [mode, setMode] = useState(
      initialMode === "plan"
        ? "方案"
        : initialMode === "results"
          ? "结果"
          : "打标",
    ),
    [cal, setCal] = useState(""),
    [calid, setCalid] = useState(""),
    [calResult, setResult] = useState(null);
  const query = "runs/" + id;
  useEffect(() => {
    let alive = true;
    async function poll() {
      try {
        const v = await api(query);
        if (!alive) return;
        setR(v);
        if (v.bundle)
          setSheet((old) =>
            v.review?.submitted
              ? v.review
              : old ||
                v.review || {
                  pages: Array(
                    Math.max(
                      ...Object.values(v.bundle.sides).map(
                        (s) => s.images.length,
                      ),
                    ),
                  ).fill(null),
                  copy: null,
                  reason: "",
                },
          );
      } catch (e) {
        if (alive) act(() => Promise.reject(e));
      }
    }
    poll();
    const t = setInterval(poll, 2500);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [id, refresh]);
  if (!r) return <p>读取任务…</p>;
  const sides = r.bundle?.sides,
    n = sheet?.pages?.length || 0;
  let locked = r.review?.submitted,
    copy = index === n;
  const answers = sheet?.pages ? [...sheet.pages, sheet.copy] : [];
  const completed = answers.filter(Boolean).length;
  const save = (path, body) =>
    act(async () => {
      await api(query + "/" + path, body);
      let d = await api(query);
      setR(d);
      if (d.review?.submitted) {
        setSheet(d.review);
        setMode("结果");
      }
    });
  const pick = (value) => {
    const next = { ...sheet, pages: [...sheet.pages] };
    if (copy) next.copy = value;
    else next.pages[index] = value;
    setSheet(next);
  };
  return (
    <>
      <div className="line panel run-heading">
        <div className="case">
          <img src={media(r.reference.images[0])} alt="当轮参考封面" />
          <div>
            <strong>{r.title}</strong>
            <small>
              参考图 {r.reference.images.length} 张 · 评论{" "}
              {r.reference.comments?.length || 0} 条
            </small>
          </div>
        </div>
        <button onClick={() => go(readOnly && r.case_id ? "runs/by-case/" + r.case_id : "runs")}>返回执行记录</button>
        <small>
          第 {r.round} 轮 · {r.id.slice(0, 12)} · {status(r.stage)}
        </small>
      </div>

      {r.case_id?.startsWith("tx-") && (
        <p>
          <RouteLink to={"studio/" + r.case_id.slice(3)}>
            返回来源创作批次
          </RouteLink>
        </p>
      )}
      <details className="panel run-info">
        <summary>
          当轮冻结参考 · {r.reference.images.length} 张原图 ·{" "}
          {r.reference.comments?.length || 0} 条评论
        </summary>
        <p>{r.reference.body}</p>
        <div className="thumbnails">
          {r.reference.images.map((src) => (
            <img key={src} src={media(src)} alt="冻结参考" />
          ))}
        </div>
        {r.reference.comments?.map((c, i) => (
          <p key={i}>
            <b>{c.nickname}</b>　{c.content}
          </p>
        ))}
      </details>
      <details className="panel run-info">
        <summary>执行进度 · {status(r.stage)}</summary>
        <ol>
          {r.milestones?.map((m, i) => (
            <li key={i}>
              {m.label}　{dateLabel(m.time)}
            </li>
          ))}
        </ol>
      </details>
      {r.error && (
        <p role="alert">
          {r.error} {status(r.stage)}
        </p>
      )}
      {!readOnly && ["judge_failed", "judge_interrupted"].includes(r.stage) && (
        <button onClick={() => save("judge-retry", {})}>
          在原作品上重试阅卷
        </button>
      )}
      {!sides && (
        <section className="panel">
          <h3>{status(r.stage)}</h3>
          <p>两侧成图通过原件校验后，此处开放评审。</p>
        </section>
      )}
      {locked && (
        <div className="switch">
          {["打标", "结果", "方案"].map((x) => (
            <button
              className={mode === x ? "on" : ""}
              key={x}
              onClick={() => setMode(x)}
            >
              {x}
            </button>
          ))}
        </div>
      )}
      {(!locked || mode === "打标") && sides && sheet?.pages && (
        <div className="reviewgrid">
          <section className="panel">
            <div className="switch">
              <button className={!copy ? "on" : ""} onClick={() => setIndex(0)}>
                选图片
              </button>
              <button className={copy ? "on" : ""} onClick={() => setIndex(n)}>
                选文案
              </button>
            </div>
            {!copy && (
              <div className="switch">
                {[...sheet.pages.map((_, i) => (i ? "内页 " + i : "封面"))].map(
                  (name, i) => (
                    <button
                      key={i}
                      className={index === i ? "on" : ""}
                      onClick={() => setIndex(i)}
                    >
                      {name}
                    </button>
                  ),
                )}
              </div>
            )}
            <div className="pair">
              {["A", "B"].map((s) => (
                <article key={s}>
                  <h3>版本 {s}</h3>
                  {copy ? (
                    <>
                      <h3>{sides[s].title}</h3>
                      <p className="body">{sides[s].body}</p>
                    </>
                  ) : sides[s].images[index] ? (
                    <button
                      className="zoom-image"
                      aria-label={"放大 " + s + " 第 " + (index + 1) + " 页"}
                      onClick={() => enlarge(sides[s].images[index])}
                    >
                      <img
                        src={media(sides[s].images[index])}
                        alt={s + " 第 " + (index + 1) + " 页"}
                      />
                    </button>
                  ) : (
                    <p>此侧未交本页</p>
                  )}
                </article>
              ))}
            </div>
            <fieldset disabled={locked || readOnly}>
              <legend>{copy ? "采用哪份文案" : "采用哪张图"}</legend>
              {["A", "B", "none"].map((s) => (
                <label className="radio" key={s}>
                  <input
                    type="radio"
                    name="item"
                    checked={(copy ? sheet.copy : sheet.pages[index]) === s}
                    disabled={s !== "none" && !copy && !sides[s].images[index]}
                    onChange={() => pick(s)}
                  />
                  {choice(s)}
                </label>
              ))}
            </fieldset>
          </section>
          <section className="panel review-sheet">
            <div className="line">
              <h2>评审单</h2>
              <small>
                {completed} / {answers.length} 项已选
              </small>
            </div>
            <progress value={completed} max={answers.length} />
            {completed < answers.length && (
              <button
                className="link"
                onClick={() => setIndex(answers.findIndex((v) => !v))}
              >
                定位未选项
              </button>
            )}
            {[...sheet.pages, sheet.copy].map((x, i) => (
              <button
                className={"row " + (index === i ? "on" : "")}
                key={i}
                onClick={() => setIndex(i)}
              >
                {i === n ? "文案" : i ? "内页 " + i : "封面"}
                <b>{choice(x)}</b>
              </button>
            ))}
            <label>
              为什么愿意用这一版？
              <textarea
                rows="5"
                maxLength="1500"
                disabled={locked || readOnly}
                value={sheet.reason}
                onChange={(e) => setSheet({ ...sheet, reason: e.target.value })}
              />
            </label>
            {locked ? (
              <>
                <p>原票已提交 · {r.review.timing}</p>
                <button className="primary" onClick={() => setMode("方案")}>
                  查看优化方案
                </button>
              </>
            ) : !readOnly && (
              <div className="buttons">
                <button
                  onClick={() => save("review", { ...sheet, submit: false })}
                >
                  保存草稿
                </button>
                <button
                  className="primary"
                  disabled={
                    !sheet.copy ||
                    sheet.pages.includes(null) ||
                    !sheet.reason.trim()
                  }
                  onClick={() => save("feedback", sheet)}
                >
                  提交评审
                </button>
              </div>
            )}
          </section>
        </div>
      )}
      {locked && mode === "结果" && (
        <>
          <Results r={r} />
          {r.identities && (
            <section className="panel">
              <h2>揭盲与保留</h2>
              {["A", "B"].map((s) => (
                <details key={s}>
                  <summary>
                    {s} · {r.identities[s]}
                  </summary>
                  {r.production_configs?.[s] && (
                    <p>
                      内容生产 V{r.production_configs[s].number} ·{" "}
                      {r.production_configs[s].config.provider} /{" "}
                      {r.production_configs[s].config.model}　
                      <RouteLink
                        to={"content-config/" + r.production_configs[s].id}
                      >
                        查看冻结版本
                      </RouteLink>
                    </p>
                  )}
                  <pre>{r.rationales[s]}</pre>
                </details>
              ))}
              <div className="buttons">
                {!readOnly && <><button onClick={() => save("retain", { choice: "previous" })}>
                  保留对照版
                </button>
                <button onClick={() => save("retain", { choice: "candidate" })}>
                  保留实验版
                </button></>}
                {r.retained && (
                  <>
                    <a
                      href={media("/api/" + query + "/retained-skill")}
                      download="SKILL.md"
                    >
                      下载保留版
                    </a>
                    {!readOnly && <button onClick={() => save("apply", {})}>写回基础 Skill</button>}
                  </>
                )}
              </div>
              {!readOnly && <details>
                <summary>在本批作品上试评新判据</summary>
                <textarea
                  value={cal}
                  onChange={(e) => setCal(e.target.value)}
                />
                <button
                  onClick={() =>
                    act(async () =>
                      setCalid(
                        (await api(query + "/calibrate", { rule: cal })).id,
                      ),
                    )
                  }
                >
                  开始试评
                </button>
                {calid && (
                  <button
                    onClick={() =>
                      act(async () =>
                        setResult(await api(query + "/calibrate/" + calid)),
                      )
                    }
                  >
                    查看试评
                  </button>
                )}
                {calResult && (
                  <p>
                    {status(calResult.status)}{" "}
                    {JSON.stringify(calResult.agreement)}
                  </p>
                )}
                {calResult?.status === "ready" && (
                  <button
                    onClick={() => save("activate-rubric", { revision: calid })}
                  >
                    启用该判据
                  </button>
                )}
              </details>}
            </section>
          )}
        </>
      )}
      {zoom && (
        <Modal title="查看原图" close={() => enlarge(null)}>
          <img
            style={{ width: "100%" }}
            src={media(zoom)}
            alt="所选匿名作品原图"
          />
        </Modal>
      )}
      {locked && mode === "方案" && <Plan r={r} act={act} readOnly={readOnly} />}
    </>
  );
}
export function Console({
  path,
  embedded = false,
  hostSystemTabs = false,
}) {
  const { api, go } = useRuntime();
  const [state, setState] = useState({ nativeCases: [], runs: [] }),
    [catalog, setCatalog] = useState({}),
    [error, setError] = useState(""),
    [refresh, update] = useState(0);
  const [tab, id, view] = path.split("/");
  const group = evaluationMenus.find((entry) => entry.pages.includes(tab));
  const isEvaluation = group?.id === "evaluation";
  const system = group?.id === "system-config";
  const { families, error: skillError } = useSkillFamilies(catalog, system);
  const skillName = tab === "skills" && id ? decodeURIComponent(id) : "";
  const needsNativeState = isEvaluation && (hostSystemTabs || tab === "cases");
  const needsVersions = isEvaluation || group?.id === "system-config";
  useEffect(() => {
    let alive = true;
    if (!needsVersions) return;
    async function read() {
      try {
        let [s, v, native] = await Promise.all([
          isEvaluation ? api("state") : null,
          api("versions"),
          needsNativeState ? api("production/state") : null,
        ]);
        if (alive) {
          if (s) setState(native?{...s,nativeCases:native.cases,runs:[...native.runs,...s.runs].sort((a,b)=>b.created.localeCompare(a.created))}:s);
          setCatalog(v);
        }
      } catch (e) {
        if (alive) setError(e.message);
      }
    }
    read();
    const t = isEvaluation ? setInterval(read, 4500) : undefined;
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [refresh, isEvaluation, needsVersions, needsNativeState]);
  async function act(fn) {
    try {
      setError("");
      const r = await fn();
      update((v) => v + 1);
      return r;
    } catch (e) {
      setError(e.message);
    }
  }
  const caseFilter = tab === "runs" && id === "by-case" ? view : "";
  const activeTab = tab === "trial" ? "studio" : tab;
  const label = ({ "content-config": "内容生产 · 历史配置", "template-config": "模板生产 · 历史配置", judges: "AI 评委规则" })[tab]
    || (skillName && skillTitle(skillName)) || group?.tabs.find(([key]) => key === activeTab)?.[1];
  const Heading = embedded && system ? "h2" : "h1";
  const showHeading = !(embedded && hostSystemTabs && tab === "skills" && !id);
  return (
    <div className={"app" + (embedded ? " embedded" : "")}>
      {!embedded && (
        <>
          <div className="topbar">
            <b>Darwin</b>
            <span>图文评测控制台</span>
          </div>
          <aside>
            <div className="brand">本地工作区</div>
            <nav aria-label="工作区目录">
              {evaluationMenus.map((entry) => (
                <RouteLink
                  key={entry.id}
                  to={entry.route}
                  className={entry === group ? "active" : ""}
                  aria-current={entry === group ? "true" : undefined}
                >
                  {entry.title}
                </RouteLink>
              ))}
            </nav>
          </aside>
        </>
      )}
      <main>
        {showHeading && <header>
          {system && (tab !== "skills" || id) && <RouteLink className="skill-back" to="skills">‹ Skills 与规则</RouteLink>}
          {!embedded && group && group.tabs.length > 1 && (
            <small>
              {group.title}　／　{label}
            </small>
          )}
          <Heading>
            {tab === "runs" && id && !caseFilter
              ? "评审详情"
              : tab === "cases" && id?.startsWith("pc-") ? "评测用例" : label || "页面不存在"}
          </Heading>
        </header>}
        {group?.tabs.length > 1 &&
          !(hostSystemTabs && group.id === "system-config") && (
            <nav className="subnav" aria-label={group.title + "页签"}>
              {group.tabs.filter(([key])=>hostSystemTabs||key!=="attribution").map(([key, name]) => (
                <RouteLink
                  key={key}
                  to={key}
                  className={activeTab === key ? "active" : ""}
                  aria-current={activeTab === key ? "page" : undefined}
                >
                  {name}
                </RouteLink>
              ))}
            </nav>
          )}
        {system && skillError && <p role="alert">{skillError}</p>}
        {tab === "skills" && !families && !skillError && <p>正在读取 Skill…</p>}
        {tab === "skills" && !id && families && <SkillLibrary families={families} catalog={catalog} showProductionConfigs={!hostSystemTabs} />}
        {tab === "skills" && id && families && !families.has(skillName) && <p>未找到这个 Skill。</p>}
        {["content-config", "template-config"].includes(tab) && (
          <ProductionConfig
            key={tab}
            families={families}
            readOnly={hostSystemTabs}
            stage={tab.split("-")[0]}
            version={id}
            catalog={catalog}
            act={act}
          />
        )}
        {tab==="attribution" && hostSystemTabs && <Attribution key={id||"list"} id={id}/>}
        {tab === "trial" && id && (
          <BriefTrial
            key={path}
            id={id}
            results={view === "results"}
            act={act}
          />
        )}
        {tab === "studio" &&
          (id ? (
            <StudioBatch
              key={id}
              id={id}
              workbench={hostSystemTabs}
              act={act}
              runs={state.runs}
              catalog={catalog}
            />
          ) : (
            <StudioList act={act} refresh={refresh} />
          ))}
        {error && (
          <div className="error" role="alert">
            {error}
            <button onClick={() => setError("")}>关闭</button>
          </div>
        )}
        {tab === "cases" && (
          <ProductionCases cases={state.nativeCases||[]} runs={state.runs} id={id} act={act}/>
        )}
        {tab === "runs" &&
          (id?.startsWith("pr-") && hostSystemTabs ? <ProductionRun key={id} id={id} act={act}/> : id && !caseFilter ? (
            <Review
              readOnly={hostSystemTabs}
              key={path}
              id={id}
              initialMode={view}
              act={act}
              refresh={refresh}
            />
          ) : (
            <RunList
              historicalReadOnly={hostSystemTabs}
              runs={state.runs}
              filter={caseFilter}
              clear={() => go("runs")}
            />
          ))}
        {((tab === "skills" && families?.has(skillName)) || (tab === "judges" && catalog.judges)) && (
          <Versions
            hostSystemTabs={hostSystemTabs}
            key={tab + skillName}
            kind={tab}
            name={skillName}
            rows={tab === "skills" ? families.get(skillName) : catalog.judges}
            version={tab === "skills" ? view : id}
            catalog={catalog}
            act={act}
          />
        )}
        {tab === "knowledge" && (
          <Knowledge
            key={(id || "index") + (view || "")}
            initialJob={id==="card"?undefined:id}
            initialCard={id==="card"?view:undefined}
            act={act}
            refresh={refresh}
          />
        )}
      </main>
    </div>
  );
}
