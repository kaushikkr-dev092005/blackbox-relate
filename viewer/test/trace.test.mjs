// Browser tests for the causal event graph (viewer/trace.html), run against a real `python -m http.server`.
// Every number below is also asserted by tests/trace/test_questions.py against the Python driver: the browser must agree.
// Usage: node viewer/test/trace.test.mjs [rootDir]       Exit codes: 0 pass, 1 failure, 77 skipped (no browser / playwright-core).
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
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
const SITE = process.env.SITE === "1";
const V = SITE ? "" : "/viewer";
const manifest = JSON.parse(readFileSync(`${root}${SITE ? "" : "/viewer"}/data/MANIFEST.json`, "utf8"));   // the node and relationship counts of the committed store
const COUNTS = new RegExp(`${manifest.plain.counts} nodes, ${manifest.plain.relationships} rels`);

const results = [];
async function test(name, fn) {
  try { await fn(); results.push([true, name]); console.log("PASS  " + name); }
  catch (err) { results.push([false, name]); console.log("FAIL  " + name + "\n      " + String(err.message).split("\n").join("\n      ")); }
}

const browser = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const external = [], badResponses = [], consoleErrors = [], pageErrors = [];
async function newPage(ctx, { width = 1440, height = 900 } = {}) {
  const page = await ctx.newPage();
  await page.setViewportSize({ width, height });
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => pageErrors.push(e.message));
  page.on("response", (r) => { const u = new URL(r.url()); if (u.origin === base && r.status() >= 400) badResponses.push(`${r.status()} ${u.pathname}`); });
  return page;
}
async function context() {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.route("**/*", (route) => { const u = route.request().url(); if (u.startsWith(base) || u.startsWith("data:") || u.startsWith("blob:")) return route.continue(); external.push(u); return route.abort(); });
  return ctx;
}
async function open(page, hash = "", query = "") {
  await page.goto(`${base}${V}/trace.html${query}#${hash}`);
  await page.waitForFunction(() => window.__trace && window.__trace.ready !== undefined, null, { timeout: 90000 });
  const r = await page.evaluate(() => ({ ready: window.__trace.ready, error: window.__trace.error }));
  assert.equal(r.ready, true, "trace viewer failed to start: " + (r.error || ""));
  await page.waitForFunction(() => /t = \d+ \/ \d+/.test(document.getElementById("tlabel").textContent));
}
const text = (p, sel) => p.locator(sel).first().innerText();
const askRows = async (p, qid) => {
  await p.evaluate(() => { document.getElementById("askOut") && (document.getElementById("askOut").innerHTML = ""); });
  await p.locator(`#askList [data-q="${qid}"]`).click();
  await p.waitForFunction(() => /\d+ rows? in [\d.]+ ms/.test(document.getElementById("askOut").innerText) || document.getElementById("askOut").innerText.includes("(no rows)"));
  return p.locator("#askOut table tbody tr").count();
};

