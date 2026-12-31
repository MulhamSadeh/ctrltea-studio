import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { output: { manualChunks: { math: ["katex"] } } } },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8765",
      "/document-fonts": "http://127.0.0.1:8765",
    },
  },
});
