import { mountEvaluation } from "./evaluation.jsx";
const route = () => location.hash.slice(1) || "cases";
const app = mountEvaluation(document.getElementById("root"), {
  standalone: true,
  initialRoute: route(),
  onNavigate: (path) => {
    location.hash = path;
  },
});
window.addEventListener("hashchange", () => app.navigate(route()));