try {
  const ctx = await context();
  const page = await newPage(ctx);

  await test("loads over plain http.server and opens the NATIVE store committed in the repo, with no external request", async () => {
    await open(page);
    const badge = await text(page, "#modeBadge");
    assert.match(badge, /native store opened in Relate WASM/);
    assert.match(badge, COUNTS);
    assert.deepEqual(external, []);
    assert.deepEqual(badResponses, []);
    assert.equal(await page.evaluate(() => typeof window.RelateDb), "undefined", "Relate must live in the worker, not the page");
  });

  await test("the run list has the 11 runs (recorded, control, forks, replays, three edit-log controls); the recording has 150 events and its pinned chain head", async () => {
    assert.equal(await page.locator("#runSel option").count(), 11);
    const info = await text(page, "#runInfo");
    assert.match(info, /events 150/); assert.match(info, /83a4402d5454b06f/);
    assert.match(info, /1 stale read, 1 clobber, loop of 6, invented API/);
    assert.match(await text(page, "#health"), /5\/42 tests failing/);
  });

  await test("Ask the graph: every canned question returns what the Python tests pin", async () => {
    await page.locator("#cypherBtn").click();
    assert.equal(await askRows(page, "who-broke-build"), 11);
    assert.match(await text(page, "#askOut table tbody tr"), /^138\s+ada\s+ledger\/lineitem\.py/);
    assert.equal(await askRows(page, "stale-reads"), 1);
    assert.match(await text(page, "#askOut table tbody tr"), /39\s+ada[\s\S]*57\s+ben[\s\S]*138/);
    assert.equal(await askRows(page, "loops"), 1);
    assert.equal(await askRows(page, "hallucinated-api"), 1);
    assert.match(await text(page, "#askOut table"), /round_half_up_cents/);
    assert.equal(await askRows(page, "commit-depends-on"), 3);
    assert.equal(await askRows(page, "waste"), 7);   // ada: 1 class, ben: 3, cy: 3
    assert.equal(await askRows(page, "blast-radius"), 84);
  });

  await test("the exact Cypher is shown next to the result, and it is the text from the Python module", async () => {
    const cypher = await text(page, "#askCypher");
    assert.match(cypher, /SHORTEST 1 \(t\)<-\[:DERIVED_FROM\]-\+\(d:Event\)/);
    const shipped = await (await fetch(`${base}${V}/data/questions.json`)).json();
    assert.equal(cypher.trim(), shipped.questions.find((q) => q.id === "blast-radius").cypher.trim());
  });

  await test("a free choice of event: the blast radius of event 138 is 12 events", async () => {
    await page.locator('#askParams [data-p="seq"]').fill("138");
    await page.locator("#askRun").click();
    await page.waitForFunction(() => document.querySelectorAll("#askOut table tbody tr").length === 12);
  });

  await test("causal cone of the clobbering write #138: depends on 45, influenced 12, both lit in the graph", async () => {
    await page.evaluate(() => { location.hash = "sel=138&v=cone"; });
    const p2 = await newPage(ctx);
    await open(p2, "sel=138&v=cone");
    await p2.waitForFunction(() => /Causal cone of\s*#138/.test(document.getElementById("pane-cone").innerText));
    const t = await text(p2, "#pane-cone");
    assert.match(t, /DEPENDS ON\s*45/); assert.match(t, /INFLUENCED\s*12/);
    const lit = await p2.evaluate(() => { const { A } = window.__trace.graphs(); return { anc: A.cy.nodes(".anc").length, desc: A.cy.nodes(".desc").length }; });
    assert.deepEqual(lit, { anc: 45, desc: 12 });
    await p2.close();
  });

  await test("hazard overlay: shows the stale read and the clobber, outlines the 6 loop events, and selecting #57 explains it", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "mode=hazards&sel=57");
    const s = await p2.evaluate(() => { const { A } = window.__trace.graphs(); return { hazEdges: A.cy.edges(".hazard").filter((e) => !e.hasClass("off")).length, loop: A.cy.nodes(".loop").length, hl: A.cy.nodes(".haz").length }; });
    assert.equal(s.hazEdges, 2); assert.equal(s.loop, 6); assert.ok(s.hl >= 9, "hazard nodes: " + s.hl);
    await p2.waitForFunction(() => document.getElementById("pane-inspect").innerText.includes("removed by the write at #138"));
    assert.match(await text(p2, "#pane-inspect"), /stale read/);
    await p2.close();
  });

  await test("hazard button jumps to the first hazard (#39, the stale read) and the control run has no hazard at all", async () => {
    const p2 = await newPage(ctx);
    await open(p2);
    await p2.locator("#hazBtn").click();
    await p2.waitForFunction(() => document.getElementById("tlabel").textContent.startsWith("t = 39 /") || document.getElementById("pane-inspect").innerText.includes("#39"), null, { timeout: 10000 });
    await p2.locator("#cypherBtn").click();
    assert.equal(await askRows(p2, "who-broke-build"), 11);
    await p2.locator("#runSel").selectOption("control");
    await p2.waitForFunction(() => document.getElementById("runInfo").innerText.includes("0 stale read, 0 clobber, no loop, no invented API"));
    await p2.locator("#askContributors").waitFor();
    assert.match(await text(p2, "#askOut"), /^Final test run passed\./);
    await p2.locator("#askContributors").click();
    await p2.waitForFunction(() => document.querySelectorAll("#askOut table tbody tr").length === 6);
    await p2.close();
  });

  await test("waste heatmap colours events by class, with the CLI's numbers (98 contributing, 40 no-op, 3 reverted, 9 unused)", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "mode=waste");
    const counts = await p2.evaluate(() => { const { A } = window.__trace.graphs(); const m = {}; A.cy.nodes().forEach((n) => { m[n.data("waste")] = (m[n.data("waste")] || 0) + 1; }); return m; });
    assert.deepEqual(counts, { contributing: 98, no_op: 40, reverted: 3, unused: 9 });
    const fills = await p2.evaluate(() => { const { A } = window.__trace.graphs(); return [...new Set(A.cy.nodes().map((n) => n.data("fill")))].sort(); });
    assert.equal(fills.length, 4);
    assert.match(await text(p2, "#wasteBars"), /cy 41 of 68 wasted \(60%\)/);
    await p2.close();
  });

  await test("fork split view: the replayed counterfactual next to the recording, with the diff numbers from Cypher", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "mode=compare&run=fix-race-replay");
    await p2.waitForFunction(() => document.getElementById("pane-diff").innerText.includes("fix-race-replay vs planted"));
    const t = await text(p2, "#pane-diff");
    assert.match(t, /IDENTICAL\s*138/); assert.match(t, /CHANGED\s*12/); assert.match(t, /ADDED\s*3/);
    assert.match(t, /test_negative_unit_price_is_rejected/);
    const g = await p2.evaluate(() => { const { A, B } = window.__trace.graphs(); const r = (g) => g.cy.container().getBoundingClientRect().toJSON();
      return { a: A.cy.nodes().length, b: B.cy.nodes().length, ra: r(A), rb: r(B), added: B.cy.nodes().filter((n) => n.data("fill") === "#93D897").length }; });
    assert.equal(g.a, 150); assert.equal(g.b, 153); assert.equal(g.added, 3);
    assert.ok(g.ra.height > 150 && g.rb.height > 150 && g.rb.top >= g.ra.bottom - 2, "two stacked graphs: " + JSON.stringify(g));
    assert.match(await text(p2, "#runInfo"), /re-executed 18 of 150 \(12\.0%\), reused 132, removed 0, inserted 3/);
    await p2.close();
  });

  await test("timeline: seq <= t is a Cypher slice; arrow keys move between events; space plays", async () => {
    const p2 = await newPage(ctx);
    await open(p2);
    await p2.locator("#slider").fill("57");
    await p2.waitForFunction(() => document.getElementById("slicestat").textContent.includes("seq<=57: 57 events"));
    await p2.locator("body").click({ position: { x: 5, y: 5 } });
    await p2.keyboard.press("ArrowRight");
    await p2.waitForFunction(() => document.getElementById("pane-inspect").innerText.includes("#58"));
    await p2.locator("#slider").fill("0");
    await p2.keyboard.press(" ");
    await p2.waitForFunction(() => Number(document.getElementById("slider").value) > 3);
    await p2.keyboard.press(" ");
    await p2.close();
  });

  await test("fallback: ?native=0 replays the JSON projection, says so in the badge, and answers the same question the same way", async () => {
    const p2 = await newPage(ctx);
    await open(p2, "", "?native=0");
    const badge = await text(p2, "#modeBadge");
    assert.match(badge, /JSON projection replayed \(fallback, not the native store\)/);
    assert.match(badge, COUNTS);
    await p2.locator("#cypherBtn").click();
    assert.equal(await askRows(p2, "who-broke-build"), 11);
    await p2.close();
  });

  await test("layout: 1440x900 and 1280x720 have no page overflow; the graph is not under the explorer, inspector or dock", async () => {
    for (const [w, h] of [[1440, 900], [1280, 720]]) {
      const p2 = await newPage(ctx, { width: w, height: h });
      await open(p2);
      await p2.waitForTimeout(500);
      const m = await p2.evaluate(() => {
        const b = (el) => { const r = el.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom }; };
        const { A } = window.__trace.graphs();
        const box = A.cy.nodes().boundingBox(), z = A.cy.zoom(), pan = A.cy.pan(), host = document.getElementById("cyA").getBoundingClientRect();
        const g = { left: host.left + box.x1 * z + pan.x, right: host.left + box.x2 * z + pan.x, top: host.top + box.y1 * z + pan.y, bottom: host.top + box.y2 * z + pan.y };
        const over = [...document.querySelectorAll("#explorer, #side, #timeline, #topbar .pillbar, #tools .capsule")].filter((e) => e.offsetParent !== null && !e.classList.contains("hidden")).map((e) => [e.id || e.className, b(e)]);
        return { g, over, sw: document.documentElement.scrollWidth, iw: innerWidth, sh: document.documentElement.scrollHeight, ih: innerHeight };
      });
      assert.ok(m.sw <= m.iw + 1 && m.sh <= m.ih + 1, `overflow at ${w}x${h}: ${JSON.stringify(m)}`);
      for (const [name, o] of m.over) {
        const hit = m.g.left < o.right - 1 && m.g.right > o.left + 1 && m.g.top < o.bottom - 1 && m.g.bottom > o.top + 1;
        assert.ok(!hit, `${w}x${h}: graph overlaps ${name}: ${JSON.stringify({ g: m.g, o })}`);
      }
      await p2.close();
    }
  });

  await test("both pages link to each other (act 1 guard, act 2 causal) and the guard viewer still starts", async () => {
    const p2 = await newPage(ctx);
    await open(p2);
    assert.equal(await p2.locator("#navGuard").getAttribute("href"), "./index.html");
    await p2.goto(`${base}${V}/index.html`);
    await p2.waitForFunction(() => window.__blackbox && window.__blackbox.ready);
    assert.equal(await p2.locator("#navTrace").getAttribute("href"), "./trace.html");
    await p2.close();
  });

  await test("no console errors and no uncaught page errors during the whole run", async () => {
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);
    assert.deepEqual(external, []);
  });
} finally {
  await browser.close();
  server.kill();
}
const failed = results.filter(([ok]) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} trace viewer checks passed`);
process.exit(failed ? 1 : 0);
