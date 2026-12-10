// Blackbox.relate: Which Agent Erased the Fix? Every number, test name, line and path on this page is a Cypher result from the
// committed recording (stores/trace.rl, opened in Relate WASM). The statements come from data/incident.json, exported from
// blackbox/trace/incident.py, so the text shown here is the text the Python tests ran. data/incident.json lists the four decisions
// and the queries; it holds no outcomes. The only precomputed item is the full-rerun comparison, and it is labelled as such.
import { openTraceStore } from "./trace-open.js";

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const word = (n) => WORDS[n] ?? String(n);
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const S = { db: null, inc: null, mode: null, manifest: null, base: new Map(), cache: new Map(), choice: null, ctrl: null, full: false };

const rows = (name, params) => S.db.rows(S.inc.queries[name], params);
const run = (c) => c.replay || c.run;
const stripRun = (id) => String(id ?? "").replace(/^[^:]+:/, "");
const eventLink = (r, seq) => `./trace.html#run=${encodeURIComponent(r)}&sel=${seq}`;

// ------------------------------------------------------------------------------------------------ text diff (small files, LCS)
function lineDiff(a, b, context = 2) {
  const x = a.split("\n"), y = b.split("\n");
  const n = x.length, m = y.length, L = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const ops = []; let i = 0, j = 0;
  while (i < n && j < m) { if (x[i] === y[j]) { ops.push([" ", x[i]]); i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) ops.push(["-", x[i++]]); else ops.push(["+", y[j++]]); }
  while (i < n) ops.push(["-", x[i++]]);
  while (j < m) ops.push(["+", y[j++]]);
  const keep = new Set();
  ops.forEach(([t], k) => { if (t !== " ") for (let d = -context; d <= context; d++) keep.add(k + d); });
  const out = []; let gap = false;
  ops.forEach((op, k) => { if (keep.has(k)) { if (gap) out.push(["…", ""]); out.push(op); gap = false; } else gap = true; });
  return { ops: out, changed: ops.filter(([t]) => t !== " ").length };
}
function diffHtml(d, title) {
  const cls = { "+": "add", "-": "del", " ": "ctx", "…": "ctx" };
  return `<div class="diff" role="group" aria-label="${esc(title)}"><div class="l hdr">${esc(title)}</div>` +
    d.ops.map(([t, s]) => `<div class="l ${cls[t]}">${esc(t === "…" ? "…" : t + " " + s)}</div>`).join("") + "</div>";
}

// ------------------------------------------------------------------------------------------------ data for one choice
function checkCounts(c) {
  // rerun + reused + removed = original events; rerun + reused + inserted = replay events. A page that cannot add up refuses to show.
  if (c.rerun + c.reused + c.removed !== c.original || c.rerun + c.reused + c.inserted !== c.replay) {
    throw new Error(`replay accounting does not add up: ${JSON.stringify(c)}`);
  }
  return c;
}

async function loadChoice(c) {
  if (S.cache.has(c.id)) return S.cache.get(c.id);
  const results = await rows("final_results", { run: run(c) });
  const out = { c, results, failing: results.filter((r) => r.result === "fail").map((r) => r.test), flips: [], counts: null, files: [], steps: [], path: null };
  if (c.replay) {
    out.flips = results.filter((r) => S.base.has(r.test) && S.base.get(r.test) !== r.result).map((r) => ({ test: r.test, before: S.base.get(r.test), after: r.result }));
    out.counts = checkCounts((await rows("counts", { replay: c.replay }))[0]);
    const [a, b] = await Promise.all([rows("final_files", { run: c.run }), rows("final_files", { run: c.replay })]);
    const bm = new Map(b.map((f) => [f.path, f]));
    out.files = a.filter((f) => bm.has(f.path) && bm.get(f.path).hash !== f.hash).map((f) => ({ path: f.path, before: f.content, after: bm.get(f.path).content, a: f, b: bm.get(f.path) }));
    for (const step of c.steps) {
      const original = await rows("intervened", { run: c.run, step });
      const replayed = await rows("intervened_in_replay", { replay: c.replay, ekeys: original.map((e) => e.ekey), inserted: [`${step}@refresh`] });
      const key = original.find((e) => e.kind === "file_read" || e.kind === "message") || original[0];
      let path = null;
      if (key) {
        const final = S.base.get("__final_seq");
        path = (await rows("dependency_path", { run: c.run, seq: key.seq, final }))[0] || null;
      }
      out.steps.push({ step, original, replayed, key, path });
    }
  }
  S.cache.set(c.id, out);
  return out;
}

