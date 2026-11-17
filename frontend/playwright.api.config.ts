import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e/api",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:5174",
    trace: "off",
    screenshot: "off",
  },
  projects: [{ name: "chromium-api", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: "backend\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000",
      url: "http://127.0.0.1:8000/health",
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 5174",
      url: "http://127.0.0.1:5174",
      // Never reuse a dev server that may have been started in demo mode by another test run.
      reuseExistingServer: false,
      timeout: 120_000,
      env: { VITE_STORY_MODE: "api" },
    },
  ],
});
