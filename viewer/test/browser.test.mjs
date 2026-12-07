// Browser tests for the static viewer, run against a real `python -m http.server`.
// Usage: node viewer/test/browser.test.mjs [rootDir]      (needs `npm install` in viewer/test and a Chrome/Chromium)
// Exit codes: 0 pass, 1 failure, 77 skipped (no browser or no playwright-core).
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createServer } from "node:net";
import assert from "node:assert/strict";

let chromium;
try { ({ chromium } = await import("playwright-core")); } catch { console.log("SKIP: playwright-core not installed (cd viewer/test && npm install)"); process.exit(77); }

const root = process.argv[2] || fileURLToPath(new URL("../../", import.meta.url));
const candidates = [process.env.CHROME_PATH, "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
  "/usr/bin/chromium", "/usr/bin/chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"].filter(Boolean);
const exe = candidates.find((p) => existsSync(p));
if (!exe) { console.log("SKIP: no Chrome/Chromium found (set CHROME_PATH)"); process.exit(77); }

const freePort = () => new Promise((res) => { const s = createServer().listen(0, () => { const p = s.address().port; s.close(() => res(p)); }); });
const port = process.env.PORT ? Number(process.env.PORT) : await freePort();
const server = spawn(process.env.PYTHON || "python", ["-m", "http.server", String(port), "--bind", "127.0.0.1"], { cwd: root, stdio: "ignore" });
await new Promise((r) => setTimeout(r, 1500));
const base = `http://127.0.0.1:${port}`;
// SITE=1 tests the assembled GitHub Pages layout (site root = viewer, graph under /data/); default tests the repo layout.
const SITE = process.env.SITE === "1";
const V = SITE ? "" : "/viewer";
const GRAPH = SITE ? "/data/demo-flight.graph.json" : "/stores/demo-flight.graph.json";

const results = [];
async function test(name, fn) {
  try { await fn(); results.push([true, name]); console.log("PASS  " + name); }
  catch (err) { results.push([false, name]); console.log("FAIL  " + name + "\n      " + String(err.message).split("\n").join("\n      ")); }
}

const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const external = [], badResponses = [], types = new Map(), consoleErrors = [], pageErrors = [];

async function newPage(context, { width = 1366, height = 768 } = {}) {
  const page = await context.newPage();
  await page.setViewportSize({ width, height });
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => pageErrors.push(e.message));
  page.on("response", (r) => {
    const u = new URL(r.url());
    if (u.origin === base) {
      if (r.status() >= 400) badResponses.push(`${r.status()} ${u.pathname}`);
      types.set(u.pathname, r.headers()["content-type"] || "");
    }
  });
  return page;
}
async function context() {
  const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  // Anything that is not the local static server counts as a network dependency and is refused.
  await ctx.route("**/*", (route) => {
    const u = route.request().url();
    if (u.startsWith(base) || u.startsWith("data:") || u.startsWith("blob:")) return route.continue();
    external.push(u); return route.abort();
  });
  return ctx;
}
async function open(page, hash = "", query = "") {
  await page.goto(`${base}${V}/${query}#${hash}`);
  await page.waitForFunction(() => window.__blackbox && window.__blackbox.ready !== undefined, null, { timeout: 90000 });
  const ready = await page.evaluate(() => ({ ready: window.__blackbox.ready, error: window.__blackbox.error }));
  assert.equal(ready.ready, true, "viewer failed to start: " + (ready.error || ""));
  await page.waitForFunction(() => /t = \d+ \/ \d+/.test(document.getElementById("tlabel").textContent));
  await page.waitForFunction(() => document.getElementById("slicestat").textContent.includes("shown"));
}
// Clear the results area first so a wait can never be satisfied by the previous query's table.
const run = async (page) => { await page.evaluate(() => { document.getElementById("qOut").innerHTML = ""; }); await page.locator("#qRun").click(); };
const text = (page, sel) => page.locator(sel).first().innerText();
const sliceNodes = async (page) => Number((await text(page, "#slicestat")).match(/(\d+) nodes/)[1]);
const settled = async (page, t) => page.waitForFunction((t) => document.getElementById("tlabel").textContent.startsWith(`t = ${t} /`) && document.getElementById("slicestat").textContent.includes(`seq<=${t}:`), t);

