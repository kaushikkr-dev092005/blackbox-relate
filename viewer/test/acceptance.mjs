// Acceptance check for a judge's first run: open the ROOT url of `python -m http.server 8000` in a real browser,
// follow the redirect to the viewer, and confirm it loads, replays the recording and answers a query,
// with every non-local request refused. Usage: node viewer/test/acceptance.mjs [http://localhost:8000/]
// Exit codes: 0 pass, 1 fail, 77 skipped (no browser / playwright-core).
import { existsSync } from "node:fs";
import assert from "node:assert/strict";

let chromium;
try { ({ chromium } = await import("playwright-core")); } catch { console.log("SKIP: playwright-core not installed"); process.exit(77); }
const exe = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "/usr/bin/google-chrome",
  "/usr/bin/chromium", "/usr/bin/chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
  .filter(Boolean).find((p) => existsSync(p));
if (!exe) { console.log("SKIP: no Chrome/Chromium found"); process.exit(77); }

const url = process.argv[2] || "http://localhost:8000/";
const origin = new URL(url).origin;
const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 } });
const external = [], failed = [], errors = [];
await ctx.route("**/*", (route) => {
  const u = route.request().url();
  if (u.startsWith(origin) || u.startsWith("data:") || u.startsWith("blob:")) return route.continue();
  external.push(u); return route.abort();
});
const page = await ctx.newPage();
page.on("response", (r) => { if (r.status() >= 400) failed.push(`${r.status()} ${r.url()}`); });
page.on("pageerror", (e) => errors.push(e.message));
page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
let ok = false;
try {
  await page.goto(url);
  await page.waitForFunction(() => window.__blackbox && window.__blackbox.ready !== undefined, null, { timeout: 90000 });
  const state = await page.evaluate(() => ({ ready: window.__blackbox.ready, error: window.__blackbox.error }));
  assert.equal(state.ready, true, "viewer did not start: " + state.error);
  // Repository layout: the root page redirects to /viewer/. Pages layout (SITE=1): the viewer is the site root.
  if (process.env.SITE !== "1") assert.match(page.url(), /\/viewer\//, "root page should redirect to /viewer/");
  assert.match(await page.locator("#badge").innerText(), /139 nodes, 410 rels/);
  await page.locator('#tabs button[data-tab="query"]').click();
  await page.locator("#qSel").selectOption("Q2");
  await page.locator("#qRun").click();
  await page.waitForFunction(() => document.querySelectorAll("#qOut table tbody tr").length === 8);
  assert.deepEqual(external, [], "external requests: " + external.join(", "));
  assert.deepEqual(failed, [], "HTTP errors: " + failed.join(", "));
  assert.deepEqual(errors, [], "console/page errors: " + errors.join(" | "));
  console.log(`PASS  ${url} -> ${page.url()}`);
  console.log("PASS  Relate WASM replayed 139 nodes / 410 relationships; Q2 returned 8 rows");
  console.log("PASS  no external request, no HTTP error, no console error");
  ok = true;
} catch (err) {
  console.log("FAIL  " + err.message);
} finally {
  await browser.close();
}
process.exit(ok ? 0 : 1);
