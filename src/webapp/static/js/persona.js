/* Creative Intelligence · personas. Registers window.CI_PERSONA (app.js reads it for the router and the top bar).
   User (default): Overview · Analyze a creative · Dashboard, no wiring shown. Engineer: today's app, unchanged.
   The choice is kept in localStorage; a deep link to a page of the other persona switches to it (so shared links always
   work). The Architecture page belongs to both.
   Architecture is a plain link in the top bar. */
"use strict";
(() => {
  const KEY = "ci.persona";
  const NAV = {
    user: [["overview", "#/overview", "Overview"], ["analyze", "#/analyze", "Analyze a creative"], ["dashboard", "#/dashboard", "Dashboard"]],
    engineer: [["home", "#/home", "Home"], ["runs", "#/runs", "Recent runs"], ["how", "#/how", "How it's built"]],
  };
  const ARCH_ITEM = ["architecture", "#/demo/architecture", "Architecture", "The system on one page, layer by layer"];
  const LANDING = { user: "#/overview", engineer: "#/home" };

  function get() {
    try { return localStorage.getItem(KEY) === "engineer" ? "engineer" : "user"; } catch (_) { return "user"; }
  }
  function set(p) {
    try { localStorage.setItem(KEY, p === "engineer" ? "engineer" : "user"); } catch (_) { /* private mode: session only */ }
  }
  /** Which persona a route belongs to: "user", "engineer" or null (both: "#/" and the demo pages). */
  function of(hash) {
    const h = hash || "#/";
    if (/^#\/(overview|analyze|dashboard)(\/|$)/.test(h)) return "user";
    if (/^#\/(home|library|tour|run|runs|how)(\/|$)/.test(h)) return "engineer";
    return null;
  }
  /** The same thing seen by the other persona (a planner handing over to an engineer), else that persona's landing page. */
  function counterpart(hash, to) {
    const h = hash || "#/";
    let m;
    if (to === "engineer") {
      if ((m = h.match(/^#\/analyze\/(library|run)\/([^/?#]+)/))) return `#/${m[1]}/${m[2]}`;
      if (/^#\/overview/.test(h) || /^#\/dashboard/.test(h)) return "#/how";
      if (/^#\/analyze/.test(h)) return "#/home";
    } else {
      if ((m = h.match(/^#\/(library|tour|run)\/([^/?#]+)/))) return `#/analyze/${m[1] === "run" ? "run" : "library"}/${m[2]}`;
    }
    if (/^#\/demo\//.test(h)) return h;
    return LANDING[to];
  }

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function navHTML(p) {
    const items = NAV[p].map(([k, href, label]) => `<a href="${href}" data-nav="${k}">${esc(label)}</a>`).join("");
    return `${items}<a href="${ARCH_ITEM[1]}" data-nav="${ARCH_ITEM[0]}">${esc(ARCH_ITEM[2])}</a>`;
  }

  /** The email chip, with "View as: User / Engineer". */
  function whoHTML(email, p, mock) {
    const opt = (k, label, sub) => `<button type="button" role="menuitemradio" aria-checked="${p === k}" data-persona="${k}">
      <span class="radio" aria-hidden="true"></span><span><b>${label}</b><span>${sub}</span></span></button>`;
    return `${mock ? '<span class="badge b-sim">Mock backend</span>' : ""}
      <div class="menu who-menu">
        <button type="button" class="chip menu-btn persona-btn" aria-haspopup="true" aria-expanded="false" aria-controls="persona-menu"
          title="Signed in (x-forwarded-email). Click to switch the view.">
          <span class="dot" style="background:var(--teal)"></span>${esc(email)}<span class="persona-tag">${p === "engineer" ? "Engineer" : "User"}</span><span aria-hidden="true">▾</span></button>
        <div class="menu-pop menu-right" id="persona-menu" role="menu" hidden>
          <div class="menu-h">View as</div>
          ${opt("user", "User", "Answers only: KPIs, analyze a creative, dashboard")}
          ${opt("engineer", "Engineer", "Every step, model and table behind the answers")}
        </div></div>`;
  }

  /** Open / close behaviour for every .menu in the top bar (click, Escape, click outside, arrow keys). */
  function bindMenus(root, onPersona) {
    const close = (except) => root.querySelectorAll(".menu").forEach((m) => {
      if (m === except) return;
      const b = m.querySelector(".menu-btn"), pop = m.querySelector(".menu-pop");
      if (b) b.setAttribute("aria-expanded", "false");
      if (pop) pop.hidden = true;
    });
    root.addEventListener("click", (e) => {
      const btn = e.target.closest(".menu-btn");
      if (btn && root.contains(btn)) {
        const m = btn.closest(".menu"), pop = m.querySelector(".menu-pop"), open = pop.hidden;
        close(m);
        pop.hidden = !open;
        btn.setAttribute("aria-expanded", String(open));
        if (open) { const first = pop.querySelector("a,button"); if (first) first.focus(); }
        return;
      }
      const pick = e.target.closest("[data-persona]");
      if (pick) { close(); onPersona(pick.dataset.persona); return; }
      if (e.target.closest(".menu-pop a")) close();
    });
    document.addEventListener("click", (e) => { if (!e.target.closest(".menu")) close(); });
    root.addEventListener("keydown", (e) => {
      const pop = e.target.closest(".menu-pop");
      if (e.key === "Escape") {
        const m = e.target.closest(".menu");
        close();
        if (m) { const b = m.querySelector(".menu-btn"); if (b) b.focus(); }
        return;
      }
      if (!pop || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
      e.preventDefault();
      const items = [...pop.querySelectorAll("a,button")], i = items.indexOf(document.activeElement);
      const next = items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length];
      if (next) next.focus();
    });
  }

  window.CI_PERSONA = { get, set, of, counterpart, navHTML, whoHTML, bindMenus, LANDING, NAV, ARCH_ITEM };
})();
