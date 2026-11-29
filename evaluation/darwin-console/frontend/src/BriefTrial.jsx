import React, { useEffect, useState } from "react";
import { useRuntime, RouteLink } from "./runtime.jsx";
const fields = { image: "封面", title: "标题", body: "正文", tags: "标签" };
const words = {
  before: "原要求",
  after: "修改后",
  tie: "持平",
  none: "都不用",
  split: "意见分散",
};
export function BriefTrial({ id, act, results }) {
  const { api, media } = useRuntime();
  const [data, set] = useState(null),
    [index, select] = useState(0),
    [report, show] = useState(null),
    [sheet, edit] = useState(null),
    [reason, write] = useState(""),
    [error, fail] = useState("");
  const base = "studio/batches/" + id + "/trial";
  useEffect(() => {
    let live = true;
    async function load() {
      try {
        const d = await api(base);
        if (!live) return;
        set(d);
        if (d.review) {
          edit(d.review.pairs);
          write(d.review.reason);
        } else edit((old) => old || d.pairs.map(() => ({})));
        if (results && d.judged) {
          const result = await api(base + "/results");
          if (live) show(result);
        }
      } catch (e) {
        if (live) fail(e.message);
      }
    }
    load();
    const timer = setInterval(load, 4500);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [id, results]);
  if (!data || !sheet) return <p>{error || "正在读取对照作品…"}</p>;
  const pair = data.pairs[index],
    fixed = !!data.review;
  return (
    <>
      <div className="line">
        <RouteLink to={"studio/" + id}>← 上轮采纳与创作要求</RouteLink>
        <small>{data.customer} · 三组同卡位对照</small>
      </div>
      <h2>创作要求对照盲评</h2>
      <div className="switch">
        {data.pairs.map((p, i) => (
          <button
            className={i === index ? "on" : ""}
            key={i}
            onClick={() => select(i)}
          >
            {p.focus}
          </button>
        ))}
      </div>
      <div className="pair">
        {Object.entries(pair.cards).map(([k, c]) => (
          <article key={k} className="panel">
            <h3>校样 {k}</h3>
            <img
              className="trial-cover"
              src={media(c.image)}
              alt={"校样 " + k + " 封面"}
            />
            <h3>{c.title}</h3>
            <p>{c.body}</p>
            <small>{c.tags.map((s) => "#" + s).join(" ")}</small>
          </article>
        ))}
      </div>
      <section className="panel">
        <h3>本卡位的选择</h3>
        {Object.entries(fields).map(([f, label]) => (
          <div className="studio-row" key={f}>
            <div>
              <strong>{label}</strong>
              <small>{data.criteria[f]}</small>
            </div>
            <div className="buttons">
              {["A", "B", "tie", "none"].map((k) => (
                <button
                  key={k}
                  disabled={fixed || !!report}
                  aria-pressed={sheet[index][f] === k}
                  className={sheet[index][f] === k ? "on" : ""}
                  onClick={() =>
                    edit(
                      sheet.map((row, n) =>
                        n === index ? { ...row, [f]: k } : row,
                      ),
                    )
                  }
                >
                  {words[k] || k}
                </button>
              ))}
            </div>
          </div>
        ))}
        <label>
          采纳理由
          <textarea
            value={reason}
            onChange={(e) => write(e.target.value)}
            disabled={fixed || !!report}
          />
        </label>
        {!fixed && !report && (
          <button
            disabled={
              !reason.trim() ||
              sheet.some((row) => Object.keys(row).length !== 4)
            }
            onClick={() =>
              act(async () => {
                await api(base + "/review", { pairs: sheet, reason });
                set(await api(base));
              })
            }
          >
            提交三组盲评
          </button>
        )}
        {fixed && <p>本轮人工票已保存。</p>}
      </section>
      <section className="panel">
        <h2>独立 AI 盲评结果</h2>
        {!report ? (
          <button
            disabled={!data.judged}
            onClick={() => act(async () => show(await api(base + "/results")))}
          >
            {data.judged ? "查看结果并揭盲" : "正在独立阅卷"}
          </button>
        ) : (
          <>
            <table>
              <thead>
                <tr>
                  {[
                    "分项",
                    "修改后胜",
                    "原要求胜",
                    "持平",
                    "都不用",
                    "分散",
                  ].map((s) => (
                    <th key={s}>{s}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Object.entries(fields).map(([f, label]) => (
                  <tr key={f}>
                    <td>{label}</td>
                    {["after", "before", "tie", "none", "split"].map((k) => (
                      <td key={k}>{report.totals[f][k] || 0}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            <h3>
              {pair.focus} · A 为{words[report.versions[index].A]}，B 为
              {words[report.versions[index].B]}
            </h3>
            {Object.entries(report.rows[index].fields).map(([f, v]) => (
              <details key={f}>
                <summary>
                  {fields[f]} · {words[v.winner]}
                </summary>
                {v.evidence.map((e, i) => (
                  <p key={i}>
                    评委 {i + 1}（原票 A 为{words[e.order.A]}，B 为
                    {words[e.order.B]}） · {words[e.choice]}
                    <br />
                    {e.reason}
                  </p>
                ))}
              </details>
            ))}
            <p>
              <RouteLink to={"studio/" + report.next_batch_id}>
                查看修改后实际生成的三张卡
              </RouteLink>
            </p>
          </>
        )}
      </section>
    </>
  );
}