try {
  const ctx = await context();
  const page = await newPage(ctx);

  await test("loads over plain http.server: worker, wasm, modules, graph.json all served and no external request", async () => {
    await open(page);
    assert.deepEqual(external, [], "external requests were attempted:\n" + external.join("\n"));
    assert.deepEqual(badResponses, [], "HTTP errors: " + badResponses.join(", "));
    for (const need of [`${V}/worker.js`, `${V}/vendor/relate-wasm/relate.js`, `${V}/vendor/relate-wasm/relate_bg.wasm`,
      `${V}/vendor/relate-wasm/snippets/relate-wasm-a53e75858bb6d8c3/js/opfs.js`, `${V}/vendor/cytoscape/cytoscape.esm.min.js`,
      `${V}/queries.json`, GRAPH]) assert.ok(types.has(need), "was not requested: " + need);
  });

  await test("MIME types: wasm is application/wasm; every script is a JavaScript type", async () => {
    assert.equal(types.get(`${V}/vendor/relate-wasm/relate_bg.wasm`), "application/wasm");
    for (const [p, t] of types) if (p.endsWith(".js")) assert.match(t, /javascript/, `${p} served as ${t}`);
    assert.match(types.get(GRAPH), /json/);
  });

  await test("Relate WASM runs in a dedicated worker and the recording is replayed (139 nodes, 410 relationships)", async () => {
    const badge = await text(page, "#badge");
    assert.match(badge, /139 nodes, 410 rels/);
    const st = await page.evaluate(() => window.__blackbox.state.storage.kind);
    assert.ok(["opfs", "memory"].includes(st));
    assert.equal(await page.evaluate(() => typeof window.RelateDb), "undefined", "Relate must not be loaded on the page thread");
  });

  await test("durable OPFS store is reused on reload (no second replay)", async () => {
    const kind = await page.evaluate(() => window.__blackbox.state.storage.kind);
    if (kind !== "opfs") { console.log("      (OPFS unavailable here; reuse not applicable)"); return; }
    await page.reload();
    await page.waitForFunction(() => window.__blackbox && window.__blackbox.ready, null, { timeout: 90000 });
    assert.match(await text(page, "#badge"), /reopened/);
  });

  await test("time machine: every slice is a Cypher seq<=t query (monotonic, edit appears at its seq)", async () => {
    await page.evaluate(() => { location.hash = ""; });
    const counts = [];
    for (const t of [0, 3, 6, 8, 10]) {
      await page.locator("#slider").fill(String(t));
      await settled(page, t);
      counts.push(await sliceNodes(page));
    }
    for (let i = 1; i < counts.length; i++) assert.ok(counts[i] >= counts[i - 1], "slice shrank: " + counts);
    assert.ok(counts[4] > counts[0], "later slice must contain more: " + counts);
    const label = (t) => page.evaluate((t) => window.__blackbox.state.view.cy.nodes("[kind = 'Symbol']").filter((n) => n.data("rawId") === "ledger.lineitem.line_total")[0].data("label"), t);
    await page.locator("#slider").fill("8"); await settled(page, 8);
    assert.ok(!(await label()).includes("edited"), "edit must not show before it lands");
    await page.locator("#slider").fill("9"); await settled(page, 9);
    assert.match(await label(), /\[edited #9\]/);
  });

  await test("arrow keys scrub time", async () => {
    await page.locator("body").click({ position: { x: 5, y: 5 } });
    await page.keyboard.press("ArrowLeft"); await settled(page, 8);
    await page.keyboard.press("ArrowRight"); await settled(page, 9);
  });

  await test("guard moment: jumps to the rejection and shows the path, locker, reason and failing test output", async () => {
    await page.locator("#guardBtn").click();
    await page.waitForFunction(() => document.getElementById("pane-guard").innerText.includes("INVARIANT_BREACH"));
    const g = await text(page, "#pane-guard");
    for (const s of ["rejected step #8", "Locked by investigator at seq 5", "ledger.money.round_money", "ledger.tax.tax_amount",
      "test_tax_rounds_half_even_on_exact_half_cent", "AssertionError"]) assert.ok(g.includes(s), "guard panel missing: " + s);
    assert.match(g, /ledger\.money\.round_money\s+(calls|is called by)\s+ledger\.tax\.tax_amount/);
    assert.match(await text(page, "#tlabel"), /t = 8 \/ 10/);
    assert.ok(await page.evaluate(() => window.__blackbox.state.view.cy.nodes(".hl").length) >= 4, "path was not highlighted");
  });

  await test("causal chain: selecting a failure runs Q3 and lights the path", async () => {
    await page.locator('#tabs button[data-tab="chain"]').click();
    await page.locator("#chainSel").selectOption("fail-0001-2");
    await page.locator("#chainGo").click();
    await page.waitForFunction(() => document.getElementById("chainOut").innerText.includes("rootcause-"));
    const c = await text(page, "#chainOut");
    for (const s of ["step-0009", "ledger.lineitem.line_total", "fail-0001-2", "path length 4", "testrun-0010", "step-0008"]) assert.ok(c.includes(s), "chain missing: " + s);
    assert.ok(await page.evaluate(() => window.__blackbox.state.view.cy.nodes(".hl").length) >= 8);
  });

  await test("query bar: Q2 returns the 8 cross-agent rows", async () => {
    await page.locator('#tabs button[data-tab="query"]').click();
    await page.locator("#qSel").selectOption("Q2");
    await run(page);
    await page.waitForFunction(() => document.querySelectorAll("#qOut table tbody tr").length > 0);
    assert.equal(await page.locator("#qOut table tbody tr").count(), 8);
    assert.match(await text(page, "#qOut table"), /patcher[\s\S]*investigator/);
    await page.locator("#qHl").click();
    assert.ok(await page.evaluate(() => window.__blackbox.state.view.cy.nodes(".hl").length) >= 3);
  });

  await test("query bar: Q4 typed text is embedded in the browser and finds the matching synthetic incident", async () => {
    await page.locator("#qSel").selectOption("Q4t");
    await page.locator("#qParams input[data-embed]").fill("FileNotFoundError: No such file or directory: out/report.csv");
    await run(page);
    await page.waitForFunction(() => document.querySelectorAll("#qOut table tbody tr").length > 0);
    assert.equal(await page.locator("#qOut table tbody tr td").first().innerText(), "INC-005");
    assert.match(await text(page, "#qOut table"), /true/); // the synthetic flag is in the result
  });

  await test("query bar: Q5, Q1 and free read-only Cypher work; writes are refused", async () => {
    for (const [q, min] of [["Q5", 4], ["Q1", 5]]) {
      await page.locator("#qSel").selectOption(q); await run(page);
      await page.waitForFunction((min) => document.querySelectorAll("#qOut table tbody tr").length >= min, min);
    }
    await page.locator("#qSel").selectOption("free");
    await page.locator("#qText").fill("MATCH (n:Step) RETURN count(n) AS steps");
    await run(page);
    await page.waitForFunction(() => document.querySelector("#qOut table td")?.innerText === "10");
    await page.locator("#qText").fill("MATCH (n:Step) DETACH DELETE n");
    await run(page);
    await page.waitForFunction(() => document.getElementById("qOut").innerText.includes("refused"));
    await page.locator("#qText").fill("MATCH (n:Step) RETURN count(n) AS steps");
    await run(page);
    await page.waitForFunction(() => document.querySelector("#qOut table td")?.innerText === "10");
  });

  await test("works with the network switched off after the initial load", async () => {
    await ctx.setOffline(true);
    await page.locator("#slider").fill("4"); await settled(page, 4);
    await page.locator("#qSel").selectOption("Q4t");
    await run(page);
    await page.waitForFunction(() => document.querySelectorAll("#qOut table tbody tr").length > 0);
    await ctx.setOffline(false);
  });

  await test("URL hash restores a view: #t=8&v=guard", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "t=8&v=guard");
    await p2.waitForFunction(() => document.getElementById("pane-guard").innerText.includes("INVARIANT_BREACH"));
    assert.match(await text(p2, "#tlabel"), /t = 8 \/ 10/);
    await p2.close();
  });

  await test("URL hash restores a query: #q=Q3&f=fail-0001-1", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "q=Q3&f=fail-0001-1");
    await p2.waitForFunction(() => document.querySelectorAll("#qOut table tbody tr").length === 1);
    assert.match(await text(p2, "#qOut table"), /rootcause-0006/);
    await p2.close();
  });

  await test("in-memory fallback: ?opfs=0 works and says so", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "", "?opfs=0");
    assert.match(await text(p2, "#badge"), /in-memory/);
    assert.match(await text(p2, "#badge"), /139 nodes/);
    await p2.close();
  });

  await test("in-memory fallback: a second tab that finds the OPFS store locked still works", async () => {
    // Use a fresh context so the first tab can take the lock (the main page above already holds it).
    const ctx2 = await context();
    const holder = await newPage(ctx2); await open(holder);
    if ((await holder.evaluate(() => window.__blackbox.state.storage.kind)) !== "opfs") {
      await ctx2.close(); console.log("      (OPFS unavailable in this browser; the ?opfs=0 test above covers the memory path)"); return;
    }
    const second = await newPage(ctx2); await open(second);
    assert.equal(await second.evaluate(() => window.__blackbox.state.storage.kind), "memory");
    assert.match(await second.evaluate(() => window.__blackbox.state.storage.reason), /lock/i);
    assert.match(await text(second, "#badge"), /139 nodes/);
    await ctx2.close();
  });

  await test("Open graph.json: a valid file replays; a wrong file shows an error and does not break the viewer", async () => {
    const p2 = await newPage(ctx); await open(p2, "", "?opfs=0");
    await p2.locator("#file").setInputFiles(`${root}${GRAPH}`);
    await p2.waitForFunction(() => document.getElementById("badge").textContent.includes("demo-flight.graph.json"));
    await p2.locator("#file").setInputFiles({ name: "bad.json", mimeType: "application/json", buffer: Buffer.from('{"hello":1}') });
    await p2.waitForFunction(() => !document.getElementById("error").hidden);
    assert.match(await text(p2, "#error"), /not a blackbox-graph\/1 file/);
    await p2.close();
  });

  await test("layout: 1366x768 has no page overflow and all regions are visible", async () => {
    const m = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: innerWidth, sh: document.documentElement.scrollHeight, ih: innerHeight,
      cy: document.getElementById("cy").getBoundingClientRect().toJSON(), tl: document.getElementById("timeline").getBoundingClientRect().toJSON(),
      side: document.getElementById("side").getBoundingClientRect().toJSON() }));
    assert.ok(m.sw <= m.iw + 1, `horizontal overflow ${m.sw} > ${m.iw}`);
    assert.ok(m.sh <= m.ih + 1, `vertical overflow ${m.sh} > ${m.ih}`);
    assert.ok(m.cy.width > 600 && m.cy.height > 300 && m.tl.height > 60 && m.side.width > 300, JSON.stringify(m));
  });

  await test("layout: phone width 390x844 has no horizontal overflow and the canvas, timeline and panel are all reachable", async () => {
    const ph = await newPage(ctx, { width: 390, height: 844 });
    await open(ph);
    const m = await ph.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: innerWidth, cy: document.getElementById("cy").getBoundingClientRect().toJSON(),
      tl: document.getElementById("timeline").getBoundingClientRect().toJSON() }));
    assert.ok(m.sw <= m.iw + 1, `horizontal overflow ${m.sw} > ${m.iw}`);
    assert.ok(m.cy.width >= 380 && m.cy.height >= 250, JSON.stringify(m));
    await ph.locator("#guardBtn").click();
    await ph.waitForFunction(() => document.getElementById("pane-guard").innerText.includes("INVARIANT_BREACH"));
    await ph.screenshot({ path: process.env.SHOT_PHONE || "phone.png", fullPage: true });
    await ph.close();
  });

  // ---------------------------------------------------------------- redesign: isometric workflow view
  const overlapping = (a, b) => a.left < b.right - 1 && a.right > b.left + 1 && a.top < b.bottom - 1 && a.bottom > b.top + 1;
  async function noOverlap(p, label) {
    await p.evaluate(() => { location.hash = "t=10"; });
    await p.waitForTimeout(900);
    const r = await p.evaluate(() => {
      const box = (el) => { const b = el.getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom }; };
      const slabs = [...document.querySelectorAll("#isohost .step .walls")].map((el) => ({ seq: el.closest(".step").dataset.seq, ...box(el) }));
      const over = {};
      for (const sel of ["#explorer", "#topbar .pillbar", "#side", "#tools .capsule", "#timeline"]) {
        const els = [...document.querySelectorAll(sel)].filter((e) => e.offsetParent !== null && !e.classList.contains("hidden"));
        els.forEach((e, i) => { over[sel + i] = box(e); });
      }
      return { slabs, over, explorer: document.querySelector(".app").classList.contains("ex-open") };
    });
    assert.equal(r.slabs.length, 10);
    for (const s of r.slabs) for (const [k, o] of Object.entries(r.over)) assert.ok(!overlapping(s, o), `${label}: slab #${s.seq} overlaps ${k} ${JSON.stringify(o)} vs ${JSON.stringify(s)}`);
  }
  for (const [w, h] of [[1440, 900], [1280, 720]]) {
    await test(`layout ${w}x${h}: the #1 to #10 path never sits under the explorer, pill bar, inspector, capsules or dock`, async () => {
      const p = await newPage(ctx, { width: w, height: h });
      await open(p);
      await p.waitForTimeout(700);
      await noOverlap(p, `${w}x${h}`);
      // and again with the explorer toggled the other way
      await p.locator("#explToggle").click();
      await p.waitForTimeout(900);
      await noOverlap(p, `${w}x${h} explorer toggled`);
      const m = await p.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: innerWidth, sh: document.documentElement.scrollHeight, ih: innerHeight }));
      assert.ok(m.sw <= m.iw + 1 && m.sh <= m.ih + 1, JSON.stringify(m));
      await p.close();
    });
  }

  await test("every t from 1 to 10 renders: slabs shown equal t, health badge and slice count follow the Cypher result", async () => {
    const p = await newPage(ctx);
    await open(p, "t=1");
    for (let t = 1; t <= 10; t++) {
      await p.locator("#slider").fill(String(t)); await settled(p, t);
      const shown = await p.evaluate(() => [...document.querySelectorAll("#isohost .step")].filter((e) => !e.classList.contains("future")).length);
      assert.equal(shown, t, `slabs shown at t=${t}`);
      const health = await text(p, "#health");
      if (t < 10) assert.equal(health, "36/40 pass", `health at t=${t}`); else assert.equal(health, "40/40 pass");
    }
    await p.close();
  });

  await test("guard moment choreography: reaching t=8 fires the prism shockwave and the slab recoil, and the inspector lands on #8", async () => {
    const p = await newPage(ctx);
    await open(p, "t=7");
    await p.evaluate(() => { window.__fx = new Set(); new MutationObserver((ms) => ms.forEach((m) => { const c = m.target.classList; for (const k of ["shock", "recoil", "flash", "enter"]) if (c.contains(k)) window.__fx.add(k); }))
      .observe(document.getElementById("isohost"), { attributes: true, attributeFilter: ["class"], subtree: true }); });
    await p.keyboard.press("ArrowRight");
    await settled(p, 8);
    await p.waitForFunction(() => ["shock", "recoil"].every((k) => window.__fx.has(k)), null, { timeout: 4000 });
    await p.waitForFunction(() => document.getElementById("pane-inspect").innerText.includes("#8 propose_edit") && document.getElementById("pane-inspect").innerText.includes("REJECTED"));
    assert.match(await text(p, "#pane-inspect"), /invariant #4/);
    await p.keyboard.press("ArrowRight"); await settled(p, 9);
    await p.keyboard.press("ArrowRight"); await settled(p, 10);
    await p.waitForFunction(() => document.getElementById("health").textContent === "40/40 pass");
    await p.close();
  });

  await test("shortcuts: g jumps to the guard moment, space plays and pauses", async () => {
    const p = await newPage(ctx);
    await open(p, "t=2");
    await p.locator("body").click({ position: { x: 5, y: 5 } });
    await p.keyboard.press("g"); await settled(p, 8);
    await p.keyboard.press("ArrowLeft"); await settled(p, 7);
    await p.keyboard.press(" ");
    await p.waitForFunction(() => document.getElementById("play").innerText.includes("Pause"));
    await settled(p, 8);
    await p.keyboard.press(" ");
    await p.waitForFunction(() => document.getElementById("play").innerText.includes("Play"));
    await p.close();
  });

  await test("Run Cypher in this tab: the call to action runs real Cypher and shows rows with a millisecond timing", async () => {
    const p = await newPage(ctx);
    await open(p, "q=Q2");
    await p.waitForFunction(() => document.querySelectorAll("#qOut table tbody tr").length === 8);
    assert.equal((await text(p, "#qRun")).trim(), "Run Cypher in this tab");
    await p.evaluate(() => { document.getElementById("qOut").innerHTML = ""; });
    await p.locator("#qRun").click();
    await p.waitForFunction(() => /8 rows in [\d.]+ ms \(Relate WASM, in this tab\)/.test(document.getElementById("qOut").innerText));
    // Q1..Q5 quick-select chips switch the preset
    await p.locator('#qChips [data-q="Q5"]').click();
    assert.equal(await p.locator("#qSel").inputValue(), "Q5");
    await p.close();
  });

  await test("rail modes switch view and layers; layers fade (14%) instead of vanishing in the isometric view", async () => {
    const p = await newPage(ctx);
    await open(p);
    if (!(await p.locator("#layers").isVisible())) await p.locator("#explToggle").click();
    await p.locator('#layers [data-layer="evidence"]').click();
    await p.waitForTimeout(500);
    assert.equal(await p.evaluate(() => Number(getComputedStyle(document.querySelector("#isohost .gates")).opacity).toFixed(2)), "0.14");
    await p.locator('#layers [data-layer="evidence"]').click();
    await p.locator('.rail-btn[data-mode="code"]').click();
    await p.waitForTimeout(500);
    assert.equal(await p.evaluate(() => getComputedStyle(document.getElementById("cy")).visibility), "visible");
    assert.equal(await p.evaluate(() => getComputedStyle(document.getElementById("isohost")).visibility), "hidden");
    await p.locator('.rail-btn[data-mode="workflow"]').click();
    await p.close();
  });

  await test("the tooltip on the Relate badge shows the whole sentence, never clipped", async () => {
    const p = await newPage(ctx);
    await open(p, "", "?opfs=0");
    await p.locator("#badge").hover();
    await p.waitForFunction(() => !document.getElementById("tip").hidden);
    const tip = await p.evaluate(() => { const t = document.getElementById("tip"); return { text: t.textContent, sw: t.scrollWidth, cw: t.clientWidth, sh: t.scrollHeight, ch: t.clientHeight }; });
    assert.match(tip.text, /Relate WASM 1\.5\.0/); assert.match(tip.text, /0 external network calls/);
    assert.ok(tip.sw <= tip.cw + 1 && tip.sh <= tip.ch + 1, JSON.stringify(tip));
    assert.doesNotMatch(tip.text, /\u2026|\.\.\.$/);
    await p.close();
  });

  await test("prefers-reduced-motion: no CSS animation runs on the scene", async () => {
    const rctx = await browser.newContext({ viewport: { width: 1366, height: 768 }, reducedMotion: "reduce" });
    const p = await rctx.newPage();
    await p.goto(`${base}${V}/#t=10`);
    await p.waitForFunction(() => window.__blackbox && window.__blackbox.ready, null, { timeout: 90000 });
    const running = await p.evaluate(() => document.getAnimations().filter((a) => a.playState === "running" && a.effect && a.effect.getTiming().iterations !== 0 && a.effect.getComputedTiming().duration > 1).length);
    assert.equal(running, 0);
    await rctx.close();
  });

  await test("no console errors and no uncaught page errors during the whole run", async () => {
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);
    assert.deepEqual(external, [], "external requests: " + external.join(", "));
  });
} finally {
  await browser.close();
  server.kill();
}
const failed = results.filter(([ok]) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} browser checks passed`);
process.exit(failed ? 1 : 0);