import { defineConfig } from "vite";

// Static build: relative base so the bundle works from any GitHub Pages sub-path.
// The data snapshot in ./data is served and copied as-is.
export default defineConfig({
  base: "./",
  publicDir: "data",
  build: {
    target: "es2022",
    chunkSizeWarningLimit: 2000,
  },
  worker: { format: "es" },
});
