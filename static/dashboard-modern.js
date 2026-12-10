/* Заявка (10.12.2026, PH Logistics Modern, DASH): поведението на модерното
   табло (templates/dashboard_modern.html) — графиките са SVG от сървъра, тук
   са само подсказките (мишка, докосване и клавиатура) и плавното „отброяване“
   на числата в картите. Без prefers-reduced-motion анимацията се пропуска.
   Етикетите идват от данните — вмъкват се само с textContent. */
(function () {
  "use strict";
  if (document.documentElement.getAttribute("data-ui") !== "modern") return;

  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function groupThousands(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  }

  /* ------------------------------------------------------------ отброяване */
  function initCountUp() {
    if (reduce || typeof window.requestAnimationFrame !== "function") return;
    var els = document.querySelectorAll(".md-dash [data-count]");
    Array.prototype.forEach.call(els, function (el) {
      var to = parseInt(el.getAttribute("data-count"), 10);
      if (!isFinite(to) || to <= 0) return;
      var finalText = el.textContent;
      var suffix = el.getAttribute("data-suffix") || "";
      var duration = 650, t0 = null;
      function tick(t) {
        if (t0 === null) t0 = t;
        var p = Math.min(1, (t - t0) / duration);
        var eased = 1 - Math.pow(1 - p, 3);
        el.textContent = p < 1 ? groupThousands(Math.round(to * eased)) + suffix : finalText;
        if (p < 1) window.requestAnimationFrame(tick);
      }
      el.textContent = "0" + suffix;
      window.requestAnimationFrame(tick);
    });
  }

  /* ------------------------------------------------------------ подсказки */
  function buildTip(tip, col) {
    while (tip.firstChild) tip.removeChild(tip.firstChild);
    var title = document.createElement("div");
    title.className = "md-tip-title";
    title.textContent = col.getAttribute("data-title") || "";
    tip.appendChild(title);
    var rows = [];
    try { rows = JSON.parse(col.getAttribute("data-rows") || "[]"); } catch (e) { rows = []; }
    rows.forEach(function (r) {
      var row = document.createElement("div");
      row.className = "md-tip-row";
      var key = document.createElement("i");
      key.className = "md-key md-key--line md-c-" + String(r[2] || "").replace(/[^a-z0-9-]/gi, "");
      var value = document.createElement("b");
      value.textContent = r[1];
      var label = document.createElement("span");
      label.textContent = r[0];
      row.appendChild(key);
      row.appendChild(value);
      row.appendChild(label);
      tip.appendChild(row);
    });
  }

  function initChart(svg) {
    var area = svg.parentNode;
    var tip = area.querySelector(".md-tip");
    var cols = svg.querySelectorAll(".md-col");
    if (!tip || !cols.length) return;
    var active = -1;

    function show(i) {
      if (active >= 0 && cols[active]) cols[active].classList.remove("is-hot");
      active = i;
      var col = cols[i];
      col.classList.add("is-hot");
      svg.classList.add("has-hot");
      buildTip(tip, col);
      var width = svg.getBoundingClientRect().width;
      var x = parseFloat(col.getAttribute("data-x")) / 100 * width;
      tip.classList.add("is-on");
      var half = tip.offsetWidth / 2;
      // Подсказката остава в рамките на графиката (без хоризонтално превъртане).
      x = Math.max(half, Math.min(width - half, x));
      tip.style.left = x + "px";
      tip.style.top = "0px";
      tip.style.transform = "translate(-50%, calc(-100% - 6px))";
    }
    function hide() {
      if (active >= 0 && cols[active]) cols[active].classList.remove("is-hot");
      active = -1;
      svg.classList.remove("has-hot");
      tip.classList.remove("is-on");
    }
    Array.prototype.forEach.call(cols, function (col, i) {
      col.addEventListener("pointerenter", function () { show(i); });
      col.addEventListener("pointerdown", function () { show(i); });
    });
    svg.addEventListener("pointerleave", function () {
      if (document.activeElement !== svg) hide();
    });
    svg.addEventListener("focus", function () { show(cols.length - 1); });
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", function (e) {
      var i = active < 0 ? cols.length - 1 : active;
      if (e.key === "ArrowLeft") i = Math.max(0, i - 1);
      else if (e.key === "ArrowRight") i = Math.min(cols.length - 1, i + 1);
      else if (e.key === "Home") i = 0;
      else if (e.key === "End") i = cols.length - 1;
      else if (e.key === "Escape") { hide(); return; }
      else return;
      e.preventDefault();
      show(i);
    });
  }

  function init() {
    initCountUp();
    Array.prototype.forEach.call(document.querySelectorAll(".md-svg"), initChart);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