// ------------------------------------------------------------------------------------------------ rendering
function describe(e) {
  if (!e) return "";
  let p = {}; try { p = JSON.parse(e.payload); } catch { /* messages are plain text */ }
  if (e.kind === "file_read") return `#${e.seq} ${e.agent} read ${e.name} (${stripRun(p.version)})`;
  if (e.kind === "file_write") return `#${e.seq} ${e.agent} wrote ${e.name} (${stripRun(p.version)})`;
  if (e.kind === "message") return `#${e.seq} ${e.agent}: ${String(e.payload).replace(/\s+/g, " ").slice(0, 200)}`;
  return `#${e.seq} ${e.agent} ${e.kind} ${e.name}`;
}

function renderQuestion() {
  const o = S.cache.get("original");
  const agents = new Set(S.inc.choices.flatMap((c) => c.steps.map((s) => s.split(".")[0])));
  $("#question").textContent = `${cap(word(agents.size))} agents broke ${word(o.failing.length)} tests. Which decision would you change?`;
}

async function renderEvidence() {
  const o = S.cache.get("original");
  const loss = (await rows("loss_versions", { run: S.inc.run }))[0];
  const stale = (await rows("stale_reads", { run: S.inc.run }))[0];
  const ada = S.cache.get("ada");
  const showTest = (ada && ada.flips[0] && ada.flips[0].test) || o.failing[0];
  const payload = (await rows("final_payload", { run: S.inc.run }))[0];
  let msg = ""; try { msg = JSON.parse(payload.payload).failed[showTest] || ""; } catch { /* no message */ }
  let html = `<p><b>Failing:</b> <code>${esc(showTest)}</code><br><span class="dim small">${esc(msg)}</span></p>`;
  if (!loss) {
    html += `<p>The graph records no supported lost update in this run.</p>`;
  } else {
    const ben = cap(loss.other_agent), ada2 = cap(loss.writer);
    const first = lineDiff(loss.before, loss.change), second = lineDiff(loss.change, loss.after);
    html += `<p><span class="tag bad">CLOBBERED</span> <b>${esc(ada2)}'s edit #${loss.write_seq}</b> wrote <code>${esc(loss.path)}</code> from an outdated read` +
      `${stale ? ` (<a href="${eventLink(S.inc.run, stale.read_seq)}">read #${stale.read_seq}</a>)` : ""} and removed ${esc(ben)}'s change ` +
      `(<a href="${eventLink(S.inc.run, loss.lost_event)}">edit #${loss.lost_event}</a>). End state: <b>${esc(loss.end_state)}</b>.</p>`;
    html += diffHtml(first, `${ben}'s edit #${loss.lost_event}: ${loss.path} v${loss.before_no} → v${loss.change_no}`);
    html += diffHtml(second, `${ada2}'s overwrite #${loss.write_seq}: ${loss.path} v${loss.change_no} → v${loss.after_no}`);
    html += `<p class="small dim">Recorded versions: ` +
      [["read", stale && stale.read_seq], ["edit", loss.lost_event], ["overwrite", loss.write_seq]].filter(([, s]) => s)
        .map(([k, s]) => `<a href="${eventLink(S.inc.run, s)}">${k} #${s}</a>`).join(" · ") + `. These come from the <code>clobbers</code> and <code>loss_versions</code> queries below.</p>`;
  }
  html += `<details><summary>Cypher behind this section</summary><pre>${esc(S.inc.queries.clobbers.trim())}</pre><pre>${esc(S.inc.queries.stale_reads.trim())}</pre></details>`;
  $("#evidenceBody").innerHTML = html;
}

function renderChoices() {
  const el = $("#choices");
  el.innerHTML = S.inc.choices.map((c, i) => {
    const d = S.cache.get(c.id), on = S.choice === c.id;
    return `<button type="button" role="radio" class="choice" data-choice="${esc(c.id)}" aria-checked="${on}" tabindex="${on || (!S.choice && i === 0) ? 0 : -1}">` +
      `<span class="name">${esc(c.title)}</span>` +
      `<span class="num ${d.failures === 0 ? "green" : "red"}">${d.failing.length}</span>` +
      `<span class="small dim">of ${d.results.length} tests fail${c.replay ? "" : " in the recording"}</span></button>`;
  }).join("");
}

function setChoice(id, { push = true } = {}) {
  if (!S.inc.choices.some((c) => c.id === id)) id = "original";
  S.choice = id;
  if (push) { const u = new URL(location.href); u.searchParams.set("choice", id); history.pushState({ choice: id }, "", u); }
  renderChoices(); renderResult();
  window.__incident.choice = id;
}

function pathHtml(p) {
  if (!p) return `<p class="dim small">The graph has no dependency path from this decision to the final test run.</p>`;
  const labels = p.labels.slice().reverse(), seqs = p.seqs.slice().reverse();
  const items = labels.map((l, i) => `<span class="n" title="${esc(l)}">#${seqs[i]} ${esc(l.split(" ").slice(0, 3).join(" "))}</span>`);
  const shown = items.length > 9 ? [...items.slice(0, 4), `<span class="a">… ${items.length - 8} more …</span>`, ...items.slice(-4)] : items;
  return `<div class="path" aria-label="dependency path, ${p.hops} hops">${shown.join('<span class="a" aria-hidden="true">→</span>')}</div>` +
    `<p class="small dim">${p.hops} causal hops by <code>DERIVED_FROM</code> (${[...new Set(p.rules)].join(", ")}). Reachability by shortest path.</p>`;
}

function renderResult() {
  const d = S.cache.get(S.choice), c = d.c, n = d.results.length;
  const rec = c.replay;
  let h = `<h3>${esc(c.title)} ${rec ? '<span class="tag pre" title="stored in the recording; not executed in your browser">precomputed replay</span>' : '<span class="tag">recorded</span>'}</h3>` +
    `<p>${esc(c.decision)}</p>`;
  h += `<div class="kv"><div><small>final test run</small><b>${d.failing.length} of ${n} fail</b></div>`;
  if (d.counts) {
    const k = d.counts, pct = (100 * k.rerun / k.original).toFixed(1);
    h += `<div><small>re-executed</small><b>${k.rerun} of ${k.original}</b> <span class="small dim">${pct}% of the original events</span></div>` +
      `<div><small>reused</small><b>${k.reused}</b></div><div><small>removed / inserted</small><b>${k.removed} / ${k.inserted}</b></div>` +
      `<div><small>replay events</small><b>${k.replay}</b> <span class="small dim">${k.rerun} + ${k.reused} + ${k.inserted}</span></div>`;
  }
  h += `</div>`;
  if (rec) {
    h += `<h3>Intervention</h3>`;
    for (const s of d.steps) {
      h += `<p class="small"><b>${esc(s.step)}</b><br>was: <code>${esc(describe(s.key))}</code>`;
      const refresh = s.replayed.find((e) => e.kind === "file_read" && e.ekey.includes("@refresh"));
      const now = refresh || s.replayed.find((e) => s.key && e.ekey === s.key.ekey);
      if (now) h += `<br>now: <code>${esc(describe(now))}</code>${refresh ? " (the replay inserted this read just before the edit)" : ""}`;
      h += `</p>`;
    }
    h += `<h3>Test outcomes</h3>`;
    h += d.flips.length ? `<ul class="flips" aria-label="tests that changed">${d.flips.map((f) => `<li><span class="tag ok">${esc(f.before)} → ${esc(f.after)}</span> ${esc(f.test)}</li>`).join("")}</ul>` : `<p>No test changed outcome.</p>`;
    if (d.failing.length) h += `<p class="small"><b>Still failing:</b></p><ul class="flips">${d.failing.map((t) => `<li><span class="tag bad">fail</span> ${esc(t)}</li>`).join("")}</ul>`;
    h += `<h3>Affected dependency path</h3>` + d.steps.map((s) => `<p class="small"><b>${esc(s.step)}</b> to the final test run of the recording</p>${pathHtml(s.path)}`).join("");
    h += `<h3>File changes, original → replay</h3>`;
    h += d.files.length ? d.files.map((f) => { const df = lineDiff(f.before, f.after); return diffHtml(df, `${f.path}: ${f.a.version_no === f.b.version_no ? "v" + f.a.version_no : "v" + f.a.version_no + " → v" + f.b.version_no} (${df.changed} changed lines)`); }).join("") : `<p>No file differs.</p>`;
  } else {
    h += `<h3>Failing in the recording</h3><ul class="flips">${d.failing.map((t) => `<li><span class="tag bad">fail</span> ${esc(t)}</li>`).join("")}</ul>`;
  }
  h += `<h3>Reproduce it</h3><div class="cmd"><pre id="cmdText">${esc(S.inc.reproduce.replace("{id}", c.id))}</pre><button class="btn" type="button" id="copy">Copy</button></div>` +
    `<p class="small dim">Runs in a temporary store from a clean checkout, never touches the committed one, and prints these same numbers.</p>`;
  const links = [`<a href="./trace.html#run=${encodeURIComponent(run(c))}${rec ? "&mode=compare" : ""}">${rec ? "Open the split view in the full graph" : "Open the recording in the full graph"}</a>`];
  h += `<p class="small">${links.join(" · ")}</p>`;
  const used = rec ? ["final_results", "counts", "intervened", "intervened_in_replay", "final_files", "dependency_path"] : ["final_results"];
  h += `<details><summary>Underlying queries (parameters: run = ${esc(run(c))})</summary>${used.map((q) => `<p class="small"><b>${q}</b></p><pre>${esc(S.inc.queries[q].trim())}</pre>`).join("")}</details>`;
  if (rec) {
    const f = S.inc.full_rerun.find((x) => x.choice === c.id);
    h += `<h3>Compare with full rerun</h3><button class="btn" type="button" id="fullBtn" aria-expanded="${S.full}">${S.full ? "Hide" : "Compare with full rerun"}</button>`;
    if (S.full && f) {
      const ok = (b) => `<span class="tag ${b ? "ok" : "bad"}">${b ? "same" : "DIFFERENT"}</span>`;
      h += `<div id="fullBody"><p class="small"><span class="tag pre">precomputed</span> by <code>python scripts/export_viewer_data.py</code>: the whole scenario re-executed from scratch with the same decision, ` +
        `${f.executed_from_scratch} events executed, next to the incremental replay that executed ${f.executed_incrementally}. It is not recomputed in your browser; ` +
        `<code>python -m blackbox reproduce ${esc(c.id)} --full</code> recomputes it. Wall-clock time is not compared: it was not timed independently.</p>` +
        `<table><tbody><tr><th>stable event keys</th><td>${ok(f.same_event_keys)} (${f.events} events)</td></tr><tr><th>payload hashes</th><td>${ok(f.same_payload_hashes)}</td></tr>` +
        `<tr><th>parent edges</th><td>${ok(f.same_parent_edges)}</td></tr><tr><th>final files</th><td>${ok(f.same_final_files)} (${f.files_compared} files)</td></tr>` +
        `<tr><th>test ids and outcomes</th><td>${ok(f.same_test_outcomes)} (${f.tests_compared} tests)</td></tr></tbody></table></div>`;
    }
  }
  $("#resultBody").innerHTML = h;
  $("#copy").addEventListener("click", async () => {
    const t = $("#cmdText").textContent;
    try { await navigator.clipboard.writeText(t); $("#copy").textContent = "Copied"; } catch { const r = document.createRange(); r.selectNodeContents($("#cmdText")); const s = getSelection(); s.removeAllRanges(); s.addRange(r); $("#copy").textContent = "Selected: press Ctrl+C"; }
  });
  const fb = $("#fullBtn"); if (fb) fb.addEventListener("click", () => { S.full = !S.full; renderResult(); $("#fullBtn").focus(); });
}

// ------------------------------------------------------------------------------------------------ controls
const VERDICT = { lost_update: ["bad", "lost update (CLOBBERED)"], partial_lost_update: ["bad", "partial lost update"], stale_read_preserved: ["ok", "stale read, change kept: nothing lost"],
  stale_read_unaffected: ["ok", "stale read, no effect"], removal_after_fresh_read: ["unk", "removal after a fresh read (intent not recorded)"], clean: ["ok", "clean"], unassessable: ["unk", "UNKNOWN: not enough evidence"] };

async function renderControls() {
  const cards = [];
  for (const [key, ctl] of Object.entries(S.inc.controls)) {
    const as = await rows("assessments", { run: ctl.run });
    const a = as.sort((x, y) => y.write_seq - x.write_seq)[0];
    const [tone, label] = VERDICT[a.verdict] || ["unk", a.verdict];
    let reasons = []; try { reasons = JSON.parse(a.reasons || "[]"); } catch { /* none */ }
    cards.push(`<div data-control="${esc(key)}"><h3>${esc(ctl.title)}</h3><p class="small dim">${esc(ctl.note)}</p><dl>` +
      `<dt>read freshness</dt><dd>${esc(a.freshness)}</dd><dt>effect at the write</dt><dd>${esc(a.effect ?? "not assessed")}</dd>` +
      `<dt>state at the end</dt><dd>${esc(a.end_state ?? "unknown")}</dd><dt>conclusion</dt><dd><span class="tag ${tone}">${esc(label)}</span></dd></dl>` +
      `${reasons.length ? `<p class="small">${esc(reasons.join("; "))}.</p>` : ""}<p class="small dim">run <code>${esc(ctl.run)}</code>, edit #${a.write_seq}</p></div>`);
  }
  $("#controlsBody").innerHTML = `<div class="ctrl">${cards.join("")}</div><details><summary>Cypher behind this section</summary><pre>${esc(S.inc.queries.assessments.trim())}</pre></details>`;
}

// ------------------------------------------------------------------------------------------------ keyboard and history
function wire() {
  const group = $("#choices");
  group.addEventListener("click", (e) => { const b = e.target.closest("[data-choice]"); if (b) setChoice(b.dataset.choice); });
  group.addEventListener("keydown", (e) => {
    const ids = S.inc.choices.map((c) => c.id), i = ids.indexOf(S.choice ?? ids[0]);
    const next = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: ids.length - 1 }[e.key];
    if (next === undefined && e.key !== " " && e.key !== "Enter") return;
    e.preventDefault();
    if (next !== undefined) { setChoice(ids[(next + ids.length) % ids.length]); $(`[data-choice="${S.choice}"]`).focus(); }
    else { const b = e.target.closest("[data-choice]"); if (b) setChoice(b.dataset.choice); }
  });
  addEventListener("popstate", () => setChoice(new URLSearchParams(location.search).get("choice") || "original", { push: false }));
}

