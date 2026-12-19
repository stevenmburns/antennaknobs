// The browser smoke (AK#1303): ONE Playwright test, against a real uvicorn
// serving the API and a real Vite dev server proxying to it. It exists for
// what jsdom cannot see: whether a prop reaches a rendered tab through the
// real DesignSession, not through a harness the test built itself.
//
// Run it with `npm run e2e` (see CONTRIBUTING.md, "Browser smoke"). Kept to
// one test on purpose: a browser lane is slow and a suite of them would be
// slower; the jsdom tests stay the place for the mutation cases.
import { createServer } from "node:net";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, "../../../..");

/** A port the OS says is free right now. */
function freePort(): Promise<number> {
  return new Promise((ok, fail) => {
    const srv = createServer();
    srv.unref();
    srv.on("error", fail);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      const port = typeof addr === "object" && addr ? addr.port : 0;
      srv.close(() => ok(port));
    });
  });
}

// Playwright loads this file in the runner AND in every worker. The ports
// are chosen once, in the runner, and ride the environment the workers
// inherit; a second draw in a worker would point the test at nothing.
process.env.AK_SMOKE_API_PORT ??= String(await freePort());
process.env.AK_SMOKE_WEB_PORT ??= String(await freePort());
const API_PORT = process.env.AK_SMOKE_API_PORT;
const WEB_PORT = process.env.AK_SMOKE_WEB_PORT;

// The interpreter, resolved the way the Makefile resolves it (#1146): an
// activated venv, then this repo's .venv, then python3. CI's setup-python
// puts its interpreter on PATH as python3.
const venv = process.env.VIRTUAL_ENV;
const PYTHON =
  process.env.AK_SMOKE_PYTHON ??
  [venv && join(venv, "bin/python"), join(REPO, ".venv/bin/python")].find(
    (p): p is string => !!p && existsSync(p),
  ) ??
  "python3";

// The server reads ~/.antennaknobs (settings.toml, user designs). A
// developer's own file would change what the smoke sees, so the server runs
// with an empty HOME: the defaults CI gets.
process.env.AK_SMOKE_HOME ??= mkdtempSync(join(tmpdir(), "ak-smoke-home-"));

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  // Both servers start before the test, are polled until they answer, and
  // are stopped when the run ends. reuseExistingServer is off: a smoke that
  // silently attached to whatever already listened would test that instead.
  webServer: [
    {
      name: "uvicorn",
      command: `"${PYTHON}" -m uvicorn antennaknobs.web.server:app --host 127.0.0.1 --port ${API_PORT}`,
      cwd: REPO,
      url: `http://127.0.0.1:${API_PORT}/healthz`,
      env: { HOME: process.env.AK_SMOKE_HOME },
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: "pipe",
      stderr: "pipe",
    },
    {
      name: "vite",
      // `vite` directly, not `npm run dev`: one process to stop, not a
      // wrapper whose child can outlive it.
      command: `npx vite --host 127.0.0.1 --port ${WEB_PORT} --strictPort`,
      cwd: HERE,
      url: `http://127.0.0.1:${WEB_PORT}/`,
      env: { AK_API_PORT: API_PORT },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
