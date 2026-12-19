import { defineConfig, devices } from "@playwright/test";

const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const CI = !!env.CI;

// A steady 1 kHz tone at -20 dBFS (generated, 2 s, loops seamlessly) replaces Chromium's quiet, intermittent
// default fake microphone, so recorder tests measure a predictable level (~69 dB(A) at zero offset).
// File URL -> filesystem path without node:url (no @types/node here); strip the slash before a Windows drive.
const toneUrl = new URL("./e2e/assets/tone-1khz.wav", import.meta.url);
const TONE_WAV = decodeURIComponent(toneUrl.pathname).replace(/^\/([A-Za-z]:)/, "$1");

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  retries: CI ? 1 : 0,
  workers: CI ? 2 : undefined,
  forbidOnly: CI,
  reporter: CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: env.E2E_BASE_URL ?? "http://localhost:5173",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    // Both projects are Chromium: a fake microphone fed from a WAV file lets the recorder run headless.
    launchOptions: {
      args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", `--use-file-for-fake-audio-capture=${TONE_WAV}`],
    },
  },
  projects: [
    { name: "mobile", use: { ...devices["Pixel 7"] } },
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: env.E2E_BASE_URL ? undefined : { command: "npm run dev", port: 5173, reuseExistingServer: !CI, timeout: 120_000 },
});
