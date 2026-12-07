// Capture the README's images from the REAL viewers, in real Chrome, against the committed stores. Dev tool; nothing is mocked or drawn by hand.
// Usage: node viewer/test/capture.mjs <imgDir> <framesDir>        (normally run through: python scripts/capture_screenshots.py)
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, rmSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const img = process.argv[2] || join(root, "docs", "img");
const frames = process.argv[3] || join(root, "runs", "frames");
rmSync(frames, { recursive: true, force: true });
mkdirSync(img, { recursive: true });
mkdirSync(frames, { recursive: true });
const exe = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
  .filter(Boolean).find((p) => existsSync(p));
if (!exe) { console.error("no Chrome found (set CHROME_PATH)"); process.exit(77); }
const port = 8773;
const server = spawn(process.env.PYTHON || "python", ["-m", "http.server", String(port), "--bind", "127.0.0.1"], { cwd: root, stdio: "ignore" });
await new Promise((r) => setTimeout(r, 1500));
const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const base = `http://127.0.0.1:${port}/viewer`;
const W = 1440, H = 900;

async function page(url, ready) {
  const p = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
  await p.goto(url);
  await p.waitForFunction((k) => window[k] && window[k].ready, ready, { timeout: 90000 });
  await p.waitForTimeout(1600);
  return p;
}
const settle = (p, t) => p.waitForFunction((t) => document.getElementById("tlabel").textContent.startsWith(`t = ${t} /`), t);

try {
  // act 1, the guard demo: the moment the guard fires, caught mid-animation, then the finished run
  let p = await page(`${base}/index.html#t=7`, "__blackbox");
  await p.locator("body").click({ position: { x: 5, y: 5 } });
  await p.keyboard.press("ArrowRight");
  await settle(p, 8);
  await p.waitForTimeout(900);
  await p.screenshot({ path: join(img, "workflow-guard-moment.png") });
  await p.close();

  p = await page(`${base}/index.html#t=10`, "__blackbox");
  await p.screenshot({ path: join(img, "workflow-green.png") });
  // the same data as the Cytoscape code graph, with the guard's path lit up
  await p.locator("#guardBtn").click();
  await p.waitForFunction(() => document.getElementById("pane-guard").innerText.includes("INVARIANT_BREACH"));
  await p.locator('.rail-btn[data-mode="code"]').click();
  await p.waitForTimeout(900);
  await p.screenshot({ path: join(img, "code-graph.png") });
  await p.close();

  // the GIF: one frame per step of the recording, t = 1..10 (frames are real viewer states)
  p = await page(`${base}/index.html#t=1`, "__blackbox");
  for (let t = 1; t <= 10; t++) {
    await p.locator("#slider").fill(String(t));
    await settle(p, t);
    await p.waitForTimeout(t === 8 ? 1000 : 700);
    await p.screenshot({ path: join(frames, `${String(t).padStart(2, "0")}.png`) });
  }
  await p.close();

  // act 2, the causal event graph
  p = await page(`${base}/trace.html#sel=138&v=cone`, "__trace");
  await p.screenshot({ path: join(img, "causal-cone.png") });
  await p.close();
  p = await page(`${base}/trace.html#mode=hazards&sel=57`, "__trace");
  await p.screenshot({ path: join(img, "hazards.png") });
  await p.close();
  p = await page(`${base}/trace.html#mode=waste`, "__trace");
  await p.screenshot({ path: join(img, "waste-heatmap.png") });
  await p.close();
  p = await page(`${base}/trace.html#mode=compare&run=fix-race-replay`, "__trace");
  await p.screenshot({ path: join(img, "fork-split-view.png") });
  await p.close();
  p = await page(`${base}/trace.html#mode=ask&ask=who-broke-build`, "__trace");
  await p.locator("#askRun").click();
  await p.waitForFunction(() => document.querySelectorAll("#askOut table tbody tr").length > 0);
  await p.waitForTimeout(500);
  await p.screenshot({ path: join(img, "ask-the-graph.png") });
  await p.close();
  console.log("captured to", img);
} finally {
  await browser.close();
  server.kill();
}
