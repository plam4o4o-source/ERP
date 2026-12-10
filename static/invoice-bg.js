/* Заявка (10.12.2026): фактура с ДДС (България) — живи суми по ставки под
   таблицата с редовете. Смята се ТОЧНО като сървъра (invoice_bg.summary):
   ред = количество × ед. цена, закръглено до цент; основа на ставка = сбор на
   закръглените редове; ДДС = основа × ставка, закръглено до цент веднъж
   (ROUND_HALF_UP). Ползва multiplyDecimalScaled/formatScaledSum от app.js
   (BigInt — без грешки от двоична аритметика). Само помощ при въвеждане —
   авторитетни са сумите на издадената бланка. */
(function () {
  "use strict";

  function init(box) {
    var table = document.getElementById(box.dataset.table);
    if (!table || typeof multiplyDecimalScaled !== "function") return;
    var options = [];
    try { options = JSON.parse(box.dataset.options || "[]"); } catch (e) { options = []; }
    var labels = {};
    try { labels = JSON.parse(box.dataset.labels || "{}"); } catch (e) { labels = {}; }
    var basis = document.getElementById(box.dataset.basis || "");
    var basisHint = document.getElementById(box.dataset.basisHint || "");

    function money(cents) { return formatScaledSum([cents], 2); }

    function cell(row, text, cls) {
      var td = document.createElement(row.parentNode && row.parentNode.tagName === "THEAD" ? "th" : "td");
      td.textContent = text;
      if (cls) td.className = cls;
      row.appendChild(td);
    }

    function update() {
      var bases = {};
      Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (tr) {
        var get = function (f) {
          var el = tr.querySelector('[data-field="' + f + '"]');
          return el ? el.value : "";
        };
        var row = multiplyDecimalScaled(get("qty"), get("unit_price"), 2);
        if (row === null) return;
        var key = get("vat") || options[0][0];
        bases[key] = (bases[key] || 0n) + row;
      });
      box.textContent = "";
      var net = 0n, vat = 0n, needsBasis = false, any = false;
      var tbl = document.createElement("table");
      tbl.className = "invbg-live";
      var body = document.createElement("tbody");
      tbl.appendChild(body);
      options.forEach(function (opt) {
        var key = opt[0], rate = BigInt(opt[2]), cat = opt[3];
        if (bases[key] === undefined) return;
        any = true;
        var base = bases[key];
        var tax = rate > 0n ? (base * rate + 50n) / 100n : 0n;
        net += base;
        vat += tax;
        if (cat !== "S") needsBasis = true;
        var tr = document.createElement("tr");
        body.appendChild(tr);
        cell(tr, opt[1]);
        cell(tr, (labels.base || "основа") + " " + money(base), "num");
        cell(tr, cat === "AE" ? "—" : (labels.vat || "ДДС") + " " + money(tax), "num");
      });
      if (!any) {
        box.textContent = labels.empty || "";
      } else {
        var tf = document.createElement("tr");
        tf.className = "invbg-live-total";
        body.appendChild(tf);
        cell(tf, labels.total || "Общо");
        cell(tf, (labels.base || "основа") + " " + money(net), "num");
        cell(tf, (labels.vat || "ДДС") + " " + money(vat), "num");
        var pay = document.createElement("tr");
        pay.className = "invbg-live-pay";
        body.appendChild(pay);
        cell(pay, labels.pay || "За плащане, EUR");
        cell(pay, "", "num");
        cell(pay, money(net + vat), "num");
        box.appendChild(tbl);
      }
      if (basis) {
        basis.required = needsBasis;
        if (basisHint) basisHint.hidden = !needsBasis;
      }
    }

    table.addEventListener("input", update);
    table.addEventListener("change", update);
    document.addEventListener("items-row-added", update);
    var tbody = table.querySelector("tbody");
    if (tbody && typeof MutationObserver === "function") {
      new MutationObserver(update).observe(tbody, { childList: true });
    }
    update();
  }

  function start() {
    Array.prototype.forEach.call(document.querySelectorAll(".invoice-vat-totals[data-table]"), init);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
