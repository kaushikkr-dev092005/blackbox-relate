// Browser tests for the incident view (viewer/incident.html), run against a real `python -m http.server`.
// The numbers asserted here are the ones tests/trace/test_incident.py asserts against the store with the Python driver.
// Usage: node viewer/test/incident.test.mjs [rootDir]      Exit codes: 0 pass, 1 failure, 77 skipped (no browser / playwright-core).
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createServer } from "node:net";
import assert from "node:assert/strict";

let chromium;
try { ({ chromium } = await import("playwright-core")); } catch { console.log("SKIP: playwright-core not installed (cd viewer/test && npm install)"); process.exit(77); }

const root = process.argv[2] || fileURLToPath(new URL("../../", import.meta.url));
const candidates = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].filter(Boolean);
const exe = candidates.find((p) => existsSync(p));
if (!exe) { console.log("SKIP: no Chrome/Chromium found (set CHROME_PATH)"); process.exit(77); }

const freePort = () => new Promise((res) => { const s = createServer().listen(0, () => { const p = s.address().port; s.close(() => res(p)); }); });
const port = process.env.PORT ? Number(process.env.PORT) : await freePort();
const server = spawn(process.env.PYTHON || "python", ["-m", "http.server", String(port), "--bind", "127.0.0.1"], { cwd: root, stdio: "ignore" });
await new Promise((r) => setTimeout(r, 1500));
const base = `http://127.0.0.1:${port}`;
const V = process.env.SITE === "1" ? "" : "/viewer";
const URL_ = `${base}${V}/incident.html`;

const results = [];
async function test(name, fn) {
  try { await fn(); results.push([true, name]); console.log("PASS  " + name); }
  catch (err) { results.push([false, name]); console.log("FAIL  " + name + "\n      " + String(err.message).split("\n").join("\n      ")); }
}

const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const external = [], badResponses = [], consoleErrors = [], pageErrors = [];
async function context(viewport = { width: 1280, height: 900 }) {
  const ctx = await browser.newContext({ viewport });
  await ctx.route("**/*", (route) => { const u = route.request().url(); if (u.startsWith(base) || u.startsWith("data:") || u.startsWith("blob:")) return route.continue(); external.push(u); return route.abort(); });
  return ctx;
}
async function open(ctx, query = "") {
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => pageErrors.push(e.message));
  page.on("response", (r) => { const u = new URL(r.url()); if (u.origin === base && r.status() >= 400) badResponses.push(`${r.status()} ${u.pathname}`); });
  await page.goto(URL_ + query);
  await ready(page);
  return page;
}
async function ready(page) {
  await page.waitForFunction(() => window.__incident && window.__incident.ready !== undefined, null, { timeout: 90000 });
  const r = await page.evaluate(() => ({ ready: window.__incident.ready, error: window.__incident.error }));
  assert.equal(r.ready, true, "incident view failed to start: " + (r.error || ""));
}
const text = (p, sel) => p.locator(sel).first().innerText();
const checked = (p) => p.evaluate(() => document.querySelector('#choices [aria-checked="true"]')?.dataset.choice);

