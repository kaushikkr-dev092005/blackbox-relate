// The impact evidence view. data/impact.json is written by scripts/export_viewer_data.py from `blackbox impact` (measured coverage from the guard
// recording, static references from the test code); the page only renders it. Co-change needs Git history and is not part of this static data.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function render(r) {
  if (!r.symbols.length) {
    return `<p>Nothing to report: ${esc(r.reason || "no symbol")}.</p>`;
  }
  let h = `<p class="small dim">Command: <code>${esc(r.command)}</code></p>`;
  h += `<h3>Callers (${r.callers.length})</h3><table><thead><tr><th>hops</th><th>path from the caller down to the change</th><th>resolved by</th></tr></thead><tbody>` +
    r.callers.slice(0, 40).map((c) => `<tr data-hops="${c.hops}"><td>${c.hops}</td><td class="mono small">${esc(c.path.join(" → "))}</td><td>${esc(c.resolution.join(", "))}</td></tr>`).join("") + `</tbody></table>`;
  h += `<h3>Public APIs reached (${r.public_apis.length})</h3><p class="small">${r.public_apis.map((c) => `<code>${esc(c.symbol)}</code> (${c.hops})`).join(", ") || "none"}</p>`;
  h += `<h3>Tests (${r.tests.length}), nearest first</h3><ul class="flips">` +
    r.tests.slice(0, 15).map((t) => `<li><b>${t.score}</b> ${esc(t.test)}<br><span class="dim small">${esc(t.reasons.join("; "))}</span></li>`).join("") + `</ul>`;
  h += `<h3>What is not known</h3><ul>${r.coverage_gaps.map((g) => `<li class="small">${esc(g)}</li>`).join("") || "<li class='small'>nothing flagged</li>"}</ul>`;
  h += `<p class="small dim">Unresolved call sites in the index: ${r.unresolved.calls}; external: ${r.unresolved.external}; resolved: ${r.unresolved.resolved}.</p>`;
  return h;
}

async function main() {
  try {
    const doc = await (await fetch("./data/impact.json", { cache: "no-cache" })).json();
    const sel = $("#sym");
    sel.innerHTML = doc.results.map((r, i) => `<option value="${i}">${esc(r.query)}</option>`).join("");
    const show = () => { $("#body").innerHTML = render(doc.results[Number(sel.value)]); };
    sel.addEventListener("change", show);
    show();
    $("#app").hidden = false; $("#boot").hidden = true;
    window.__impact = { ready: true };
  } catch (err) {
    $("#boot").innerHTML = `<b>The page could not start.</b><pre>${esc(err.stack || err.message)}</pre>`;
    window.__impact = { ready: false, error: String(err.message || err) };
  }
}
main();
