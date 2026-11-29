import React, { useEffect, useState } from "react";
import { RouteLink, useRuntime } from "./runtime.jsx";

export const templateSkill = "tuxu-produce-template";
export const selectionSkill = "tuxu-select-template";
const nativeNames = ["tuxu-produce-content", selectionSkill, "tuxu-render-note"];
const titles = {
  "tuxu-produce-content": "内容生产编排",
  "tuxu-render-note": "单卡图文生成",
  [selectionSkill]: "Jev 选类目与选模板",
  [templateSkill]: "图文模板制作",
  "xhs-reference-to-post": "内容生成（评测对照）",
};
const cache = new WeakMap();

function readSkill(api, id) {
  if (!cache.has(api)) cache.set(api, new Map());
  const versions = cache.get(api);
  if (!versions.has(id)) {
    versions.set(id, api("versions/skills/" + id).then((detail) => {
      const front = detail.content.split(/^---\s*$/m)[1] || "";
      const field = (key) => (front.match(new RegExp("^" + key + ":[ \\t]*(.+)$", "m"))?.[1] || "").trim().replace(/^["']|["']$/g, "");
      return { ...detail, name: field("name") || id, description: field("description") };
    }).catch((error) => {
      versions.delete(id);
      throw error;
    }));
  }
  return versions.get(id);
}

export function useSkillFamilies(catalog, enabled) {
  const { api } = useRuntime();
  const [families, setFamilies] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!enabled || !catalog.skills) return;
    let alive = true;
    Promise.all(catalog.skills.map((row) => readSkill(api, row.id))).then((rows) => {
      if (!alive) return;
      const groups = new Map();
      for (const row of rows) {
        if (!groups.has(row.name)) groups.set(row.name, []);
        const family = groups.get(row.name);
        family.push({ ...row, familyVersion: family.length + 1 });
      }
      setFamilies(groups);
      setError("");
    }).catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [api, enabled, catalog.skills]);
  return { families, error };
}

export const familyPath = (name) => "skills/" + encodeURIComponent(name);
export const skillTitle = (name) => titles[name] || name;

export function SkillLibrary({ families, catalog, showProductionConfigs }) {
  function skillRow(name) {
    const rows = families.get(name);
    if (!rows) return null;
    return (
      <RouteLink key={name} className="skill-row" to={familyPath(name)}>
        <span><strong>{skillTitle(name)}</strong> <code>{name}</code>
          <small>{rows.at(-1).description}</small></span>
        <span className="skill-link">{rows.length} 个版本 ›</span>
      </RouteLink>
    );
  }
  return (
    <div className="skill-library">
      <section className="panel">
        <div className="line"><h2>内容生产</h2>{showProductionConfigs && <RouteLink to="content-config">内容生产配置</RouteLink>}</div>
        {nativeNames.map(skillRow)}
      </section>
      <section className="panel">
        <div className="line"><h2>模板生产</h2>{showProductionConfigs && <RouteLink to="template-config">模板生产配置</RouteLink>}</div>
        {skillRow(templateSkill)}
      </section>
      <section className="panel">
        <div className="line"><h2>评测</h2></div>
        {[...families.keys()].filter((name) => name !== templateSkill && !nativeNames.includes(name)).map(skillRow)}
        <RouteLink to="judges" className="skill-row">
          <span><strong>AI 评委规则</strong><small>盲评使用的检查项、判据和输出格式。</small></span>
          <span className="skill-link">{catalog.judges?.length || 0} 个版本 ›</span>
        </RouteLink>
      </section>
    </div>
  );
}
