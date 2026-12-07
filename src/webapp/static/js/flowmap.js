/* Creative Intelligence · the flow map: one SVG used on home, on every creative page (sticky), in the tour and on
   "How it's built". It shows the real shape of the system: one asset, two readers in parallel (the LLM reads it,
   tools measure it), people feeding Compare, then audience fit (simulated) and Ask Genie.

   CI_FLOWMAP.render(el, {
     current: "read",                         // chapter key to highlight ("you are here"), or null
     status: {asset: "done", read: "running"},// per chapter: idle | stored | queued | running | done | failed | skipped
     timings: {read: "23 s"},                 // optional text under a node
     media: "video" | "image",                // image: the measure node says "colour only"
     href: (key) => "#/library/CR-0011/read", // optional: nodes become links
     onSelect: (key) => {},                    // optional: click / Enter handler
     size: "full" | "compact",
   })                                                                                                            */
"use strict";
(() => {
  const E = () => window.CI_ENGINES;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // geometry in a 1200 × 250 box
  const NODES = {
    asset:   { x: 4,    y: 92,  w: 168, h: 76 },
    read:    { x: 226,  y: 30,  w: 260, h: 80 },
    measure: { x: 226,  y: 150, w: 260, h: 80 },
    people:  { x: 540,  y: 0,   w: 210, h: 52 },
    compare: { x: 540,  y: 92,  w: 210, h: 76 },
    fit:     { x: 800,  y: 92,  w: 236, h: 76 },
    ask:     { x: 1084, y: 92,  w: 112, h: 76 },
  };
  const R = (k, side) => {
    const n = NODES[k];
    return { l: [n.x, n.y + n.h / 2], r: [n.x + n.w, n.y + n.h / 2], t: [n.x + n.w / 2, n.y], b: [n.x + n.w / 2, n.y + n.h] }[side];
  };
  const curve = (a, b) => { const mx = (a[0] + b[0]) / 2; return `M${a[0]},${a[1]} C${mx},${a[1]} ${mx},${b[1]} ${b[0]},${b[1]}`; };
  const EDGES = [
    ["asset", "read", () => curve(R("asset", "r"), R("read", "l"))],
    ["asset", "measure", () => curve(R("asset", "r"), R("measure", "l"))],
    ["read", "compare", () => curve(R("read", "r"), R("compare", "l"))],
    ["measure", "compare", () => curve(R("measure", "r"), R("compare", "l"))],
    ["people", "compare", () => `M${R("people", "b")[0]},${R("people", "b")[1]} L${R("compare", "t")[0]},${R("compare", "t")[1]}`, "people"],
    ["compare", "fit", () => curve(R("compare", "r"), R("fit", "l"))],
    ["fit", "ask", () => curve(R("fit", "r"), R("ask", "l")), "optional"],
  ];

  const ENGINE_COLOR = { llm: "#B794F6", agent: "#B794F6", ml: "#4CC9F0", code: "#2BD4C5" };
  const STATUS_TEXT = { idle: "", stored: "stored result", queued: "queued", running: "running…", done: "done", failed: "failed", skipped: "skipped" };

  function nodeSVG(key, ch, o) {
    const n = NODES[key], st = (o.status && o.status[key]) || "idle", cur = o.current === key;
    const eng = key === "measure" && o.media === "image" ? ["code"] : (ch.engines || []);
    const color = key === "people" ? "#FF6B8B" : ENGINE_COLOR[eng[0]] || "#7A90BC";
    const pills = key === "people" ? "people · offline" : eng.map((e) => E().ENGINES[e].short || E().ENGINES[e].label).join(" + ");
    const sub = key === "measure" && o.media === "image" ? "colour only (an image)" : (ch.map || ch.tools || "");
    const t = (o.timings && o.timings[key]) || STATUS_TEXT[st] || "";
    const title = key === "people" ? ch.title : key === "ask" ? `${ch.n} · Ask` : `${ch.n} · ${ch.title}`;
    const label = `${title}. ${pills}. ${sub}. ${t}`;
    const link = o.href || o.onSelect;
    return `<g class="fm-node fm-${key} st-${st}${cur ? " cur" : ""}${ch.simulated ? " sim" : ""}${ch.optional ? " opt" : ""}" data-key="${key}"
        style="--c:${color}" ${link ? `tabindex="0" role="link" aria-label="${esc(label)}"` : `aria-label="${esc(label)}"`}>
      <rect class="fm-box" x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="12"/>
      <text class="fm-t" x="${n.x + 12}" y="${n.y + (key === "people" ? 22 : 25)}">${esc(title)}</text>
      <text class="fm-e" x="${n.x + 12}" y="${n.y + (key === "people" ? 40 : 46)}">${esc(pills)}</text>
      ${key === "people" || key === "ask" ? "" : `<text class="fm-s" x="${n.x + 12}" y="${n.y + 65}">${esc(sub)}</text>`}
      ${key === "people" || !t ? "" : `<text class="fm-st" x="${n.x + n.w}" y="${n.y - 7}" text-anchor="end">${esc(t)}</text>`}
      ${ch.simulated ? `<g class="fm-simtag"><rect x="${n.x + n.w - 88}" y="${n.y + 11}" width="78" height="17" rx="5"/><text x="${n.x + n.w - 49}" y="${n.y + 23}" text-anchor="middle">SIMULATED</text></g>` : ""}
      <circle class="fm-dot" cx="${n.x + n.w - 14}" cy="${n.y + n.h - 14}" r="0"/>
    </g>`;
  }

  function render(el, opts) {
    if (!el || !E()) return;
    const o = Object.assign({ status: {}, timings: {}, size: "full" }, opts || {});
    const chapters = Object.fromEntries(E().CHAPTERS.map((c) => [c.key, c]));
    chapters.people = Object.assign({ engines: [] }, E().PEOPLE);
    const st = (k) => (o.status && o.status[k]) || "idle";
    const live = (a, b) => ["running", "done", "stored"].includes(st(a)) && st(b) === "running";
    const edges = EDGES.map(([a, b, d, kind]) =>
      `<path class="fm-edge${kind ? " " + kind : ""}${live(a, b) ? " flowing" : ""}${["done", "stored"].includes(st(a)) && ["done", "stored", "running"].includes(st(b)) ? " lit" : ""}" d="${d()}"/>`).join("");
    const par = `<text class="fm-par" x="356" y="135" text-anchor="middle">in parallel</text>`;
    el.innerHTML = `<svg class="flowmap ${o.size}" viewBox="0 -18 1200 252" role="group" aria-label="The flow: asset, then the LLM reads it and tools measure it in parallel, then compare, audience fit (simulated) and ask Genie">
      <defs><marker id="fm-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#5F7399"/></marker></defs>
      <g class="fm-edges">${edges}</g>${par}
      ${["asset", "read", "measure", "people", "compare", "fit", "ask"].map((k) => nodeSVG(k, chapters[k], o)).join("")}
    </svg>`;
    if (o.href || o.onSelect) {
      const go = (k) => { if (o.onSelect) o.onSelect(k); else if (o.href) location.hash = o.href(k); };
      el.querySelectorAll(".fm-node").forEach((g) => {
        const k = g.dataset.key; if (k === "people" && !o.peopleSelectable) return;
        g.addEventListener("click", () => go(k));
        g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(k); } });
      });
    }
  }

  window.CI_FLOWMAP = { render, NODES };
})();
