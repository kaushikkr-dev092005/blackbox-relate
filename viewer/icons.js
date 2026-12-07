// Inline SVG icons (24x24 grid, stroke only) and the isometric preview drawn at the top of the inspector card.
// No external assets: everything here is plain path data.

export const ICON = {
  flask: '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3"/><path d="M7.5 15h9"/>',
  search: '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l6 6"/>',
  bulb: '<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.8.8 1 1.5 1 2.5h6c0-1 .2-1.7 1-2.5A6 6 0 0 0 12 3z"/>',
  lock: '<rect x="5.5" y="11" width="13" height="9.5" rx="2"/><path d="M8.5 11V8a3.5 3.5 0 0 1 7 0v3"/>',
  diff: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M14 5l-4 14"/>',
  check: '<path d="M4.5 12.5l5 5 10-11"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  dot: '<circle cx="12" cy="12" r="4"/>',
  func: '<path d="M9 4C6 4 7 8 7 12s-1 8 2 8M15 4c3 0 2 4 2 8s1 8-2 8M8 12h8"/>',
  tube: '<path d="M8 3h8M9 3v15a3 3 0 0 0 6 0V3"/>',
  file: '<path d="M6 3h8l4 4v14H6zM14 3v4h4"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5"/>',
  graph: '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="8" r="2.5"/><circle cx="9" cy="18" r="2.5"/><path d="M8 7l8 1M7 8l2 8M17 10l-6 7"/>',
  console: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M7 10l3 2-3 2M12 15h5"/>',
  alert: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/>',
  home: '<path d="M4 11l8-7 8 7v9H4z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  prev: '<path d="M15 5l-7 7 7 7"/>',
  next: '<path d="M9 5l7 7-7 7"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  pause: '<path d="M8 4v16M16 4v16"/>',
  cursor: '<path d="M5 3l14 8-6 2-3 6z"/>',
  focus: '<circle cx="12" cy="12" r="3"/><path d="M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"/>',
  zoomIn: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l5 5M11 8v6M8 11h6"/>',
  zoomOut: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l5 5M8 11h6"/>',
  fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  chevrons: '<path d="M7 6l6 6-6 6M13 6l6 6-6 6"/>',
  open: '<path d="M4 8V5h6l2 2h8v12H4z"/>',
  store: '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
};

export const iconSvg = (name, size = 18, extra = "") =>
  `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}>${ICON[name] || ICON.dot}</svg>`;

export const ACTION_ICON = {
  run_tests: "flask", inspect: "search", hypothesize: "bulb", lock_invariant: "lock", propose_edit: "diff",
};
export const iconForAction = (a) => ACTION_ICON[a] || "dot";

export const TONES = {
  neutral: { t: "#FFFFFF", l: "#EAECEF", r: "#D6DAE4", a: "#14161D", name: "Investigator step" },
  mint: { t: "#D5F5D6", l: "#B4E7B6", r: "#93D897", a: "#0F7A56", name: "Accepted / verified" },
  lav: { t: "#E8E3FE", l: "#CFC6FB", r: "#B5A8F7", a: "#4A3FB0", name: "Patcher / invariant / guard" },
  lime: { t: "#EEF998", l: "#DCEB6E", r: "#C7DA4B", a: "#5C6A0E", name: "Active focus / recall" },
  coral: { t: "#FFE0E2", l: "#F8B9BD", r: "#EE959B", a: "#D92D3A", name: "Rejected / failing" },
};

const pts = (a) => a.map((p) => p.join(",")).join(" ");

