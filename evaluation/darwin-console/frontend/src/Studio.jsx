import React, { useState, useEffect } from "react";
import { Diff } from "./Console.jsx";

import { useRuntime, RouteLink } from "./runtime.jsx";
const fields = { image: "封面", title: "标题", body: "正文", tags: "标签" };
const blank = { image: null, title: null, body: null, tags: null };
const choice = (s) => ({ none: "都不用", tie: "持平" })[s] || s || "未选";
const states = {
  idle: "未开始",
  running: "进行中",
  ready: "已完成",
  failed: "失败，可重试",
  interrupted: "中断，可重试",
};

export function StudioList({ act, refresh }) {
  const { api, go, media } = useRuntime();
  const [list, set] = useState(null);
  const [draws, show] = useState(null);
  useEffect(() => {
    let live = true;
    api("studio/batches")
      .then((x) => live && set(x))
      .catch((e) => live && act(() => Promise.reject(e)));
    return () => {
      live = false;
    };
  }, [refresh]);
  if (!list) return <p>正在读取创作批次…</p>;
  return (
    <>
      <div className="studio-tools">
        <p>从同一批创作卡里挑选四项内容，把采纳理由带入下一批。</p>
        {list.connected && (
          <button
            onClick={() =>
              act(async () => show((await api("studio/source")).draws))
            }
          >
            从图序选批次
          </button>
        )}
      </div>
      {draws && (
        <section className="panel">
          <div className="line">
            <h2>图序创作批次</h2>
            <button onClick={() => show(null)}>收起</button>
          </div>
          {!draws.length && (
            <p>当前连接的图序库还没有抽卡批次。抽卡完成后可在这里导入。</p>
          )}
          {draws.map((d) => (
            <div className="studio-row" key={d.draw_id}>
              <div>
                <strong>{d.title}</strong>
                {d.brief}
                <small>
                  {d.ready} / {d.total} 张可评审
                </small>
              </div>
              <button
                disabled={d.ready < 2}
                onClick={() =>
                  act(async () =>
                    go(
                      "studio/" +
                        (await api("studio/imports", { draw_id: d.draw_id }))
                          .id,
                    ),
                  )
                }
              >
                冻结并评审
              </button>
            </div>
          ))}
        </section>
      )}
      <section className="panel studio-list">
        <h2>评审批次</h2>
        {!list.batches.length && (
          <p>
            导入至少两张已完成校对准备的创作卡后，即可分别评审封面、标题、正文和标签。
          </p>
        )}
        {list.batches.map((b) => (
          <div key={b.id} className="studio-row">
            <div>
              <small>
                {b.sample ? "图序验收数据" : "图序创作批次"} · {b.count} 张卡 ·{" "}
                {b.confirmed
                  ? "下批要求已确认"
                  : b.submitted
                    ? "已提交采纳"
                    : "待盲评"}
              </small>
              <h3>{b.customer}</h3>
              <p>{b.brief}</p>
            </div>
            {b.trial_complete && (
              <RouteLink to={"trial/" + b.id + "/results"}>
                查看改前改后实测
              </RouteLink>
            )}
            <button className="primary" onClick={() => go("studio/" + b.id)}>
              {b.submitted ? "查看结果" : "进入盲评"}
            </button>
          </div>
        ))}
      </section>
    </>
  );
}

