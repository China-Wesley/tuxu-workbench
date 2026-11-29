import React, { useEffect, useState } from "react";
import { RouteLink, useRuntime } from "./runtime.jsx";
import { familyPath, templateSkill } from "./SkillLibrary.jsx";
import { Modal } from "./Console.jsx";

export const providers = { codex: "Codex CLI", bailian: "百炼", jev: "七牛" };
export const modelName = (value) => (value === "default" ? "CLI 默认模型" : value);
const versionName = (row) => "V" + row.number + " · " + row.note;

export function ProductionConfig({
  stage,
  version,
  catalog,
  families,
  act,
  readOnly=false,
}) {
  const { api, go } = useRuntime();
  const content = stage === "content";
  const page = stage + "-config";
  const [rows, setRows] = useState(null);
  const [production, setProduction] = useState(null);
  const [draft, edit] = useState(null);
  const [baseline, compare] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let live = true;
    api("system-config/" + stage)
      .then((data) => {
        if (live) {
          setRows(data.versions);
          setProduction(data.production);
        }
      })
      .catch((e) => {
        if (live) act(() => Promise.reject(e));
      });
    return () => {
      live = false;
    };
  }, [stage]);
  const active = version ? rows?.find((r) => r.id === version) : rows?.find((r) => r.id === production?.active) || rows?.at(-1);
  useEffect(() => {
    compare(active?.parent || "");
    edit(null);
  }, [active?.id]);
  if (!rows) return <p>正在读取配置…</p>;
  if (readOnly) return <section className="panel"><RouteLink to="skills">‹ Skills 与规则</RouteLink>
    {version&&active?<><h2>{content?"内容生产":"模板制作"}历史配置 V{active.number}</h2>
      <dl className="archive"><dt>模型服务</dt><dd>{providers[active.config.provider]||active.config.provider}</dd>
        <dt>模型</dt><dd>{modelName(active.config.model)}</dd><dt>版本说明</dt><dd>{active.note}</dd>
        {active.config.skill_id&&<><dt>Skill 快照</dt><dd><code>{active.config.skill_id}</code></dd></>}
        {active.config.instructions&&<><dt>冻结指令</dt><dd className="pe-copy">{active.config.instructions}</dd></>}
        <dt>版本编号</dt><dd><code>{active.id}</code></dd></dl></>:
      <p>{version?"未找到这个历史版本。":"可在启动评测时选择本次使用的 Skill、服务和模型。"}</p>}
    <RouteLink to={"cases/"+stage}>进入评测用例</RouteLink></section>;
  if (!active)
    return (
      <p>
        未找到这个配置版本。<RouteLink to={page}>返回版本列表</RouteLink>
      </p>
    );
  const cfg = active.config;
  const previous = rows.find((r) => r.id === baseline);
  const skillVersions = new Map();
  for (const versions of families?.values() || []) {
    for (const row of versions) skillVersions.set(row.id, row);
  }
  const fields = [
    ["provider", "模型服务", (v) => providers[v]],
    ["model", "模型", modelName],
    ["skill_id", content ? "创作 Skill" : "模板生产 Skill", (id) => {
      if (!id) return "独立指令";
      const skill = skillVersions.get(id);
      return skill
        ? <RouteLink to={familyPath(skill.name) + "/" + id}>{skill.name} · V{skill.familyVersion}</RouteLink>
        : catalog.skills?.find((s) => s.id === id)?.note || id;
    }],
  ];
  if (!content && (cfg.instructions || previous?.config.instructions)) {
    fields.push(["instructions","模板拆解指令", (text) => text || "见所选 Skill 原文"]);
  }
  const choices = (catalog.skills || []).filter((row) =>
    production && families ? skillVersions.get(row.id)?.name === (content?"tuxu-render-note":templateSkill) :
      (content ? row.name !== templateSkill : row.name === templateSkill));
  const change = (key, value) => edit({ ...draft, [key]: value });
  const startEdit = () => edit({ ...cfg, parent: active.id, note: "" });
  const nativePair=content&&production?.eligible.includes(active.id)&&production.eligible.includes(previous?.id);
  const supported =
    content &&
    cfg.provider === "codex" &&
    previous?.config.provider === "codex";
  async function deploy(id) {
    await act(async () => {
      const result = await api("system-config/" + stage + "/activate", {
        id,
        expected: production.active,
      });
      setProduction({ ...production, active: result.active });
    });
  }
  return (
    <>
      <section className="panel">
        <div className="line">
          <h2>
            配置版本 <small>{rows.length} 个</small>
          </h2>
          <button className="primary" onClick={startEdit}>
            新建版本
          </button>
        </div>
        <div className="config-select">
          <label>
            查看版本
            <select
              value={active.id}
              onChange={(e) => go(page + "/" + e.target.value)}
            >
              {[...rows].reverse().map((r) => (
                <option key={r.id} value={r.id}>
                  {versionName(r)}
                </option>
              ))}
            </select>
          </label>
          <label>
            对比版本
            <select
              value={previous?.id || ""}
              onChange={(e) => compare(e.target.value)}
            >
              <option value="">仅看当前版本</option>
              {rows
                .filter((r) => r.id !== active.id)
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {versionName(r)}
                  </option>
                ))}
            </select>
          </label>
        </div>
        <table className="config-details">
          <thead>
            <tr>
              <th>配置项</th>
              {previous && <th>对照 V{previous.number}</th>}
              <th>当前 V{active.number}</th>
            </tr>
          </thead>
          <tbody>
            {fields.map(([key, label, format]) => (
              <tr key={key}>
                <th scope="row">{label}</th>
                {previous && <td>{format(previous.config[key])}</td>}
                <td
                  className={
                    previous && cfg[key] !== previous.config[key]
                      ? "config-changed"
                      : ""
                  }
                >
                  {format(cfg[key])}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="config-note">
          {content && production?.eligible.includes(active.id)
            ? "内容用例可以分别指定两组的编排、Jev 选模和单卡生成 Skill。比较两个生产配置时，两组沿用相同的客户输入。"
            : content
            ? cfg.provider === "codex"
              ? "本地评测可用。选择两个 Codex 配置后，可用同一条用例比较模型或 Skill 的改动。"
              : "此服务配置可登记和比较。Codex 对照实验可从使用 Codex 的配置版本发起。"
            : "模板生产以拆层、替换规则和可复用性为评测对象。在下方启用适用的版本后，工作台「制作模板」会使用它起草替换规则。"}
        </p>
        {production && (
          <section className="production-binding">
            <h3>工作台生产配置</h3>
            <p>
              {production.active
                ? "已启用 V" +
                  (rows.find((r) => r.id === production.active)?.number || "—")
                : "当前使用工作台内置配置"}{" "}
              ·{" "}
              {content ? "单卡备稿、审稿与渲染指令" : "封面和笔记替换规则起草"}
            </p>
            {production.connected ? (
              production.active === active.id ? (
                <button onClick={() => deploy(null)}>恢复内置配置</button>
              ) : (
                production.eligible.includes(active.id) && (
                  <button onClick={() => deploy(active.id)}>
                    为后续生产启用 V{active.number}
                  </button>
                )
              )
            ) : (
              <small>
                主站正在沿用原有模型连接。切换到新版主服务后可启用生产版本。
              </small>
            )}
          </section>
        )}
        {production?.eligible.includes(active.id) && cfg.skill_id &&
          <RouteLink to={"cases/"+stage+"/"+active.id}>用此配置执行{content?"内容生产":"模板制作"}评测</RouteLink>}
        {nativePair && <RouteLink className="primary" to={"cases/content/"+active.id+"/"+previous.id}>用这两个配置发起 A/B 评测</RouteLink>}
        {supported && !nativePair && (
          <RouteLink className="primary" to="cases/content">进入内容评测用例</RouteLink>
        )}
      </section>
      {draft && (
        <Modal
          title={(content ? "内容生产" : "模板生产") + " · 新建配置版本"}
          close={() => {
            if (!saving) edit(null);
          }}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (saving) return;
              setSaving(true);
              act(async () => {
                const row = await api("system-config/" + stage, draft);
                setRows((old) =>
                  old.some((v) => v.id === row.id) ? old : [...old, row],
                );
                edit(null);
                go(page + "/" + row.id);
                setProduction((await api("system-config/" + stage)).production);
              }).finally(() => setSaving(false));
            }}
          >
            <label>
              模型服务
              <select
                value={draft.provider}
                onChange={(e) =>
                  edit({ ...draft, provider: e.target.value, model: "" })
                }
              >
                {Object.entries(providers).map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              模型标识
              <input
                value={draft.model}
                maxLength={120}
                required
                placeholder={
                  draft.provider === "codex"
                    ? "模型 ID，或 default 沿用 CLI 默认"
                    : "服务提供的模型 ID"
                }
                onChange={(e) => change("model", e.target.value)}
              />
            </label>
            <label>
                {content ? "创作 Skill" : "模板生产 Skill"}
                <select
                  value={draft.skill_id || ""}
                  onChange={(e) => change("skill_id", e.target.value)}
                >
                  {!content && !cfg.skill_id && <option value="">沿用独立指令</option>}
                  {choices.map((r) => (
                    <option key={r.id} value={r.id}>
                      {skillVersions.has(r.id) ? skillVersions.get(r.id).name + " · V" + skillVersions.get(r.id).familyVersion : r.note}
                    </option>
                  ))}
                </select>
              </label>
            {!content && !draft.skill_id && (
              <label>
                模板拆解指令
                <textarea
                  rows={7}
                  value={draft.instructions}
                  required
                  maxLength={60000}
                  onChange={(e) => change("instructions", e.target.value)}
                />
              </label>
            )}
            <label>
              改动说明
              <input
                required
                maxLength={500}
                value={draft.note}
                onChange={(e) => change("note", e.target.value)}
              />
            </label>
            <button
              type="submit"
              className="primary"
              disabled={
                saving || fields.every(([key]) => cfg[key] === draft[key])
              }
            >
              保存为新版本
            </button>
          </form>
        </Modal>
      )}
    </>
  );
}
