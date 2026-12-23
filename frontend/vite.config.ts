import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = "http://127.0.0.1:8000";
export default defineConfig({
  plugins: [react()],
  test: { setupFiles: "src/test/browser.ts" },
  build: { chunkSizeWarningLimit: 900 },
  server: { proxy: { "/api": api, "/samples": api, "/ws": { target: api, ws: true } } },
});
