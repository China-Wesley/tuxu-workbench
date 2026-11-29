import React, { useState, useEffect } from "react";
import { Diff, status } from "./Console.jsx";
import { useRuntime } from "./runtime.jsx";
import {
  KnowledgeBrowser,
  stages as labels,
  sourceTypes,
} from "./KnowledgeBrowser.jsx";

const blankDraft = () => ({ id: "", title: "", stage: "cover", body: "" });
const blankSource = () => ({
  source_type: "material",
  source_title: "",
  locator: "",
  material: "",
});
function SourceInputs({ source, update }) {
  function field(k, label, type = "text") {
    return (
      <label key={k}>
        {label}
        <input
          type={type}
          min={type === "number" ? 0 : undefined}
          value={source[k] ?? ""}
          onChange={(e) => {
            const value = e.target.value;
            update({
              ...source,
              [k]:
                type === "number"
                  ? value === ""
                    ? undefined
                    : Number(value)
                  : value,
            });
          }}
        />
      </label>
    );
  }
  return (
    <>
      <label>
        资料类型
        <select
          value={source.source_type}
          onChange={(e) =>
            update({
              ...source,
              asset_id: undefined,
              placement_id: undefined,
              window: undefined,
              impressions: undefined,
              clicks: undefined,
              source_type: e.target.value,
              source_title: source.source_title,
              locator: source.locator,
              material: source.material,
            })
          }
        >
          {["material", "historical_asset", "ad_report", "operator_review"].map(
            (k) => (
              <option key={k} value={k}>
                {sourceTypes[k]}
              </option>
            ),
          )}
        </select>
      </label>
      {field("source_title", "来源名称")}
      {field("locator", "原始资料位置（文件、行号或单元格）")}
      {["historical_asset", "ad_report"].includes(source.source_type) &&
        field("asset_id", "素材标识")}
      {source.source_type === "ad_report" && (
        <>
          {field("placement_id", "投放标识")}
          {field("window", "统计窗口")}
          {field("impressions", "曝光次数（选填）", "number")}
          {field("clicks", "点击次数（选填）", "number")}
        </>
      )}
      <label>
        材料原文
        <textarea
          rows="5"
          value={source.material}
          onChange={(e) => update({ ...source, material: e.target.value })}
        />
      </label>
    </>
  );
}
export function Knowledge({ act, refresh, initialJob, initialCard }) {
  const { api } = useRuntime();
  const [source, updateSource] = useState(blankSource),
    [proposal, setProposal] = useState(null);
  const [tab, setTab] = useState(initialJob ? "审核建议" : "知识目录"),
    [g, graph] = useState({ nodes: [], edges: [] }),
    [selected, choose] = useState(initialCard || ""),
    [jobs, setJobs] = useState([]),
    [runs, setRuns] = useState([]),
    [id, setId] = useState(initialJob || ""),
    [job, setJob] = useState(null),
    [marks, setMarks] = useState([]),
    [fb, F] = useState(""),
    [draft, D] = useState(blankDraft);
  useEffect(() => {
    let live = true;
    api("knowledge/structure")
      .then((gr) => {
        if (live) {
          graph(gr);
          choose((x) =>
            gr.nodes.some((n) => n.id === x)
              ? x
              : gr.edges.find(
                  (e) =>
                    e.kind === "导航" &&
                    gr.nodes.some(
                      (n) =>
                        n.id === e.target &&
                        n.kind === "card" &&
                        n.status === "active",
                    ),
                )?.target ||
                gr.nodes[0]?.id ||
                "",
          );
        }
      })
      .catch((e) => act(() => Promise.reject(e)));
    return () => {
      live = false;
    };
  }, [refresh]);
  useEffect(() => {
    if (tab !== "审核建议") return;
    let live = true;
    Promise.all([api("knowledge/workflow"), api("knowledge/review-sources")])
      .then(([result, sources]) => {
        if (live) {
          setJobs(result.jobs);
          setRuns(sources);
        }
      })
      .catch((e) => {
        if (live) act(() => Promise.reject(e));
      });
    return () => {
      live = false;
    };
  }, [tab, refresh]);

  useEffect(() => {
    setMarks([]);
    setJob(null);
    if (!id || tab !== "审核建议") return;
    let live = true;
    const read = () =>
      api("knowledge/workflow/jobs/" + id)
        .then((j) => {
          if (live) setJob(j);
        })
        .catch((e) => {
          if (live)
            setJob({
              source: { title: "作业读取失败" },
              status: "failed",
              error: e.message,
            });
        });
    read();
    const t = setInterval(read, 2000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [id, tab]);
  const browse = () => {
    setTab("知识目录");
    setProposal(null);
  };
  const propose = (n) => {
    setProposal({
      id: n.id,
      revision: n.revision,
      after: n.body,
      quote: "",
      reason: "",
      scope: "",
      ...blankSource(),
    });
    setTab("修订");
  };
  return (
    <>
      <div className="switch knowledge-tabs">
        {["知识目录", "关系图谱"].map((t) => (
          <button
            className={
              (tab === "关系图谱" ? "关系图谱" : "知识目录") === t ? "on" : ""
            }
            key={t}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      {["知识目录", "关系图谱"].includes(tab) && (
        <KnowledgeBrowser
          graph={g}
          graphMode={tab === "关系图谱"}
          selected={selected}
          choose={choose}
          create={() => {
            D(blankDraft());
            setTab("草稿");
          }}
          edit={(n) => {
            if (n.status === "draft") {
              D(n);
              setTab("草稿");
            } else propose(n);
          }}
        />
      )}
      {tab === "修订" && proposal && (
        <section className="panel form-panel">
          <div className="line">
            <h2>修订与发布审核</h2>
            <button onClick={browse}>返回目录</button>
          </div>
          <label>
            候选正文
            <textarea
              rows="6"
              value={proposal.after}
              onChange={(e) =>
                setProposal({ ...proposal, after: e.target.value })
              }
            />
          </label>
          <SourceInputs
            source={proposal}
            update={(values) => setProposal({ ...proposal, ...values })}
          />
          {[
            ["quote", "逐字证据"],
            ["reason", "改动理由"],
            ["scope", "适用范围"],
          ].map(([k, t]) => (
            <label key={k}>
              {t}
              <input
                value={proposal[k]}
                onChange={(e) =>
                  setProposal({ ...proposal, [k]: e.target.value })
                }
              />
            </label>
          ))}
          <button
            className="primary"
            onClick={() =>
              act(async () => {
                const job = await api("knowledge/proposals", proposal);
                setId(job.id);
                setJob(job);
                setTab("审核建议");
              })
            }
          >
            生成差异并审核
          </button>
        </section>
      )}
      {tab === "审核建议" && (
        <div className="twocol">
          <section className="panel">
            <h2>提交知识来源</h2>
            <label>
              已提交的运营理由
              <select value={fb} onChange={(e) => F(e.target.value)}>
                <option value="">粘贴自有材料</option>
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.title} · {r.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            {!fb && <SourceInputs source={source} update={updateSource} />}
            <button
              className="primary"
              onClick={() =>
                act(async () =>
                  setId(
                    (
                      await api(
                        "knowledge/workflow/jobs",
                        fb ? { feedback_id: fb } : source,
                      )
                    ).id,
                  ),
                )
              }
            >
              提取建议
            </button>
            <h3>作业记录</h3>
            {jobs.map((j) => (
              <button className="row" key={j.id} onClick={() => setId(j.id)}>
                {j.id.slice(0, 12)}
                <small>{status(j.status)}</small>
              </button>
            ))}
          </section>
          <section className="panel">
            <h2>审核建议</h2>
            {job ? (
              <>
                <p>
                  {job.source.title} · {status(job.status)}
                </p>
                {job.error && <p className="error">{job.error}</p>}
                {job.proposals?.length === 0 && (
                  <p>本次未提取到有证据的建议。</p>
                )}
                {job.proposals?.map((p) => (
                  <article key={p.id}>
                    <label className="radio">
                      <input
                        type="checkbox"
                        checked={
                          job.status === "applied"
                            ? job.selected_ids.includes(p.id)
                            : marks.includes(p.id)
                        }
                        disabled={job.status !== "ready"}
                        onChange={(e) =>
                          setMarks(
                            e.target.checked
                              ? [...marks, p.id]
                              : marks.filter((x) => x !== p.id),
                          )
                        }
                      />
                      {p.title}
                    </label>
                    <blockquote>
                      第 {p.line}–{p.end_line} 行　{p.quote}
                    </blockquote>
                    <p>
                      {p.reason} · {p.scope}
                    </p>
                    <Diff value={p.diff} />
                  </article>
                ))}
                {job.status === "ready" && (
                  <button
                    disabled={!marks.length}
                    onClick={() =>
                      act(async () =>
                        setJob(
                          await api(
                            "knowledge/workflow/jobs/" + id + "/apply",
                            { revision: job.revision, selected_ids: marks },
                          ),
                        ),
                      )
                    }
                  >
                    发布所选建议
                  </button>
                )}
              </>
            ) : (
              <p>请选择提取作业。</p>
            )}
          </section>
        </div>
      )}
      {tab === "草稿" && (
        <section className="panel">
          <div className="line">
            <h2>编辑知识草稿</h2>
            <div className="buttons">
              <button onClick={() => setTab("审核建议")}>从材料提取</button>
              <button onClick={browse}>返回目录</button>
            </div>
          </div>
          {[
            ["卡片 ID", "id"],
            ["标题", "title"],
            ["正文", "body"],
          ].map(([label, k]) => (
            <label key={k}>
              {label}
              <textarea
                rows={k === "body" ? 7 : 1}
                readOnly={k === "id" && !!draft.revision}
                value={draft[k]}
                onChange={(e) => D({ ...draft, [k]: e.target.value })}
              />
            </label>
          ))}
          <label>
            生产环节
            <select
              value={draft.stage}
              onChange={(e) => D({ ...draft, stage: e.target.value })}
            >
              {Object.entries(labels).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <button
            onClick={() =>
              act(async () =>
                D({ ...draft, ...(await api("knowledge/draft", draft)) }),
              )
            }
          >
            保存草稿
          </button>
          {draft.revision && (
            <button onClick={() => propose(draft)}>提交发布审核</button>
          )}
        </section>
      )}
    </>
  );
}
