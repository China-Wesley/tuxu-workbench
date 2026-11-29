import React, { createContext, useContext } from "react";

export function createRuntime(apiBase = "/api", navigate, href, popup) {
  const url = new URL(apiBase, location.origin);
  const legacy =
    ["127.0.0.1", "localhost"].includes(location.hostname) &&
    location.port === "8743" &&
    url.origin === "http://127.0.0.1:8745" &&
    url.pathname === "/api";
  if ((!legacy && url.origin !== location.origin) || url.search || url.hash)
    throw Error("评测 API 需要同源路径");
  const base = (legacy ? url.origin : "") + url.pathname.replace(/\/$/, "");
  const media = (value) =>
    value?.startsWith("/api/") ? base + value.slice(4) : value;
  const api = async (path, body) => {
    const response = await fetch(
      base + "/" + path,
      body === undefined
        ? {}
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    );
    const data = await response.json();
    if (!response.ok) throw Object.assign(Error(data.error || "请求失败"), {status:response.status});
    return data;
  };
  return { api, media, go: navigate, href, popup };
}
export const Runtime = createContext(null);
export const useRuntime = () => useContext(Runtime);
export function RouteLink({ to, children, ...props }) {
  const { href, go } = useRuntime();
  return (
    <a
      href={href(to)}
      {...props}
      onClick={(e) => {
        if (
          e.button === 0 &&
          !e.ctrlKey &&
          !e.metaKey &&
          !e.altKey &&
          !e.shiftKey
        ) {
          e.preventDefault();
          go(to);
        }
      }}
    >
      {children}
    </a>
  );
}

export const evaluationMenus = [
  {
    id: "evaluation",
    title: "评测",
    route: "cases",
    tabs: [
      ["cases", "用例列表"],
      ["runs", "评测任务"],
      ["attribution", "归因优化"],
      ["studio", "创作批次"],
    ],
    details: ["trial"],
  },
  {
    id: "knowledge",
    title: "知识库",
    route: "knowledge",
    tabs: [["knowledge", "知识库"]],
  },
  {
    id: "system-config",
    title: "系统配置",
    route: "skills",
    tabs: [["skills", "Skills 与规则"]],
    details: ["content-config", "template-config", "judges"],
  },
].map((entry) => ({
  ...entry,
  pages: [...entry.tabs.map(([route]) => route), ...(entry.details || [])],
}));
