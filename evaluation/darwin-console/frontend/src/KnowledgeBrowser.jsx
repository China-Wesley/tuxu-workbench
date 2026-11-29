import React, { useEffect, useRef, useState } from "react";
import {
  IconArchive,
  IconBook,
  IconCheckCircle,
  IconCompass,
  IconDown,
  IconFolder,
  IconImage,
  IconPen,
  IconPlus,
  IconRight,
  IconSearch,
  IconList,
} from "@arco-design/web-react/icon";
import { RouteLink, useRuntime } from "./runtime.jsx";

export const stages = {
  topic: "选题策划",
  cover: "封面设计",
  inner: "内页编排",
  copy: "标题与正文",
  review: "校对与复盘",
};
export const sourceTypes = {
  material: "运营材料",
  method_reference: "公开方法",
  editorial: "原创编辑笔记",
  historical_asset: "历史素材",
  ad_report: "投放数据",
  operator_review: "运营评审",
};
const questions = {
  topic: "要回答哪一个读者问题？",
  cover: "缩略图能看清对象和承诺吗？",
  inner: "这页新增了什么可用信息？",
  copy: "标题与正文能兑现图片的承诺吗？",
  review: "事实、素材和成品能逐项对应吗？",
};
const types = { card: "知识卡", navigation: "导航页", source: "资料出处" };
const directory = (n) =>
  n.kind === "card" ? "wiki/xhs/" + n.directory : types[n.kind];
const section = (n) => (n.kind === "card" ? stages[n.stage] : types[n.kind]);