export function StudioBatch({ id, act, runs, catalog, workbench }) {
  const { api, go, media } = useRuntime();
  const base = "studio/batches/" + id;
  const [data, set] = useState(null),
    [sheet, edit] = useState(null),
    [field, focus] = useState("image");
  const [brief, setBrief] = useState(null),
    [judge, setJudge] = useState(""),
    [notice, say] = useState("");
  useEffect(() => {
    let live = true;
    async function poll() {
      try {
        const d = await api(base);
        if (live) {
          set(d);
          edit((s) =>
            d.submitted
              ? d.review
              : s || d.review || { picks: { ...blank }, reason: "" },
          );
        }
      } catch (e) {
        if (live) say(e.message);
      }
    }
    poll();
    const timer = setInterval(poll, 2200);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [base]);
  const send = (op, body, callback) =>
    act(async () => {
      const val = await api(base + "/" + op, body);
      const d = await api(base);
      set(d);
      if (d.submitted) edit(d.review);
      if (callback) callback(val);
    });
  if (!data || !sheet) return <p>{notice || "正在读取批次…"}</p>;
  const labels = Object.keys(data.cards),
    locked = data.submitted;
  const change = (v) =>
    edit({ ...sheet, picks: { ...sheet.picks, [field]: v } });
  const approved = data.handoff,
    diagnosis = data.optimization;
  const nextBrief =
    approved?.draw.brief ?? brief ?? diagnosis?.brief ?? data.suggestion ?? "";
  const related = runs.filter((r) => r.case_id === "tx-" + id);
  return (
    <>
      <div className="line">
        <RouteLink to="studio">← 创作评审</RouteLink>
        <small>
          {data.sample ? "图序验收数据" : "图序创作批次"} · {labels.length}{" "}
          张校样
        </small>
      </div>
      <h2>{data.customer}</h2>
      <section className="panel">
        <h3>本批创作要求</h3>
        <p>{data.brief}</p>
        <details>
          <summary>客户已确认的事实</summary>
          {Object.entries(data.facts || {}).map(([k, v]) => (
            <p key={k}>
              <b>{k}</b>　{String(v)}
            </p>
          ))}
        </details>
      </section>
      <section className="panel">
        <div className="line">
          <h2>{locked ? "采纳记录" : "匿名选稿"}</h2>
          <small>AI 独立评审 · {states[data.judge_status]}</small>
        </div>
        <div className="switch">
          {Object.entries(fields).map(([k, name]) => (
            <button
              key={k}
              className={field === k ? "on" : ""}
              onClick={() => focus(k)}
            >
              {name} · {choice(sheet.picks[k])}
            </button>
          ))}
        </div>
        <div className="studio-cards">
          {labels.map((k) => {
            const c = data.cards[k];
            return (
              <article
                key={k}
                className={sheet.picks[field] === k ? "chosen" : ""}
              >
                <div className="line">
                  <b>校样 {k}</b>
                  {locked && (
                    <small>
                      原卡 {"ABC"[data.origins[k].slot]} ·{" "}
                      {data.origins[k].templateName}
                    </small>
                  )}
                </div>
                {field === "image" ? (
                  <img alt={"匿名封面 " + k} src={media(c.image)} />
                ) : (
                  <p>
                    {field === "tags"
                      ? c.tags.map((t) => "#" + t).join(" ")
                      : c[field]}
                  </p>
                )}
                {!locked && (
                  <button
                    aria-pressed={sheet.picks[field] === k}
                    onClick={() => change(k)}
                  >
                    采纳 {k} 的{fields[field]}
                  </button>
                )}
              </article>
            );
          })}
        </div>
        {!locked && (
          <button
            aria-pressed={sheet.picks[field] === "none"}
            className={sheet.picks[field] === "none" ? "on" : ""}
            onClick={() => change("none")}
          >
            本项都不用
          </button>
        )}
        <label>
          为什么愿意采用这些内容
          <textarea
            value={sheet.reason}
            disabled={locked}
            maxLength={1500}
            onChange={(e) => edit({ ...sheet, reason: e.target.value })}
          />
        </label>
        <div className="buttons">
          {!locked && (
            <>
              <button
                onClick={() => send("draft", sheet, () => say("草稿已保存"))}
              >
                保存草稿
              </button>
              <button
                className="primary"
                disabled={
                  !sheet.reason.trim() ||
                  Object.values(sheet.picks).some((v) => !v)
                }
                onClick={() =>
                  send("review", sheet, () => say("采纳记录已提交"))
                }
              >
                提交采纳
              </button>
            </>
          )}
          {["idle", "failed", "interrupted"].includes(data.judge_status) && (
            <>
              {data.judge_status === "idle" && (
                <select
                  aria-label="批次评委版本"
                  value={judge || catalog.default_judge || ""}
                  onChange={(e) => setJudge(e.target.value)}
                >
                  {(catalog.judges || []).map((v) => (
                    <option key={v.id} value={v.id}>
                      评委 V{v.number}
                    </option>
                  ))}
                </select>
              )}
              <button
                onClick={() =>
                  send("judge", {
                    judge_version: judge || catalog.default_judge,
                  })
                }
              >
                {data.judge_status === "idle" ? "启动 AI 评审" : "重试 AI 评审"}
              </button>
            </>
          )}
        </div>
      </section>
      {notice && <p role="status">{notice}</p>}
      {locked && (
        <>
          <section className="panel">
            <h2>人工与 AI 分歧</h2>
            {data.verdict && data.judge_order && (
              <small>
                表中选项已对齐。评委原话的代号对应本页校样：
                {Object.entries(data.judge_order)
                  .map(([a, b]) => a + " → " + b)
                  .join("，")}
              </small>
            )}
            {data.verdict ? (
              <table>
                <thead>
                  <tr>
                    {["分项", "人工", "AI", "评委理由"].map((x) => (
                      <th key={x}>{x}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(fields).map(([k, n]) => (
                    <tr key={k}>
                      <td>{n}</td>
                      <td>{choice(sheet.picks[k])}</td>
                      <td>
                        <b>{choice(data.verdict[k].prefer)}</b>
                      </td>
                      <td>{data.verdict[k].reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p>人工票已保存。AI 完成后会在这里逐项对照。</p>
            )}
          </section>
          <section className="panel">
            <h2>下一批创作要求</h2>
            {data.verdict && !approved && !diagnosis && (
              <button
                disabled={data.optimization_status === "running"}
                onClick={() => send("optimize", {})}
              >
                {data.optimization_status === "running"
                  ? "正在分析原稿和采纳理由"
                  : "根据分歧起草修改"}
              </button>
            )}
            {diagnosis && (
              <>
                <p>{diagnosis.evidence}</p>
                <details>
                  <summary>查看 AI 建议与原要求的差异</summary>
                  <Diff value={diagnosis.diff} />
                </details>
                {!approved && brief !== null && (
                  <button onClick={() => setBrief(null)}>使用 AI 建议</button>
                )}
              </>
            )}
            <label>
              带回同一创作会话的要求
              <textarea
                rows={4}
                value={nextBrief}
                disabled={!!approved}
                maxLength={10000}
                onChange={(e) => setBrief(e.target.value)}
              />
            </label>
            {approved ? (
              <>
                <p>
                  {approved.compose
                    ? "四项来源已映射到图序原卡。"
                    : "含有未采纳项，本次仅返回再创作要求。"}
                  {data.receipts.draw
                    ? "图序已接收下一批。"
                    : "已确认，等待图序接收。"}{" "}
                </p>
                {approved.compose && (
                  <details>
                    <summary>查看采纳组合稿</summary>
                    <div className="picked-post">
                      <img
                        alt="采纳的封面"
                        src={media(data.cards[sheet.picks.image].image)}
                      />
                      <div>
                        <h3>{data.cards[sheet.picks.title].title}</h3>
                        <p>{data.cards[sheet.picks.body].body}</p>
                        <small>
                          {data.cards[sheet.picks.tags].tags
                            .map((t) => "#" + t)
                            .join(" ")}
                        </small>
                      </div>
                    </div>
                  </details>
                )}
                {approved.brief_diff && (
                  <details>
                    <summary>已确认要求的差异</summary>
                    <Diff value={approved.brief_diff} />
                  </details>
                )}
                <a
                  download={"图序回写-" + id + ".json"}
                  href={media("/api/" + base + "/handoff")}
                >
                  下载回写单
                </a>
                {!data.sample && !data.receipts?.draw && (
                  <button
                    className="primary"
                    onClick={() =>
                      send("deliver", {}, () => say("下一批已进入当前创作会话"))
                    }
                  >
                    保存到工作台并生成下一批
                  </button>
                )}
                {data.receipts?.draw && (
                  <p>
                    {data.receipts.compose && (
                      <a href={"#record/" + data.receipts.compose.recordId}>
                        查看组合稿
                      </a>
                    )}
                    　
                    <a
                      href={
                        "#studio/" +
                        data.session_id +
                        "/" +
                        data.receipts.draw.drawId
                      }
                    >
                      回到创作会话查看下一批
                    </a>
                  </p>
                )}
                {data.preview_available && !data.preview_receipts?.draw && (
                  <div className="buttons">
                    <button
                      onClick={() =>
                        send("preview-delivery", {}, () => say(""))
                      }
                    >
                      在图序验证副本执行回写
                    </button>
                    <small>在隔离库保存组合稿、排入下一批三张卡。</small>
                  </div>
                )}
                {data.preview_receipts?.draw && (
                  <div className="receipt">
                    <b>验证副本已接收</b>
                    {data.preview_receipts.compose && (
                      <small>
                        组合稿 {data.preview_receipts.compose.recordId}
                      </small>
                    )}
                    <small>
                      下一批 {data.preview_receipts.draw.drawId} ·{" "}
                      {data.preview_receipts.draw.jobIds.length} 张卡
                      {data.trial_child ? "已生成" : "已入队"}
                    </small>
                  </div>
                )}
                {data.trial_ready && (
                  <p>
                    <RouteLink to={"trial/" + id}>
                      进入修改前后对照盲评
                    </RouteLink>
                  </p>
                )}
                {data.trial_child && (
                  <p>
                    <RouteLink to={"studio/" + data.trial_child.id}>
                      查看下一批实际校样
                    </RouteLink>
                  </p>
                )}
                {(data.next_batches || []).map((key) => (
                  <p key={key}>
                    <RouteLink to={"studio/" + key}>进入下一批评审</RouteLink>
                  </p>
                ))}
                {data.receipts.compose && (
                  <small>组合稿 {data.receipts.compose.recordId}</small>
                )}
                {data.receipts.draw && (
                  <small>下一批 {data.receipts.draw.drawId}</small>
                )}
              </>
            ) : (
              <button
                className="primary"
                disabled={
                  !data.verdict ||
                  !nextBrief.trim() ||
                  data.optimization_status === "running"
                }
                onClick={() =>
                  send("confirm", { brief: nextBrief }, () =>
                    say("已生成回写单"),
                  )
                }
              >
                确认要求并生成回写单
              </button>
            )}
          </section>
          <section className="panel">
            <h2>验证和复用</h2>
            <div className="buttons">
              {workbench && !data.sample && data.customer_id && data.brief ? (
                <button onClick={() => act(async () => {
                  const item = await api("production/cases", {
                    type: "content", customerId: data.customer_id, brief: data.brief,
                  });
                  go("cases/" + item.id);
                })}>用此客户和要求创建内容用例</button>
              ) : <RouteLink to="cases/content">查看内容评测用例</RouteLink>}
              <button
                onClick={() =>
                  data.knowledge_job
                    ? go("knowledge/" + data.knowledge_job.id)
                    : send("knowledge", {}, (v) => go("knowledge/" + v.id))
                }
              >
                {data.knowledge_job ? "查看知识提案" : "从采纳理由提取知识"}
              </button>
            </div>
            {related.map((r) => (
              <p key={r.id}>
                <RouteLink to={"runs/" + r.id}>
                  查看第 {r.round} 轮版本实验
                </RouteLink>
              </p>
            ))}
          </section>
        </>
      )}
      {data.parent && (
        <RouteLink to={"studio/" + data.parent}>查看上一批采纳理由</RouteLink>
      )}
    </>
  );
}