/** A crisp isometric box (top, left wall, right wall with hatching). Origin = centre of the top face. */
export function boxSvg(tone, w, h, d, { hatch = true, cls = "" } = {}) {
  return `<g class="box ${cls}">` +
    `<polygon points="${pts([[-w, 0], [0, h], [0, h + d], [-w, d]])}" fill="${tone.l}"/>` +
    `<polygon points="${pts([[0, h], [w, 0], [w, d], [0, h + d]])}" fill="${tone.r}"/>` +
    (hatch ? `<polygon class="hatch" points="${pts([[0, h], [w, 0], [w, d], [0, h + d]])}" fill="url(#hatch)"/>` : "") +
    `<polygon points="${pts([[0, -h], [w, 0], [0, h], [-w, 0]])}" fill="${tone.t}"/></g>`;
}

/** A glyph printed on the isometric top plane. `s` scales the 24-unit icon. */
export function planeGlyph(name, s = 0.7, stroke = "#14161D") {
  return `<g transform="matrix(${(s).toFixed(3)},${(s / 2).toFixed(3)},${(-s).toFixed(3)},${(s / 2).toFixed(3)},0,0)">` +
    `<rect x="-14" y="-14" width="28" height="28" rx="7" fill="#fff" stroke="#14161D" stroke-width="1.4"/>` +
    `<g transform="translate(-12,-12)" fill="none" stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICON[name] || ICON.dot}</g></g>`;
}

/**
 * The inspector's hero: an isometric zoom-in of the selected node. A coloured core block sits on a hatched base slab;
 * a rejected step gets a pulse running to a small guard shield, anything else a calm pulse to a check.
 */
export function previewSvg({ icon = "dot", tone = "neutral", state = "ok", label = "" }) {
  const T = TONES[tone] || TONES.neutral;
  const core = state === "bad" ? TONES.coral : state === "good" ? TONES.mint : TONES.lime;
  const bad = state === "bad";
  return `<svg class="preview" viewBox="0 0 312 150" role="img" aria-label="Isometric preview of ${label.replace(/"/g, "")}">
  <defs><pattern id="hatchP" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="5" stroke="#14161D" stroke-width="1" opacity=".3"/></pattern></defs>
  <g transform="translate(120,64)" class="prev-slab">
    <ellipse cx="0" cy="62" rx="104" ry="34" fill="rgba(20,22,29,.10)"/>
    <g stroke="#14161D" stroke-width="1.5" stroke-linejoin="round">
      <polygon points="-96,6 0,54 0,76 -96,28" fill="${T.l}"/>
      <polygon points="0,54 96,6 96,28 0,76" fill="${T.r}"/>
      <polygon points="0,54 96,6 96,28 0,76" fill="url(#hatchP)" stroke="none"/>
      <polygon points="0,-42 96,6 0,54 -96,6" fill="${T.t}"/>
      <polygon points="-50,6 0,31 50,6 0,-19" fill="none" stroke-dasharray="3 4" opacity=".55"/>
    </g>
    <g class="prev-core bob" stroke="#14161D" stroke-width="1.6" stroke-linejoin="round">
      <polygon points="-40,-6 0,14 0,52 -40,32" fill="${core.l}"/>
      <polygon points="0,14 40,-6 40,32 0,52" fill="${core.r}"/>
      <polygon points="0,14 40,-6 40,32 0,52" fill="url(#hatchP)" stroke="none"/>
      <polygon points="0,-26 40,-6 0,14 -40,-6" fill="${core.t}"/>
      <g transform="translate(0,-6) scale(1.05)">${planeGlyph(icon, 0.62)}</g>
    </g>
  </g>
  <path class="beads" d="M176,40 C206,26 224,28 242,34" fill="none" stroke="${bad ? "#D92D3A" : "#0F7A56"}" stroke-width="2.2" stroke-linecap="round"/>
  <g transform="translate(262,40)">
    <circle class="pd" r="22" fill="${bad ? "#FFE0E2" : "#D5F5D6"}" stroke="#14161D" stroke-width="1.5"/>
    <g transform="translate(-10,-10) scale(.84)" fill="none" stroke="#14161D" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">${bad ? ICON.shield + '<path d="M9 9l6 6M15 9l-6 6" stroke="#D92D3A"/>' : ICON.check}</g>
  </g>
</svg>`;
}
