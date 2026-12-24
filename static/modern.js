/* Заявка (10.12.2026, PH Logistics Modern): поведението на новото оформление —
   свиване на менюто, падащите менюта в горната лента, известията, местенето
   на глобалното търсене между горната лента (компютър) и менюто (телефон) и
   смяната на темата на място. Работи само при data-ui="modern"; класическият
   дизайн не зарежда нищо от тук (освен смяната на тема от Настройки). */
(function () {
  "use strict";
  var root = document.documentElement;

  function csrfToken() {
    var el = document.querySelector('input[name="csrf_token"]');
    return el ? el.value : "";
  }

  /* ------------------------------------------------------------ смяна на тема на място */
  /* Карти с [data-theme-choice] (Настройки → Външен вид): запазва избора
     (POST /ui/theme) и сменя data-theme/data-ui без презареждане. Ако се
     сменя семейството (modern ↔ classic), страницата се презарежда — горната
     лента и таблото се различават. Без JS формата се изпраща нормално. */
  function initThemeChoice() {
    var cards = document.querySelectorAll("[data-theme-choice]");
    if (!cards.length) return;
    Array.prototype.forEach.call(cards, function (card) {
      var input = card.querySelector('input[type="radio"]');
      if (!input) return;
      input.addEventListener("change", function (e) {
        e.stopPropagation();
        var url = card.getAttribute("data-theme-url");
        var body = new FormData();
        body.append("theme", input.value);
        body.append("csrf_token", csrfToken());
        Array.prototype.forEach.call(cards, function (c) { c.classList.toggle("selected", c === card); });
        var beforeUi = root.getAttribute("data-ui");
        fetch(url, { method: "POST", body: body, credentials: "same-origin",
                     headers: { "X-Requested-With": "fetch" } })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (!data || !data.ok) { window.location.reload(); return; }
            if (data.ui !== beforeUi) { window.location.reload(); return; }
            root.classList.add("theme-switching");
            root.setAttribute("data-theme", data.theme);
            window.setTimeout(function () { root.classList.remove("theme-switching"); }, 320);
            var saved = document.querySelector("[data-theme-saved]");
            if (saved) { saved.hidden = false; saved.classList.remove("is-pop"); void saved.offsetWidth; saved.classList.add("is-pop"); }
          })
          .catch(function () { window.location.reload(); });
      });
    });
  }

  if (root.getAttribute("data-ui") !== "modern") {
    document.addEventListener("DOMContentLoaded", initThemeChoice);
    return;
  }

  /* ------------------------------------------------------------ свиване на менюто */
  function initCollapse() {
    var btn = document.getElementById("sidebar-collapse-btn");
    if (!btn) return;
    function sync() {
      var collapsed = root.getAttribute("data-sidebar") === "collapsed";
      btn.setAttribute("aria-pressed", collapsed ? "true" : "false");
    }
    btn.addEventListener("click", function () {
      var collapsed = root.getAttribute("data-sidebar") !== "collapsed";
      if (collapsed) root.setAttribute("data-sidebar", "collapsed");
      else root.removeAttribute("data-sidebar");
      try { window.localStorage.setItem("ph.sidebar.collapsed", collapsed ? "1" : "0"); } catch (e) { /* няма */ }
      sync();
    });
    sync();
  }

  /* ------------------------------------------------------------ търсенето: горна лента ↔ меню */
  function initSearchSlot() {
    var form = document.getElementById("gs-form");
    var top = document.getElementById("gs-topbar-slot");
    var side = document.getElementById("gs-sidebar-slot");
    if (!form || !top || !side || !window.matchMedia) return;
    var mq = window.matchMedia("(min-width: 981px)");
    function place() {
      var target = mq.matches ? top : side;
      if (form.parentNode !== target) target.appendChild(form);
    }
    place();
    if (mq.addEventListener) mq.addEventListener("change", place);
    else if (mq.addListener) mq.addListener(place);
  }

  /* ------------------------------------------------------------ падащи менюта */
  function initMenus() {
    var toggles = document.querySelectorAll("[data-tb-toggle]");
    function closeAll(except) {
      Array.prototype.forEach.call(toggles, function (t) {
        var pop = document.getElementById(t.getAttribute("data-tb-toggle"));
        if (pop && pop !== except) { pop.hidden = true; t.setAttribute("aria-expanded", "false"); }
      });
    }
    Array.prototype.forEach.call(toggles, function (t) {
      var pop = document.getElementById(t.getAttribute("data-tb-toggle"));
      if (!pop) return;
      t.addEventListener("click", function (e) {
        e.stopPropagation();
        var open = pop.hidden;
        closeAll(pop);
        pop.hidden = !open;
        t.setAttribute("aria-expanded", open ? "true" : "false");
        if (open && t.hasAttribute("data-notes-url")) loadNotes(t, pop);
      });
    });
    document.addEventListener("click", function (e) {
      if (!e.target.closest || !e.target.closest(".tb-pop")) closeAll(null);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeAll(null);
    });
  }

  /* ------------------------------------------------------------ известия */
  var notesCache = null;
  function renderNotes(pop, data) {
    var list = pop.querySelector("[data-tb-notes-list]");
    list.textContent = "";
    if (!data.items || !data.items.length) {
      var empty = document.createElement("div");
      empty.className = "tb-note";
      empty.textContent = pop.getAttribute("data-t-empty");
      list.appendChild(empty);
      return;
    }
    data.items.forEach(function (it) {
      var a = document.createElement("a");
      a.href = it.url;
      var label = document.createElement("span");
      label.textContent = it.label;
      var num = document.createElement("span");
      num.className = "tb-num";
      num.textContent = it.count;
      a.appendChild(label);
      a.appendChild(num);
      list.appendChild(a);
    });
  }
  function fetchNotes(btn) {
    return fetch(btn.getAttribute("data-notes-url"), { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); });
  }
  function updateCount(btn, data) {
    var badge = btn.querySelector("[data-tb-count]");
    if (!badge) return;
    badge.hidden = !data.count;
    badge.textContent = data.count > 99 ? "99+" : String(data.count || "");
  }
  function loadNotes(btn, pop) {
    if (notesCache) { renderNotes(pop, notesCache); return; }
    fetchNotes(btn).then(function (data) { notesCache = data; updateCount(btn, data); renderNotes(pop, data); })
      .catch(function () {
        var list = pop.querySelector("[data-tb-notes-list]");
        list.textContent = "";
        var err = document.createElement("div");
        err.className = "tb-note";
        err.textContent = pop.getAttribute("data-t-error");
        list.appendChild(err);
      });
  }
  function initNotesBadge() {
    var btn = document.querySelector("[data-notes-url]");
    if (!btn) return;
    /* Броят идва след изчертаването — не забавя страницата. */
    window.setTimeout(function () {
      fetchNotes(btn).then(function (data) { notesCache = data; updateCount(btn, data); }).catch(function () { /* тихо */ });
    }, 400);
  }

  /* Заявка (24.12.2026): таблица, по-широка от картата си, се плъзга вътре в
     нея (.is-wide — modern-modules.css), вместо да излиза навън. Мери се наново
     при промяна на ширината (и свито меню) и след живото търсене. */
  function initWideTables() {
    var boxes = document.querySelectorAll("[data-search-results]");
    if (!boxes.length) return;
    function check() {
      Array.prototype.forEach.call(document.querySelectorAll('[data-search-results] .card > div[style*="overflow-x"]'), function (wrap) {
        var table = wrap.querySelector("table.list");
        if (table) wrap.classList.toggle("is-wide", table.offsetWidth > wrap.clientWidth + 1);
      });
    }
    check();
    Array.prototype.forEach.call(boxes, function (box) {
      if (typeof ResizeObserver === "function") new ResizeObserver(check).observe(box);
      new MutationObserver(check).observe(box, { childList: true });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initCollapse();
    initWideTables();
    initSearchSlot();
    initMenus();
    initNotesBadge();
    initThemeChoice();
  });
})();
