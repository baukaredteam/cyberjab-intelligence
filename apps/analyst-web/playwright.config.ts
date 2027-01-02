import path from "node:path";
import fs from "node:fs";

import { defineConfig, devices } from "@playwright/test";

import { artifactsDir } from "./e2e/support/env";

fs.mkdirSync(artifactsDir, { recursive: true });

const channel = process.env.PLAYWRIGHT_CHANNEL;

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.spec.ts",
  timeout: 180_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: Boolean(process.env.CI),
  reporter: [
    ["list"],
    ["json", { outputFile: path.join(artifactsDir, "playwright-report.json") }],
    ["html", { outputFolder: path.join(artifactsDir, "playwright-html"), open: "never" }],
  ],
  outputDir: path.join(artifactsDir, "playwright"),
  use: {
    baseURL: process.env.M1_FRONTEND_URL ?? "http://127.0.0.1:5173",
    trace: "on",
    screenshot: "only-on-failure",
    video: "off",
    ...(channel ? { channel } : {}),
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