try {
  const ctx = await context();
  const page = await open(ctx);

  await test("opens on the question, the failing test and the edit, with the native store and no external request", async () => {
    assert.equal(await page.title(), "Blackbox.relate — Which Agent Erased the Fix?");
    assert.equal(await text(page, "#question"), "Two agents broke five tests. Which decision would you change?");
    const ev = await text(page, "#evidenceBody");
    assert.match(ev, /test_negative_unit_price_is_rejected/);
    assert.match(ev, /Ada's edit #138[\s\S]*outdated read[\s\S]*Ben's change[\s\S]*End state: still missing/);
    assert.match(ev, /read #39/); assert.match(ev, /edit #57/); assert.match(ev, /overwrite #138/);
    const hrefs = await page.locator("#evidenceBody a").evaluateAll((as) => as.map((a) => a.getAttribute("href")));
    assert.ok(hrefs.some((h) => h.includes("run=planted") && h.includes("sel=39")) && hrefs.some((h) => h.includes("sel=57")) && hrefs.some((h) => h.includes("sel=138")));
    assert.match(await text(page, "#badge"), /native store opened in Relate WASM/);
    assert.deepEqual(external, []); assert.deepEqual(badResponses, []);
    assert.match(await text(page, "#evidenceBody .diff"), /\+\s+validation\.require_non_negative/);
  });

  await test("four choices, each with its final failure count out of 42, read from the database", async () => {
    const btns = await page.locator('#choices [role="radio"]').evaluateAll((bs) => bs.map((b) => ({ id: b.dataset.choice, t: b.innerText.replace(/\s+/g, " ") })));
    assert.deepEqual(btns.map((b) => b.id), ["original", "ada", "cy", "both"]);
    assert.match(btns[0].t, /Original recording 5 of 42/); assert.match(btns[1].t, /Refresh Ada's read 4 of 42/);
    assert.match(btns[2].t, /Correct Cy's helper call 1 of 42/); assert.match(btns[3].t, /Apply both corrections 0 of 42/);
    assert.equal(await checked(page), "original");
  });

  await test("original recording: events 39, 57 and 138 link to their recorded versions, and the reproduce command is copyable", async () => {
    const r = await text(page, "#resultBody");
    assert.match(r, /5 of 42 fail/); assert.match(r, /python -m blackbox reproduce original/);
    assert.equal(await page.locator("#copy").count(), 1);
  });

  const expectCounts = { ada: [/18 of 150/, /12\.0%/, /reused\s*132/, /0 \/ 3/, /153/], cy: [/78 of 150/, /52\.0%/, /reused\s*72/, /0 \/ 0/, /150/], both: [/83 of 150/, /55\.3%/, /reused\s*65/, /2 \/ 3/, /151/] };
  for (const [id, label] of [["ada", "Refresh Ada's read"], ["cy", "Correct Cy's helper call"], ["both", "Apply both corrections"]]) {
    await test(`choice ${id}: intervention, named test outcomes, counts, file diff, dependency path, query and reproduce command`, async () => {
      await page.locator(`#choices [data-choice="${id}"]`).click();
      await page.waitForFunction((l) => document.getElementById("resultBody").innerText.includes(l), label);
      const r = (await text(page, "#resultBody")).replace(/\s+/g, " ");
      for (const re of expectCounts[id]) assert.match(r, re);
      assert.match(r, /precomputed replay/);
      assert.match(r, new RegExp(`python -m blackbox reproduce ${id}`));
      assert.match(r, /Affected dependency path/); assert.match(r, /File changes, original → replay/);
      assert.ok((await page.locator("#resultBody .diff .add").count()) > 0 && (await page.locator("#resultBody .diff .del, #resultBody .diff .add").count()) > 0);
      const flips = await page.locator("#resultBody ul[aria-label='tests that changed'] li").allInnerTexts();
      if (id === "ada") assert.deepEqual(flips.map((f) => f.replace(/\s+/g, " ")), ["fail → pass tests/test_unit_price_validation.py::test_negative_unit_price_is_rejected"]);
      if (id === "cy") assert.equal(flips.length, 4);
      if (id === "both") assert.equal(flips.length, 5);
      if (id === "cy") assert.match(r, /Still failing: .*test_negative_unit_price_is_rejected/);
      assert.match(await text(page, "#resultBody details"), /Underlying queries/);
      assert.ok((await page.locator("#resultBody details pre").count()) >= 5);
      assert.ok((await page.locator("#resultBody a[href*='mode=compare']").getAttribute("href")).includes(`run=fix-`));
    });
  }

  await test("the intervention is shown from the database: Ada's refresh read is inserted, Cy's plan text changes", async () => {
    await page.locator('#choices [data-choice="both"]').click();
    const r = (await text(page, "#resultBody")).replace(/\s+/g, " ");
    assert.match(r, /ada\.r_li was: #39 ada read ledger\/lineitem\.py \(ledger\/lineitem\.py@v0\) now: #\d+ ada read ledger\/lineitem\.py \(ledger\/lineitem\.py@v1\)/);
    assert.match(r, /round_half_up_cents\(\)[\s\S]*now: #34 cy:[\s\S]*round_half_up\(\)/);
  });

  await test("compare with full rerun: precomputed, labelled, five equalities and the command to recompute it", async () => {
    await page.locator("#fullBtn").click();
    await page.waitForSelector("#fullBody");
    const r = (await text(page, "#fullBody")).replace(/\s+/g, " ");
    assert.match(r, /precomputed/); assert.match(r, /151 events executed/); assert.match(r, /reproduce both --full/);
    assert.equal(await page.locator("#fullBody .tag.ok").count(), 5); assert.equal(await page.locator("#fullBody .tag.bad").count(), 0);
    assert.match(r, /not compared/);
    await page.locator("#fullBtn").click();
    assert.equal(await page.locator("#fullBody").count(), 0);
  });

  await test("controls: a real loss, a preserved change, and withheld evidence give three different conclusions", async () => {
    const lost = (await text(page, '[data-control="lost"]')).replace(/\s+/g, " ");
    const kept = (await text(page, '[data-control="kept"]')).replace(/\s+/g, " ");
    const held = (await text(page, '[data-control="withheld"]')).replace(/\s+/g, " ");
    assert.match(lost, /outdated.*removed.*still missing.*lost update \(CLOBBERED\)/);
    assert.match(kept, /outdated.*preserved.*preserved.*stale read, change kept: nothing lost/);
    assert.match(held, /insufficient.*not assessed.*unknown.*UNKNOWN: not enough evidence/);
    assert.match(held, /the version the write was based on is not recorded/);
  });

  await test("direct URL load selects the choice, and back/forward walk the history", async () => {
    const p = await open(ctx, "?choice=cy");
    assert.equal(await checked(p), "cy"); assert.match(await text(p, "#resultBody"), /78 of 150/);
    await p.locator('#choices [data-choice="ada"]').click();
    await p.locator('#choices [data-choice="both"]').click();
    assert.equal(new URL(p.url()).searchParams.get("choice"), "both");
    await p.goBack(); await p.waitForFunction(() => document.querySelector('#choices [aria-checked="true"]').dataset.choice === "ada");
    await p.goBack(); await p.waitForFunction(() => document.querySelector('#choices [aria-checked="true"]').dataset.choice === "cy");
    await p.goForward(); await p.waitForFunction(() => document.querySelector('#choices [aria-checked="true"]').dataset.choice === "ada");
    assert.match(await text(p, "#resultBody"), /18 of 150/);
    await p.close();
  });

  await test("an unknown choice in the URL falls back to the original recording", async () => {
    const p = await open(ctx, "?choice=nope");
    assert.equal(await checked(p), "original");
    await p.close();
  });

  await test("keyboard: tab reaches the group, arrows, Home and End move and select, focus stays visible", async () => {
    const p = await open(ctx);
    await p.locator("#choices [aria-checked='true']").focus();
    await p.keyboard.press("ArrowRight"); assert.equal(await checked(p), "ada");
    await p.keyboard.press("ArrowDown"); assert.equal(await checked(p), "cy");
    await p.keyboard.press("End"); assert.equal(await checked(p), "both");
    await p.keyboard.press("ArrowRight"); assert.equal(await checked(p), "original");
    await p.keyboard.press("ArrowLeft"); assert.equal(await checked(p), "both");
    await p.keyboard.press("Home"); assert.equal(await checked(p), "original");
    assert.equal(await p.evaluate(() => document.activeElement.dataset.choice), "original");
    assert.equal(await p.evaluate(() => [...document.querySelectorAll("#choices [role=radio]")].filter((b) => b.tabIndex === 0).length), 1);
    assert.notEqual(await p.evaluate(() => getComputedStyle(document.activeElement).outlineStyle), "none");
    await p.keyboard.press("Tab");                                  // leaves the radio group for the next control (the result's Copy button is later)
    assert.notEqual(await p.evaluate(() => document.activeElement.getAttribute("role")), "radio");
    await p.close();
  });

  await test("mobile width (390px): no horizontal overflow, choices stacked, result readable", async () => {
    const m = await context({ width: 390, height: 800 });
    const p = await open(m, "?choice=both");
    const o = await p.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: innerWidth, cols: getComputedStyle(document.getElementById("choices")).gridTemplateColumns.split(" ").length }));
    assert.ok(o.sw <= o.iw + 1, `page is ${o.sw}px wide in a ${o.iw}px viewport`);
    assert.equal(o.cols, 1);
    await p.locator('#choices [data-choice="ada"]').click();
    assert.match(await text(p, "#resultBody"), /18 of 150/);
    await p.close(); await m.close();
  });

  await test("the existing guard viewer and the trace viewer still start from the same site", async () => {
    for (const [path, probe] of [["/index.html", () => document.title.includes("flight recorder")], ["/trace.html", () => document.title.includes("causal event graph")]]) {
      const p = await ctx.newPage();
      const resp = await p.goto(`${base}${V}${path}`);
      assert.equal(resp.status(), 200, path);
      assert.ok(await p.evaluate(probe), path + " title");
      await p.close();
    }
    const trace = await ctx.newPage();
    await trace.goto(`${base}${V}/trace.html#run=planted&sel=138`);
    await trace.waitForFunction(() => window.__trace && window.__trace.ready === true, null, { timeout: 90000 });
    await trace.close();
  });

  await test("the impact evidence view lists callers with hop counts and ranked tests with reasons, and says what is not known", async () => {
    const p = await ctx.newPage();
    await p.goto(`${base}${V}/impact.html`);
    await p.waitForFunction(() => window.__impact && window.__impact.ready !== undefined, null, { timeout: 30000 });
    assert.equal(await p.evaluate(() => window.__impact.ready), true);
    const body = (await p.locator("#body").innerText()).replace(/\s+/g, " ");
    assert.match(body, /Callers \(19\)/); assert.match(body, /ledger\.currency\.convert/); assert.match(body, /measured coverage: executes/);
    assert.match(body, /What is not known/); assert.match(body, /python -m blackbox impact ledger\.money\.round_money/);
    assert.equal(await p.locator("#body tr[data-hops=\"2\"]").first().isVisible(), true);
    await p.locator("#sym").selectOption({ index: 1 });
    assert.match(await text(p, "#body"), /ledger\.tax\.tax_amount/);
    await p.close();
  });

  await test("no console errors, no uncaught page errors, no external requests during the whole run", async () => {
    assert.deepEqual(consoleErrors, []); assert.deepEqual(pageErrors, []); assert.deepEqual(external, []); assert.deepEqual(badResponses, []);
  });
} finally {
  await browser.close();
  server.kill();
}
const failed = results.filter(([ok]) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} incident view checks passed`);
process.exit(failed ? 1 : 0);
