import React from "react";
import { createRoot } from "react-dom/client";
import { ConfigProvider } from "@arco-design/web-react";
import arco from "@arco-design/web-react/dist/css/arco.css?inline";
import css from "./style.css?inline";
import { Console } from "./Console.jsx";
import { Runtime, createRuntime } from "./runtime.jsx";

export { evaluationMenus } from "./runtime.jsx";

export function mountEvaluation(
  container,
  {
    initialRoute = "cases",
    apiBase = "/api",
    onNavigate,
    routeHref,
    standalone = false,
    hostSystemTabs = false,
  } = {},
) {
  const wrapper = document.createElement("div");
  container.append(wrapper);
  const scope = standalone ? wrapper : wrapper.attachShadow({ mode: "open" });
  const style = document.createElement("style");
  const styles = arco + "\n" + css;
  style.textContent = standalone
    ? styles
    : styles.replace(/:root\b|(?<![-.\w])body\b/g, ":host");
  const content = document.createElement("div");
  const portal = document.createElement("div");
  scope.append(style, content, portal);
  const root = createRoot(content);
  let active = true;
  const href =
    routeHref || ((route) => "#" + (standalone ? "" : "evaluation/") + route);
  const runtime = createRuntime(
    apiBase,
    (route) => navigate(route, true),
    href,
    () => portal,
  );
  function navigate(route, fromLink = false) {
    if (!active) return;
    const [page, id] = route.split("/");
    const caseRoute = page === "cases";
    const current = caseRoute && id && !["content", "template"].includes(id) && !id.startsWith("pc-")
      ? "cases" : route;
    if (standalone && caseRoute) {
      const url = "http://127.0.0.1:8743/#evaluate/" + current;
      if (fromLink) window.location.assign(url);
      else window.location.replace(url);
      return;
    }
    if (fromLink || current !== route) onNavigate?.(current, { replace: !fromLink });
    root.render(
      <Runtime.Provider value={runtime}>
        <ConfigProvider getPopupContainer={runtime.popup}>
          <Console
            path={current}
            hostSystemTabs={hostSystemTabs}
            embedded={!standalone}
          />
        </ConfigProvider>
      </Runtime.Provider>,
    );
  }
  navigate(initialRoute);
  return {
    navigate,
    unmount() {
      if (active) {
        active = false;
        root.unmount();
        wrapper.remove();
      }
    },
  };
}
