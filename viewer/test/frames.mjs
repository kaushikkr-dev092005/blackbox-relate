// Capture the frames of docs/media/viewer.gif from the real viewer. Dev tool.
// Usage: node viewer/test/frames.mjs <outDir>   then   python scripts/make_gif.py <outDir>
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const out = process.argv[2] || join(root, "runs", "frames");
mkdirSync(out, { recursive: true });
const exe = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium"]
  .filter(Boolean).find((p) => existsSync(p));
const port = 8772;
const server = spawn(process.env.PYTHON || "python", ["-m", "http.server", String(port), "--bind", "127.0.0.1"], { cwd: root, stdio: "ignore" });
await new Promise((r) => setTimeout(r, 1200));
const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 } });
const frames = [
  ["01-structure", "t=0&v=inspect"],
  ["02-first-failures", "t=1"],
  ["03-invariants-locked", "t=5"],
  ["04-root-cause", "t=6"],
  ["05-guard-moment", "t=8&v=guard"],
  ["06-fix-lands", "t=9"],
  ["07-green", "t=10"],
  ["08-causal-chain", "chain=fail-0001-2&v=chain"],
  ["09-flagship-query", "q=Q2"],
  ["10-hybrid-recall", "q=Q4&f=fail-0001-2"],
];
for (const [name, hash] of frames) {
  const page = await ctx.newPage();
  await page.goto(`http://127.0.0.1:${port}/viewer/#${hash}`);
  await page.waitForFunction(() => window.__blackbox && window.__blackbox.ready, null, { timeout: 90000 });
  await page.waitForTimeout(900);
  await page.screenshot({ path: join(out, `${name}.png`) });
  await page.close();
  console.log("captured", name);
}
await browser.close();
server.kill();
