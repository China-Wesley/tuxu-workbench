import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
const target = "http://127.0.0.1:8765";
export default defineConfig({
  base: "./",
  build: {
    rollupOptions: {
      input: { index: "index.html", evaluation: "src/evaluation.jsx" },
      preserveEntrySignatures: "strict",
      output: {
        entryFileNames: (chunk) =>
          chunk.name === "evaluation"
            ? "evaluation-module.js"
            : "assets/[name]-[hash].js",
      },
    },
  },
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target,
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (req) => req.setHeader("Origin", target));
        },
      },
    },
  },
});