async function main() {
  window.__incident = { ready: undefined };
  try {
    const opened = await openTraceStore({ native: new URLSearchParams(location.search).get("native") !== "0" });
    S.db = opened.db; S.mode = opened.mode; S.inc = opened.incident; S.manifest = opened.manifest;
    const orig = S.inc.choices[0];
    const o = await loadChoice({ ...orig, steps: [] });
    S.base = new Map(o.results.map((r) => [r.test, r.result]));
    S.base.set("__final_seq", o.results[0].run_seq);
    for (const c of S.inc.choices) { const d = await loadChoice(c); d.failures = d.failing.length; }
    renderQuestion(); await renderEvidence(); await renderControls();
    wire();
    const requested = new URLSearchParams(location.search).get("choice");
    const first = S.inc.choices.some((c) => c.id === requested) ? requested : "original";
    S.choice = first;
    renderChoices(); renderResult();
    history.replaceState({ choice: first }, "", location.href);
    const m = S.mode;
    $("#badge").textContent = `Relate WASM 1.5.0 | ${m.kind === "native" ? "native store opened in Relate WASM (OPFS)" : "JSON projection replayed (fallback, not the native store)"} | ${m.nodes} nodes, ${m.relationships} rels | 0 external network calls`;
    $("#linkGraph").href = "./trace.html#run=" + S.inc.run;
    $("#app").hidden = false; $("#boot").hidden = true;
    window.__incident = { ready: true, choice: first, state: S };
  } catch (err) {
    $("#boot").innerHTML = "<b>The page could not start.</b>";
    const e = $("#error"); e.hidden = false; e.textContent = err.stack || err.message;
    window.__incident = { ready: false, error: String(err.message || err), state: S };
  }
}
main();