function KnowledgeGraph({ graph, selected, choose }) {
  const [kind, filter] = useState(""),
    [relation, edgeFilter] = useState(""),
    [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef(null);
  const nodes = graph.nodes.filter((n) => !kind || kind === n.kind);
  const points = {};
  const columns = Math.max(1, Math.ceil(Math.sqrt(nodes.length)));
  const w = Math.max(620, columns * 155),
    h = Math.max(380, Math.ceil(nodes.length / columns) * 90);
  const nav = nodes.filter((n) => n.kind === "navigation"),
    outer = nodes.filter((n) => n.kind !== "navigation");
  const sorted = [
    ...outer.filter((n) => n.kind === "card"),
    ...outer.filter((n) => n.kind === "source"),
  ];
  sorted.forEach((n, i) => {
    const angle = (2 * Math.PI * i) / sorted.length - Math.PI / 2;
    points[n.id] = {
      x: w / 2 + Math.cos(angle) * (w / 2 - 98),
      y: h / 2 + Math.sin(angle) * (h / 2 - 45),
    };
  });
  nav.forEach((n, i) => {
    points[n.id] = { x: w / 2, y: h / 2 + i * 35 };
  });
  const edges = graph.edges.filter(
    (e) =>
      points[e.source] &&
      points[e.target] &&
      (!relation || relation === e.kind),
  );
  const active = !!points[selected],
    adjacent = (e) => e.source === selected || e.target === selected;
  const near = new Set([
    selected,
    ...edges.filter(adjacent).flatMap((e) => [e.source, e.target]),
  ]);
  const zoom = (f) =>
    setView((v) => ({ ...v, k: Math.min(4, Math.max(0.3, v.k * f)) }));
  return (
    <section className="panel graph-pane">
      <h2>
        全库图谱{" "}
        <small>
          {graph.nodes.length} 个节点 · {graph.edges.length} 条关系
        </small>
      </h2>
      <div className="toolbar">
        <select
          aria-label="节点类型"
          value={kind}
          onChange={(e) => filter(e.target.value)}
        >
          <option value="">全部节点</option>
          {Object.entries(types).map(([v, t]) => (
            <option key={v} value={v}>
              {t}
            </option>
          ))}
        </select>
        <select
          aria-label="关系类型"
          value={relation}
          onChange={(e) => edgeFilter(e.target.value)}
        >
          <option value="">全部关系</option>
          {["导航", "关联", "出处"].map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
      </div>
      <svg
        aria-label="全库关系图"
        viewBox={`0 0 ${w} ${h}`}
        onWheel={(e) => zoom(e.deltaY < 0 ? 1.08 : 0.93)}
        onPointerDown={(e) => {
          if (e.target.closest("[role=button]")) return;
          const matrix = e.currentTarget.getScreenCTM();
          drag.current = {
            sx: e.clientX,
            sy: e.clientY,
            x: view.x,
            y: view.y,
            scale: matrix?.a || 1,
          };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (d)
            setView((v) => ({
              ...v,
              x: d.x + (e.clientX - d.sx) / d.scale,
              y: d.y + (e.clientY - d.sy) / d.scale,
            }));
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
      >
        <g
          transform={`translate(${w / 2 + view.x} ${h / 2 + view.y}) scale(${view.k}) translate(${-w / 2} ${-h / 2})`}
        >
          {edges.map((e) => (
            <line
              key={e.source + ":" + e.kind + ":" + e.target}
              x1={points[e.source].x}
              y1={points[e.source].y}
              x2={points[e.target].x}
              y2={points[e.target].y}
              stroke={adjacent(e) ? "#4864a8" : "#a7afc0"}
              opacity={active && !adjacent(e) ? 0.23 : 1}
              strokeDasharray={e.kind === "出处" ? "5 4" : undefined}
            />
          ))}
          {nodes.map((n) => (
            <g
              key={n.id}
              role="button"
              tabIndex={0}
              aria-label={types[n.kind] + " · " + n.title}
              onClick={() => choose(n.id)}
              onKeyDown={(e) => {
                if (["Enter", " "].includes(e.key)) {
                  e.preventDefault();
                  choose(n.id);
                }
              }}
              transform={`translate(${points[n.id].x} ${points[n.id].y})`}
              opacity={active && !near.has(n.id) ? 0.24 : 1}
            >
              <title>{n.title}</title>
              <rect
                x="-73"
                y="-12"
                width="146"
                height="45"
                fill="transparent"
              />
              <circle
                r={n.id === selected ? 9 : 6}
                fill={
                  { card: "#4168be", navigation: "#8059a8", source: "#be8542" }[
                    n.kind
                  ]
                }
                stroke="white"
                strokeWidth="2"
              />
              <text textAnchor="middle" y="24">
                {n.title.length > 15 ? n.title.slice(0, 14) + "…" : n.title}
              </text>
            </g>
          ))}
        </g>
      </svg>
      <div className="line">
        <small>
          显示 {nodes.length} 个节点 · {edges.length} 条关系
        </small>
        <div className="buttons">
          <button onClick={() => zoom(1.2)}>放大</button>
          <button onClick={() => zoom(1 / 1.2)}>缩小</button>
          <button onClick={() => setView({ x: 0, y: 0, k: 1 })}>复位</button>
        </div>
      </div>
    </section>
  );
}

function CardText({ body, graph, choose }) {
  const lines = body.split("\n").filter((l) => !l.trim().startsWith("<!--"));
  function inline(line) {
    return line.split(/(\[\[[^\]]+\]\]|\*\*[^*]+\*\*)/g).map((s, i) => {
      if (s.startsWith("**")) return <b key={i}>{s.slice(2, -2)}</b>;
      if (!s.startsWith("[[")) return s;
      const [id, name] = s.slice(2, -2).split("|"),
        node = graph.nodes.find((n) => n.id === id);
      return node ? (
        <button key={i} className="link" onClick={() => choose(id)}>
          {name || node.title}
        </button>
      ) : (
        s
      );
    });
  }
  return (
    <div className="card-text">
      {lines.map((line, i) => {
        if (/^#{1,6} /.test(line))
          return <h3 key={i}>{inline(line.replace(/^#+ /, ""))}</h3>;
        if (line.startsWith("> "))
          return <blockquote key={i}>{inline(line.slice(2))}</blockquote>;
        return line.trim() ? (
          <p key={i}>{inline(line.replace(/^[-*] /, "• "))}</p>
        ) : null;
      })}
    </div>
  );
}

const chapterIcons = {
  topic: IconCompass,
  cover: IconImage,
  inner: IconBook,
  copy: IconPen,
  review: IconCheckCircle,
};

function orderedNodes(graph) {
  const order = new Map(
    graph.edges.filter((e) => e.kind === "导航").map((e, i) => [e.target, i]),
  );
  return [...graph.nodes].sort(
    (a, b) =>
      (order.get(a.id) ?? Infinity) - (order.get(b.id) ?? Infinity) ||
      a.title.localeCompare(b.title, "zh-CN"),
  );
}

function HandbookIndex({ nodes, selected, choose, create }) {
  const [mode, setMode] = useState("stage");
  const [query, search] = useState("");
  const groupOf = (n) =>
    n.kind === "card" ? (mode === "stage" ? n.stage : directory(n)) : n.kind;
  const current = nodes.find((n) => n.id === selected);
  const currentGroup = current ? groupOf(current) : "topic";
  const [expanded, expand] = useState(currentGroup);
  useEffect(() => expand(currentGroup), [currentGroup, selected, mode]);
  const term = query.trim().toLocaleLowerCase();
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const matches = (n) =>
    !term ||
    [
      n.title,
      n.body,
      n.locator,
      n.material,
      sourceTypes[n.source_type],
      n.asset_id,
      n.placement_id,
      ...(n.tags || []),
      ...(n.evidence || []).flatMap((id) => [
        id,
        byId.get(id)?.title,
        byId.get(id)?.locator,
      ]),
    ]
      .filter(Boolean)
      .join(" ")
      .toLocaleLowerCase()
      .includes(term);
  const cards = nodes.filter((n) => n.kind === "card");
  const chapters =
    mode === "stage"
      ? Object.keys(stages)
      : [...new Set(cards.map(groupOf))].sort();
  const visible = nodes.filter(matches);
  const groupTitle = (k) => stages[k] || types[k] || k;

  function chapter(key) {
    const entries = visible.filter((n) => groupOf(n) === key);
    if (!entries.length) return null;
    const title = groupTitle(key);
    const Icon =
      chapterIcons[key] ||
      (key === "source"
        ? IconArchive
        : key === "navigation"
          ? IconList
          : IconFolder);
    const open = !!term || expanded === key;
    return (
      <div
        key={key}
        className={"chapter" + (currentGroup === key ? " current" : "")}
      >
        <button
          className="chapter-toggle"
          aria-expanded={open}
          onClick={() => {
            if (term) {
              search("");
              expand(key);
            } else expand(open ? null : key);
          }}
        >
          <Icon aria-hidden />
          <span>{title}</span>
          <small>{entries.length}</small>
          {open ? <IconDown aria-hidden /> : <IconRight aria-hidden />}
        </button>
        {open && (
          <div className="chapter-articles">
            {entries.map((n) => (
              <button
                key={n.id}
                className={
                  "article-link" + (n.id === selected ? " selected" : "")
                }
                aria-current={n.id === selected ? "page" : undefined}
                onClick={() => choose(n.id)}
              >
                <span>{n.title}</span>
                {n.status === "draft" && <small>草稿</small>}
              </button>
            ))}
          </div>
        )}
      </div>
    );
  }
  return (
    <section className="panel catalog-pane" aria-label="手册目录">
      <div className="handbook-heading">
        <h2>
          <IconBook aria-hidden />
          创作手册
        </h2>
        <button
          className="new-note"
          onClick={create}
          aria-label="新建知识"
          title="新建知识"
        >
          <IconPlus aria-hidden />
        </button>
      </div>
      <div className="catalog-search">
        <IconSearch aria-hidden />
        <input
          type="search"
          aria-label="检索知识"
          placeholder="搜索知识或出处"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
      </div>
      <div className="catalog-mode">
        {[
          ["stage", "按生产环节"],
          ["folder", "按文件夹"],
        ].map(([key, label]) => (
          <button
            key={key}
            aria-pressed={mode === key}
            onClick={() => setMode(key)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="chapters">{chapters.map(chapter)}</div>
      {visible.some((n) => n.kind !== "card") && (
        <div className="catalog-reference">
          {["navigation", "source"].map(chapter)}
        </div>
      )}
      {!visible.length && (
        <p className="empty-search">
          没有找到「{query}」
          <button className="link" onClick={() => search("")}>
            清除搜索
          </button>
        </p>
      )}
    </section>
  );
}

export function KnowledgeBrowser({
  graph,
  graphMode,
  selected,
  choose,
  create,
  edit,
}) {
  const { api } = useRuntime();
  const [trace, setUsage] = useState(null);
  const usage = trace?.id === selected ? trace.usage : [];
  const [usageError, setUsageError] = useState("");
  useEffect(() => {
    let live = true;
    setUsage(null);
    setUsageError("");
    if (selected)
      api("knowledge/document?id=" + encodeURIComponent(selected))
        .then((d) => {
          if (live) setUsage({ id: d.id, usage: d.usage || [] });
        })
        .catch((e) => {
          if (live) setUsageError(e.message);
        });
    return () => {
      live = false;
    };
  }, [selected, graph, api]);
  const nodes = orderedNodes(graph),
    node = nodes.find((n) => n.id === selected);
  const articleOrder = Object.keys(stages).flatMap((stage) =>
    nodes.filter((n) => n.kind === "card" && n.stage === stage),
  );
  const place = articleOrder.findIndex((n) => n.id === selected);
  const reading = useRef(null);
  function openArticle(id) {
    choose(id);
    if (
      window.matchMedia("(max-width: 800px)").matches ||
      reading.current?.getBoundingClientRect().top < 0
    )
      requestAnimationFrame(() =>
        reading.current?.scrollIntoView({ block: "start" }),
      );
  }
  function related(kind) {
    const neighbors = graph.edges
      .filter(
        (e) =>
          e.kind === kind && (e.target === selected || e.source === selected),
      )
      .map((e) =>
        nodes.find(
          (n) => n.id === (e.target === selected ? e.source : e.target),
        ),
      );
    return [...new Set(neighbors)];
  }
  const links = (heading, items) =>
    items.length > 0 && (
      <div className="article-resources">
        <h3>{heading}</h3>
        {items.map((n) => (
          <button key={n.id} className="row" onClick={() => openArticle(n.id)}>
            {n.title}
            <small>{section(n)}</small>
          </button>
        ))}
      </div>
    );
  return (
    <div className={graphMode ? "graphgrid" : "directory-grid"}>
      {graphMode ? (
        <KnowledgeGraph graph={graph} selected={selected} choose={choose} />
      ) : (
        <HandbookIndex
          nodes={nodes}
          selected={selected}
          choose={openArticle}
          create={create}
        />
      )}
      <section
        ref={reading}
        className={
          "panel node-detail" + (!graphMode ? " handbook-reading" : "")
        }
        aria-label="知识详情"
      >
        {node ? (
          <>
            <small className="article-meta">
              {section(node)}
              {node.kind === "card" && (
                <span className="publication-state">
                  {node.status === "active" ? "已发布" : "草稿"}
                </span>
              )}
            </small>
            <div className="line">
              <h2>{node.title}</h2>
              {node.kind === "card" && (
                <button onClick={() => edit(node)}>
                  {node.status === "draft" ? "编辑草稿" : "修订知识"}
                </button>
              )}
            </div>
            {node.tags?.length > 0 && (
              <div className="buttons article-tags">
                {node.tags.map((t) => (
                  <em key={t}>{t}</em>
                ))}
              </div>
            )}
            {node.kind === "source" ? (
              <>
                <h3>原始资料位置</h3>
                <p>{node.locator}</p>
                {/^https?:\/\//i.test(node.url || "") && (
                  <a href={node.url} target="_blank" rel="noreferrer">
                    打开原始方法文档 ↗
                  </a>
                )}
                <dl className="archive">
                  <dt>资料类型</dt>
                  <dd>{sourceTypes[node.source_type] || "登记材料"}</dd>
                  {[
                    ["asset_id", "素材标识"],
                    ["placement_id", "投放标识"],
                    ["window", "统计窗口"],
                    ["impressions", "曝光"],
                    ["clicks", "点击"],
                  ]
                    .filter(([k]) => node[k] != null)
                    .map(([k, t]) => (
                      <React.Fragment key={k}>
                        <dt>{t}</dt>
                        <dd>{node[k]}</dd>
                      </React.Fragment>
                    ))}
                  <dt>来源 ID</dt>
                  <dd>{node.id}</dd>
                </dl>
                {node.run_id && (
                  <RouteLink to={"runs/" + node.run_id}>查看原评审</RouteLink>
                )}
                {node.batch_id && (
                  <RouteLink to={"studio/" + node.batch_id}>
                    查看创作批次
                  </RouteLink>
                )}
                {node.material && <blockquote>{node.material}</blockquote>}
                {links("引用这份资料的知识", related("出处"))}
              </>
            ) : node.kind === "navigation" ? (
              <>
                <CardText
                  body={node.body.split("<!-- xhs-console:notes:start -->")[0]}
                  graph={graph}
                  choose={choose}
                />
                <table>
                  <thead>
                    <tr>
                      <th>生产环节</th>
                      <th>核对的问题</th>
                      <th>知识页</th>
                    </tr>
                  </thead>
                  <tbody>
                    {related("导航").map((n) => (
                      <tr key={n.id}>
                        <td>{section(n)}</td>
                        <td>{questions[n.stage]}</td>
                        <td>
                          <button className="link" onClick={() => choose(n.id)}>
                            {n.title}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            ) : (
              <>
                <CardText body={node.body} graph={graph} choose={openArticle} />
                {links("资料出处", related("出处"))}
                {links("关联知识", related("关联"))}
                {graphMode && links("收录导航", related("导航"))}
              </>
            )}
          </>
        ) : (
          <p>请选择知识或资料出处。</p>
        )}
        {!graphMode && place >= 0 && (
          <div className="article-pager">
            {[
              [articleOrder[place - 1], "上一篇"],
              [articleOrder[place + 1], "下一篇"],
            ].map(
              ([n, label]) =>
                n && (
                  <button key={label} onClick={() => openArticle(n.id)}>
                    <small>{label}</small>
                    {n.title}
                  </button>
                ),
            )}
          </div>
        )}
        {usageError && <p role="alert">{usageError}</p>}
        {usage.length > 0 && (
          <div>
            <h3>已揭盲任务中的召回</h3>
            {usage.map((u) => (
              <details key={[u.run_id, u.side, u.stage, u.card_id].join("/")}>
                <summary>
                  {u.side} · {stages[u.stage]} ·{" "}
                  {u.citation ? "创作依据提及" : "已召回"} ·{" "}
                  {u.run_id.slice(0, 8)}
                </summary>
                <small>
                  知识卡 {u.card_id} · 创作版 {u.skill_id} · 知识快照{" "}
                  {u.snapshot}
                </small>
                {u.citation && <blockquote>{u.citation}</blockquote>}
                <RouteLink to={"runs/" + u.run_id + "/results"}>
                  查看原作品与选票
                </RouteLink>
              </details>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
