import { defineConfig } from "vite";

export default defineConfig({
  build: {
    target: "es2022",
    outDir: "dist/teams-widget/v1",
    emptyOutDir: true,
    lib: { entry: "src/teams-widget.js", name: "FoundryChartsWidget", formats: ["iife"], fileName: () => "widget.js" },
    rollupOptions: { output: { assetFileNames: "widget.[ext]" } },
  },
});
