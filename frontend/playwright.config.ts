import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const port = 8123;
// Each test session gets an empty data folder, so it never touches real runs.
const data = (process.env.CROWDSAFE_E2E_DATA ??= mkdtempSync(join(tmpdir(), "crowdsafe-e2e-")));
export default defineConfig({
  testDir: "e2e",
  timeout: 240_000,
  expect: { timeout: 20_000 },
  workers: 1,
  use: { baseURL: `http://127.0.0.1:${port}`, viewport: { width: 1366, height: 768 }, channel: process.env.CI ? undefined : process.platform === "win32" ? "msedge" : "chrome", screenshot: "only-on-failure" },
  webServer: { command: `python run.py --no-browser --port ${port}`, cwd: "..", url: `http://127.0.0.1:${port}/api/v1/meta`, timeout: 300_000, env: { CROWDSAFE_DATA: data, CROWDSAFE_DEMO: "1" } },
});
