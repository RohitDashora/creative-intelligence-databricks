/* Creative Intelligence · the Architecture page (#/demo/architecture[/<tab>[/<card>]]). Registers
   window.CI_PAGES.architecture; app.js routes to it for both personas. The interactive diagrams themselves are in
   js/archmap.js (window.CI_ARCH). Optional modules may add header buttons by pushing HTML strings onto
   window.CI_ARCH_ACTIONS before the page renders. */
"use strict";
(() => {
  const W = typeof window !== "undefined" ? window : null;
  const ARCH = () => (W && W.CI_ARCH) || (typeof require === "function" ? require("./archmap.js") : null);

  function architecture(main, CI, hash) {
    const actions = ((W && W.CI_ARCH_ACTIONS) || []).join("");
    main.innerHTML = `
      <div class="dm-page arch-page">
        <header class="dm-head">
          <div><div class="kicker">Architecture</div><h1>The whole system, four ways</h1>
            <p class="note">One view per audience. Click any card: it lights up with its connections, and the panel says what it is, why it matters, how it is built and where to see it.</p></div>
          ${actions ? `<div class="dm-actions">${actions}</div>` : ""}
        </header>
        <div id="arch-root"></div>
      </div>`;
    const A = ARCH(), el = main.querySelector("#arch-root");
    if (A && A.mount) A.mount(el, CI, hash);
    else el.innerHTML = '<div class="alert">The architecture view did not load (js/archmap.js).</div>';
  }

  if (W) {
    W.CI_PAGES = W.CI_PAGES || {};
    W.CI_PAGES.architecture = architecture;
  }
  if (typeof module === "object" && module.exports) module.exports = { architecture };
})();
