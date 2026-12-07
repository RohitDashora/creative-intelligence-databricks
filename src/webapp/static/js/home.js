/* Creative Intelligence · home (#/). Registers window.CI_PAGES.home(main, CI, hash) (app.js router calls it).
   Order: a one-line hero, then the three ways in above the fold (upload, browse the library, the two guided tours),
   then the flow map with the engine legend, then the library. Upload and gallery reuse app.js through window.CI: the element IDs are the
   ones CI.bindUpload(), CI.loadLibrary() and CI.renderGallery() expect. */
"use strict";
window.CI_PAGES = window.CI_PAGES || {};
(() => {
  // The sample library's two tour creatives; with other creatives (your own), the tour follows the first video and the
  // first image of the library instead (CI.tourId), and a card is left out when the library has none of its kind.
  const TOURS = [
    { id: "CR-0011", kind: "video", title: "Tour a video", meta: "Wonder Bread · CR-0011 · 8.5 s · public domain",
      text: "Follow one ad through the six chapters. An LLM reads the video with its sound, tools measure shots, audio and colour, and the two readings are compared." },
    { id: "CR-0052", kind: "image", title: "Tour an image", meta: "Marisol · CR-0052 · square social ad · CC BY 4.0",
      text: "The same pipeline on a still. There is no sound or motion, so several features do not apply, and colour is the only measured feature." },
  ];
  function resolvedTours(CI) {
    return TOURS.map((t) => {
      const id = CI.tourId(t.kind);
      if (!id) return null;
      if (id === t.id) return t;
      const c = (CI.S.library || []).find((x) => x.creative_id === id) || {};
      return { ...t, id, meta: [c.title, id, c.brand && c.brand !== "unknown" ? c.brand : null].filter(Boolean).join(" · ") };
    }).filter(Boolean);
  }
  const LEGEND = ["llm", "agent", "ml", "code"];
  const FILTERS = [["all", "All"], ["image", "Images"], ["video", "Videos"]];

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const reduceMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const limitsText = (L) => `Images JPG / PNG / WebP ≤ ${L.image_mb} MB · Videos MP4 / MOV ≤ ${L.video_s} s and ≤ ${L.video_mb} MB`;

  function tourCard(t) {
    return `<a class="tour-card" href="#/tour/${t.id}" data-tour="${t.id}">
      <span class="tour-thumb"><img src="api/library/${t.id}/thumbnail" alt="" loading="lazy" decoding="async"></span>
      <span class="tour-body">
        <span class="kicker">${t.kind === "video" ? "Video" : "Image"}</span>
        <h3>${esc(t.title)}</h3>
        <span class="tour-meta">${esc(t.meta)}</span>
        <span class="tour-go">Start the tour <span aria-hidden="true">→</span></span>
      </span>
    </a>`;
  }

  function render(main, CI) {
    const E = CI.E, L = CI.limits();
    const legend = LEGEND.map((k) => `<li title="${esc(E.ENGINES[k].what)}">${E.pill(k)}</li>`).join("");

    main.innerHTML = `
      <section class="home-hero" aria-labelledby="hero-h">
        <h1 id="hero-h">One ad goes in: an <span class="term" data-term="llm">LLM</span> reads it while tools measure it, and the two readings are compared.</h1>
        <p class="home-honest">The ads are real and openly licensed. All campaign performance in this app is <span class="term" data-term="simulated">simulated</span>.</p>
      </section>

      <section class="home-start" aria-label="Start here">
        <div class="panel home-upload">
          <div class="kicker">Your own file · live</div>
          <h2>Upload an ad</h2>
          <label class="drop" id="drop" for="file" tabindex="0" role="button" aria-describedby="drop-limits">
            <span class="big">Drop an image or video, or <u>browse</u></span>
            <span class="limits" id="drop-limits">${esc(limitsText(L))}</span>
            <span class="progress" aria-hidden="true"><i></i></span>
            <span id="drop-status" class="note" aria-live="polite"></span>
          </label>
          <input id="file" type="file" class="sr-only" tabindex="-1"
                 accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,image/jpeg,image/png,image/webp,video/mp4,video/quicktime">
          <div id="upload-error"></div>
          <div class="home-prompt">${CI.promptPickerHTML ? CI.promptPickerHTML() : ""}</div>
          <p class="guard">About 15–30 s. Stored in the Unity Catalog uploads volume, read by the app's service principal,
            fingerprint written to <code>app_fingerprints</code>. <b>Upload only creatives you are allowed to use.</b></p>
        </div>

        <div class="panel home-browse">
          <div class="kicker">Stored results · instant</div>
          <h2>Browse the library</h2>
          <p class="note">Openly licensed ads already processed by the pipeline. Open one to see its stored result, then re-run it live.</p>
          <div class="stats" id="lib-stats"><span class="sk" style="width:120px;height:24px"></span><span class="sk" style="width:90px;height:24px"></span></div>
          <button type="button" class="btn btn-primary" id="go-library">Browse the library <span aria-hidden="true">↓</span></button>
        </div>

      </section>

      <section class="panel home-explore" aria-labelledby="tours-h">
        <div class="home-explore-head">
          <div>
            <div class="kicker">Guided · six chapters · stored results, no model call</div>
            <h2 id="tours-h">Take the tour: how one ad is read</h2>
            <p class="note">Each box names the engine that runs it; click a box or a tour to open that chapter.</p>
          </div>
          <button type="button" class="btn btn-sm" id="gl-open" aria-haspopup="dialog">Glossary</button>
        </div>
        <div class="home-explore-body">
          <div class="home-explore-map">
            <div id="home-map" class="home-map"></div>
            <ul class="home-legend" aria-label="Engine legend">${legend}<li class="lg-hint">hover a pill for its meaning</li></ul>
          </div>
          <div class="tour-cards" id="tour-cards" aria-busy="true"></div>
        </div>
      </section>

      <section id="library" class="home-library" aria-labelledby="gal-h">
        <div class="gallery-head">
          <h2 id="gal-h" tabindex="-1">Library</h2>
          <div class="gallery-tools">
            <div class="seg" role="group" aria-label="Filter by media type">
              ${FILTERS.map(([f, label]) => `<button type="button" data-action="filter" data-filter="${f}" aria-pressed="${CI.S.filter === f}">${label}</button>`).join("")}
            </div>
            <label class="sr-only" for="q">Search the library</label>
            <input id="q" type="search" placeholder="Search title, brand, collection…" value="${esc(CI.S.query)}">
          </div>
        </div>
        <div id="grid" class="grid" aria-live="polite" aria-busy="true">${Array.from({ length: 10 }, () =>
          '<div class="tile"><div class="thumb sk"></div><div class="tile-body"><div class="sk sk-line" style="width:80%"></div><div class="sk sk-line" style="width:50%"></div></div></div>').join("")}</div>
      </section>

      <dialog id="gl-dialog" class="gl-dialog" aria-labelledby="gl-dlg-h">
        <div class="gl-dlg">
          <div class="gl-dlg-head">
            <h2 id="gl-dlg-h">Glossary</h2>
            <button type="button" class="btn btn-sm" data-close>Close</button>
          </div>
          <div class="gl-dlg-body"></div>
        </div>
      </dialog>`;

    // the tour cards and the flow map (every box opens its chapter in the first tour) follow the library's creatives
    CI.ensureLibrary().then(() => {
      const tours = resolvedTours(CI), cards = main.querySelector("#tour-cards");
      if (cards) { cards.innerHTML = tours.map(tourCard).join(""); cards.setAttribute("aria-busy", "false"); }
      const first = tours[0] && tours[0].id;
      CI.FLOWMAP.render(main.querySelector("#home-map"), first ? { href: (k) => `#/tour/${first}/${k}` } : {});
    });
    window.CI_GLOSSARY.decorate(main);

    // upload: app.js wires the drop zone, the file input and the validation / upload flow; the prompt picker sends
    // the chosen version with the file (default @production)
    CI.bindUpload();
    if (CI.loadPrompts) CI.loadPrompts();
    CI.renderLibStats();
    CI.loadLibrary();

    const q = main.querySelector("#q");
    q.addEventListener("input", (e) => { CI.S.query = e.target.value; CI.renderGallery(); });

    // limits come from /api/meta, which may land after this render: refresh the text once it does
    if (!CI.S.meta) {
      const t = CI.every(() => {
        if (!CI.S.meta) return;
        clearInterval(t);
        const el = main.querySelector("#drop-limits");
        if (el) el.textContent = limitsText(CI.limits());
      }, 300);
    }

    // glossary dialog: the panel is rendered on first open
    const dlg = main.querySelector("#gl-dialog");
    main.querySelector("#gl-open").addEventListener("click", () => {
      const body = dlg.querySelector(".gl-dlg-body");
      if (!body.dataset.ready) { window.CI_GLOSSARY.panel(body); body.dataset.ready = "1"; }
      dlg.showModal();
      const input = body.querySelector("input");
      if (input) input.focus();
    });
    dlg.querySelector("[data-close]").addEventListener("click", () => dlg.close());
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });

    main.querySelector("#go-library").addEventListener("click", () => {
      const lib = main.querySelector("#library");
      lib.scrollIntoView({ block: "start", behavior: reduceMotion() ? "auto" : "smooth" });
      main.querySelector("#gal-h").focus({ preventScroll: true });
    });
  }

  window.CI_PAGES.home = (main, CI) => render(main, CI);
})();
