// PH Logistics — общи скриптове за формите

// ---------------------------------------------------------------- превод на низовете (i18n)
// Одит (19.08.2026, находка №13): дотук ВСИЧКИ потребителски низове в този
// файл бяха твърдо на български — EN/TR потребителят виждаше кирилица в
// toast-овете, подсказките и (най-лошо) в title/aria-label, които стигат
// до екранния четец. Речникът се рендира СЪРВЪРНО в templates/base.html
// (стойностите минават през _() → влизат в двата каталога) и пътува като
// data-i18n атрибут на СЪЩИЯ <script> таг, който зарежда този файл —
// формите нямат право на вграден <script> блок извън app.js (виж
// tests/test_form_scripts). Тук го разопаковаме веднъж в window.I18N,
// който си остава публичният договор за останалия код.
//
// При БЪЛГАРСКИ интерфейс атрибутът изобщо липсва (българският е
// изходният език — msgstr би бил равен на msgid), затова window.I18N е
// празен обект и всичко пада към fallback-ите по-долу.
window.I18N = (function () {
  try {
    var tag = document.currentScript || document.querySelector("script[data-i18n]");
    var raw = tag && tag.getAttribute("data-i18n");
    return raw ? JSON.parse(raw) : {};
  } catch (e) {
    // Повреден/непълен JSON не бива да събаря целия скрипт — интерфейсът
    // просто остава на български (виж t() по-долу).
    return {};
  }
})();

// t(key, fallback) НАРОЧНО пада към българския fallback, а не към празен
// низ: при български интерфейс, при кеширана стара страница без речника
// или при новодобавен ключ преди преводът да е готов интерфейсът остава
// четим на български, вместо да покаже празни бутони и празни съобщения.
function t(key, fallback) {
  var dict = window.I18N || {};
  var value = dict[key];
  return (typeof value === "string" && value !== "") ? value : fallback;
}

// tf(key, fallback, params) — същото, но замества ИМЕНУВАНИ плейсхолдъри
// във ФИГУРНИ скоби: {name}. Именувани са, за да може преводът свободно
// да ги пренарежда или да ползва един и същ повторно (напр. двуезичното
// „Карта {n} / Card {n}“, което на EN е само „Card {n}“), без
// форматирането да се счупи. Фигурни скоби, а НЕ %(name)s: Jinja-версията
// на _() в base.html е „newstyle“ и сама прилага `%` върху резултата, при
// което %(name)s гърми с KeyError още при рендирането на страницата (виж
// коментара при js_i18n в templates/base.html). Липсващ ключ в params
// оставя плейсхолдъра непокътнат — по-добре видим дефект, отколкото тихо
// "undefined" в изречението.
/* Одит (05.09.2026, подобрение): българското ЕДИНСТВЕНО число.
   „Намерени 1 резултата“, „Заредени 1 реда“ и „ORD-5001 — 1 реда“ се
   виждаха при всяко търсене с едно попадение. tfp избира между два
   ключа/шаблона по броя; преводите на EN/TR ползват своите две форми. */
function tfp(keyOne, fallbackOne, keyMany, fallbackMany, params) {
  var count = params && params.count;
  return Math.abs(Number(count)) === 1
    ? tf(keyOne, fallbackOne, params)
    : tf(keyMany, fallbackMany, params);
}

function tf(key, fallback, params) {
  var p = params || {};
  return t(key, fallback).replace(/\{(\w+)\}/g, function (whole, name) {
    return Object.prototype.hasOwnProperty.call(p, name) ? String(p[name]) : whole;
  });
}

// „N от M“ в полето „Палет №“ при карта с няколко палета. Форматът е
// СЪЩИЯТ msgid, който ползва и сървърът (routes_pallet_extra._apply_bulk_
// fields → _("{n} от {total}")), за да съвпадат стойностите, издадени от
// формата и от bulk импорта. palletNoOfPattern() гради разпознаващия израз
// от същия (вече преведен) шаблон — иначе на EN/TR полето нямаше да се
// изчиства при връщане към един палет.
/* Одит (04.10.2026, Б6/Д2): номерът „N от M“ влиза В ДОКУМЕНТА — затова е
   на езика на документа (data-doc-lang на формата: sender_lang), а не на
   интерфейса. Сървърът (routes_pallet_extra._collect_bulk_pallet_drafts)
   ползва същите два шаблона („{n} от {total}“ и английския му превод). */
var DOC_PALLET_NO_OF = { bg: "{n} от {total}", en: "{n} of {total}" };

function docLangOf(el) {
  var holder = el && el.closest ? el.closest("[data-doc-lang]") : null;
  var lang = holder ? holder.getAttribute("data-doc-lang") : "";
  return DOC_PALLET_NO_OF[lang] ? lang : "";
}

function palletNoOf(index, total, lang) {
  if (lang && DOC_PALLET_NO_OF[lang]) {
    return DOC_PALLET_NO_OF[lang].replace("{n}", index).replace("{total}", total);
  }
  return tf("pallet_no_of", "{n} от {total}", { n: index, total: total });
}

function palletNoOfPattern() {
  // Първо екранираме всичко като литерал, чак после връщаме двата
  // плейсхолдъра като \d+ — иначе фигурните скоби в шаблона биха се
  // изтълкували като квантификатор и изразът щеше да е невалиден.
  // Одит (04.10.2026, Б6): разпознава и двата езика на документа.
  var templates = [t("pallet_no_of", "{n} от {total}"), DOC_PALLET_NO_OF.bg, DOC_PALLET_NO_OF.en];
  return new RegExp("^(?:" + templates.map(function (tpl) {
    var escaped = tpl.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return escaped.replace(/\\\{(?:n|total)\\\}/g, "\\d+");
  }).join("|") + ")$");
}

// ---------------------------------------------------------------- fetch + JSON помощник
// Одит (находка С6, среден риск): всички fetch(...).then(r => r.json())
// извиквания в тази страница НЕ проверяваха r.ok — при изтекла сесия
// login_required пренасочва (302) към /login; fetch АВТОМАТИЧНО следва
// пренасочването и получава HTML на входната страница с обикновен 200
// (r.ok си остава true!), затова r.json() гърми с SyntaxError (HTML не е
// валиден JSON) и попада в общия .catch — потребителят вижда "Грешка при
// заявката." и няма никаква представа, че всъщност трябва да влезе отново
// (продължава да пълни форма, която накрая ще го изхвърли). r.redirected
// (стандартно, широко поддържано свойство на Response) е true точно в
// такъв случай — крайният адрес (r.url) сочи /login. fetchJsonSafe тук
// разпознава изрично този случай и подава ясен маркер (err.sessionExpired)
// на извикващия .catch, вместо неразличимо генерично "Грешка".
function fetchJsonSafe(url, opts) {
  return fetch(url, opts).then(function (r) {
    if (r.redirected && /\/login(?:[/?]|$)/.test(r.url)) {
      var expiredErr = new Error("session-expired");
      expiredErr.sessionExpired = true;
      throw expiredErr;
    }
    if (!r.ok) {
      var httpErr = new Error("http-" + r.status);
      httpErr.httpStatus = r.status;
      // Одит (04.10.2026, I2): сървърът вече връща JSON и при 4xx
      // ({error, session_expired}) — изтекла сесия се разпознава и тук,
      // а преведеният текст на грешката е в serverMessage.
      return r.json().catch(function () { return null; }).then(function (data) {
        if (data && data.session_expired) httpErr.sessionExpired = true;
        if (data && typeof data.error === "string") httpErr.serverMessage = data.error;
        throw httpErr;
      });
    }
    return r.json();
  });
}

//: Текстът, показван при разпознато изтичане на сесията (виж fetchJsonSafe
//: по-горе) — общ за всички fetch извиквания на страницата, за да е
//: еднакво/разпознаваемо съобщението навсякъде.
// Одит (19.08.2026, находка №13): преведен през window.I18N (виж t() в
// началото на файла). Изчислява се при зареждане на скрипта — вграденият
// речник в base.html е ПРЕДИ <script src="app.js">, значи вече е наличен.
var SESSION_EXPIRED_MSG = t("session_expired",
  "Сесията е изтекла — презаредете страницата и влезте отново.");

// ---------------------------------------------------------------- toast съобщения
// Появяват се анимирано горе вдясно (виж .toasts в style.css). Успех/инфо
// (.toast-auto) се скриват сами след AUTO_DISMISS_MS; при посочване с
// мишката таймерът И прогрес-линийката се паузират, за да се дочете.
// Грешки/предупреждения остават до ръчно затваряне с ✕.
var TOAST_AUTO_DISMISS_MS = 5000;

function dismissToast(toast) {
  if (toast.dataset.hiding) return;
  toast.dataset.hiding = "1";
  toast.classList.add("toast-hide");
  // Изчакваме анимацията на скриване (200ms в style.css); резервният
  // таймер маха елемента и при prefers-reduced-motion, където
  // animationend не се случва (анимациите са изключени).
  var done = false;
  function remove() { if (!done) { done = true; toast.remove(); } }
  // Одит (13.10.2026, Г5): след избледняването мястото на toast-а се „свива“
  // (височина → 0, .toast-collapse в style.css), за да не скачат рязко
  // останалите известия в купчината. transitionend на височината маха
  // елемента; резервният таймер — при изключени анимации/преходи.
  var collapsing = false;
  function collapse(e) {
    if (e && e.target !== toast) return;
    if (collapsing || done) return;
    collapsing = true;
    toast.style.height = toast.offsetHeight + "px";
    void toast.offsetHeight;
    toast.classList.add("toast-collapse");
    toast.addEventListener("transitionend", function (ev) {
      if (ev.target === toast && ev.propertyName === "height") remove();
    });
  }
  toast.addEventListener("animationend", collapse);
  setTimeout(remove, 600);
}

function initToasts() {
  Array.prototype.forEach.call(document.querySelectorAll(".toasts .toast"), function (toast) {
    var closeBtn = toast.querySelector(".toast-close");
    if (closeBtn) closeBtn.addEventListener("click", function () { dismissToast(toast); });
    if (!toast.classList.contains("toast-auto")) return;

    var bar = toast.querySelector(".toast-bar");
    if (bar) bar.style.animationDuration = TOAST_AUTO_DISMISS_MS + "ms";
    var remaining = TOAST_AUTO_DISMISS_MS;
    var startedAt = Date.now();
    var timer = setTimeout(function () { dismissToast(toast); }, remaining);
    toast.addEventListener("mouseenter", function () {
      clearTimeout(timer);
      remaining -= Date.now() - startedAt;
      if (bar) bar.style.animationPlayState = "paused";
    });
    toast.addEventListener("mouseleave", function () {
      startedAt = Date.now();
      timer = setTimeout(function () { dismissToast(toast); }, Math.max(remaining, 400));
      if (bar) bar.style.animationPlayState = "running";
    });
  });
}

// ---------------------------------------------------------------- модали: фокус
// Одит (19.08.2026, находка №33): и трите модала в приложението
// (#confirm-modal, #camera-scan-modal, #pallet-type-modal) се обявяваха с
// role="dialog" aria-modal="true", но нямаха НИКАКВО управление на фокуса.
// Измерено: при отваряне фокусът оставаше върху бутона ЗАД наслагването, а
// 8 последователни Tab-а минаваха през елементите на страницата отдолу —
// тоест клавиатурен потребител „натиска“ бутони, които не вижда (те са под
// затъмнението), а екранен четец чете съдържание, което диалогът твърди, че
// е недостъпно (aria-modal="true"). След Escape фокусът увисваше в началото
// на документа, вместо да се върне на бутона, който е отворил диалога.
//
// activateModal прави четирите неща, които правят диалога истински модален:
//   1) премества фокуса ВЪТРЕ в модала;
//   2) затваря Tab в кръг между елементите му (циклира от последния към
//      първия и обратно при Shift+Tab);
//   3) изважда фона (.app-shell) от достъпното дърво с `inert` (резервно
//      aria-hidden за по-стари браузъри), така че нито мишка, нито
//      клавиатура, нито екранен четец да го достигат;
//   4) при затваряне връща фокуса ТОЧНО на елемента, който е отворил
//      модала — иначе следващият Tab тръгва от началото на страницата.
// Връща функция за деактивиране, която затварящият код вика вместо да
// повтаря тези стъпки на три места.
var MODAL_FOCUSABLE_SELECTOR = 'a[href], button:not([disabled]), ' +
  'input:not([disabled]):not([type="hidden"]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function modalFocusableItems(modal) {
  return Array.prototype.filter.call(
    modal.querySelectorAll(MODAL_FOCUSABLE_SELECTOR),
    function (el) { return el.offsetWidth > 0 || el.offsetHeight > 0; });
}

function activateModal(modal, initialFocus, restoreFocusTo) {
  // Елементът, от който е тръгнало отварянето — точката, в която фокусът
  // трябва да се върне при затваряне. Извикващият може да го подаде
  // изрично (напр. падащото меню „Тип палет“): при отваряне, задействано
  // от събитие БЕЗ фокус (програмна промяна, докосване на екран, което
  // някои браузъри не фокусират), document.activeElement е <body> и
  // връщането на фокуса не би имало къде да стане.
  var restoreTo = restoreFocusTo || document.activeElement;
  // .app-shell съдържа ЦЯЛОТО приложение без самите модали (виж base.html
  // — те стоят извън него именно за да може фонът да се неутрализира
  // наведнъж). Проверката contains() е предпазна: модал ВЪТРЕ в обвивката
  // би станал inert заедно с нея (inert се наследява и не се „отменя“
  // отвътре) и диалогът би останал без фокус изобщо.
  var shell = document.querySelector(".app-shell");
  if (shell && shell.contains(modal)) shell = null;
  if (shell) {
    shell.inert = true;
    if (!("inert" in HTMLElement.prototype)) shell.setAttribute("aria-hidden", "true");
  }

  function onKeydown(e) {
    if (e.key !== "Tab") return;
    var items = modalFocusableItems(modal);
    if (!items.length) { e.preventDefault(); return; }
    var first = items[0];
    var last = items[items.length - 1];
    var inside = modal.contains(document.activeElement);
    if (e.shiftKey && (!inside || document.activeElement === first)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (!inside || document.activeElement === last)) {
      e.preventDefault();
      first.focus();
    }
  }
  // capture фаза: прихващаме Tab-а преди страницата отдолу да реагира.
  document.addEventListener("keydown", onKeydown, true);

  var target = initialFocus || modalFocusableItems(modal)[0];
  if (target) target.focus();

  return function deactivateModal() {
    document.removeEventListener("keydown", onKeydown, true);
    if (shell) {
      shell.inert = false;
      shell.removeAttribute("aria-hidden");
    }
    // document.contains: бутонът, отворил модала, може вече да не
    // съществува (напр. редът с него е премахнат) — тогава поне махаме
    // фокуса от вече скрития модал, вместо да гърмим.
    if (restoreTo && restoreTo !== document.body &&
        typeof restoreTo.focus === "function" && document.contains(restoreTo)) {
      restoreTo.focus();
    } else if (modal.contains(document.activeElement)) {
      // Скриването с display:none НЕ размества само по себе си фокуса в
      // Chromium — активен остава невидим елемент и следващият Tab тръгва
      // от нищото. blur() го връща на <body>, откъдето Tab продължава
      // нормално от началото на страницата.
      document.activeElement.blur();
    }
  };
}

// ---------------------------------------------------------------- потвърждение
// Форма с data-confirm="съобщение" показва стилизирания модал #confirm-modal
// (маркъпът е в base.html, за да мине през преводите) вместо браузърния
// confirm(). При „Потвърди“ формата се изпраща наистина (флагът
// data-confirmed спира повторното прихващане).
function initConfirmModal() {
  var modal = document.getElementById("confirm-modal");
  if (!modal) return;
  var text = document.getElementById("confirm-modal-text");
  var okBtn = document.getElementById("confirm-modal-ok");
  var cancelBtn = document.getElementById("confirm-modal-cancel");
  var closeBtn = document.getElementById("confirm-modal-close");
  var pendingForm = null;
  // Одит (находка С8, среден риск): initBusyForms маркира .btn-busy
  // (pointer-events:none) на ВСЯКО подаване на data-busy форма —
  // включително това, прихванато ТУК от submit слушателя по-долу
  // (e.preventDefault() спира само РЕАЛНОТО изпращане, не другите
  // слушатели на СЪЩОТО събитие). pendingSubmitter пази кой точно
  // бутон е това, за да можем да го изчистим при "Отказ"/затваряне.
  var pendingSubmitter = null;
  // Одит (19.08.2026, находка №33): функцията за връщане на фокуса и
  // „отпускане“ на фона, върната от activateModal при отварянето.
  var deactivate = null;

  function closeModalUI() {
    modal.style.display = "none";
    document.removeEventListener("keydown", onKey);
    if (deactivate) { deactivate(); deactivate = null; }
  }

  function hide() {
    // Истинско "Отказ" (или затваряне/клик извън модала) — формата НЕ се
    // изпраща, затова .btn-busy трябва да се махне, иначе бутонът остава
    // НАВЕЧНО некликаем (pointer-events:none) до презареждане на
    // страницата. Засягаше най-вече "Изтегли от GitHub" — точно бутона,
    // при който човек най-вероятно ще се откаже поне веднъж.
    closeModalUI();
    if (pendingSubmitter) pendingSubmitter.classList.remove("btn-busy");
    pendingForm = null;
    pendingSubmitter = null;
  }
  function onKey(e) { if (e.key === "Escape") hide(); }

  okBtn.addEventListener("click", function () {
    if (!pendingForm) return hide();
    var form = pendingForm;
    // Формата РЕАЛНО ще се изпрати ей сега — НЕ минаваме през hide(),
    // за да НЕ махнем .btn-busy точно преди истинското подаване (иначе
    // бутонът за миг би изглеждал "неактивен", после пак busy).
    closeModalUI();
    pendingForm = null;
    pendingSubmitter = null;
    form.dataset.confirmed = "1";
    // requestSubmit минава през нормалния submit път (CSRF полето и
    // items_json сериализацията се пращат както при истински клик).
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
  });
  cancelBtn.addEventListener("click", hide);
  closeBtn.addEventListener("click", hide);
  modal.addEventListener("click", function (e) { if (e.target === modal) hide(); });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.dataset || !form.dataset.confirm) return;
    if (form.dataset.confirmed === "1") { delete form.dataset.confirmed; return; }
    e.preventDefault();
    // Одит (16.08.2026, находка №25): initBusyForms (виж app.js по-горе)
    // вече е сложил form.dataset.submitting="1" за ТОЗИ опит (target-фаза
    // на form листенъра се изпълнява преди document-нивото тук) — но той
    // всъщност НЕ води до истинско подаване сега (модалът тепърва пита за
    // потвърждение). Нулираме флага (НЕ и визуалния .btn-busy клас — той
    // нарочно остава, докато модалът е отворен, виж hide()/находка С8 по-
    // долу), иначе следващото form.requestSubmit() (при "Прилагане") би
    // било блокирано от initBusyForms като "вече се подава".
    if (form.dataset) form.dataset.submitting = "";
    pendingForm = form;
    pendingSubmitter = e.submitter || form.querySelector('button[type="submit"]');
    text.textContent = form.dataset.confirm;
    modal.style.display = "flex";
    document.addEventListener("keydown", onKey);
    // Одит (19.08.2026, находка №33): фокусът отива върху „Отказ“ (не
    // върху „Потвърди“ — диалогът пита за НЕОБРАТИМО действие, затова
    // случайният Enter трябва да значи „не“), Tab се затваря в кръг в
    // модала, фонът става inert, а при затваряне фокусът се връща на
    // бутона, който е отворил диалога.
    deactivate = activateModal(modal, cancelBtn);
  });
}

// ---------------------------------------------------------------- зает бутон
// Форма с data-busy: при изпращане submit бутонът ѝ получава въртящ се
// индикатор и спира да приема кликове — видим знак, че бавната/фонова
// операция (GitHub качване, архив, отдалечен достъп) е започнала.

/* ============================================================================
   ЖИВО ТЪРСЕНЕ (заявка: „живо търсене, докато пишете“)
   ----------------------------------------------------------------------------
   Формата си остава обикновена GET форма — БЕЗ JS бутонът „Търси“ работи както
   винаги. Тук само добавяме: докато операторът пише, след кратка пауза
   изтегляме СЪЩИЯ адрес и подменяме единствено контейнера с резултатите.

   Защо така, а не с нов „API“ маршрут: сървърът вече рендира точно тази
   страница за точно тези GET параметри — цялата логика на търсенето
   (пагинация, групиране, права) остава на ЕДНО място. Изваждаме нужното парче
   от готовия HTML, вместо да поддържаме втори път, който би се разминал с
   първия при следваща промяна.

   Три неща, които правят разликата между „работи“ и „работи наистина“:
     · закъсняла заявка НИКОГА не презаписва по-нова (пореден номер + abort);
     · фокусът и позицията на курсора в полето остават непокътнати;
     · адресът в лентата се обновява, така че презареждане/споделяне/„назад“
       показват същия резултат.
   ========================================================================== */

var LIVE_SEARCH_DELAY = 300;   /* пауза след последната буква */
var LIVE_SEARCH_BUSY_AFTER = 400;  /* чак след толкова показваме индикатор */

function initLiveSearch() {
  Array.prototype.forEach.call(
    document.querySelectorAll("form[data-live-search]"),
    function (form) { bindLiveSearch(form); }
  );
}

/* Одит (25.08.2026, находка №8): съобщава на екранните четци какво се е
   променило след живо търсене — кратко, вместо цялата таблица да се чете
   наглас. Брои редовете с данни в подменения контейнер (заглавният ред и
   евентуалният групиращ ред не се броят); при празен резултат казва го
   изрично. Тихо не прави нищо, ако скритата област липсва (стар шаблон). */
function announceLiveSearch(results) {
  var region = document.getElementById("live-search-announce");
  if (!region) return;
  var msg;
  if (results.querySelector(".empty-state")) {
    msg = tf("live_search_none", "Няма намерени резултати.");
  } else {
    var table = results.querySelector("table.list");
    if (table) {
      var count = table.querySelectorAll("tr").length;
      /* минус заглавния ред и минус евентуалните групиращи редове */
      var headers = table.querySelectorAll("tr > th").length ? 1 : 0;
      var groups = table.querySelectorAll("tr.list-group-row").length;
      count = Math.max(0, count - headers - groups);
      msg = tfp("live_search_found_one", "Намерен {count} резултат.",
                "live_search_found", "Намерени {count} резултата.", { count: count });
    } else {
      msg = tf("live_search_updated", "Резултатите са обновени.");
    }
  }
  /* Смяната на текста е сигналът за aria-live; ако е същият текст, кратко
     го изчистваме, за да се преизлъчи (иначе четецът мълчи). */
  if (region.textContent === msg) region.textContent = "";
  region.textContent = msg;
}

function bindLiveSearch(form) {
  var selector = form.dataset.liveSearch;
  var results = document.querySelector(selector);
  var input = form.querySelector(".searchbar-input");
  if (!results || !input) return;
  /* Одит (13.10.2026, PERF-2): отговорът се разбира през ЕДИН <template>
     (инертен, без скриптове/изображения), а не нов DOMParser документ на
     всяка буква — паметта на прозореца растеше с ~3 MB на търсене. */
  var parser = document.createElement("template");
  if (typeof window.fetch !== "function" || !("content" in parser)) return;

  var clearBtn = form.querySelector(".searchbar-clear");
  var busy = form.querySelector(".searchbar-busy");
  var timer = null, busyTimer = null, controller = null, seq = 0;

  function toggleClear() {
    if (clearBtn) clearBtn.classList.toggle("is-visible", input.value !== "");
  }

  function setBusy(on) {
    if (busy) busy.classList.toggle("is-visible", !!on);
    results.classList.toggle("is-loading", !!on);
  }

  function run() {
    var mySeq = ++seq;
    /* Прекъсваме предишната заявка: при бързо писане иначе се трупат
       заявки, а бавната мрежа ги връща разбъркано. */
    if (controller) { try { controller.abort(); } catch (e) {} }
    controller = (typeof AbortController === "function") ? new AbortController() : null;

    var params = new URLSearchParams(new FormData(form));
    var url = (form.getAttribute("action") || window.location.pathname);
    var qs = params.toString();
    if (qs) url += "?" + qs;

    clearTimeout(busyTimer);
    busyTimer = setTimeout(function () { if (mySeq === seq) setBusy(true); }, LIVE_SEARCH_BUSY_AFTER);

    fetch(url, {
      headers: {"X-Requested-With": "live-search"},
      signal: controller ? controller.signal : undefined
    }).then(function (r) {
      /* Одит (25.08.2026, находка №7): при изтекла сесия login_required
         пренасочва (302) към /login; fetch следва пренасочването сам, значи
         r.ok е true, а крайният адрес (r.url) сочи /login. Преди това кодът
         просто не намираше контейнера с резултатите в HTML-а на входа и
         тихо връщаше — операторът оставаше пред СТАР списък на страница,
         която ИЗГЛЕЖДА логната, и продължаваше да пише напразно. Сега го
         пренасочваме към входа (същата проверка като fetchJsonSafe по-горе),
         за да види ясно, че трябва да влезе пак. __handled спира form.submit
         в catch-а по-долу да не се надпреварва с навигацията. */
      if (r.redirected && /\/login(?:[/?]|$)/.test(r.url)) {
        window.location.href = r.url;
        var expired = new Error("session-expired");
        expired.__handled = true;
        throw expired;
      }
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.text();
    }).then(function (html) {
      if (mySeq !== seq) return;   /* закъсняла — по-нова вече е тръгнала */
      parser.innerHTML = html;
      var fresh = parser.content.querySelector(selector);
      if (!fresh) { parser.innerHTML = ""; return; }  /* друга страница (напр. вход) */
      /* Възлите се преместват (без повторно сериализиране и разбор). */
      var frag = document.createDocumentFragment();
      while (fresh.firstChild) frag.appendChild(fresh.firstChild);
      parser.innerHTML = "";
      results.textContent = "";
      results.appendChild(frag);
      try { window.history.replaceState(null, "", url); } catch (e) {}
      announceLiveSearch(results);
    }).catch(function (err) {
      /* Прекъснатата заявка НЕ е грешка — тя е точно каквото искахме. */
      if (err && err.name === "AbortError") return;
      /* Изтекла сесия (находка №7) — вече пренасочваме към входа, не пипаме. */
      if (err && err.__handled) return;
      if (mySeq !== seq) return;
      /* При реален проблем не оставяме стар резултат да изглежда актуален:
         връщаме се към обикновено изпращане на формата. */
      form.submit();
    }).then(function () {
      if (mySeq === seq) { clearTimeout(busyTimer); setBusy(false); }
    });
  }

  function schedule() {
    toggleClear();
    clearTimeout(timer);
    timer = setTimeout(run, LIVE_SEARCH_DELAY);
  }

  input.addEventListener("input", schedule);
  /* Промяна на падащо меню/дата се прилага веднага — там няма писане. */
  Array.prototype.forEach.call(form.querySelectorAll("select, input[type=date]"), function (el) {
    el.addEventListener("change", function () { clearTimeout(timer); run(); });
  });

  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      input.value = "";
      toggleClear();
      input.focus();
      clearTimeout(timer);
      run();
    });
  }

  /* Enter не бива да презарежда цялата страница, щом вече филтрираме живо. */
  form.addEventListener("submit", function (e) {
    /* Одит (04.10.2026, UX-№4): бутон със собствен адрес (formaction — напр.
       „Excel (.xlsx)“ в списъка с документи) изпраща формата нормално. */
    if (e.submitter && e.submitter.hasAttribute("formaction")) return;
    if (!controller && typeof AbortController !== "function") return;  /* стар браузър — нормално изпращане */
    e.preventDefault();
    clearTimeout(timer);
    run();
  });

  toggleClear();
}

/* Одит (22.09.2026, находка №2): видим индикатор върху бутона „Изтегли
   PDF“, докато сървърът генерира файла.

   Измерено (опаковъчен лист, реален износ): 20 реда = 0.4 сек, 100 = 1.9,
   300 = 5.9, 600 = 13.7 сек. Самото рендиране НЕ може да се ускори
   съществено, без да се плати с външния вид на документа — разцепването
   на таблицата на парчета дава ~33% по-бързо, но добавя от 1 до 9 листа
   хартия на документ (измерено: 600 реда, 36 листа без парчета срещу
   37-45 с парчета), а за митнически документ, който се печата и подпечатва,
   това е по-лошата сделка; същото заключение вече е записано при одита от
   05.09.2026 (находка №9).

   Затова поправяме реалната вреда: операторът натискаше бутона, НИЩО не
   се случваше видимо десетина секунди, и той натискаше пак — а всяко
   следващо натискане застава на опашката зад предишното (рендирането е
   сериализирано, виж _render_lock в pdf_export.py) и само удължава
   собственото си чакане.

   Изтеглянето си остава обикновен линк (работи и без JS — без него
   поведението е точно както преди). JS само добавя: въртящия се
   индикатор .btn-busy (същия, който ползват формите по-долу), кратка
   подсказка за големите документи и надеждно спиране на индикатора,
   когато файлът РЕАЛНО пристигне — по бисквитчето `ph_pdf_ready`,
   което маршрутът връща със същия токен (виж export_document_pdf). Ако
   отговорът закъснее необичайно (или изобщо не дойде), таймерът пуска
   бутона обратно, за да не остане мъртъв завинаги. */
var PDF_BUSY_MAX_MS = 95000;   /* малко над _RENDER_LOCK_TIMEOUT (90 сек) */
var PDF_BUSY_POLL_MS = 400;

function initPdfExportBusy() {
  Array.prototype.forEach.call(
    document.querySelectorAll("a[data-pdf-export]"), function (link) {
      link.addEventListener("click", function (e) {
        /* Одит (26.09.2026, находка №5): докато тече изтегляне, повторното
           задействане се СПИРА изрично. pointer-events:none на .btn-busy пази
           само от мишка — Enter върху фокусирания линк пак стигаше до тук и
           (без preventDefault) браузърът теглеше файла отново: измерено
           3 заявки и 2 изтегляния, а бисквитчето ph_pdf_ready оставаше. */
        if (link.classList.contains("btn-busy")) { e.preventDefault(); return; }
        var token = "d" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
        // Токенът пътува в адреса и се връща в бисквитчето — така два
        // отворени документа не си гасят взаимно индикаторите.
        var base = link.getAttribute("href").split("?")[0];
        link.setAttribute("href", base + "?dl=" + token);
        link.classList.add("btn-busy");
        var timer = null;
        var deadline = Date.now() + PDF_BUSY_MAX_MS;
        function done() {
          if (timer) clearInterval(timer);
          // Бисквитчето се чисти в края на ВСЕКИ цикъл (и при изтекъл
          // таймер), за да не подведе следващо изтегляне.
          document.cookie = "ph_pdf_ready=; Max-Age=0; path=/";
          /* Одит (07.10.2026): и старото име (до v3.79), ако е останало. */
          document.cookie = "pacho_pdf_ready=; Max-Age=0; path=/";
          link.classList.remove("btn-busy");
          link.setAttribute("href", base);
        }
        timer = setInterval(function () {
          if (document.cookie.indexOf("ph_pdf_ready=" + token) !== -1) {
            done();
          } else if (Date.now() > deadline) {
            done();
          }
        }, PDF_BUSY_POLL_MS);
      });
    });
}

function initBusyForms() {
  Array.prototype.forEach.call(document.querySelectorAll("form[data-busy]"), function (form) {
    form.addEventListener("submit", function (e) {
      // Одит (16.08.2026, находка №25, средна): .btn-busy (pointer-events:
      // none по-долу) е чисто ВИЗУАЛНА/CSS защита — блокира само МИШКА/
      // допир върху КОНКРЕТНИЯ вече кликнат бутон. НЕ пречи на: (а) Enter
      // в текстово поле, което задейства submit на подразбиращия се бутон
      // отново, докато СЪЩАТА заявка още виси; (б) много бърз двоен клик,
      // при който вторият click/submit евент може да се случи, преди
      // браузърът реално да е приложил новодобавения CSS клас в следващия
      // кадър на рендиране. form.dataset.submitting е проверка на нивото
      // на самото SUBMIT СЪБИТИЕ (не CSS) — e.preventDefault() тук спира
      // ВСЯКО повторно подаване на ТАЗИ форма, докато първото все още не е
      // довело до презареждане/пренасочване на страницата (което по
      // естествен начин нулира флага заедно с цялата JS state).
      if (form.dataset.submitting === "1") { e.preventDefault(); return; }
      form.dataset.submitting = "1";
      // Одит (находка С5, среден риск): формите за издаване на документи
      // (напр. cmr_form.html) имат ДВА (или повече) submit бутона в
      // ЕДНА форма — основният "Издай.../Запази промените" И "Предварителен
      // преглед" (различен formaction). e.submitter (стандартно, широко
      // поддържано свойство на SubmitEvent) сочи ТОЧНО кой бутон реално е
      // изпратил формата — иначе form.querySelector('button[type="submit"]')
      // винаги би хванал ПЪРВИЯ бутон в DOM реда, независимо кой всъщност
      // е бил натиснат, и щеше да остави РЕАЛНО натиснатия бутон напълно
      // кликаем за повторно изпращане. e.submitter е null само при
      // form.requestSubmit() без аргумент (виж initConfirmModal по-горе) —
      // тогава пада обратно към първия submit бутон, какъвто е бил преди.
      var btn = e.submitter || form.querySelector('button[type="submit"]');
      // След началото на submit-а е безопасно да маркираме бутона —
      // .btn-busy ползва pointer-events:none (не disabled), за да не
      // попречи на изпращането на стойността на самия бутон.
      if (btn) btn.classList.add("btn-busy");
    });
  });

  /* Одит (01.09.2026, девети одит, находка №12, ВИСОКА): нулираме флага при
     ВРЪЩАНЕ на страницата от bfcache.

     Коментарът по-горе разчита, че „презареждането/пренасочването по
     естествен начин нулира флага заедно с цялата JS state“. Но находка №41
     (16.08) НАРОЧНО премахна `beforeunload`, ИМЕННО за да остане страницата
     годна за bfcache, а `_add_security_headers` не поставя `Cache-Control:
     no-store` — значи страницата РЕАЛНО влиза в bfcache и се възстановява с
     непокътнати DOM и JS state, включително `submitting="1"`.

     Сценарий: /pallet/new → попълнена карта → „Предварителен преглед“ →
     бутонът НАЗАД на браузъра (не линкът „Назад към формата“) → формата се
     връща с всичко въведено, но „Издай“ вече е мъртъв: e.preventDefault()
     на всяко натискане, а „Предварителен преглед“ е физически некликаем
     (pointer-events:none) с вечно въртящ се индикатор. Няма съобщение, няма
     обяснение — единственият изход е F5, който губи въведеното след
     връщането.

     Че флагът се нуждае от ИЗРИЧНО нулиране, когато НЕ следва навигация, е
     вече доказано в самия файл: initConfirmModal го прави на два реда
     (находки С8/№25). Липсваше точно за пътя „подадено, но се върнахме“. */
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;   /* обикновено зареждане — state е нов така или иначе */
    Array.prototype.forEach.call(document.querySelectorAll("form[data-busy]"), function (form) {
      form.dataset.submitting = "";
      Array.prototype.forEach.call(form.querySelectorAll(".btn-busy"), function (btn) {
        btn.classList.remove("btn-busy");
      });
    });
  });
}


// Кратко зелено премигване на автоматично попълнено поле (адресна книга/
// справочник материали) — операторът вижда какво точно се е попълнило.
function markAutofilled(el) {
  if (!el || el.type === "hidden") return;
  el.classList.remove("autofilled");
  void el.offsetWidth; // рестартира CSS анимацията при повторен избор
  el.classList.add("autofilled");
}

// ---------------------------------------------------------------- сървърно
// търсене на клиент във формите
// Одит (19.08.2026, находка №25, средна): всяка форма вграждаше ЦЯЛАТА
// адресна книга ДВА пъти — веднъж като <option>-и и веднъж като JSON за
// автоматичното попълване на полетата. Измерено при 5 000 клиента:
// /cmr/new → 2 695 KB, /invoice-br/new → 2 123 KB HTML на ВСЯКО отваряне
// на форма, при това често през тунел/бавна LAN.
//
// Сега сървърът вгражда най-много appcore.CLIENT_EMBED_LIMIT записа. При
// типична адресна книга (десетки записи) това са ВСИЧКИ — тогава нищо от
// кода по-долу не се задейства и поведението е буквално непроменено.
// Само когато книгата е по-голяма от вграденото, над падащото меню се
// появява поле за търсене, което пита сървъра (/clients/lookup).
//
// Автодовършването е ключова функция и не бива да зависи от мрежата:
// вграденият списък ОСТАВА напълно работещ през цялото време (изборът от
// него попълва полетата без нито една заявка), заявките са дебоунснати,
// закъснели отговори се изхвърлят по пореден номер, а при грешка/бавна
// мрежа менюто пази текущото си съдържание и се показва обяснение —
// никога не се изпразва под ръцете на оператора.
var CLIENT_SEARCH_DEBOUNCE_MS = 300;

function clientOptionLabel(c) {
  // Същият текст като сървърния макрос client_select_options в
  // templates/_macros.html — списъкът не бива да изглежда различно според
  // това дали клиентът е дошъл вграден, или от търсенето.
  var label = c.name || "";
  if (c.alias) label += " (" + c.alias + ")";
  label += " — " + (c.city || "");
  if (c.country) label += ", " + c.country;
  return label;
}

function mergeClients(list) {
  var all = window.CLIENTS || (window.CLIENTS = []);
  list.forEach(function (c) {
    for (var i = 0; i < all.length; i++) {
      if (all[i].id === c.id) { all[i] = c; return; }
    }
    all.push(c);
  });
}

// Одит (09.09.2026, подобрение №2): полетата НЯМАше по никакъв начин
// търсене за адресна книга, по-малка от appcore.CLIENT_EMBED_LIMIT=300
// (типичен случай — реална фирма с примерно 50-250 клиента), защото
// early-return-ът по-долу отпадаше едва когато книгата НЕ се побира
// изцяло. Прагът тук решава друго: дали изобщо има смисъл от търсачка,
// не дали книгата е цяла вградена — под него чист <select> е достатъчен.
var LOCAL_CLIENT_SEARCH_MIN = 12;

function clientMatchesLocalQuery(c, qLower) {
  return [c.name, c.alias, c.city, c.country, c.eik, c.vat].some(function (v) {
    return v && String(v).toLowerCase().indexOf(qLower) !== -1;
  });
}

function attachClientSearch(select) {
  var form = select.closest ? select.closest("form") : null;
  if (!form || !form.dataset.clientsUrl) return;
  var total = parseInt(form.dataset.clientsTotal, 10);
  var embedded = (window.CLIENTS || []).slice();
  // Цялата адресна книга вече е във формата (обичайният случай) — тогава
  // търсенето е ЛОКАЛНО (филтрира embedded в JS, без заявка към сървъра),
  // освен ако книгата е твърде малка, за да си струва. Само когато
  // книгата НЕ се побира изцяло (над CLIENT_EMBED_LIMIT), търсенето пита
  // сървъра — клонът по-долу с fetchJsonSafe.
  var allEmbedded = !isFinite(total) || total <= embedded.length;
  if (allEmbedded && embedded.length <= LOCAL_CLIENT_SEARCH_MIN) return;

  var box = document.createElement("div");
  box.style.margin = "0 0 6px";
  var input = document.createElement("input");
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = t("client_search_placeholder",
    "Търсене на клиент (фирма, град, ЕИК)…");
  input.setAttribute("aria-label", input.placeholder);
  /* Одит (31.08.2026, находка №2, ВИСОКА): Enter в това поле НЕ бива да
     изпраща формата.

     Полето се вгражда ВЪТРЕ в <form id="main-doc-form"> (виж insertBefore
     по-долу), а формата има submit бутон — значи Enter задейства
     подразбиращото се HTML изпращане. Проверено в реален браузър (321
     клиента, /cmr/new с вече попълнен получател): пишеш част от името,
     списъкът се филтрира правилно, натискаш Enter, за да потвърдиш
     търсенето — и браузърът отива на /doc/1. Издадено е истинско ЧМР,
     изразходван е номер от годишната номерация, от полупопълнена форма, без
     изобщо да е избран клиент. Засяга всичките 6 документни форми и
     pallet_bulk_review.html.

     За оператора Enter в поле за търсене значи „покажи ми намереното“, не
     „издай документа“ — затова просто го спираме. Същото вече се прави при
     издърпването от палетна карта (initPullFromPallet). */
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") e.preventDefault();
  });
  var status = document.createElement("div");
  status.setAttribute("aria-live", "polite");
  status.style.cssText = "color:var(--fg-soft);font-size:12.5px;margin-top:4px";
  status.textContent = allEmbedded
    ? tf("client_search_local_hint",
        "Показани са всички {total} клиента — филтрирайте по въведеното.",
        { total: embedded.length })
    : tf("client_search_partial",
        "Показани са първите {shown} от {total} клиента — напишете няколко букви, за да намерите останалите.",
        { shown: embedded.length, total: total });
  box.appendChild(input);
  box.appendChild(status);
  select.parentNode.insertBefore(box, select);

  // Първата опция е „— изберете клиент —“ (рендира се от шаблона) и
  // остава на място при всяко пренареждане, за да може операторът винаги
  // да изчисти избора си.
  var placeholder = select.options.length ? select.options[0] : null;
  var timer = null;
  var seq = 0;

  function renderOptions(list) {
    var keep = select.value;
    select.innerHTML = "";
    if (placeholder) select.appendChild(placeholder);
    list.forEach(function (c) {
      var opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = clientOptionLabel(c);
      select.appendChild(opt);
    });
    // Ако вече избраният клиент е сред новите резултати, изборът се пази
    // (иначе смяната на текста в полето за търсене би „отбрала“ вече
    // попълнените адресни полета).
    select.value = keep;
    if (!select.value && placeholder) select.value = placeholder.value;
  }

  function resetStatus() {
    status.textContent = allEmbedded
      ? tf("client_search_local_hint",
          "Показани са всички {total} клиента — филтрирайте по въведеното.",
          { total: embedded.length })
      : tf("client_search_partial",
          "Показани са първите {shown} от {total} клиента — напишете няколко букви, за да намерите останалите.",
          { shown: embedded.length, total: total });
  }

  input.addEventListener("input", function () {
    var q = input.value.trim();
    if (timer) clearTimeout(timer);
    if (!q) {
      seq++;  // отменя всеки летящ отговор
      renderOptions(embedded);
      resetStatus();
      return;
    }
    // Книгата е ЦЯЛА вградена — филтрираме в JS, без заявка към сървъра
    // (по-бързо и работи офлайн/при бавна мрежа).
    if (allEmbedded) {
      seq++;
      var qLower = q.toLowerCase();
      var matches = embedded.filter(function (c) { return clientMatchesLocalQuery(c, qLower); });
      renderOptions(matches);
      status.textContent = matches.length
        ? tf("client_search_found", "Намерени: {count}", { count: matches.length })
        : t("client_search_none", "Няма намерени клиенти по това търсене.");
      return;
    }
    status.textContent = t("searching", "Търсене…");
    timer = setTimeout(function () {
      var mine = ++seq;
      fetchJsonSafe(form.dataset.clientsUrl + "?q=" + encodeURIComponent(q))
        .then(function (data) {
          // Закъснял отговор от предишно търсене — изхвърля се, за да не
          // презапише резултата от по-новото (класически race при бавна
          // мрежа, където отговорите се разминават по ред).
          if (mine !== seq) return;
          var list = (data && data.clients) || [];
          mergeClients(list);
          renderOptions(list);
          if (!list.length) {
            status.textContent = t("client_search_none",
              "Няма намерени клиенти по това търсене.");
          } else if (data.truncated) {
            status.textContent = tf("client_search_truncated",
              "Показани са първите {count} съвпадения — уточнете търсенето.",
              { count: list.length });
          } else {
            status.textContent = tf("client_search_found",
              "Намерени: {count}", { count: list.length });
          }
        })
        .catch(function (err) {
          if (mine !== seq) return;
          // Менюто НЕ се пипа — операторът продължава да работи с това,
          // което вече вижда.
          status.textContent = err && err.sessionExpired
            ? SESSION_EXPIRED_MSG
            : t("client_search_failed",
                "Търсенето не успя (бавна или прекъсната връзка) — опитайте пак "
                + "или изберете от показаните клиенти.");
        });
    }, CLIENT_SEARCH_DEBOUNCE_MS);
  });
}

// Автоматично попълване от адресната книга.
// Селект с class="client-select" и data-target="префикс" попълва полетата
// с имена: префикс_name, префикс_address, ... от window.CLIENTS.
function bindClientSelect(select) {
  attachClientSearch(select);
  select.addEventListener("change", function () {
    var id = parseInt(select.value, 10);
    var client = (window.CLIENTS || []).find(function (c) { return c.id === id; });
    var p = select.dataset.target;
    // Дребни (одит): при "-- избери --" (празна опция) select.value е "",
    // parseInt("", 10) дава NaN, никой клиент не съвпада (NaN !== NaN) —
    // кодът преди поправката правеше `if (!client) return;` ТУК, без да
    // изчисти полетата, оставяйки данните на ПРЕДИШНО избрания клиент
    // видимо попълнени, макар падащото меню да показва "не е избран".
    // Сега при празен избор всички полета се ИЗЧИСТВАТ изрично.
    var map = client ? {
      name: client.name,
      address: client.address,
      city: [client.postcode, client.city].filter(Boolean).join(" "),
      country: client.country,
      eik: client.eik,
      vat: client.vat,
      phone: client.phone,
      contact: client.contact,
      email: client.email
    } : {
      name: "", address: "", city: "", country: "", eik: "", vat: "",
      phone: "", contact: "", email: ""
    };
    Object.keys(map).forEach(function (k) {
      var el = document.querySelector('[name="' + p + '_' + k + '"]');
      if (el && map[k] !== undefined) {
        el.value = map[k] || "";
        if (el.value) markAutofilled(el);
      }
    });
    // По избор: селект с data-autofill-country="поле" попълва И друго,
    // отделно поле (различно от {target}_country) само с държавата на
    // избрания клиент — напр. декларацията за двойна употреба показва
    // само поле "Държава на износ" (destination_country), без пълен блок
    // с адресни полета за получателя.
    if (select.dataset.autofillCountry) {
      var target = document.querySelector('[name="' + select.dataset.autofillCountry + '"]');
      if (target) target.value = client ? (client.country || "") : "";
    }
  });
}

// Предварително попълва форма за издаване с данните на вече издаден
// документ (за редакция) — задава стойност на всеки елемент по неговия
// name атрибут от подадения обект. Редовете на динамичните таблици с
// артикули (items) се пълнят отделно, чрез initItemsTable(..., items) —
// затова "items"/"items_format" тук се пропускат нарочно.
// Одит (01.10.2026, R5): валутата на фактурите е винаги EURO (полето е
// readonly) — стара фактура с "USD" в данните не бива да я подменя.
var PREFILL_SKIP_KEYS = ["items", "items_format", "currency"];

function prefillForm(form, data) {
  if (!form || !data) return;
  Object.keys(data).forEach(function (key) {
    if (PREFILL_SKIP_KEYS.indexOf(key) !== -1) return;
    var val = data[key];
    if (val === null || val === undefined) return;
    var els = form.querySelectorAll('[name="' + key + '"]');
    Array.prototype.forEach.call(els, function (el) {
      if (el.type === "checkbox") {
        el.checked = !!val;
      } else if (el.type === "radio") {
        el.checked = (el.value === String(val));
      } else {
        el.value = val;
      }
    });
  });
}

// Динамична таблица с артикули: добавяне/махане на редове и сериализация
// към скрито поле items_json при изпращане на формата.
function initItemsTable(table, columns, initialItems, hiddenFieldName) {
  hiddenFieldName = hiddenFieldName || "items_json";
  var tbody = table.querySelector("tbody");
  // Дребни (одит, достъпност): полетата на динамичните редове се
  // създаваха без name/id/aria-label — екранен четец обявяваше всяко
  // просто като „текстово поле, празно“, без връзка към заглавието на
  // колоната. Четем видимите <th> текстове (същите, които вижда зрящ
  // потребител) и ги ползваме за aria-label на всеки генериран <input>.
  var headerCells = table.querySelectorAll("thead th");

  // Стойности по подразбиране за НОВ/празен ред — от data-row-defaults
  // (JSON) на самата таблица. Ползва се от фактурите: заявка „в фактурите
  // по подразбиране винаги да се поставя автоматично HS code 85389099“ —
  // и началният празен ред, и „+ Добави ред“ идват с попълнен HS code.
  // Ред, зареден от данни (палетна карта/Excel/редакция), не получава
  // подразбиране изобщо — само новите празни редове (виж addRow).
  var rowDefaults = {};
  if (table.dataset.rowDefaults) {
    try { rowDefaults = JSON.parse(table.dataset.rowDefaults) || {}; } catch (e) { rowDefaults = {}; }
  }
  // Заявка (10.12.2026): колони с избор от списък (ставката на ДДС във
  // фактурата с ДДС) — data-select-columns='{"vat": [["20", "20 %"], …]}'.
  // Без атрибута всички клетки си остават текстови полета, както досега.
  var selectColumns = {};
  if (table.dataset.selectColumns) {
    try { selectColumns = JSON.parse(table.dataset.selectColumns) || {}; } catch (e) { selectColumns = {}; }
  }

  // Редовете от първоначалното зареждане (редакция на документ) се
  // появяват без анимация — плавното появяване (.row-new в style.css) е
  // само за редове, добавени СЛЕД това („+ Добави ред“, палетна карта,
  // Excel), където операторът трябва да види какво точно се е добавило.
  var initialFillDone = false;

  function addRow(item) {
    /* Одит (26.09.2026, находка №3): подразбиращите се стойности (HS code
       85389099 във фактурите) се слагат САМО на НОВ празен ред — „+ Добави
       ред“, Tab от последната клетка, началният ред на нов документ (все
       извиквания addRow() без аргумент). Ред, дошъл от данни (редакция,
       връщане от предварителен преглед, палетна карта, Excel), пази
       стойностите си точно, включително съзнателно ИЗТРИТ HS code — досега
       празното поле се попълваше обратно при „Назад към формата“ и при
       /doc/N/edit и тихо влизаше в записа. */
    var isNewRow = !item;
    item = item || {};
    var tr = document.createElement("tr");
    if (initialFillDone) tr.className = "row-new";
    var idxTd = document.createElement("td");
    idxTd.className = "row-idx";
    tr.appendChild(idxTd);
    columns.forEach(function (col, i) {
      var td = document.createElement("td");
      var options = selectColumns[col];
      var input = document.createElement(options ? "select" : "input");
      if (options) {
        options.forEach(function (opt) {
          var o = document.createElement("option");
          o.value = opt[0];
          o.textContent = opt[1];
          input.appendChild(o);
        });
      } else {
        input.type = "text";
      }
      input.dataset.field = col;
      // +1 — thead има водеща <th>№</th> преди колоните с данни.
      var headerCell = headerCells[i + 1];
      input.setAttribute("aria-label", (headerCell && headerCell.textContent.trim()) || col);
      // Дребни (одит): `item[col] || rowDefaults[col] || ""` изяжда
      // числовата 0 — ако item[col] е ЧИСЛОТО 0 (не низ "0"), `0 || x`
      // дава x, защото 0 е falsy в JS: истинска въведена стойност "0"
      // (напр. количество/код) би се заменила мълчаливо с подразбиращата
      // се стойност. Проверяваме изрично за undefined/null/"", не за
      // falsy — 0 е валидна стойност, не липсваща.
      input.value = (item[col] !== undefined && item[col] !== null && item[col] !== "")
        ? item[col] : (isNewRow ? (rowDefaults[col] || "") : "");
      // Избор от списък не може да е празен/непознат — подразбиращата се стойност.
      if (options && input.selectedIndex < 0) input.value = rowDefaults[col] || options[0][0];
      // Одит (09.09.2026, подобрение №1): Tab от последната клетка на
      // ПОСЛЕДНИЯ ред добавя нов ред и премества фокуса в първата му
      // клетка — Excel-подобно поведение. Преди това единственият начин
      // да се добави ред беше клик върху „+ Добави ред“ — измерено
      // ~740ms само за навигация с мишката при всеки нов ред, в най-
      // често използваната част от 6 от 9-те типа документи (всички с
      // редове стока). Само на последната клетка на последния ред — на
      // друго място в таблицата Tab следва обичайния си ред (следваща
      // клетка/бутон „✕“), нищо друго не се променя.
      if (i === columns.length - 1) {
        input.addEventListener("keydown", function (e) {
          if (e.key !== "Tab" || e.shiftKey) return;
          if (tr !== tbody.lastElementChild) return;
          e.preventDefault();
          addRow();
          var newRow = tbody.lastElementChild;
          var firstInput = newRow && newRow.querySelector("input[data-field]");
          if (firstInput) firstInput.focus();
        });
      }
      td.appendChild(input);
      tr.appendChild(td);
    });
    var delTd = document.createElement("td");
    var delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.textContent = "✕";
    delBtn.className = "btn-danger btn-small";
    delBtn.title = t("remove_row", "Премахни реда");
    delBtn.addEventListener("click", function () {
      tr.remove();
      renumber();
    });
    delTd.appendChild(delBtn);
    tr.appendChild(delTd);
    tbody.appendChild(tr);
    renumber();
    // Одит (29.08.2026, находка №6): известяваме, че е добавен ред.
    //
    // initPackingTotals вече слушаше точно за това събитие, но то НИКЪДЕ не
    // се излъчваше — мъртъв слушател. Затова след „Издърпай от палетна
    // карта“ (addRow се вика програмно, без input/change от потребител)
    // подсказките „Сбор от редовете“ под обобщаващите полета на опаковъчния
    // лист оставаха СТАРИ, докато операторът не пипне някоя клетка — тоест
    // точно проверката срещу разминаване мълчеше в момента, в който е
    // най-нужна. Излъчването на самото място на добавяне покрива всички
    // програмни пътища наведнъж (издърпване от палет, Excel импорт, бъдещи).
    if (initialFillDone && typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent("items-row-added"));
    }
  }

  function renumber() {
    Array.prototype.forEach.call(tbody.querySelectorAll(".row-idx"), function (td, i) {
      td.textContent = i + 1;
    });
  }

  function collect() {
    var items = [];
    Array.prototype.forEach.call(tbody.querySelectorAll("tr"), function (tr) {
      var item = {};
      var empty = true;
      Array.prototype.forEach.call(tr.querySelectorAll("input[data-field], select[data-field]"), function (inp) {
        var field = inp.dataset.field;
        var value = inp.value.trim();
        item[field] = value;
        /* Одит (31.08.2026, находка №3, ВИСОКА): стойност, която още е
           равна на предварително попълнената по подразбиране, НЕ прави реда
           непразен.

           Трите фактурни таблици носят data-row-defaults
           '{"hs_code": "85389099"}', а addRow попълва тези стойности при
           създаването на реда. Затова „празен“ ред никога не беше празен:
           проверката гледаше само дали ВСИЧКИ полета са празни, а hs_code
           винаги имаше стойност. Проверено в реален браузър — нова фактура
           за Норвегия без нито един попълнен ред сериализираше
           [{"hs_code":"85389099","description":"", … }], редът се записваше
           и се отпечатваше като номерирана позиция „2 | 85389099 | | | |“
           на търговска фактура към чуждестранен клиент и митница.

           Ако операторът СЪЗНАТЕЛНО е въвел нещо другаде в реда, редът си
           остава непразен и подразбиращата се стойност пътува с него —
           затова сравняваме поле по поле, а не целия ред наведнъж. */
        if (value && value !== (rowDefaults[field] || "")) empty = false;
      });
      if (!empty) items.push(item);
    });
    return items;
  }

  (initialItems || []).forEach(addRow);
  if (!initialItems || !initialItems.length) addRow();
  initialFillDone = true;

  var addBtn = document.querySelector('[data-add-row="' + table.id + '"]');
  if (addBtn) addBtn.addEventListener("click", function () { addRow(); });

  var form = table.closest("form");
  if (form) {
    form.addEventListener("submit", function () {
      // Чете АКТУАЛНОТО име на скритото поле от table.dataset.hiddenField
      // (не константата, прихваната при извикването на initItemsTable) —
      // при палетната карта то може да се преномерира по-късно (напр.
      // "items_json" → "items_json_2"), след като потребителят добави
      // ощ карта чрез "+ Добави следваща палетна карта" (виж
      // initPalletMultiCard) — самото изпращане на формата става МНОГО
      // по-късно, след като преномерирането вече е приключило.
      //
      // Бъг (поправен): резервната стойност беше твърдо закодираното
      // "items_json" — вярно САМО за initPalletMultiCard композитора,
      // който винаги го записва в table.dataset.hiddenField. Таблиците в
      // pallet_bulk_review.html/pallet_bulk_preview.html обаче се
      // инициализират директно с други имена ("items_json_1",
      // "items_json_2", ...) и НИКОГА не задават table.dataset.hiddenField
      // — резервната стойност трябваше да сочи към РЕАЛНОТО поле с това
      // име, но сочеше към несъществуващо "items_json", form.querySelector
      // не намираше нищо и заредените/въведените редове изобщо не се
      // изпращаха към сървъра. Резултат: „Предварителен преглед“ (и
      // самото издаване) на импортирани от Excel палетни карти показваше
      // „Няма палетни карти за преглед“ — данните изглеждаха изтрити,
      // макар да си стояха видими в таблицата на екрана. Резервната
      // стойност сега е ПАРАМЕТЪРЪТ, подаден при самото извикване на
      // initItemsTable (винаги коректен за всички страници), не низов
      // литерал.
      var currentHiddenName = table.dataset.hiddenField || hiddenFieldName;
      var hidden = form.querySelector('input[name="' + currentHiddenName + '"]');
      if (hidden) hidden.value = JSON.stringify(collect());
    });
  }
  return { collect: collect, addRow: addRow };
}

// ---------------------------------------------------------------- палетна
// карта: „Общ брой“ (жива сума на количеството от таблицата на картата,
// заменя старото ръчно въвеждано „Нето, кг“ — виж appcore.pallet_total_qty
// за СЪЩАТА сметка на сървъра, ползвана при печат/Excel износ).
function sumQtyForDisplay(items) {
  // Одит (находки К6/С1): parseDecimal (дефинирана по-долу — вдигната тук
  // чрез hoisting на function-декларации в JS) е СЪЩИЯТ стриктен разбор,
  // ползван и за фактурите, и на сървъра (appcore.pallet_total_qty) —
  // отхвърля „боклук“ след числото, nan/inf и отрицателни стойности,
  // вместо parseFloat да ги приема мълчаливо/различно от сървъра.
  //
  // Одит (19.08.2026, находка №9): сумирането минава през мащабиран BigInt
  // (scaleDecimalToBigInt/formatScaledSum), не през parseFloat +
  // Math.round. Старият път закръгляше половинката НАГОРЕ (0.0625 →
  // 0.063), докато сървърът форматираше float и я закръгляше към ЧЕТНО
  // (0.062) — операторът виждаше едно число, а издадената карта и Excel
  // износът твърдяха друго. Сега двете страни ползват идентична
  // ROUND_HALF_UP аритметика върху СУРОВИЯ текст, без междинен float.
  //
  // Одит (29.08.2026, находка №5): колонната сума минава през sumRawDecimals
  // — сумиране с пълна точност и ЕДНО закръгляне накрая, точно както
  // appcore.pallet_total_qty. Досега всяка стойност се закръгляше поотделно
  // на 3 знака преди сумата, затова два реда по „1.2345“ показваха 2.470 на
  // екрана срещу 2.469 на издадената карта.
  var text = sumRawDecimals((items || []).map(function (it) {
    return it && it.qty;
  }), 3, true);
  return text || "—";
}

/** Одит (19.08.2026, находка №8): жива подсказка „сборът на редовете е X“
 *  под всяко от четирите обобщаващи полета на опаковъчния лист.
 *
 *  Тези полета се въвеждат НА РЪКА и се печатат буквално в реда ОБЩО/TOTAL
 *  на бланката, която придружава ЧМР при митническо оформяне — за разлика
 *  от палетната карта („Общ брой“ се преизчислява винаги) и от фактурите
 *  (живи суми). Съзнателно НЕ попълваме полето автоматично: общото
 *  легитимно може да включва тара на палета/опаковка. Показваме сбора и
 *  оцветяваме подсказката при разминаване; сървърът предупреждава още
 *  веднъж при самото издаване. */
function initPackingTotals(form, tableApi) {
  var wrap = form.querySelector("[data-packing-totals]");
  if (!wrap || !tableApi) return;
  var hints = Array.prototype.slice.call(wrap.querySelectorAll("[data-packing-sum]"));
  if (!hints.length) return;

  function update() {
    var items = tableApi.collect();
    hints.forEach(function (hint) {
      var field = hint.dataset.packingSum;
      // Одит (29.08.2026, находка №5): същият ред на операциите като
      // appcore.packing_sum — пълна точност, едно закръгляне накрая. Иначе
      // подсказката „Сбор от редовете“ можеше да се разминава с проверката,
      // която сървърът прави при издаване (packing_total_mismatches), и да
      // предупреждава за разминаване, каквото реално няма (или обратното).
      var sum = sumRawDecimals(items.map(function (it) {
        return it && it[field];
      }), 3, true);
      var input = hint.parentNode.querySelector("input");
      var typed = input ? String(input.value || "").trim() : "";
      if (!sum) {
        hint.textContent = ""; hint.classList.remove("field-hint--warn", "field-hint--clickable");
        hint.removeAttribute("data-sum-value"); hint.removeAttribute("tabindex");
        hint.removeAttribute("role"); hint.title = "";
        return;
      }
      var shown = withDecimalSep(sum, decimalSepOf(items.map(function (it) {
        return it && it[field];
      }), formDecimalSep(form)));  // Одит (21.10.2026, APPFIX-9)
      hint.textContent = tf("rows_sum", "Сбор от редовете: {sum}", { sum: shown });
      var typedScaled = scaleDecimalToBigInt(typed, 3);
      var typedText = typedScaled === null ? "" : formatScaledSum([typedScaled], 3, true);
      hint.classList.toggle("field-hint--warn", typed !== "" && typedText !== sum);
      /* Одит (09.09.2026, подобрение №6): подсказката беше само текст —
         сборът вече се вижда на екрана, но операторът пак трябваше да го
         препише ръчно в полето (обичайният случай — общото тегло без
         тара). Общото поле СЪЗНАТЕЛНО не се попълва автоматично (може
         легитимно да включва тара — виж сървърната проверка
         packing_total_mismatches), но кликът върху ВЕЧЕ ВИДИМИЯ сбор е
         пряк път за честия случай, не ново поведение по подразбиране. */
      hint.dataset.sumValue = shown;
      if (!hint.classList.contains("field-hint--clickable")) {
        hint.classList.add("field-hint--clickable");
        hint.setAttribute("tabindex", "0");
        hint.setAttribute("role", "button");
      }
      hint.title = t("rows_sum_fill_hint", "Кликнете, за да попълните полето с тази стойност.");
    });
  }

  function fillFromHint(hint) {
    var sum = hint.dataset.sumValue;
    var input = hint.parentNode.querySelector("input");
    if (!sum || !input) return;
    input.value = sum;
    markAutofilled(input);
    // programно зададено — известяваме слушателите (bindInvoiceTotals-
    // подобни модели вече слушат за 'input', виж находка №16 от 01.09).
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }
  wrap.addEventListener("click", function (e) {
    var hint = e.target.closest ? e.target.closest("[data-packing-sum].field-hint--clickable") : null;
    if (hint) fillFromHint(hint);
  });
  wrap.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" && e.key !== " ") return;
    var hint = e.target.closest ? e.target.closest("[data-packing-sum].field-hint--clickable") : null;
    if (!hint) return;
    e.preventDefault();
    fillFromHint(hint);
  });

  var table = form.querySelector("table.items");
  if (table) {
    table.addEventListener("input", update);
    table.addEventListener("change", update);
    /* Одит (31.08.2026, находка №16): ИЗТРИВАНЕТО на ред с ✕ не излъчва
       нито input, нито change, нито „items-row-added“ — подсказките
       „Сбор от редовете“ оставаха на старите суми и не предупреждаваха за
       разминаване, а сървърът после противоречеше при издаване.
       setTimeout(…, 0) — точно както bindPalletQtyTotal и bindInvoiceTotals
       — за да се прочете таблицата СЛЕД като редът вече е премахнат. */
    table.addEventListener("click", function () { setTimeout(update, 0); });
  }
  wrap.addEventListener("input", update);
  document.addEventListener("items-row-added", update);
  update();
  /* Одит (01.09.2026, находка №13): връщаме `update`, за да може извикващият
     да преизчисли ИЗРИЧНО след програмно попълване на полетата — виж
     initDocumentForm след prefillForm. */
  return update;
}

/* Одит (13.10.2026, FORMS-UX): десетичният знак на сумите следва редовете —
   редове „300,5“ даваха сбор „1602.5“. Запетая, ако повечето непразни
   десетични стойности в колоната са със запетая; иначе точка (както досега).
   Сървърът приема и двата знака (appcore._DECIMAL_RE). */
function decimalSepOf(values, fallback) {
  var commas = 0, dots = 0;
  (values || []).forEach(function (v) {
    /* Одит (21.10.2026, APPFIX-9): и групирани хиляди („1 250,75“). */
    var text = String(v == null ? "" : v).trim().replace(/\s+/g, "");
    if (/^-?\d+,\d+$/.test(text)) commas++;
    else if (/^-?\d+\.\d+$/.test(text)) dots++;
  });
  if (commas !== dots) return commas > dots ? "," : ".";
  /* Без десетични стойности — знакът на формата (formDecimalSep), иначе точка. */
  return fallback === "," ? "," : ".";
}

/* Одит (21.10.2026, APPFIX-9): десетичният знак, който ФОРМАТА вече ползва
   (числата на опаковъчния лист + `extra`, напр. тарата) — така обем от Д×Ш×В,
   нето от бруто и сборовете следват запетаята навсякъде. */
var PACKING_NUMBER_SELECTOR = ['volume', 'net', 'gross', 'length', 'width', 'height'].map(function (f) {
  return 'table#packing-items input[data-field="' + f + '"]';
}).concat(['[name="total_volume"]', '[name="total_net"]', '[name="total_gross"]']).join(",");

function formDecimalSep(form, extra) {
  var values = Array.prototype.map.call(form.querySelectorAll(PACKING_NUMBER_SELECTOR),
                                        function (el) { return el.value; });
  return decimalSepOf(values.concat(extra || []));
}

function withDecimalSep(text, sep) {
  return sep === "," ? String(text).replace(".", ",") : String(text);
}

/* Обем в м³ (3 знака, ROUND_HALF_UP) от размери в мм — точна BigInt
   аритметика като останалите суми; "" при невалиден/липсващ размер. */
function volumeM3FromMm(l, w, h) {
  var a = scaleDecimalToBigInt(l, 3), b = scaleDecimalToBigInt(w, 3), c = scaleDecimalToBigInt(h, 3);
  if (a === null || b === null || c === null) return "";
  // мм³ ×10^9 (три мащаба по 10^3); м³ = мм³ / 10^9 → до 3 знака: / 10^15.
  var divisor = 10n ** 15n;
  var scaled = (a * b * c + divisor / 2n) / divisor;
  return formatScaledSum([scaled], 3, true);
}

/** Одит (01.10.2026, P4): умни подразбирания в опаковъчния лист —
 *  „Обем“ на реда от Д×Ш×В и „Общо колети“ = брой непразни редове.
 *  Пишат САМО в празно поле (или в стойност, която самите те са сложили);
 *  ръчно въведеното никога не се презаписва. */
function initPackingSmartDefaults(form, tableApi) {
  var table = form.querySelector("table#packing-items");
  var totalPackages = form.querySelector('[name="total_packages"]');
  if (!table || !tableApi) return;

  function setAuto(input, value) {
    var current = input.value.trim();
    if (current && current !== input.dataset.autofilledValue) return false;
    if (current === value) return false;
    input.value = value;
    if (value) { input.dataset.autofilledValue = value; markAutofilled(input); }
    else delete input.dataset.autofilledValue;
    return true;
  }

  function fillVolume(tr) {
    var get = function (f) {
      var el = tr.querySelector('input[data-field="' + f + '"]');
      return el ? el.value : "";
    };
    var vol = tr.querySelector('input[data-field="volume"]');
    if (!vol) return;
    var calc = withDecimalSep(volumeM3FromMm(get("length"), get("width"), get("height")),
                              formDecimalSep(form, [table.dataset.palletTare]));
    if (setAuto(vol, calc)) {
      vol.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }

  function fillPackages() {
    if (!totalPackages) return;
    var n = tableApi.collect().length;
    setAuto(totalPackages, n ? String(n) : "");
  }

  /* Заявка (13.10.2026): „нетно тегло да е −20 кг от бруто на палета“ —
     при въведено бруто празното (или още автоматичното) нето става
     бруто − тара (Настройки → Опаковъчен лист). Ръчно нето не се пипа. */
  var tare = scaleDecimalToBigInt(table.dataset.palletTare || "", 3);
  function fillNet(tr) {
    var gross = tr.querySelector('input[data-field="gross"]');
    var net = tr.querySelector('input[data-field="net"]');
    if (!gross || !net || tare === null) return;
    var g = scaleDecimalToBigInt(gross.value, 3);
    var value = "";
    if (g !== null && g > tare) {
      value = withDecimalSep(formatScaledSum([g - tare], 3, true),
                             decimalSepOf([gross.value], formDecimalSep(form, [table.dataset.palletTare])));
    }
    if (setAuto(net, value)) {
      net.title = t("net_from_tare", "Нето = бруто − тара на палета (Настройки) — проверете.");
      net.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }

  table.addEventListener("input", function (e) {
    var f = e.target && e.target.dataset ? e.target.dataset.field : "";
    if (f === "length" || f === "width" || f === "height") fillVolume(e.target.closest("tr"));
    if (f === "gross") fillNet(e.target.closest("tr"));
    /* Одит (21.10.2026, APPFIX-9): запетая, въведена по-късно (напр. в брутото),
       обръща и вече автоматично изчислените обеми на редовете. */
    if (f === "gross" || f === "net" || f === "volume") {
      Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), fillVolume);
    }
    fillPackages();
  });
  table.addEventListener("click", function () { setTimeout(fillPackages, 0); });
  document.addEventListener("items-row-added", function () {
    Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), fillVolume);
    fillPackages();
  });
  // Възстановените стойности (редакция/преглед) се приемат за ръчни.
  if (!form.dataset.edit) fillPackages();
  /* Одит (13.10.2026, FORMS-UX): при редакция/възстановяване стойност, която
     СЪВПАДА с изчислената (обем от Д×Ш×В, брой редове), се приема за
     автоматична — иначе при промяна на редовете не следваше и сървърът
     после предупреждаваше за разминаване. Различната остава ръчна.
     Вика се след prefillForm (initDocumentForm). */
  return function adopt() {
    Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (tr) {
      var get = function (f) {
        var el = tr.querySelector('input[data-field="' + f + '"]');
        return el ? el.value : "";
      };
      var vol = tr.querySelector('input[data-field="volume"]');
      var calc = vol ? volumeM3FromMm(get("length"), get("width"), get("height")) : "";
      if (calc && sameDecimal(vol.value, calc)) vol.dataset.autofilledValue = vol.value.trim();
    });
    if (totalPackages && totalPackages.value.trim() &&
        totalPackages.value.trim() === String(tableApi.collect().length)) {
      totalPackages.dataset.autofilledValue = totalPackages.value.trim();
    }
  };
}

/* Две десетични стойности са едно и също число (до 3 знака). */
function sameDecimal(a, b) {
  var x = scaleDecimalToBigInt(a, 3), y = scaleDecimalToBigInt(b, 3);
  return x !== null && y !== null && x === y;
}

/** Одит (04.10.2026, Б8/F9): „Общо обем/нето/бруто“ се попълват сами от
 *  сбора на редовете — но САМО когато полето е празно (или още държи
 *  стойността, която самите ние сме сложили) и ВСЕКИ непразен ред има
 *  разчетена стойност в съответната колона (частичен сбор би бил грешно
 *  число). Стойността се вижда като предложение — значка „авто“ до етикета;
 *  ръчно въведеното никога не се презаписва, а изтриването му спира
 *  автоматиката до следващата промяна в редовете. Тарата и всичко друго,
 *  което операторът знае по-добре, си остава негово решение. */
function showBadge(badge, on) { badge.style.display = on ? "" : "none"; }

var PACKING_AUTO_TOTALS = [["volume", "total_volume"], ["net", "total_net"], ["gross", "total_gross"]];

function initPackingAutoTotals(form, tableApi, afterUpdate) {
  var table = form.querySelector("table#packing-items");
  if (!table || !tableApi) return;
  var fields = [];
  PACKING_AUTO_TOTALS.forEach(function (pair) {
    var input = form.querySelector('[name="' + pair[1] + '"]');
    if (!input) return;
    var badge = document.createElement("span");
    badge.className = "badge packing-auto-badge";
    // .badge има display:inline-block, който надделява над [hidden] —
    // затова видимостта се управлява през style.display (showBadge).
    badge.style.display = "none";
    badge.style.marginLeft = "6px";
    badge.textContent = t("auto_badge", "авто");
    badge.title = t("auto_total_hint",
      "Попълнено автоматично от сбора на редовете — можете да го промените.");
    var label = form.querySelector('label[for="' + input.id + '"]');
    if (label) label.appendChild(badge);
    /* Одит (13.10.2026, FORMS-UX): ред без стойност (напр. без размери →
       без обем) спира автоматичния сбор — досега полето просто опустяваше
       без обяснение. Кратка бележка под полето казва кои редове липсват. */
    var note = document.createElement("small");
    note.className = "field-hint field-hint--warn packing-auto-note";
    note.style.display = "none";
    input.parentNode.appendChild(note);
    input.addEventListener("input", function () {
      if (input.value.trim() !== (input.dataset.autoTotal || "")) {
        delete input.dataset.autoTotal;
        showBadge(badge, false);
      }
    });
    fields.push({ column: pair[0], input: input, badge: badge, note: note });
  });
  if (!fields.length) return;

  function setNote(f, rows) {
    if (!rows.length) { f.note.style.display = "none"; f.note.textContent = ""; return; }
    var list = rows.length > 8 ? rows.slice(0, 8).join(", ") + " …" : rows.join(", ");
    f.note.textContent = f.column === "volume"
      ? tf("auto_total_missing_volume",
           "Не е изчислено автоматично: ред(ове) № {rows} нямат обем — въведете размерите (Д×Ш×В) или обема.",
           { rows: list })
      : tf("auto_total_missing_values",
           "Не е изчислено автоматично: ред(ове) № {rows} нямат стойност в тази колона.",
           { rows: list });
    f.note.style.display = "";
  }

  function update() {
    var items = tableApi.collect();
    var changed = false;
    fields.forEach(function (f) {
      var current = f.input.value.trim();
      var ours = f.input.dataset.autoTotal !== undefined && current === f.input.dataset.autoTotal;
      if (current && !ours) { setNote(f, []); return; }   // ръчно въведено — не пипаме
      var values = items.map(function (it) { return (it && it[f.column]) || ""; });
      var missing = [];
      values.forEach(function (v, i) {
        var scaled = scaleDecimalToBigInt(v, 3);
        if (scaled === null || scaled < 0n) missing.push(i + 1);
      });
      var complete = values.length > 0 && !missing.length;
      // Бележка само при ЧАСТИЧНО попълнена колона (иначе — шум за всяко поле).
      setNote(f, missing.length < values.length ? missing : []);
      var sum = complete ? withDecimalSep(sumRawDecimals(values, 3, true),
                                          decimalSepOf(values, formDecimalSep(form, [table.dataset.palletTare]))) : "";
      if (sum === current && (sum === "" || ours)) { showBadge(f.badge, !!sum); return; }
      f.input.value = sum;
      if (sum) {
        f.input.dataset.autoTotal = sum;
        markAutofilled(f.input);
      } else {
        delete f.input.dataset.autoTotal;
      }
      showBadge(f.badge, !!sum);
      changed = true;
    });
    if (changed && afterUpdate) afterUpdate();
  }

  table.addEventListener("input", update);
  table.addEventListener("change", update);
  table.addEventListener("click", function () { setTimeout(update, 0); });
  document.addEventListener("items-row-added", function () { setTimeout(update, 0); });
  // При редакция/възстановяване стойностите се приемат за ръчни.
  if (!form.dataset.edit) update();
  /* Одит (13.10.2026, FORMS-UX): …освен когато СЪВПАДАТ със сбора на
     редовете — тогава са „авто“ и следват редовете като при нов лист
     (вика се след prefillForm в initDocumentForm). Празно поле също
     следва редовете при първата им промяна. */
  return function adopt() {
    var items = tableApi.collect();
    fields.forEach(function (f) {
      var current = f.input.value.trim();
      if (!current) return;
      var values = items.map(function (it) { return (it && it[f.column]) || ""; });
      if (values.length && sameDecimal(current, sumRawDecimals(values, 3, true))) {
        f.input.dataset.autoTotal = current;
        showBadge(f.badge, true);
      }
    });
  };
}

function bindPalletQtyTotal(block, tableApi) {
  var out = block.querySelector(".pallet-total-qty");
  var table = block.querySelector("table.items");
  if (!out || !table || !tableApi) return;
  function update() { out.textContent = sumQtyForDisplay(tableApi.collect()); }
  table.addEventListener("input", update);
  table.addEventListener("click", function () { setTimeout(update, 0); });
  update();
}

// „Тип палет“ → „Друг“: истински модален прозорец за ръчно въвеждане на
// размери (Дължина × Ширина), вместо свободен текст в самата форма —
// потвърденото от модала се добавя като нова опция в списъка и се избира
// автоматично; при отказ селектът се връща на предишната си стойност.
function openPalletTypeModal(callback, returnFocusTo) {
  var modal = document.getElementById("pallet-type-modal");
  if (!modal) { callback(null); return; }
  var lengthInput = document.getElementById("pallet-type-modal-length");
  var widthInput = document.getElementById("pallet-type-modal-width");
  var confirmBtn = document.getElementById("pallet-type-modal-confirm");
  var cancelBtn = document.getElementById("pallet-type-modal-cancel");
  var closeBtn = document.getElementById("pallet-type-modal-close");
  lengthInput.value = "";
  widthInput.value = "";
  modal.style.display = "flex";
  // Одит (19.08.2026, находка №33): началният фокус е в полето „Дължина“
  // (тук единственото смислено начало — модалът съществува само за да се
  // въведат две числа), Tab се затваря в кръг в модала, фонът става inert,
  // а при затваряне фокусът се връща на падащото меню „Тип палет“, от
  // което модалът е отворен — иначе следващият Tab тръгва от началото на
  // страницата и операторът се озовава в съвсем друга форма.
  var deactivate = activateModal(modal, lengthInput, returnFocusTo);

  function finish(result) {
    modal.style.display = "none";
    confirmBtn.removeEventListener("click", onConfirm);
    cancelBtn.removeEventListener("click", onCancel);
    closeBtn.removeEventListener("click", onCancel);
    modal.removeEventListener("keydown", onKeydown);
    if (deactivate) { deactivate(); deactivate = null; }
    callback(result);
  }
  function onConfirm() {
    var l = lengthInput.value.trim();
    var w = widthInput.value.trim();
    if (!l || !w) { (l ? widthInput : lengthInput).focus(); return; }
    finish(l + "×" + w);
  }
  function onCancel() { finish(null); }
  // Одит (16.08.2026, находка №8, висока — довършва поправката за
  // изнасяне на модала извън <form>, виж pallet_bulk_review.html): дори
  // извън формата, Enter в текстово поле по подразбиране не прави нищо
  // без изричен обработчик — потребителите естествено натискат Enter след
  // попълване, очаквайки „Прилагане“ (както confirm/camera модалите).
  // Escape затваря (=Отказ), огледално на другите модали в приложението.
  function onKeydown(e) {
    if (e.key === "Enter") { e.preventDefault(); onConfirm(); }
    else if (e.key === "Escape") { e.preventDefault(); onCancel(); }
  }
  confirmBtn.addEventListener("click", onConfirm);
  cancelBtn.addEventListener("click", onCancel);
  closeBtn.addEventListener("click", onCancel);
  modal.addEventListener("keydown", onKeydown);
}

// Общ помощник за <select> с фиксиран списък опции, който все пак трябва
// да покаже КОРЕКТНО стойност, записана преди списъкът да е съществувал
// (стар/друг формат) — вместо select.value=... тихо да не избере нищо,
// добавя липсващата стойност като допълнителна опция и чак тогава я
// избира. Ползва се и за "Тип палет" (модал "Друг"), и за "Вид транспорт"
// на фактурите за Бразилия (заявка за падащо меню — стари фактури,
// издадени преди то да съществува, може да пазят свободен текст, различен
// от двата стандартни варианта).
function injectAndSelectOption(select, value) {
  if (!select || !value) return;
  var exists = Array.prototype.some.call(select.options, function (o) { return o.value === value; });
  if (!exists) {
    var other = select.querySelector('option[value="__other__"]');
    var opt = document.createElement("option");
    opt.value = value;
    opt.textContent = value;
    if (other) select.insertBefore(opt, other); else select.appendChild(opt);
  }
  select.value = value;
  // Одит (29.08.2026, находка №2): програмното задаване осведомява менюто за
  // размери коя е текущата „добра“ стойност — иначе „Отказ“ в диалога за
  // „Друг…“ би върнал застояла (подразбираща се) стойност. За останалите
  // селекти извикването е безобидно (само записва data-prev-value).
  rememberPalletTypeValue(select);
}

/* Одит (29.08.2026, находка №2, средна): „последната добра стойност“ на
   менюто за размери (тази, към която се връщаме при „Отказ“) живее в САМИЯ
   елемент (data-prev-value), а не в затворена променлива.

   Защо: на формата за РЕДАКЦИЯ initPalletTypeSelect се връзва, докато менюто
   още показва подразбиращата се първа опция (120×80) — истинската запазена
   стойност се налага ПРОГРАМНО чак след това, и то по ДВА пътя
   (injectAndSelectOption и prefillForm в initDocumentForm), и двата с директно
   `.value = …`, БЕЗ `change` събитие. Затова затвореният prevValue оставаше
   „120×80“, а „Друг / Other… → Отказ“ подменяше размера на палета с
   подразбиращия се — тихо. Ако операторът не забележеше и натиснеше „Запази
   промените“, размерите в официалния документ се променяха. (Формата за НОВ
   документ и bulk прегледът не бяха засегнати: там стойността идва през
   change, съответно сървърно със `selected`.)

   Понеже стойността стои на елемента, всеки програмен път може да я поднови
   (виж rememberPalletTypeValue по-долу и извикванията ѝ) — включително бъдещ,
   който още не съществува. */
function rememberPalletTypeValue(select) {
  if (select && select.value && select.value !== "__other__") {
    select.dataset.prevValue = select.value;
  }
}

function initPalletTypeSelect(select) {
  if (!select || select.dataset.otherBound) return;
  select.dataset.otherBound = "1";
  rememberPalletTypeValue(select);
  /* Втора защита към подновяването при програмно задаване: снимаме и в
     момента на ДОКОСВАНЕ — човек няма как да смени <select> без да го
     фокусира/натисне, така че това покрива и мишка, и клавиатура. */
  function snapshotPrevValue() { rememberPalletTypeValue(select); }
  select.addEventListener("mousedown", snapshotPrevValue);
  select.addEventListener("keydown", snapshotPrevValue);
  select.addEventListener("focus", snapshotPrevValue);
  select.addEventListener("change", function () {
    if (select.value === "__other__") {
      openPalletTypeModal(function (dims) {
        if (dims) { injectAndSelectOption(select, dims); }
        else { select.value = select.dataset.prevValue || select.options[0].value; }
      // Одит (19.08.2026, находка №33): фокусът се връща изрично на СЪЩОТО
      // падащо меню — то е „бутонът“, отворил модала, и от него операторът
      // продължава нататък по формата.
      }, select);
    } else {
      rememberPalletTypeValue(select);
    }
  });
}

// Одит (01.10.2026, P4): справочникът материали и в палетната карта —
// Референция → Описание, както кодът на материал във фактурите.
function bindPalletMaterialLookup(table) {
  if (!table || !table.dataset.lookupUrl || table.dataset.lookupBound) return;
  table.dataset.lookupBound = "1";
  bindInvoiceMaterialLookup(table);
  attachMaterialCodeSearch(table);
}

// „+ Добави следваща палетна карта“ — композиране на НЯКОЛКО палетни
// карти в ЕДНА сесия, преди общо издаване. По подразбиране (само 1 карта)
// формата се държи ТОЧНО както досега — праща се направо към
// pallet_new/pallet_preview, с непроменени (несуфиксирани) имена на
// полетата. Едва при добавяне на втора карта полетата се преномерират
// (напр. name="pallet_type" → "pallet_type_1"/"pallet_type_2"...) и
// формата минава през pallet_bulk_issue/pallet_bulk_preview — точно
// същата машина, която вече издава палетни карти от импортирана справка
// за поръчки (виж _collect_bulk_pallet_drafts в routes_pallet_extra.py).
// При връщане обратно до 1 карта всичко се връща в изходно състояние —
// нарочно, за да не се променя поведението на обичайния единичен случай.
/* Одит (13.10.2026, S7): етикетите на клонирана карта (<template> няма id-та,
   за да не се дублират) — всяко поле на картата получава уникален id и
   етикетът с data-for-field се връзва към него (for=…). */
var palletCardSeq = 0;
function linkCardLabels(block) {
  palletCardSeq += 1;
  Array.prototype.forEach.call(block.querySelectorAll("label[data-for-field]"), function (label) {
    var field = label.getAttribute("data-for-field");
    var el = block.querySelector('[data-field="' + field + '"]');
    if (!el || el.closest("table.items")) return;
    el.id = "pallet-card-" + palletCardSeq + "-" + field;
    label.htmlFor = el.id;
  });
}

/* Одит (15.10.2026, PALLET-7): „Нето, кг“ на палетната карта = бруто − тара
   (Настройки → Опаковъчен лист). Пише само в празно поле или в стойност, която
   самото то е сложило (значка „авто“); ръчно нето не се презаписва. Празна
   тара — без автоматика. Десетичният знак следва брутото. */
function palletNetFromGross(grossText, tare, tareText) {
  var g = scaleDecimalToBigInt(grossText, 3);
  if (tare === null || g === null || g <= tare) return "";
  // Одит (21.10.2026, APPFIX-9): цяло бруто − тара „25,5“ → запетая като тарата.
  return withDecimalSep(formatScaledSum([g - tare], 3, true),
                        decimalSepOf([grossText], decimalSepOf([tareText])));
}

function bindPalletNetAuto(gross, net, tareText) {
  if (!gross || !net || net.dataset.netAutoBound) return;
  net.dataset.netAutoBound = "1";
  var tare = scaleDecimalToBigInt(tareText || "", 3);
  if (tare === null) return;
  var badge = document.createElement("span");
  badge.className = "badge packing-auto-badge";
  badge.style.display = "none";
  badge.style.marginLeft = "6px";
  badge.textContent = t("auto_badge", "авто");
  badge.title = t("net_from_tare", "Нето = бруто − тара на палета (Настройки) — проверете.");
  var label = net.parentNode.querySelector("label");
  if (label) label.appendChild(badge);
  function ours() {
    return net.dataset.autoNet !== undefined && net.value.trim() === net.dataset.autoNet;
  }
  function update() {
    var current = net.value.trim();
    if (current && !ours()) { showBadge(badge, false); return; }   // ръчно — не пипаме
    var value = palletNetFromGross(gross.value, tare, tareText);
    if (value !== current) {
      net.value = value;
      if (value) markAutofilled(net);
    }
    if (value) net.dataset.autoNet = value; else delete net.dataset.autoNet;
    showBadge(badge, !!value);
  }
  gross.addEventListener("input", update);
  gross.addEventListener("change", update);
  net.addEventListener("input", function () {
    if (!ours()) { delete net.dataset.autoNet; showBadge(badge, false); }
  });
  /* Редакция/възстановяване (стойностите идват след тази функция): нето,
     равно на бруто − тара, е „авто“; различното остава ръчно, празното — празно. */
  setTimeout(function () {
    var calc = palletNetFromGross(gross.value, tare, tareText);
    if (calc && net.value.trim() && sameDecimal(net.value, calc)) {
      net.dataset.autoNet = net.value.trim();
      showBadge(badge, true);
    }
  }, 0);
}

function bindPalletCardNet(block, form) {
  bindPalletNetAuto(block.querySelector('input[data-field="gross"]'),
                    block.querySelector('input[data-field="net"]'),
                    form.dataset.palletTare);
}

/* Заявка (30.11.2026): „изчисляване на нетно на материали на палет“ — бутонът
   „Нето от материалите“ в палетната карта праща редовете на картата към
   сървъра (pallet_net.py), показва разбивката по редове и предлага да попълни
   „Нето, кг“. При промяна на редовете/брутото резултатът се маха (остарял). */
function bindPalletNetMaterials(block, form, getApi) {
  var box = block.querySelector("[data-pnet]");
  if (!box || box.dataset.pnetBound) return;
  box.dataset.pnetBound = "1";
  var btn = box.querySelector("[data-pnet-calc]");
  var out = box.querySelector("[data-pnet-out]");
  var gross = block.querySelector('input[data-field="gross"]');
  var net = block.querySelector('input[data-field="net"]');
  var csrfInput = form.querySelector('[name="csrf_token"]');
  var busy = false;

  function clearOut() { if (out.firstChild) out.textContent = ""; }
  var table = block.querySelector("table.items");
  if (table) {
    table.addEventListener("input", clearOut);
    table.addEventListener("click", function (e) {
      if (e.target.closest && e.target.closest("button")) setTimeout(clearOut, 0);
    });
  }
  if (gross) gross.addEventListener("input", clearOut);

  btn.addEventListener("click", function () {
    var api = getApi();
    if (busy || !api) return;
    busy = true;
    btn.classList.add("btn-busy");
    var fmt = block.querySelector('[data-field="items_format"]');
    var body = new FormData();
    body.append("csrf_token", csrfInput ? csrfInput.value : "");
    body.append("items", JSON.stringify(api.collect()));
    body.append("items_format", fmt ? fmt.value : "orders");
    body.append("gross", gross ? gross.value : "");
    fetchJsonSafe(box.dataset.url, { method: "POST", body: body })
      .then(function (data) {
        if (!data.ok) { out.textContent = data.error || t("generic_error", "Грешка."); return; }
        out.innerHTML = data.html;  // сървърно рендиран (Jinja, екраниран) фрагмент
      })
      .catch(function (err) {
        out.textContent = (err && err.sessionExpired)
          ? SESSION_EXPIRED_MSG : t("request_error", "Грешка при заявката.");
      })
      .then(function () {
        busy = false;
        btn.classList.remove("btn-busy");
      });
  });

  out.addEventListener("click", function (e) {
    var fill = e.target.closest ? e.target.closest("[data-pnet-fill]") : null;
    if (!fill || !net) return;
    var value = fill.getAttribute("data-pnet-fill");
    // Десетичният знак следва брутото („520,5“ → нето със запетая).
    if (gross && gross.value.indexOf(",") >= 0) value = value.replace(".", ",");
    net.value = value;
    net.dispatchEvent(new Event("input", { bubbles: true }));
    markAutofilled(net);
    net.focus();
  });
}

function initPalletMultiCard(form, itemsTables) {
  var root = document.getElementById("pallet-cards");
  if (!root || !form) return;

  // Тия две (общ брой + "Друг" размери) важат ВИНАГИ за картата, дори при
  // редакция на вече издадена палетна карта (когато „+ Добави следваща
  // карта“ изобщо не се показва) — само машината за композиране на
  // НЯКОЛКО карти по-долу изисква бутона/<template>-а да съществуват.
  Array.prototype.forEach.call(root.querySelectorAll(".pallet-card"), function (block) {
    initPalletTypeSelect(block.querySelector("select.pallet-type-select"));
    var table = block.querySelector("table.items");
    if (table && itemsTables[table.id]) bindPalletQtyTotal(block, itemsTables[table.id]);
    bindPalletMaterialLookup(table);
    bindPalletCardNet(block, form);
    bindPalletNetMaterials(block, form, function () {
      var tb = block.querySelector("table.items");
      return tb ? itemsTables[tb.id] : null;
    });
  });

  var addBtn = document.getElementById("pallet-add-card-btn");
  var template = document.getElementById("pallet-card-template");
  if (!addBtn || !template) return;  // редакция на съществуваща карта — без композитор

  var singleAction = form.dataset.palletNewAction;
  var singlePreviewAction = form.dataset.palletPreviewAction;
  var bulkAction = form.dataset.palletBulkIssueAction;
  var bulkPreviewAction = form.dataset.palletBulkPreviewAction;
  var previewBtn = singlePreviewAction && form.querySelector('button[formaction="' + singlePreviewAction + '"]');
  var groupsInput = null;
  var issueLabel = form.querySelector("#pallet-issue-btn .pallet-issue-label");
  var issueLabelSingle = issueLabel ? issueLabel.textContent : "";

  function cardBlocks() {
    return Array.prototype.slice.call(root.querySelectorAll(".pallet-card"));
  }

  function suffixBlock(block, n, multi) {
    // ВАЖНО: суфиксът зависи от ОБЩИЯ брой карти (multi), не само от
    // позицията n — при 2+ карти дори ПЪРВАТА карта трябва да получи
    // суфикс "_1" (иначе _collect_bulk_pallet_drafts, което търси
    // "items_json_1" за група "1", не намира нищо и цялата първа карта
    // тихо отпада от издаването).
    block.dataset.card = n;
    /* Одит (22.09.2026, находка №1, ТЕЖКА — загуба на данни): този цикъл
       минаваше през ВСИЧКИ `[data-field]` в картата и задаваше `name` на
       всеки от тях. Но `data-field` носи ДВЕ различни значения в проекта:

         * на полетата на самата карта (pallet_no, packaging_type,
           pallet_type, height, gross, items_json, items_format) е точно
           това, което изглежда — името на полето, което при 2+ карти
           трябва да получи суфикс "_N" за _collect_bulk_pallet_drafts;
         * на input-ите В РЕДОВЕТЕ на table.items (създавани от addRow,
           виж initItemsTable) е само ВЪТРЕШЕН ключ за collect(), който
           НАРОЧНО никога не е имал `name` — редовете пътуват към сървъра
           единствено сериализирани в скритото поле items_json.

       Понеже `<div class="pallet-card">` обгражда и таблицата с редовете
       (шаблонът го слага дори при ЕДНА карта), тук всички редове
       получаваха `name` — и то ЕДНАКЪВ по колона за всеки ред
       ("order_no", "reference", …, повторени N пъти). Измерено в реален
       браузър: след „Предварителен преглед“ → „Назад към формата“
       съдържанието на ПЪРВИЯ ред се появяваше и във всички следващи
       (браузърът третира еднакво именуваните полета в една форма като
       една група при възстановяване на стойности), а „Издай“ записваше
       така подменените редове в реалния документ — вторият и следващите
       артикули изчезваха безвъзвратно, без никакво съобщение.

       Затова тук се пипат само полетата НА КАРТАТА: всичко вътре в
       table.items се прескача и си остава без `name`, както е било
       замислено. */
    Array.prototype.forEach.call(block.querySelectorAll("[data-field]"), function (el) {
      if (el.closest("table.items")) return;
      el.name = multi ? (el.dataset.field + "_" + n) : el.dataset.field;
    });
    var table = block.querySelector("table.items");
    if (table) {
      if (!table.dataset.baseId) table.dataset.baseId = table.id || "pallet-items";
      var baseId = table.dataset.baseId;
      var newId = multi ? (baseId + "-" + n) : baseId;
      var addRowBtn = block.querySelector("[data-add-row]");
      table.id = newId;
      table.dataset.hiddenField = multi ? ("items_json_" + n) : "items_json";
      if (addRowBtn) addRowBtn.setAttribute("data-add-row", newId);
    }
  }

  function renumber() {
    var blocks = cardBlocks();
    var multi = blocks.length > 1;
    blocks.forEach(function (block, i) { suffixBlock(block, i + 1, multi); });
    blocks.forEach(function (block, i) {
      var title = block.querySelector(".pallet-card-title");
      // Одит (19.08.2026, находка №13): заглавието на картата беше твърдо
      // двуезично („Карта N / Card N“); сега минава през речника — на БГ
      // остава точно същото, на EN/TR е само съответният език.
      if (title) title.textContent = multi
        ? tf("pallet_card_title", "Карта {n} / Card {n}", { n: i + 1 })
        : "";
      // Одит (01.10.2026, U9): лентата „Карта N + Премахни“ е над картата,
      // а не плаваща в легендата (застъпваше я).
      var head = block.querySelector(".pallet-card-head");
      if (head) head.hidden = !multi;
      var removeBtn = block.querySelector(".pallet-card-remove");
      if (removeBtn) removeBtn.style.display = multi ? "" : "none";
      var noInput = block.querySelector('[data-field="pallet_no"]');
      if (noInput) {
        if (multi) {
          noInput.readOnly = true;
          noInput.value = palletNoOf(i + 1, blocks.length, docLangOf(form));
        } else {
          noInput.readOnly = false;
          if (palletNoOfPattern().test(noInput.value)) noInput.value = "";
        }
      }
    });
    // Одит (01.10.2026, U9): бутонът казва колко карти ще издаде.
    if (issueLabel) {
      issueLabel.textContent = multi
        ? tf("pallet_issue_n", "Издай {n} палетни карти (запазват се автоматично)", { n: blocks.length })
        : issueLabelSingle;
    }
    if (multi) {
      if (!groupsInput) {
        groupsInput = document.createElement("input");
        groupsInput.type = "hidden";
        groupsInput.name = "groups";
        form.appendChild(groupsInput);
      }
      groupsInput.value = blocks.map(function (_b, i) { return i + 1; }).join(",");
      ensureMultiCardHiddenFields(form);
      if (bulkAction) form.action = bulkAction;
      if (previewBtn && bulkPreviewAction) previewBtn.setAttribute("formaction", bulkPreviewAction);
    } else {
      if (groupsInput) { groupsInput.remove(); groupsInput = null; }
      removeMultiCardHiddenFields(form);
      if (singleAction) form.action = singleAction;
      if (previewBtn && singlePreviewAction) previewBtn.setAttribute("formaction", singlePreviewAction);
    }
  }

  function wireRemove(block) {
    var removeBtn = block.querySelector(".pallet-card-remove");
    if (!removeBtn) return;
    removeBtn.addEventListener("click", function () {
      var table = block.querySelector("table.items");
      if (table) delete itemsTables[table.id];
      block.remove();
      renumber();
    });
  }

  function addCard() {
    var frag = template.content.cloneNode(true);
    root.appendChild(frag);
    var block = root.lastElementChild;
    linkCardLabels(block);
    wireRemove(block);
    initPalletTypeSelect(block.querySelector("select.pallet-type-select"));
    bindPalletCardNet(block, form);
    initNonNegativeFields(block);
    renumber();
    var table = block.querySelector("table.items");
    if (table) {
      var columns = table.dataset.columns.split(",");
      itemsTables[table.id] = initItemsTable(table, columns, [], table.dataset.hiddenField);
      bindPalletQtyTotal(block, itemsTables[table.id]);
      bindPalletMaterialLookup(table);
    }
    bindPalletNetMaterials(block, form, function () {
      var tb = block.querySelector("table.items");
      return tb ? itemsTables[tb.id] : null;
    });
  }

  cardBlocks().forEach(wireRemove);

  addBtn.addEventListener("click", addCard);
  renumber();
  initPalletMultiCardDraft(form, root, itemsTables, addCard);
}

/* Одит (04.10.2026, F6/Б6): при 2+ карти формата отива към груповото
   издаване — то иска езика на документа (doc_lang, за „1 of 3“) и
   еднократен токен (issue_token, срещу повторно издаване на партидата при
   „Назад“ + повторно „Издай“). Токенът се генерира веднъж за страницата и
   оцелява при „Назад“ чрез черновата (initPalletMultiCardDraft). */
function ensureMultiCardHiddenFields(form) {
  [["doc_lang", function () { return docLangOf(form) || ""; }],
   ["issue_token", function () { return newIssueToken(); }]].forEach(function (pair) {
    var input = form.querySelector('input[type="hidden"][name="' + pair[0] + '"]');
    if (!input) {
      input = document.createElement("input");
      input.type = "hidden";
      input.name = pair[0];
      input.dataset.multiCardField = "1";
      form.appendChild(input);
    }
    if (!input.value) input.value = pair[1]();
  });
}

function removeMultiCardHiddenFields(form) {
  Array.prototype.forEach.call(form.querySelectorAll("input[data-multi-card-field]"), function (el) {
    el.remove();
  });
}

function newIssueToken() {
  var bytes = new Uint8Array(16);
  if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(bytes);
  else for (var i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return Array.prototype.map.call(bytes, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
}

/* Одит (04.10.2026, F5): „Назад“ на браузъра след „Предварителен преглед“ на
   НЯКОЛКО карти връщаше една празна карта — без клиента и бележките. При
   2+ карти формата сменя action-а си (към /pallet/bulk-*), а Chrome
   възстановява полетата само на форма със същия „подпис“ (action + имена);
   и дори тогава няма как да пресъздаде клонираните от <template> карти.
   Затова при изпращане с 2+ карти пазим чернова в sessionStorage (само в
   този таб, за 30 минути), а при връщане с „Назад“ (navigation type
   back_forward) пресъздаваме картите и попълваме полетата. Единичната карта
   не се пипа — там браузърът се справя сам. */
var PALLET_DRAFT_TTL_MS = 30 * 60 * 1000;

function palletDraftKey() { return "pallet-multi-draft:" + location.pathname; }

function navigationIsBackForward() {
  try {
    var nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
    if (nav) return nav.type === "back_forward";
    return performance.navigation && performance.navigation.type === 2;
  } catch (e) { return false; }
}

function initPalletMultiCardDraft(form, root, itemsTables, addCard) {
  if (form.dataset.edit) return;
  var storage = null;
  try { storage = window.sessionStorage; } catch (e) { storage = null; }
  if (!storage) return;

  function cards() { return Array.prototype.slice.call(root.querySelectorAll(".pallet-card")); }

  form.addEventListener("submit", function () {
    var blocks = cards();
    if (blocks.length < 2) { try { storage.removeItem(palletDraftKey()); } catch (e) {} return; }
    var shared = {};
    Array.prototype.forEach.call(form.elements, function (el) {
      if (!el.name || el.closest(".pallet-card") || el.type === "file") return;
      if (el.type === "submit" || el.type === "button") return;
      if (el.name === "csrf_token" || el.name === "groups") return;
      shared[el.name] = el.value;
    });
    var draft = {
      time: Date.now(),
      shared: shared,
      cards: blocks.map(function (block) {
        var table = block.querySelector("table.items");
        var api = table && itemsTables[table.id];
        var card = { items: api ? api.collect() : [] };
        ["packaging_type", "pallet_type", "height", "gross", "net"].forEach(function (f) {
          var el = block.querySelector('[data-field="' + f + '"]');
          if (el) card[f] = el.value;
        });
        return card;
      })
    };
    try { storage.setItem(palletDraftKey(), JSON.stringify(draft)); } catch (e) { /* пълно хранилище — без чернова */ }
  });

  if (!navigationIsBackForward()) {
    try { storage.removeItem(palletDraftKey()); } catch (e) {}
    return;
  }
  var draft = null;
  try { draft = JSON.parse(storage.getItem(palletDraftKey()) || "null"); } catch (e) { draft = null; }
  if (!draft || !draft.cards || draft.cards.length < 2 ||
      Date.now() - (draft.time || 0) > PALLET_DRAFT_TTL_MS) return;
  // Браузърът може вече да е възстановил ЕДНА карта; останалите липсват.
  while (cards().length < draft.cards.length) addCard();
  var blocks = cards();
  Object.keys(draft.shared || {}).forEach(function (name) {
    var els = form.querySelectorAll('[name="' + name + '"]');
    Array.prototype.forEach.call(els, function (el) {
      if (!el.closest(".pallet-card") && el.type !== "file") el.value = draft.shared[name];
    });
  });
  draft.cards.forEach(function (card, i) {
    var block = blocks[i];
    if (!block) return;
    ["packaging_type", "height", "gross", "net"].forEach(function (f) {
      var el = block.querySelector('[data-field="' + f + '"]');
      if (el && card[f] !== undefined) {
        if (el.tagName === "SELECT") injectAndSelectOption(el, card[f]); else el.value = card[f];
      }
    });
    var pt = block.querySelector('select[data-field="pallet_type"]');
    if (pt && card.pallet_type) { injectAndSelectOption(pt, card.pallet_type); rememberPalletTypeValue(pt); }
    var table = block.querySelector("table.items");
    var api = table && itemsTables[table.id];
    if (api && card.items && card.items.length) {
      Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (tr) { tr.remove(); });
      card.items.forEach(function (it) { api.addRow(it); });
      table.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });
  restoreClientSelects(form);
}

/* Одит (22.09.2026, находка №3, тежка — общият предпазител): Enter в
   едноредово поле на документната форма вече НЕ я изпраща.

   Досега единствената причина Enter да не издава документ беше страничен
   ефект: native HTML5 валидацията спираше изпращането, защото формата
   имаше поне едно празно `required` поле. Двете декларации (dualuse,
   export_it) нямаха нито едно такова — измерено в реален браузър: текст
   в първото поле + Enter издаваше номерирана декларация с всичко
   останало празно. Но и за другите седем типа „защитата“ е привидна:
   щом операторът попълни задължителното поле, Enter отново става
   „издай документа“ — точно в средата на въвеждането.

   За оператор Enter в поле значи „готов съм с това поле“, не „издай
   официалния документ“. Същото вече се прави на три отделни места в
   този файл (търсачката за клиенти — находка №1 от 31.08.2026,
   издърпването от палетна карта, търсачката за фактурни клиенти); тук
   е обобщено за цялата форма, за да не остане следващият нов документен
   тип пак непокрит.

   Изпращането си остава напълно достъпно: клик върху бутона, както и
   Enter/интервал, когато фокусът е ВЪРХУ самия бутон (затова се
   прихващат само INPUT елементи). <textarea> не се пипа — там Enter и
   без това прави нов ред, не изпраща.

   Одит (26.09.2026, находка №1, тежка): предпазителят е отделна функция,
   защото стоеше САМО върху #main-doc-form — екранът за преглед на импорт
   от справка (pallet_bulk_review.html, <form id="bulk-form">) остана без
   него. Измерено: 3 палета от Excel, промяна на количество в карта 2 +
   Enter → издадени ВСИЧКИ 3 палетни карти наведнъж (и същото след
   „Предварителен преглед“ → „Назад към формата“). Сега се слага на всяка
   форма, която издава/записва документ — виж DOCUMENT_FORM_SELECTOR.

   Одит (26.09.2026, находка №2): type="file" и type="color" се пропускат —
   там Enter не изпраща формата, а отваря прозореца за избор (проверено в
   Chromium); досега preventDefault правеше „Excel файл (.xlsx)“ във
   фактурите недостъпен от клавиатура. checkbox/radio/range остават
   блокирани НАРОЧНО — в Chromium Enter върху тях ИЗПРАЩА формата. */
var ENTER_GUARD_SKIP_TYPES = ["submit", "button", "image", "reset", "file", "color"];
var DOCUMENT_FORM_SELECTOR = "#main-doc-form, #bulk-form";

function guardEnterSubmit(form) {
  if (!form || form.dataset.enterGuard === "1") return;
  form.dataset.enterGuard = "1";
  form.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey) return;
    var el = e.target;
    if (!el || el.tagName !== "INPUT") return;
    // type="submit"/"button"/"image" в <input> форма се държат като бутон —
    // там Enter трябва да работи както обикновено.
    var type = (el.getAttribute("type") || "text").toLowerCase();
    if (ENTER_GUARD_SKIP_TYPES.indexOf(type) !== -1) return;
    e.preventDefault();
  });
}

function initEnterGuards() {
  Array.prototype.forEach.call(document.querySelectorAll(DOCUMENT_FORM_SELECTOR), guardEnterSubmit);
}

// ---------------------------------------------------------------- форми за
// издаване/редакция на документ (ЧМР, опаковъчен лист, палетна карта,
// декларациите) — общата инициализация (window.CLIENTS, таблици с
// артикули, предварително попълване при редакция), задвижена от data-*
// атрибути на #main-doc-form, вместо всеки шаблон да я дублира в
// собствен вграден <script> блок. Специфичната за отделните документи
// бизнес логика (ЧМР: избор на пункт за товарене/разтоварване от
// адресната книга; опаковъчен лист: добавяне на ред от палетна карта)
// си остава отделна функция по-долу — извиква се условно, само ако
// съответните ѝ HTML елементи присъстват на страницата.
function initDocumentForm() {
  var form = document.getElementById("main-doc-form");
  if (!form) return;

  if (form.dataset.clients) {
    try { window.CLIENTS = JSON.parse(form.dataset.clients); } catch (e) { window.CLIENTS = []; }
  }

  var itemsTables = {};
  Array.prototype.forEach.call(
    form.querySelectorAll("table.items[data-columns]"),
    function (table) {
      var columns = table.dataset.columns.split(",");
      var initial = [];
      if (table.dataset.items) {
        try { initial = JSON.parse(table.dataset.items); } catch (e) { initial = []; }
      }
      itemsTables[table.id] = initItemsTable(table, columns, initial, table.dataset.hiddenField);
    }
  );

  // Предпазителят срещу Enter — виж guardEnterSubmit (одит 22.09 и 26.09.2026).
  guardEnterSubmit(form);
  initNonNegativeFields(form);
  initQueryPrefill(form);

  initCmrPlaces();
  initWaybillPlaceFromSender();
  var updatePackingTotals = initPackingTotals(form, itemsTables["packing-items"]);
  var adoptPackingDefaults = initPackingSmartDefaults(form, itemsTables["packing-items"]);
  var adoptPackingTotals = initPackingAutoTotals(form, itemsTables["packing-items"], updatePackingTotals);
  initPullFromPallet(itemsTables["packing-items"]);
  initPalletMultiCard(form, itemsTables);
  initInvoiceForm(form, itemsTables);

  if (form.dataset.edit) {
    var editData = null;
    try { editData = JSON.parse(form.dataset.edit); } catch (e) {}
    if (editData) {
      // "Тип палет" може да пази стойност от модала за "Друг" (напр.
      // "150×100"), която НЕ е сред статичните <option>-и — трябва да се
      // добави ръчно, иначе select.value=... по-долу тихо не избира нищо.
      var ptSelect = form.querySelector('select[name="pallet_type"]');
      if (ptSelect && editData.pallet_type) injectAndSelectOption(ptSelect, editData.pallet_type);
      // "Вид транспорт" е падащо меню само за фактурите за Бразилия
      // (select[name="transport_way"]) — за Норвегия е свободен текст и
      // този селектор просто не намира нищо. Стара фактура, издадена
      // преди менюто да съществува, може да пази стойност извън двата
      // стандартни варианта — inject-ва се, за да не изчезне тихо.
      var twSelect = form.querySelector('select[name="transport_way"]');
      if (twSelect && editData.transport_way) injectAndSelectOption(twSelect, editData.transport_way);
      // Одит (находка В8, висок риск): "Вид на опаковката" (ЧМР) и "Вид
      // опаковка" (палетна карта) НЯМАТ value= атрибут на <option>-ите
      // си — браузърът ползва самия ПРЕВЕДЕН текст като стойност.
      // Записан документ на български ("Палети") пази точно този низ; ако
      // потребителят после смени езика на интерфейса (нова заявка, нов
      // render на <option>-ите вече на английски "Pallets"), select.value
      // = "Палети" тихо не намира съвпадение и полето изглежда изчистено
      // — макар записаната стойност в базата да си е СЪЩАТА. Същата
      // inject-and-select техника като pallet_type/transport_way по-горе.
      var packingSelect = form.querySelector('select[name="packing"]');
      if (packingSelect && editData.packing) injectAndSelectOption(packingSelect, editData.packing);
      var packagingTypeSelect = form.querySelector('select[name="packaging_type"]');
      if (packagingTypeSelect && editData.packaging_type)
        injectAndSelectOption(packagingTypeSelect, editData.packaging_type);
      /* Одит (26.09.2026, находка №7, проверена в браузър): „Terms of
         Delivery“ на фактурите е меню FCA/DAP едва от v3.42.0 — дотогава
         беше свободен текст. Фактура със стара стойност (напр. „EXW“) се
         отваряше за редакция с ПРАЗНО меню, а през „Предварителен преглед“
         → „Назад към формата“ → запис стойността ставаше тихо FCA. */
      var termsSelect = form.querySelector('select[name="terms_delivery"]');
      if (termsSelect && editData.terms_delivery)
        injectAndSelectOption(termsSelect, editData.terms_delivery);
      prefillForm(form, editData);
      restoreClientSelects(form);
      // Одит (29.08.2026, находка №2): prefillForm задава `el.value` направо,
      // без `change` — затова подновяваме „последната добра стойност“ ИЗРИЧНО
      // след него, вместо менюто да остане с подразбиращата се. Без този ред
      // „Друг / Other… → Отказ“ при редакция подменяше размера на палета тихо.
      rememberPalletTypeValue(ptSelect);
      /* Одит (01.09.2026, девети одит, находка №13, ВИСОКА): подсказките
         „Сбор от редовете“ се преизчисляват СЛЕД предзареждането.

         initPackingTotals се връзва (и вика update() веднъж) НАД този блок,
         докато четирите обобщаващи полета на опаковъчния лист (total_packages/
         total_volume/total_net/total_gross) още са ПРАЗНИ — prefillForm ги
         пълни чак тук, при това с директно `el.value = ...`, без `input`
         събитие. Затова предупредителният клас `field-hint--warn` (сравнява
         въведеното със сбора на редовете) никога не се преизчисляваше.

         Реален сценарий: опаковъчен лист със сбор на редовете нето 1240 кг и
         ръчно въведено „Общо нето 1420“ (разменени цифри). Операторът прави
         „Предварителен преглед“ → „Назад към формата“ (или отваря /doc/<id>/
         edit) и вижда „Сбор от редовете: 1240“ в НЕУТРАЛЕН сив цвят до поле с
         1420 — тоест проверката срещу разминаване мълчи точно когато
         документът вече е подготвен за издаване. Разминаването изплува чак от
         сървъра (packing_total_mismatches), а бланката придружава ЧМР на
         митница. Същият клас като находка №2 (29.08), която за pallet_type
         добави реда точно над този. */
      // Одит (13.10.2026, FORMS-UX): съвпадащите със сбора — „авто“.
      if (adoptPackingDefaults) adoptPackingDefaults();
      if (adoptPackingTotals) adoptPackingTotals();
      if (updatePackingTotals) updatePackingTotals();
    }
  }
}

// ЧМР (cmr_form.html): 4. Товарен пункт — бутон „Зареди от изпращача“
// копира текущите стойности на поле 1 „Изпращач“ (фирма/адрес/град/
// държава) в текстовото поле за мястото на натоварване (place_loading).
// Заявка: „товарен пункт да се зарежда от фирма изпращач, но да има
// опция и ръчно въвеждане“ — САМО при изрично натискане на бутона (не
// автоматично при всяка промяна на изпращача, за да не изтрива тихомълком
// вече ръчно въведен различен адрес за товарене), а самото поле си остава
// обикновен текстови вход и може да се пише в него свободно по всяко
// време — преди, след или вместо бутона.
//
// По-рано (v3.39.0) тук имаше падащо меню за избор на ПРОИЗВОЛНА фирма от
// адресната книга, което променяше и мястото на товарене, и самия
// изпращач — премахнато по изрична заявка (link отпадна и в
// templates/cmr_form.html), защото посоката вече е обратна: изпращачът е
// изходната точка, не товарният пункт.
//
// 3. Разтоварен пункт — списъкът зависи от избрания клиент получател
// (поле 2): всеки клиент може да има неограничен брой запаметени пунктове
// за разтоварване (адресна книга → редакция на клиент). Задейства се само
// ако страницата има тези елементи (само cmr_form.html ги съдържа).
function initCmrPlaces() {
  var loadFromSenderBtn = document.getElementById("load-place-from-sender-btn");
  var placeLoading = document.getElementById("place_loading");
  var consigneeSelect = document.querySelector('select.client-select[data-target="consignee"]');
  var unloadSelect = document.getElementById("unload-point-select");
  var placeDelivery = document.getElementById("place_delivery");
  if (!loadFromSenderBtn && !unloadSelect) return;

  function fmtAddress(o) {
    return [o.address, [o.postcode, o.city].filter(Boolean).join(" "), o.country]
      .filter(Boolean).join(", ");
  }

  if (loadFromSenderBtn && placeLoading) {
    var senderCity = document.querySelector('[name="sender_city"]');
    var senderCountry = document.querySelector('[name="sender_country"]');
    loadFromSenderBtn.addEventListener("click", function () {
      var senderName = document.querySelector('[name="sender_name"]');
      var senderAddress = document.querySelector('[name="sender_address"]');
      var addr = [senderAddress && senderAddress.value, senderCity && senderCity.value,
                  senderCountry && senderCountry.value].filter(Boolean).join(", ");
      placeLoading.value = [senderName && senderName.value, addr].filter(Boolean).join(" — ");
      delete placeLoading.dataset.autofilledValue;
    });
    // Одит (01.10.2026, P4): празно поле 4 се попълва с града/държавата на
    // изпращача и ги следва, докато операторът не го промени ръчно.
    // При редакция/връщане от преглед prefillForm после налага записаното.
    var senderPlace = function () {
      return [senderCity && senderCity.value.trim(), senderCountry && senderCountry.value.trim()]
        .filter(Boolean).join(", ");
    };
    var followSender = function () {
      var auto = placeLoading.dataset.autofilledValue;
      if (placeLoading.value.trim() && placeLoading.value !== auto) return;
      placeLoading.value = senderPlace();
      placeLoading.dataset.autofilledValue = placeLoading.value;
    };
    followSender();
    [senderCity, senderCountry].forEach(function (el) {
      if (el) el.addEventListener("input", followSender);
    });
  }

  if (consigneeSelect && unloadSelect && placeDelivery) {
    var refreshUnloadPoints = function (autoSelect) {
      var id = parseInt(consigneeSelect.value, 10);
      var client = (window.CLIENTS || []).find(function (c) { return c.id === id; });
      unloadSelect.innerHTML = "";
      var placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = t("select_unload_point",
        "— избери пункт за разтоварване (по клиента получател) —");
      unloadSelect.appendChild(placeholder);
      var autoValue = "";
      if (client) {
        var mainAddr = fmtAddress(client);
        if (mainAddr) {
          var mainOpt = document.createElement("option");
          mainOpt.value = mainAddr;
          mainOpt.textContent = tf("central_address", "Централен адрес — {addr}", { addr: mainAddr });
          unloadSelect.appendChild(mainOpt);
        }
        var points = (client.unload_points || []).map(fmtAddress).filter(Boolean);
        (client.unload_points || []).forEach(function (p) {
          var addr = fmtAddress(p);
          if (!addr) return;
          var opt = document.createElement("option");
          opt.value = addr;
          opt.textContent = (p.label ? p.label + " — " : "") + addr;
          unloadSelect.appendChild(opt);
        });
        // Одит (01.10.2026, P4): единственият запазен пункт (или само
        // централният адрес, ако няма запазени) се избира сам.
        autoValue = points.length === 1 ? points[0] : (points.length ? "" : mainAddr);
      }
      // Одит (01.10.2026, U6): при възстановяване (редакция/„Назад към
      // формата“) показваме записания пункт, без да пипаме полето.
      if (!autoSelect) {
        unloadSelect.value = placeDelivery.value;
        if (unloadSelect.value !== placeDelivery.value) unloadSelect.value = "";
        return;
      }
      var current = placeDelivery.value.trim();
      var wasAuto = current && current === placeDelivery.dataset.autofilledValue;
      if (current && !wasAuto) return;
      placeDelivery.value = autoValue || "";
      if (autoValue) {
        unloadSelect.value = autoValue;
        placeDelivery.dataset.autofilledValue = autoValue;
        markAutofilled(placeDelivery);
      } else {
        delete placeDelivery.dataset.autofilledValue;
      }
    };
    consigneeSelect.addEventListener("change", function () { refreshUnloadPoints(true); });
    consigneeSelect.addEventListener("client-restored", function () { refreshUnloadPoints(false); });
    unloadSelect.addEventListener("change", function () {
      if (unloadSelect.value) {
        placeDelivery.value = unloadSelect.value;
        delete placeDelivery.dataset.autofilledValue;
      }
    });
    refreshUnloadPoints(false);
  }
}

/* Одит (01.10.2026, U6): изборът от адресната книга (select без name) не
   се записва, затова при редакция/„Назад към формата“ менюто оставаше
   празно. Възстановяваме го по вече попълненото име (без `change` —
   полетата на получателя НЕ се презаписват) и известяваме зависимите
   (пунктовете за разтоварване на ЧМР) със събитие client-restored. */
function restoreClientSelects(form) {
  Array.prototype.forEach.call(form.querySelectorAll("select.client-select[data-target]"), function (select) {
    if (select.value) return;
    var nameEl = form.querySelector('[name="' + select.dataset.target + '_name"]');
    var name = nameEl ? nameEl.value.trim() : "";
    if (!name) return;
    var matches = (window.CLIENTS || []).filter(function (c) { return (c.name || "").trim() === name; });
    if (matches.length > 1) {
      // Еднакви имена — уточняваме по ДДС/ЕИК, ако формата ги има.
      var vatEl = form.querySelector('[name="' + select.dataset.target + '_vat"]');
      var vat = vatEl ? vatEl.value.trim() : "";
      var byVat = matches.filter(function (c) { return vat && (c.vat === vat || c.eik === vat); });
      matches = byVat.length === 1 ? byVat : matches.slice(0, 1);
    }
    if (!matches.length) return;
    var client = matches[0];
    var exists = Array.prototype.some.call(select.options, function (o) { return o.value === String(client.id); });
    if (!exists) {
      var opt = document.createElement("option");
      opt.value = client.id;
      opt.textContent = clientOptionLabel(client);
      select.appendChild(opt);
    }
    select.value = String(client.id);
    if (typeof CustomEvent === "function") select.dispatchEvent(new CustomEvent("client-restored"));
  });
}

// Товарителница (waybill_form.html): „Място на натоварване“ — огледално на
// initCmrPlaces по-горе (подобрение №4, одит 09.09.2026), но отделна
// функция, не преизползване на initCmrPlaces: waybill ползва `f-` префикс
// за id-та (различно от cmr_form.html) и няма отделни sender_city/
// sender_country полета — sender_address тук вече идва СЛЯТ с града от
// сървъра (виж стойността на f-sender_address в шаблона), затова тук
// просто съединяваме name + address, без ръчно сглобяване на адрес.
function initWaybillPlaceFromSender() {
  var btn = document.getElementById("load-place-from-sender-btn");
  var placeLoading = document.getElementById("f-place_loading");
  if (!btn || !placeLoading) return;
  btn.addEventListener("click", function () {
    var senderName = document.getElementById("f-sender_name");
    var senderAddress = document.getElementById("f-sender_address");
    placeLoading.value = [senderName && senderName.value,
                          senderAddress && senderAddress.value]
      .filter(Boolean).join(" — ");
  });
}

// ---------------------------------------------------------------- ЧМР: побиране в един лист
// Одит (19.08.2026, находка №11): официалната ЧМР бланка е ЕДНОСТРАНИЧНА,
// а при по-дълго описание на стоката (поле 6–9 е свободен текст) печатът
// ставаше на 2 страници — на втория лист оставаха само кутиите с подписите
// 22/23/24, без рамки и без номер на документа, а при „4 екземпляра“ това
// са 8 листа половин-бланки.
//
// Тук се избира най-едрата „степен на побиране“ (.cmr-fit-1…5 в
// style.css, само размери на текст/отстъпи — подредбата не се пипа), при
// която бланката се събира във височината на листа. Измерва се на екрана,
// но резултатът важи и за хартията, защото ШИРИНАТА на съдържанието е
// една и съща (194мм: .print-page е 210мм с 8мм отстъп на екран, а при
// печат заема точно печатното поле на A4 при 8мм полета от @page) —
// височината е единственото, което се променя. За времето на измерването
// класът .cmr-measuring неутрализира min-height-а на страницата и скрива
// .no-print елементите, за да не се мери нещо,
// което на хартия няма да го има.
//
// Ако дори последната степен не стигне, документът СЪЗНАТЕЛНО прелива на
// втора страница — нищо не се изрязва (виж находка К5: мълчаливото
// изрязване е по-лошият дефект).
var CMR_FIT_LEVELS = 5;

function fitCmrPages() {
  var pages = document.querySelectorAll(".cmr-page");
  if (!pages.length) return;
  var PX_PER_MM = 96 / 25.4;
  // 268мм е височината, на която style.css фиксира самата бланка при печат
  // (`@media print { .cmr-page { min-height: 268mm } }` — внимателно
  // настроената височина, при която бланката запълва листа A4 при 8мм
  // полета). Съдържание, което не се събира в тези 268мм, ПРЕЛИВА извън
  // кутията (`.cmr-grid` е flex:1 с min-height:0 — свива се под своя
  // min-content и излишъкът излиза навън) и точно това преливане — понякога
  // само няколко десети от милиметъра — ражда втората страница. Затова
  // мерим срещу 268мм, не срещу цялото печатно поле, и оставяме 1мм резерв
  // за закръгленията на печатния движок (същият ефект „косъм под ръба“,
  // доказан при находка В9 за етикетния формат).
  var limitPx = (268 - 1) * PX_PER_MM;
  Array.prototype.forEach.call(pages, function (page) {
    var cmr = page.querySelector(".cmr");
    if (!cmr) return;
    page.classList.add("cmr-measuring");
    var chosen = 0;
    var fits = false;
    // Одит (04.10.2026, P6): втори проход с редове по съдържание
    // (.cmr-overflow, grid-auto-rows: auto) — само ако и най-малката степен
    // с изравнените `1fr` редове не се събира. Без него екстремно ЧМР
    // излизаше на 2 листа с огромни празни кутии на втория.
    for (var pass = 0; pass < 2 && !fits; pass++) {
      page.classList.toggle("cmr-overflow", pass === 1);
      for (var level = 0; level <= CMR_FIT_LEVELS; level++) {
        for (var i = 1; i <= CMR_FIT_LEVELS; i++) {
          page.classList.toggle("cmr-fit-" + i, i === level);
        }
        chosen = level;
        if (cmr.getBoundingClientRect().height <= limitPx) { fits = true; break; }
      }
    }
    page.classList.remove("cmr-measuring");
    page.dataset.cmrFit = String(chosen);
  });
}

function initCmrPrintFit() {
  if (!document.querySelector(".cmr-page")) return;
  fitCmrPages();
  // Логото на фирмата (.doc-logo) е обикновено <img> БЕЗ размери в
  // атрибути — до зареждането му заглавната част е по-ниска, отколкото ще
  // бъде на хартия, затова премерваме отново след `load`. Печат преди
  // това е практически невъзможен (страницата се отваря и чак после се
  // натиска „Печат“), но повторното измерване е евтино и премахва цялата
  // зависимост от реда на зареждане.
  window.addEventListener("load", fitCmrPages);
  // НЯМА преизмерване на `beforeprint`: това събитие се задейства, когато
  // страницата вече е в печатен режим, а тогава .print-page е `width: auto`
  // и се разпъва по ШИРИНАТА НА ПРОЗОРЕЦА (обикновено много по-широка от
  // 194мм) — описанието на стоката се пренася на по-малко редове, височината
  // излиза измамно ниска и се избира прекалено едра степен. Доказано:
  // headless печатът (page.pdf) също вдига beforeprint и точно това връщаше
  // ЧМР с 400 знака обратно на 2 страници. Измерването при зареждане, докато
  // страницата е с фиксирана ширина 210мм, е единственото достоверно.
}

// ---------------------------------------------------------------- Товарителница: „2 на лист“ по измерване
// Одит (04.10.2026, P8): изборът „2 копия на лист“ / „по едно пълноразмерно
// копие на лист“ ставаше само по БРОЯ редове (≤ 8, waybill_print.html). При
// дълги описания 8 реда заемат двойно повече място — всяко смалено копие
// отиваше на собствен лист с половин празна страница. Сега решава
// ИЗМЕРЕНАТА височина на едно копие в смаления вид (същата схема като
// fitCmrPages: фиксирана ширина 210мм с 8мм отстъп, скрити .no-print):
// двете копия + линията за рязане трябва да се съберат в печатното поле на
// A4 (297 − 2×8мм = 281мм, с 1мм резерв). Сървърното правило по брой редове
// остава като начален вид (и за печат без JavaScript).
var WAYBILL_PRINTABLE_MM = 281 - 1;
var WAYBILL_CUT_MM = 6;   // .twb-cut: ред 9px + 2×5px отстъп ≈ 5.5мм

function waybillCutElement() {
  var cut = document.createElement("div");
  cut.className = "twb-cut";
  cut.setAttribute("aria-hidden", "true");
  var span = document.createElement("span");
  span.textContent = "✂" + new Array(71).join(" ·");
  cut.appendChild(span);
  return cut;
}

function fitWaybillPages() {
  // Одит (05.10.2026): по избор аргумент — една бланка от „Печат на цялата
  // пратка“ (.shipment-doc); без него (или при load събитие) — цялата страница.
  var root = arguments[0];
  var scope = (root && root.querySelectorAll) ? root : document;
  var copies = scope.querySelectorAll(".print-page > .twb");
  if (copies.length !== 2) return;
  var first = copies[0].parentNode;
  var twoUpNow = first.classList.contains("twb-2up");
  var PX_PER_MM = 96 / 25.4;
  first.classList.add("twb-measuring");
  if (!twoUpNow) first.classList.add("twb-2up");
  var copyMm = copies[0].getBoundingClientRect().height / PX_PER_MM;
  if (!twoUpNow) first.classList.remove("twb-2up");
  first.classList.remove("twb-measuring");
  var wantTwoUp = 2 * copyMm + WAYBILL_CUT_MM <= WAYBILL_PRINTABLE_MM;
  if (wantTwoUp && !twoUpNow) {
    var second = copies[1].parentNode;
    first.appendChild(waybillCutElement());
    first.appendChild(copies[1]);
    second.parentNode.removeChild(second);
    first.classList.add("twb-2up");
  } else if (!wantTwoUp && twoUpNow) {
    var cut = first.querySelector(".twb-cut");
    if (cut) cut.parentNode.removeChild(cut);
    var page = document.createElement("div");
    page.className = "print-page";
    // Одит (21.10.2026, PRINT-6): двуезичната бланка — lang="bg" (както в шаблона).
    page.setAttribute("lang", first.getAttribute("lang") || "bg");
    var mark = first.querySelector(".draft-watermark");
    if (mark) page.appendChild(mark.cloneNode(true));
    page.appendChild(copies[1]);
    first.parentNode.insertBefore(page, first.nextSibling);
    first.classList.remove("twb-2up");
  }
  first.dataset.twbCopyMm = copyMm.toFixed(1);
}

function initWaybillPrintFit() {
  if (!document.querySelector(".print-page > .twb")) return;
  fitWaybillPages();
  // Логото без размери в атрибутите — премерване след зареждането му
  // (виж initCmrPrintFit; по същата причина и тук няма `beforeprint`).
  window.addEventListener("load", fitWaybillPages);
}

// ---------------------------------------------------------------- Палетен етикет 100×150: един етикет
// Одит (21.10.2026, PRINT-2): етикетът с „Нето“ и екстремно дълги стойности
// (клиент 130 + адрес 200 знака, „123456 от 999999“, „Дървена каса / Wooden
// crate / Holzkiste“) излизаше на 2 етикета. Същата схема като fitCmrPages:
// мери се на екрана (ширината на етикета е същата — 100мм с 4мм отстъп) без
// min-height (.plt-measuring) и се избира най-едрото смаляване (CSS zoom) на
// кутиите с клиента и стойностите, при което .plt се побира в 140мм
// (150 − 2×4мм отстъп − 2мм резерв, виж находка В9). Баркодът НЕ се смалява.
var PALLET_LABEL_LIMIT_MM = 140 - 0.5;
var PALLET_LABEL_ZOOMS = [1, 0.92, 0.84, 0.76, 0.68, 0.6, 0.52, 0.45, 0.4];

function fitPalletLabels() {
  var plts = document.querySelectorAll(".print-page.label-format .plt");
  if (!plts.length) return;
  var limitPx = PALLET_LABEL_LIMIT_MM * 96 / 25.4;
  Array.prototype.forEach.call(plts, function (plt) {
    var parts = plt.querySelectorAll(".plt-client-box, .plt-stats");
    var chosen = 1;
    plt.classList.add("plt-measuring");
    for (var i = 0; i < PALLET_LABEL_ZOOMS.length; i++) {
      chosen = PALLET_LABEL_ZOOMS[i];
      for (var j = 0; j < parts.length; j++) {
        parts[j].style.zoom = chosen === 1 ? "" : String(chosen);
      }
      if (plt.getBoundingClientRect().height <= limitPx) break;
    }
    plt.classList.remove("plt-measuring");
    plt.dataset.labelZoom = String(chosen);
  });
}

function initPalletLabelFit() {
  if (!document.querySelector(".print-page.label-format .plt")) return;
  fitPalletLabels();
  // Логото/шрифтовете — премерване след зареждането (виж initCmrPrintFit).
  window.addEventListener("load", fitPalletLabels);
}

// Опаковъчен лист (packing_form.html): добавяне на ред в таблицата с
// артикули директно от вече издадена палетна карта (по номер или
// баркод), вместо ръчно преписване на съдържанието ѝ. tableApi е
// резултатът от initItemsTable за таблицата "packing-items" — undefined
// на страници без такава таблица, затова функцията излиза веднага.
/* Одит (01.10.2026, U4): Д×Ш×В на палета от /packing/pull-pallet влизат в
   колоните Дължина/Широчина/Височина (мм) на реда, ако сървърът ги е
   върнал (в реда или отделно като l/w/h). */
function palletRowWithDims(data) {
  var row = {};
  Object.keys(data.row || {}).forEach(function (k) { row[k] = data.row[k]; });
  var src = data.dimensions || data.dims || data.row || {};
  [["length", "l"], ["width", "w"], ["height", "h"]].forEach(function (pair) {
    if (row[pair[0]] !== undefined && row[pair[0]] !== "") return;
    var v = src[pair[0]] !== undefined ? src[pair[0]] : src[pair[1]];
    if (v !== undefined && v !== null && v !== "") row[pair[0]] = String(v);
  });
  delete row.l; delete row.w; delete row.h;
  return row;
}

/* Одит (04.10.2026, UX-6): маха НАПЪЛНО празните редове (напр. началния
   празен ред на нов документ) преди програмно добавени редове — иначе
   остава видим празен ред №1 над издърпаните данни. Ред със стойност по
   подразбиране (HS code във фактурите), но без нищо друго, също е празен. */
function removeBlankItemRows(table) {
  if (!table) return;
  var defaults = {};
  try { defaults = JSON.parse(table.dataset.rowDefaults || "{}") || {}; } catch (e) { defaults = {}; }
  Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (tr) {
    var blank = Array.prototype.every.call(tr.querySelectorAll("input[data-field], select[data-field]"), function (inp) {
      var v = inp.value.trim();
      return !v || v === (defaults[inp.dataset.field] || "");
    });
    if (blank) tr.remove();
  });
}

/* Маха изброените параметри от адреса в историята (без презареждане). */
function dropQueryParams(names) {
  try {
    var url = new URL(location.href);
    names.forEach(function (n) { url.searchParams.delete(n); });
    history.replaceState(history.state, "", url.pathname + url.search + url.hash);
  } catch (e) { /* стар браузър — параметърът просто остава */ }
}

function initPullFromPallet(tableApi) {
  var btn = document.getElementById("pull-pallet-btn");
  var input = document.getElementById("pull-pallet-code");
  var msg = document.getElementById("pull-pallet-msg");
  if (!btn || !input || !tableApi) return;
  var form = btn.closest("form");
  var csrfInput = form ? form.querySelector('[name="csrf_token"]') : null;

  /* Одит (01.09.2026, девети одит, находка №14): пазач срещу ПОВТОРНО
     задействане, докато заявката още лети.

     Складовият сценарий: физическият скенер вкарва баркода и сам изпраща
     Enter → заявката тръгва → при бавна мрежа/тунел операторът не вижда
     промяна (само сивото „Търсене…“) и натиска Enter или бутона втори път →
     втора идентична заявка → addRow се изпълнява ДВА пъти. За опаковъчния
     лист това е дублиран ред (двойно количество и тегло на документа,
     придружаващ ЧМР); съобщението за успех се презаписва от второто
     извикване, значи няма и следа, че е станало два пъти.

     Формите вече имат същия пазач на нивото на submit (dataset.submitting,
     находка №25) — тези бутони бяха останалата непокрита половина. */
  var pullInFlight = false;
  var table = document.getElementById("packing-items");

  function pull() {
    if (pullInFlight) return;
    var code = input.value.trim();
    if (!code) return;
    pullInFlight = true;
    btn.classList.add("btn-busy");
    /* Одит (03.09.2026, находка №17): и този блок минава през setImportMsg,
       за да се оцветява грешката. Дотук пишеше направо в textContent, тоест
       „Няма документ с номер/баркод …“ и „Добавен ред от палетна карта №…“
       изглеждаха БАЙТ ЗА БАЙТ еднакво. При работа със скенер операторът
       сканира, отговорът е отказ в същия сив дребен шрифт, и опаковъчният
       лист тръгва към митницата без цял палет. */
    setImportMsg(msg, t("searching", "Търсене…"));
    var body = new URLSearchParams();
    body.set("code", code);
    body.set("csrf_token", csrfInput ? csrfInput.value : "");
    // Одит (04.10.2026, Б6/Д2): текстът на реда — на езика на документа.
    if (btn.dataset.docLang) body.set("lang", btn.dataset.docLang);
    fetchJsonSafe(btn.dataset.url, { method: "POST", body: body })
      .then(function (data) {
        if (data.ok && data.multi) {
          addPalletRows(data);
        } else if (data.ok) {
          if (alreadyAdded(data)) askDuplicate(data); else addPalletRow(data);
        } else {
          setImportMsg(msg, data.error || t("generic_error", "Грешка."), "err");
        }
      })
      .catch(function (err) {
        setImportMsg(msg, (err && err.sessionExpired)
          ? SESSION_EXPIRED_MSG : t("request_error", "Грешка при заявката."), "err");
      })
      .then(function () {           /* и при успех, и при грешка */
        pullInFlight = false;
        btn.classList.remove("btn-busy");
      });
  }

  btn.addEventListener("click", pull);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); pull(); }
  });

  /* Одит (01.10.2026, U4): повторно сканиране на същата карта тихо
     удвояваше реда (двойно количество/бруто). Редът помни номера на
     картата; при повторение питаме изрично („Добави въпреки това“).
     Сравнението по описание покрива редовете след редакция/преглед. */
  function alreadyAdded(data) {
    if (!table) return false;
    return Array.prototype.some.call(table.querySelectorAll("tbody tr"), function (tr) {
      if (tr.dataset.palletNumber === String(data.number)) return true;
      // Заявка (13.10.2026): общото описание от Настройки е еднакво за всички
      // карти — тогава то не издава повторение.
      if (data.fixed_description) return false;
      var desc = tr.querySelector('input[data-field="description"]');
      return !!(desc && data.row && data.row.description &&
                desc.value.trim() === String(data.row.description).trim());
    });
  }

  function addPalletRow(data) {
    appendPalletRow(data);
    // Одит (находка С12): "note" (напр. „нето тегло не се пази в
    // палетната карта — попълнете го ръчно“) обяснява ЗАЩО полето
    // „Нето, кг“ идва празно, вместо операторът да реши, че е грешка.
    setImportMsg(msg, tf("pallet_row_added", "Добавен ред от палетна карта № {number}.",
      { number: data.number }) + (data.note ? " " + data.note : ""), "ok");
    input.value = "";
    input.focus();
  }

  /* Одит (04.10.2026, UX-6): празният начален ред на новия лист не остава
     видим над издърпаните палети; Д3 — нетото от справочника се маркира
     като автоматично попълнено (предложение, остава редактируемо). */
  function appendPalletRow(data) {
    removeBlankItemRows(table);
    tableApi.addRow(palletRowWithDims(data));
    var tr = table && table.querySelector("tbody").lastElementChild;
    if (tr) {
      tr.dataset.palletNumber = String(data.number);
      var net = tr.querySelector('input[data-field="net"]');
      if (net && data.row && data.row.net) {
        net.dataset.autofilledValue = net.value.trim();
        // Заявка (13.10.2026): нето = бруто − тара на палета (Настройки).
        net.title = data.net_source === "tare"
          ? t("net_from_tare", "Нето = бруто − тара на палета (Настройки) — проверете.")
          : data.net_source === "card"   // PALLET-7: записано в самата карта
            ? t("net_from_card", "Нето теглото е от палетната карта.")
            : t("net_from_materials",
                "Изчислено от справочника материали (количество × нето тегло) — проверете.");
        markAutofilled(net);
      }
    }
  }

  /* Одит (04.10.2026, Б3): диапазон/списък от карти („2747-2766“, „1,3,5“) —
     всяка карта е отделен ред; вече добавените се пропускат с бележка. */
  function addPalletRows(data) {
    var added = [], skipped = [], notes = [];
    (data.results || []).forEach(function (res) {
      if (alreadyAdded(res)) { skipped.push(res.number); return; }
      appendPalletRow(res);
      added.push(res.number);
      if (res.note && notes.indexOf(res.note) === -1) notes.push(res.note);
    });
    var parts = [];
    if (added.length) {
      // Одит (13.10.2026, FORMS-11): „Добавен 1 ред“, не „Добавени 1 реда“.
      parts.push(tfp("pallet_rows_added_one", "Добавен {count} ред от палетна карта: {list}.",
        "pallet_rows_added", "Добавени {count} реда от палетни карти: {list}.",
        { count: added.length, list: added.join(", ") }));
    }
    if (skipped.length) {
      parts.push(tf("pallet_rows_skipped", "Вече са в листа и са пропуснати: {list}.",
        { list: skipped.join(", ") }));
    }
    (data.errors || []).forEach(function (err) { parts.push(err); });
    if (added.length && notes.length) parts.push(notes.join(" "));
    setImportMsg(msg, parts.join(" "), (data.errors && data.errors.length) || !added.length ? "err" : "ok");
    // Одит (13.10.2026, FORMS-UX): ненамерените карти остават в полето за поправка.
    input.value = (data.missing || []).join(", ");
    input.focus();
  }

  /* Одит (04.10.2026, Б2): „Опаковъчен лист от тези карти“ (екранът с
     издадените палетни карти) отваря формата с ?pull=<номерата> — зареждаме
     ги веднага и махаме параметъра от адреса, за да не се повтори при F5. */
  if (!(form && form.dataset.edit)) {
    var params = null;
    try { params = new URLSearchParams(location.search); } catch (e) { params = null; }
    var preset = params && params.get("pull");
    if (preset) {
      input.value = preset;
      pull();
      dropQueryParams(["pull"]);
    }
  }

  function askDuplicate(data) {
    setImportMsg(msg, tf("pallet_already_added",
      "Палетна карта № {number} вече е добавена в този лист — не е добавена втори път.",
      { number: data.number }), "err");
    var again = document.createElement("button");
    again.type = "button";
    again.className = "btn-secondary btn-small";
    again.style.marginLeft = "8px";
    again.textContent = t("add_anyway", "Добави въпреки това");
    again.addEventListener("click", function () { addPalletRow(data); });
    msg.appendChild(again);
    input.value = "";
    input.focus();
  }
}

// ---------------------------------------------------------------- фактури
// (invoice_br_form.html / invoice_no_form.html / invoice_dubai_form.html).
// Три отделни поведения, всичките задвижени от data-* атрибути на самата
// таблица, за да работят еднакво и за трите фактури, въпреки че колоните
// им се различават:
//
//  1) автоматично попълване на теглото (Бразилия) или описанието
//     (Норвегия) от справочника материали по въведения Material code —
//     кое поле се пълни идва от data-lookup-fill;
//  2) живи суми под таблицата (общо количество/стойност/тегло) — същата
//     сметка като на сървъра (appcore.invoice_totals), за да няма изненада
//     между формата и готовата бланка;
//  3) зареждане на ВСИЧКИ редове от вече издадена палетна карта.

// Одит (находки К6/С1): ЕДИНЕН, стриктен формат за десетично число — САМО
// цифри и НАЙ-МНОГО ЕДИН десетичен разделител (запетая ИЛИ точка), без
// разделител на хилядите (двусмислен без locale) и БЕЗ nan/inf (структурно
// изключени, защото regex-ът позволява само цифри). Точно СЪЩИЯТ regex
// (буква по буква) е приложен и на сървъра — вижте appcore._DECIMAL_RE —
// за да не могат живата сума на екрана и записаният в документа резултат
// да излязат РАЗЛИЧНИ числа за един и същ въведен текст: преди тази
// поправка `parseFloat` тук четеше само водещите цифри и мълчаливо
// пренебрегваше остатъка (напр. „12 кг“ → 12), докато Python изискваше
// ЦЯЛОТО поле да е валиден литерал — резултат: екранът показваше сума, а
// готовата фактура излизаше с ПРАЗНА клетка за същия ред.
var DECIMAL_RE = /^-?\d+([.,]\d+)?$/;

function parseDecimal(value) {
  if (value === undefined || value === null) return null;
  var text = String(value).trim().replace(/\s+/g, "");
  if (!text || !DECIMAL_RE.test(text)) return null;
  var n = parseFloat(text.replace(",", "."));
  if (isNaN(n) || n < 0) return null;  // отрицателно кол-во/цена/тегло няма смисъл тук
  return n;
}

// Запазено старо име (ползвано другаде в тази секция) — same function.
function invoiceNumber(value) { return parseDecimal(value); }

function invoiceFmt(value, decimals) {
  if (value === null) return "";
  var text = value.toFixed(decimals === undefined ? 2 : decimals);
  if (text.indexOf(".") >= 0) text = text.replace(/0+$/, "").replace(/\.$/, "");
  return text || "0";
}

// ---------------------------------------------------------------- точна
// парична аритметика (BigInt, без двоично приближение на float) — одит,
// находка С1: IEEE754 double смята 0.145 като 0.1449999999999999..., затова
// обикновено `(qty*price).toFixed(2)` закръгля НАДОЛУ вместо очакваното
// "училищно" закръгляне нагоре при .5 (напр. 7×0.145 → "1.01" вместо 1.02).
// Тук умножаваме directно суровите текстови низове като цели числа
// (мащабирани с 10^decimals), СЪЩИЯТ резултат, който сървърът смята с
// decimal.Decimal (appcore._parse_decimal_exact/_fmt_money) — за да не се
// разминават живата сума на екрана и готовата фактура.
// Одит (02.09.2026, десети одит, находка №1, ВИСОКА): допълването беше с
// ФИКСИРАН литерал от 10 нули — `(fracPart + "0000000000").slice(0, scale)`.
// При scale > 10 срезът връща по-малко от `scale` цифри и стойността излиза
// мащабирана с 10^10 вместо с 10^scale, тоест разделена на 10^(scale-10).
// `multiplyDecimalScaled`/`scaleDecimalToBigInt` викат с точния мащаб на
// самата стойност, затова там дефектът спи; но `sumRawDecimals` НАРОЧНО
// премащабира всяка стойност до maxScale на колоната — един-единствен ред с
// повече от 10 знака трови ЦЯЛАТА колона. А такъв ред не е хипотетичен:
// `_cellstr` в двата вносителя на Excel връщаше суровия IEEE754 запис, тоест
// клетка с формула даваше „2.9000000000000004“ (16 знака). Проверено с
// изпълнение: колона 2.9000000000000004 + 10 + 5 показваше на екрана 2.900015,
// а издадената карта, PDF-ът и Excel — 17.9 (appcore.pallet_total_qty).
// Засегнати бяха и трите живи суми: „Общ брой“ на палетната карта,
// „Сбор от редовете“ на опаковъчния лист и „Общо количество“ на фактурата.
function _scaledBigInt(text, scale) {
  var dot = text.indexOf(".");
  var intPart = dot >= 0 ? text.slice(0, dot) : text;
  var fracPart = dot >= 0 ? text.slice(dot + 1) : "";
  if (fracPart.length < scale) {
    fracPart += new Array(scale - fracPart.length + 1).join("0");
  } else {
    fracPart = fracPart.slice(0, scale);
  }
  return BigInt((intPart || "0") + fracPart);
}

/** Умножение на два СУРОВИ текстови входа (директно от полетата на реда,
 *  НЕ през parseFloat) — връща BigInt, мащабирано с 10^decimals,
 *  закръглено ROUND_HALF_UP, или null ако някой от двата текста не е
 *  валидно неотрицателно десетично число. */
function multiplyDecimalScaled(rawA, rawB, decimals) {
  var target = decimals === undefined ? 2 : decimals;
  var textA = String(rawA == null ? "" : rawA).trim().replace(/\s+/g, "");
  var textB = String(rawB == null ? "" : rawB).trim().replace(/\s+/g, "");
  if (!DECIMAL_RE.test(textA) || !DECIMAL_RE.test(textB)) return null;
  if (textA.charAt(0) === "-" || textB.charAt(0) === "-") return null;
  var na = textA.replace(",", "."), nb = textB.replace(",", ".");
  var scaleA = na.indexOf(".") >= 0 ? na.length - na.indexOf(".") - 1 : 0;
  var scaleB = nb.indexOf(".") >= 0 ? nb.length - nb.indexOf(".") - 1 : 0;
  var product = _scaledBigInt(na, scaleA) * _scaledBigInt(nb, scaleB);
  var scale = scaleA + scaleB;
  if (scale > target) {
    var divisor = 10n ** BigInt(scale - target);
    product = (product + divisor / 2n) / divisor;  // ROUND_HALF_UP (неотрицателни числа)
  } else if (scale < target) {
    product = product * (10n ** BigInt(target - scale));
  }
  return product;
}

/** Одит (19.08.2026, находка №9): една ЕДИНИЧНА десетична стойност като
 *  мащабиран BigInt, със същото ROUND_HALF_UP закръгляне като
 *  multiplyDecimalScaled. Нужна е за СУМАРНИТЕ количества/тегла, които
 *  досега минаваха през parseFloat + Math.round/toFixed — три различни
 *  режима на закръгляне между палетния екран, фактурния екран и Python,
 *  тоест едно число на екрана и друго в издадения документ. */
function scaleDecimalToBigInt(raw, decimals) {
  var target = decimals === undefined ? 3 : decimals;
  var text = String(raw == null ? "" : raw).trim().replace(/\s+/g, "");
  if (!DECIMAL_RE.test(text)) return null;
  if (text.charAt(0) === "-") return null;  // отрицателните се пропускат, както в Python
  var n = text.replace(",", ".");
  var scale = n.indexOf(".") >= 0 ? n.length - n.indexOf(".") - 1 : 0;
  var scaled = _scaledBigInt(n, scale);
  if (scale > target) {
    var divisor = 10n ** BigInt(scale - target);
    scaled = (scaled + divisor / 2n) / divisor;  // ROUND_HALF_UP (неотрицателни)
  } else if (scale < target) {
    scaled = scaled * (10n ** BigInt(target - scale));
  }
  return scaled;
}

/** Сумата на няколко вече мащабирани BigInt стойности (multiplyDecimalScaled),
 *  форматирана като десетичен текст с `decimals` знака.
 *
 *  `trimZeros` (одит 19.08.2026, находка №45): маха завършващите нули, за
 *  да съвпада с appcore._fmt_amount_exact — цялото приложение показва
 *  количества/тегла като „6.25“, а живата сума под таблицата с редове
 *  единствена изписваше „6.250“. За ПАРИ се ползва БЕЗ този флаг
 *  (счетоводно „1234.50 €“, не „1234.5 €“). */
function formatScaledSum(scaledValues, decimals, trimZeros) {
  var target = decimals === undefined ? 2 : decimals;
  var sum = 0n;
  var any = false;
  scaledValues.forEach(function (v) {
    if (v !== null && v !== undefined) { sum += v; any = true; }
  });
  if (!any) return "";
  var s = sum.toString().padStart(target + 1, "0");
  var intStr = s.slice(0, s.length - target) || "0";
  var fracStr = target > 0 ? s.slice(s.length - target) : "";
  var out = fracStr ? intStr + "." + fracStr : intStr;
  if (trimZeros && out.indexOf(".") >= 0) {
    out = out.replace(/0+$/, "").replace(/\.$/, "");
  }
  return out || "0";
}

/** Одит (29.08.2026, находка №5): сума на КОЛОНА сурови стойности с точно
 *  същия ред на операциите като сървъра — сумиране с ПЪЛНА точност и
 *  закръгляне САМО НАКРАЯ.
 *
 *  Разликата има значение: за редовите ПРОИЗВЕДЕНИЯ (цена = кол.×ед.цена,
 *  тегло) и двете страни съзнателно закръглят всеки ред и после сумират —
 *  защото на бланката се вижда всеки ЗАКРЪГЛЕН ред и общото трябва да е
 *  сборът на видимите редове. Но за проста колонна сума (общо количество,
 *  опаковъчни нето/бруто/обем) бланката показва въведеното КАКТО Е, тоест
 *  няма закръглен ред, към който да се равняваме — там авторитетът е
 *  сървърът (appcore.pallet_total_qty/packing_sum/invoice_totals), който
 *  трупа decimal.Decimal с пълна точност и квантува веднъж накрая.
 *
 *  Досега JS закръгляше ВСЯКА стойност на 3 знака преди сумата, затова два
 *  реда по „1.2345“ даваха 2.470 на екрана и 2.469 на издадения документ,
 *  в Excel и в PDF — операторът виждаше едно, а официалната бланка твърдеше
 *  друго (проверено с изпълнение). */
function sumRawDecimals(rawValues, decimals, trimZeros) {
  var target = decimals === undefined ? 3 : decimals;
  var parsed = [];
  var maxScale = 0;
  (rawValues || []).forEach(function (raw) {
    var text = String(raw == null ? "" : raw).trim().replace(/\s+/g, "");
    if (!DECIMAL_RE.test(text)) return;
    if (text.charAt(0) === "-") return;  // отрицателните се пропускат, както в Python
    var n = text.replace(",", ".");
    var scale = n.indexOf(".") >= 0 ? n.length - n.indexOf(".") - 1 : 0;
    if (scale > maxScale) maxScale = scale;
    parsed.push(n);
  });
  if (!parsed.length) return "";
  /* Сумата се трупа при НАЙ-ГОЛЯМАТА срещната точност — нищо не се губи. */
  var sum = 0n;
  parsed.forEach(function (n) { sum += _scaledBigInt(n, maxScale); });
  /* И чак сега — едно-единствено закръгляне ROUND_HALF_UP до target знака,
     точно както Decimal.quantize(ROUND_HALF_UP) на сървъра. */
  if (maxScale > target) {
    var divisor = 10n ** BigInt(maxScale - target);
    sum = (sum + divisor / 2n) / divisor;
  } else if (maxScale < target) {
    sum = sum * (10n ** BigInt(target - maxScale));
  }
  return formatScaledSum([sum], target, trimZeros);
}

/** Попълва поле на реда от справочника материали, само ако е ПРАЗНО (или
 *  още държи стойността, попълнена автоматично за предишния код) — вече
 *  въведена ръчно стойност никога не се презаписва автоматично. */
function bindInvoiceMaterialLookup(table, onChanged) {
  var url = table.dataset.lookupUrl;
  var fillField = table.dataset.lookupFill;
  if (!url || !fillField) return;
  // Одит (01.10.2026, P4): палетните карти ползват същия справочник с
  // други колони — Референция (ключ) → Описание (поле description).
  var keyField = table.dataset.lookupKey || "material_code";
  var sourceField = table.dataset.lookupSource || fillField;

  var cache = {};

  function fillRow(tr, code, lookupFailed) {
    var target = tr.querySelector('input[data-field="' + fillField + '"]');
    if (!target) return;
    /* Одит (26.09.2026, находка №4): помним какво е попълнено АВТОМАТИЧНО
       (data-autofilled-value). Досега автоматично попълнената стойност се
       приемаше за ръчна при следваща смяна на кода — поправка на печатна
       грешка MAT-1180 → MAT-1108 оставяше нетото на MAT-1180 (2.5 вместо
       9.75), а във фактурата за Норвегия — чуждото описание. Ако полето
       още държи точно попълненото от предишния код, то се изчиства и се
       попълва наново; ръчно въведеното (различно) печели както досега. */
    var current = target.value.trim();
    var staleCleared = false;
    if (current) {
      if (target.dataset.autofilledValue === undefined ||
          current !== target.dataset.autofilledValue) return;  // ръчното въведено печели
      target.value = "";
      staleCleared = true;
    }
    delete target.dataset.autofilledValue;
    if (staleCleared && onChanged) onChanged();
    // Одит (находка С6, среден риск): преди поправката .catch тук беше
    // НАПЪЛНО празен — при мрежова грешка/изтекла сесия полето просто
    // оставаше празно, неразличимо от "проверихме, материалът наистина
    // няма зададено тегло/описание в справочника" — операторът може да
    // реши второто и да издаде фактура с празно тегло. Тук поне маркираме
    // полето видимо (пунктирана рамка + подсказка при задържане), за да е
    // ясно, че трябва да се провери/попълни РЪЧНО.
    target.classList.remove("lookup-failed");
    target.removeAttribute("title");
    if (lookupFailed) {
      target.classList.add("lookup-failed");
      target.title = t("material_lookup_failed",
        "Проверката в справочника материали не бе успешна " +
        "(мрежова грешка или изтекла сесия) — попълнете стойността ръчно.");
      return;
    }
    var entry = cache[code.toUpperCase()];
    if (entry === undefined) return;
    if (entry && entry[sourceField]) {
      target.value = entry[sourceField];
      target.dataset.autofilledValue = target.value.trim();
      markAutofilled(target);
      /* Одит (01.09.2026, девети одит, находка №16): попълването е ПРОГРАМНО
         (`target.value = ...`), без `input`/`change` — а bindInvoiceTotals
         слуша точно тези две събития. Затова „Общо нето тегло“ под таблицата
         на фактурата за Бразилия оставаше на старата стойност/„—“, докато
         полето видимо мига в зелено с реално тегло от справочника. Същият
         дефектен клас като находки №2/№6 (29.08) и №13 по-горе: стойност,
         наложена програмно, не стига до слушателите. */
      if (onChanged) onChanged();
    }
  }

  table.addEventListener("change", function (e) {
    var input = e.target;
    if (!input.dataset || input.dataset.field !== keyField) return;
    var code = input.value.trim();
    if (!code) return;
    var tr = input.closest("tr");
    var key = code.toUpperCase();
    if (cache[key] !== undefined) { fillRow(tr, code); return; }
    fetchJsonSafe(url + "?code=" + encodeURIComponent(code))
      .then(function (data) {
        cache[key] = data.ok ? data : null;
        /* Одит (01.09.2026, девети одит, находка №15): попълваме само ако
           кодът В РЕДА все още е СЪЩИЯТ, за който е тръгнала заявката.

           Това беше единственият fetch в проекта без защита срещу
           разминат ред на отговорите — bindLiveSearch има seq +
           AbortController, attachClientSearch има seq.

           Сценарий: операторът пише „MAT-1180“ в реда, tab (заявка A),
           веднага се връща, поправя печатната грешка на „MAT-1108“, tab
           (заявка B). B се връща ПЪРВА и е непознат код (нищо не попълва).
           A се връща след нея, вижда полето още празно и попълва теглото
           на MAT-1180, докато в клетката до него пише MAT-1108 — фактурата
           за Бразилия тръгва с тегло на ДРУГ материал, а полето мига в
           зелено като „успешно намерено“. */
        if (currentCodeOf(tr) !== key) return;
        fillRow(tr, code);
      })
      .catch(function () {
        if (currentCodeOf(tr) !== key) return;
        fillRow(tr, code, true);
      });
  });

  /* Текущият (нормализиран) код на материала в реда — или null, ако редът
     вече е премахнат от таблицата. */
  function currentCodeOf(tr) {
    if (!tr || !tr.isConnected) return null;
    var cell = tr.querySelector('input[data-field="' + keyField + '"]');
    return cell ? cell.value.trim().toUpperCase() : null;
  }
}

/** Одит (09.09.2026, подобрение №3): живо търсене за полето с код на
 *  материал в редовете на фактура — досега проверката ставаше едва при
 *  напускане на полето (виж bindInvoiceMaterialLookup по-горе), без
 *  никакво предложение докато операторът пише. Ако кодът не се помни
 *  наизуст (обичайно при справочник с хиляди артикули), единственият път
 *  беше отделен таб към /materials и обратно, с риск от сгрешен код при
 *  ръчно преписване (изтеглено грешно тегло на друг материал).
 *
 *  Ползва вградения <datalist> на браузъра (list="…" на всяко поле за
 *  код) — клавиатурно достъпно по подразбиране, без собствен dropdown UI.
 *  Датолистата се захранва от СЪЩИЯ `/materials/lookup` route, вече
 *  ползван от bindInvoiceMaterialLookup (виж клона `q=` там), само с нов
 *  параметър — не нов endpoint. */
function attachMaterialCodeSearch(table) {
  var url = table.dataset.lookupUrl;
  if (!url) return;

  var datalistId = table.id + "-materials-datalist";
  var datalist = document.getElementById(datalistId);
  if (!datalist) {
    datalist = document.createElement("datalist");
    datalist.id = datalistId;
    table.parentNode.insertBefore(datalist, table);
  }

  var timer = null;
  var seq = 0;
  var lastQuery = null;
  var keyField = table.dataset.lookupKey || "material_code";

  table.addEventListener("input", function (e) {
    var input = e.target;
    if (!input.dataset || input.dataset.field !== keyField) return;
    // list се задава лениво, при първото писане в реда — покрива и редове,
    // добавени по-късно (бутон, Tab, Excel импорт, издърпване от палет),
    // без делегираният слушател тук да зависи от МОМЕНТА на създаване.
    if (input.getAttribute("list") !== datalistId) input.setAttribute("list", datalistId);
    var q = input.value.trim();
    if (q === lastQuery) return;
    lastQuery = q;
    if (timer) clearTimeout(timer);
    if (!q) { datalist.innerHTML = ""; return; }
    timer = setTimeout(function () {
      var mine = ++seq;
      fetchJsonSafe(url + "?q=" + encodeURIComponent(q))
        .then(function (data) {
          if (mine !== seq) return;  // закъснял отговор — вижте attachClientSearch
          datalist.innerHTML = "";
          ((data && data.materials) || []).forEach(function (m) {
            var opt = document.createElement("option");
            opt.value = m.code;
            opt.textContent = m.description
              ? m.code + " — " + m.description : m.code;
            datalist.appendChild(opt);
          });
        })
        .catch(function () { /* тихо — датолистата просто остава непроменена,
          проверката при напускане на полето (bindInvoiceMaterialLookup) си
          важи независимо и си остава крайният предпазител. */ });
    }, CLIENT_SEARCH_DEBOUNCE_MS);
  });
}

/** Живи суми под таблицата — общо количество, обща стойност и (само за
 *  Бразилия, където има колона с тегло) общо нето тегло. */
function bindInvoiceTotals(table, tableApi) {
  var box = document.querySelector('.invoice-totals[data-table="' + table.id + '"]');
  if (!box || !tableApi) return;
  var hasWeight = table.dataset.columns.split(",").indexOf("net_weight") >= 0;

  function update() {
    var items = tableApi.collect();
    // Одит (16.08.2026, находка №43): "Общо количество: 0" се показваше
    // дори когато НИТО един ред няма валидно количество, защото
    // invoiceFmt(0, ...) връща низа "0" (истинска стойност в JS —
    // `"0" || "—"` дава "0", не "—"; само празният низ "" е falsy).
    // hasQtyValue проследява дали поне ЕДИН ред реално е допринесъл —
    // теглото вече не се нуждае от аналогичен флаг (виж находка №17
    // по-долу — formatScaledSum вече връща "" сама, ако няма нито един
    // валиден принос, точно както при цената).
    var hasQtyValue = false;
    var scaledRowPrices = [];
    var scaledRowWeights = [];
    // Одит (19.08.2026, находка №9): и количеството минава през BigInt —
    // виж sumQtyForDisplay по-горе за пълното обяснение.
    // Одит (29.08.2026, находка №5): количеството е проста КОЛОННА сума —
    // сървърът (invoice_totals) я трупа с пълна точност и закръгля веднъж,
    // затова тук пазим суровите текстове и ги подаваме на sumRawDecimals
    // по-долу, вместо да закръгляме всеки ред поотделно. (Цената и теглото
    // са редови ПРОИЗВЕДЕНИЯ и си остават закръглени на ред — така е и на
    // сървъра, и така се равняват на видимите редове на бланката.)
    var rawRowQty = [];
    items.forEach(function (it) {
      var qty = invoiceNumber(it.qty);
      if (qty !== null) { hasQtyValue = true; }
      rawRowQty.push(it.qty);
      // Одит (16.08.2026, находка №17): огледално на цената по-долу —
      // тегло×количество вече минава през СЪЩАТА ТОЧНА (BigInt, не
      // двоичен float) аритметика вместо предишното `(qty*weight).
      // toFixed(3)` — при стойност точно на границата (x.xxx5) JS-кото
      // toFixed и Python-овото форматиране на float МОЖЕХА да закръглят в
      // различни посоки (виж appcore._GRAMS/invoice_row_weight), затова
      // живата сума тук и готовата бланка можеха да покажат различни
      // числа за ЕДНИ И СЪЩИ въведени стойности.
      scaledRowWeights.push(multiplyDecimalScaled(it.qty, it.net_weight, 3));
      // Сумата на цената се трупа от ТОЧНИ (BigInt, не двоичен float) редови
      // произведения — вижте multiplyDecimalScaled по-горе — СЪЩИЯТ резултат,
      // който сървърът смята (appcore.invoice_row_total/invoice_totals),
      // за да не се разминава живата сума тук с готовата бланка.
      scaledRowPrices.push(multiplyDecimalScaled(it.qty, it.unit_price, 2));
    });
    var totalPriceText = formatScaledSum(scaledRowPrices, 2);
    // trimZeros=true (находка №45): „6.25“, не „6.250“ — както навсякъде
    // другаде в приложението и както appcore._fmt_amount_exact на сървъра.
    var totalWeightText = formatScaledSum(scaledRowWeights, 3, true);
    var totalQtyText = sumRawDecimals(rawRowQty, 3, true);
    // Одит (22.08.2026, находка №11): преди тази поправка редът беше
    // `box.innerHTML = parts.join(" · ")`, а самите `parts` се сглобяваха
    // чрез конкатенация на t(…) с "<b>". Числата са безопасни (идват от
    // собствената ни аритметика), но ПРЕВОДИТЕ влизаха в документа като
    // HTML — това беше ЕДИНСТВЕНОТО място в целия файл, където низ от
    // t() стига до innerHTML. Достатъчно е бъдещ турски/английски превод
    // да съдържа „<“ (напр. „< 1 кг“) и изгледът се чупи мълчаливо, а
    // низовете идват от .po файл, който не минава през никаква HTML
    // проверка. Сглобяваме с createElement/textContent, както навсякъде
    // другаде в app.js — теглото/сумата остават в <b>, но като ЕЛЕМЕНТ,
    // не като текст с ъглови скоби.
    var parts = [
      [t("summary_rows", "Редове"), String(items.length)],
      [t("summary_total_qty", "Общо количество"),
       hasQtyValue ? (totalQtyText || "—") : "—"],
      [t("summary_total_value", "Обща стойност"), (totalPriceText || "—") + " €"],
    ];
    if (hasWeight) {
      parts.push([t("summary_total_net", "Общо нето тегло"),
                  (totalWeightText || "—") + " " + t("unit_kg", "кг")]);
    }
    box.textContent = "";
    parts.forEach(function (part, i) {
      if (i) { box.appendChild(document.createTextNode(" · ")); }
      box.appendChild(document.createTextNode(part[0] + ": "));
      var strong = document.createElement("b");
      strong.textContent = part[1];
      box.appendChild(strong);
    });
  }

  table.addEventListener("input", update);
  table.addEventListener("click", function () { setTimeout(update, 0); });
  update();
  return update;
}

/** Етикет на група по поръчка — празната група са редовете без P.O NO. */
/** Пише статус под импортите с цвят по изхода: „ok“ зелено, „err“
 *  червено, без вид — неутрално сиво (напр. „Търсене…“). Виж
 *  .msg-ok/.msg-err в style.css — дотук успех и грешка изглеждаха
 *  еднакво и грешката лесно се пропускаше. */
function setImportMsg(msg, textContent, kind) {
  msg.classList.remove("msg-ok", "msg-err");
  if (kind === "ok") msg.classList.add("msg-ok");
  if (kind === "err") msg.classList.add("msg-err");
  msg.textContent = textContent;
}

function invoicePoLabel(po) {
  return po ? po : t("po_none", "(редове без поръчка №)");
}

/** Показва избор „коя поръчка да заредя“ — сървърът е върнал choose_po,
 *  защото източникът (палетна карта/Excel файл) съдържа редове от НЯКОЛКО
 *  поръчки, а една фактура се издава за ЕДНА (заявка: „във фактури един
 *  номер на поръчка да бъде на една фактура“). loadFn(po) презарежда със
 *  same източник, но само за избраната поръчка. */
function renderInvoicePoChoice(msg, data, loadFn) {
  msg.textContent = "";
  var note = document.createElement("div");
  note.textContent = tf("po_choose",
    "Източникът съдържа {count} различни поръчки — една фактура се издава за ЕДНА поръчка."
    + " Изберете коя да заредите тук; за останалите издайте отделни фактури:",
    { count: data.pos.length });
  msg.appendChild(note);

  var select = document.createElement("select");
  select.style.maxWidth = "340px";
  data.pos.forEach(function (p) {
    var opt = document.createElement("option");
    opt.value = p.po_no;
    opt.textContent = invoicePoLabel(p.po_no) + " — " +
      tfp("po_rows_count_one", "{count} ред", "po_rows_count", "{count} реда",
          { count: p.count });
    select.appendChild(opt);
  });
  var pick = document.createElement("button");
  pick.type = "button";
  pick.className = "btn-secondary btn-small";
  pick.style.marginLeft = "8px";
  pick.textContent = t("po_load", "Зареди тази поръчка");
  pick.addEventListener("click", function () { loadFn(select.value); });

  var rowEl = document.createElement("div");
  rowEl.style.marginTop = "6px";
  rowEl.appendChild(select);
  rowEl.appendChild(pick);
  msg.appendChild(rowEl);
}

/** Съобщението след успешно зареждане + напомняне за останалите поръчки,
 *  които трябва да отидат на отделни фактури. */
function invoiceLoadedMessage(baseText, data) {
  var text = baseText;
  if (data.matched < data.count) {
    text += " " + tf("lookup_partial",
      "Тегло/описание от справочника е намерено за {matched} от тях — останалите попълнете ръчно.",
      { matched: data.matched });
  }
  if (data.remaining && data.remaining.length) {
    var parts = data.remaining.map(function (p) {
      return invoicePoLabel(p.po_no) + " (" +
        tfp("po_rows_count_one", "{count} ред", "po_rows_count", "{count} реда",
            { count: p.count }) + ")";
    });
    text += " " + tf("po_remaining", "ОСТАВАТ ЗА ОТДЕЛНИ ФАКТУРИ: {list}.",
      { list: parts.join(", ") });
  }
  return text;
}

/** Зарежда редовете на издадена палетна карта във фактурата — за разлика
 *  от initPullFromPallet (опаковъчен лист), който добавя един обобщен
 *  ред. При карта с няколко поръчки първо се избира коя (choose_po). Виж
 *  routes_invoices.invoice_pull_pallet за съответствието между колоните. */
function bindInvoicePullPallet(box, tableApi, onChanged) {
  var btn = box.querySelector(".invoice-pull-btn");
  var input = box.querySelector(".invoice-pull-code");
  var msg = box.querySelector(".invoice-pull-msg");
  if (!btn || !input || !tableApi) return;
  var form = btn.closest("form");
  var csrfInput = form ? form.querySelector('[name="csrf_token"]') : null;

  /* Одит (01.09.2026, находка №14): същият пазач като при опаковъчния лист
     (виж initPullFromPallet). Тук цената на дублирането е още по-висока —
     `data.rows.forEach(addRow)` вкарва ЦЯЛАТА палетна карта втори път, тоест
     удвоена стойност и тегло на търговска фактура. */
  var pullInFlight = false;

  function pull(poNo) {
    if (pullInFlight) return;
    var code = input.value.trim();
    if (!code) return;
    pullInFlight = true;
    btn.classList.add("btn-busy");
    setImportMsg(msg, t("searching", "Търсене…"));
    var body = new URLSearchParams();
    body.set("code", code);
    body.set("csrf_token", csrfInput ? csrfInput.value : "");
    if (poNo !== undefined) body.set("po_no", poNo);
    // Одит (04.10.2026, Б6/Д2): „Pallet Number“ — на езика на фактурата.
    if (btn.dataset.docLang) body.set("lang", btn.dataset.docLang);
    fetchJsonSafe(btn.dataset.url, { method: "POST", body: body })
      .then(function (data) {
        if (!data.ok) { setImportMsg(msg, data.error || t("generic_error", "Грешка."), "err"); return; }
        if (data.choose_po) {
          // НЕ чистим input — повторното зареждане чете същия номер оттам.
          setImportMsg(msg, "");
          renderInvoicePoChoice(msg, data, pull);
          return;
        }
        // Одит (04.10.2026, UX-6): без празния начален ред над заредените.
        removeBlankItemRows(document.getElementById(btn.dataset.table));
        data.rows.forEach(function (row) { tableApi.addRow(row); });
        // Одит (04.10.2026, Б3): при няколко карти — „от палетни карти №“.
        var manyCards = /[,…]/.test(String(data.number || ""));
        setImportMsg(msg, invoiceLoadedMessage(
          (manyCards
            ? tf("loaded_from_pallets", "Заредени {count} реда от палетни карти № {number}",
                 { count: data.count, number: data.number })
            : tfp("loaded_from_pallet_one", "Зареден {count} ред от палетна карта № {number}",
                  "loaded_from_pallet", "Заредени {count} реда от палетна карта № {number}",
                  { count: data.count, number: data.number })) +
          (data.loaded_po !== undefined
            ? " " + tf("loaded_for_po", "за поръчка {po}", { po: invoicePoLabel(data.loaded_po) })
            : "") + ".",
          data) + ((data.errors && data.errors.length) ? " " + data.errors.join(" ") : ""),
          (data.errors && data.errors.length) ? "err" : "ok");
        // Одит (13.10.2026, FORMS-UX): ненамерените карти остават в полето.
        input.value = (data.missing || []).join(", ");
        input.focus();
        if (onChanged) onChanged();
        /* Заявка (06.11.2026, BOOK): клиентът на пратката → static/book.js
           (предупреждение „фактурата е за друг клиент“). */
        if (form && data.shipment_clients && typeof CustomEvent === "function") {
          form.dispatchEvent(new CustomEvent("ph:shipment-clients",
            { bubbles: true, detail: { names: data.shipment_clients } }));
        }
      })
      .catch(function (err) {
        setImportMsg(msg, (err && err.sessionExpired)
          ? SESSION_EXPIRED_MSG : t("request_error", "Грешка при заявката."), "err");
      })
      .then(function () {
        pullInFlight = false;
        btn.classList.remove("btn-busy");
      });
  }

  btn.addEventListener("click", function () { pull(); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); pull(); }
  });

  /* Одит (04.10.2026, Б2): „Фактура от тези карти“ (издадените палетни
     карти) — ?pull=<номерата> зарежда редовете на всички карти наведнъж. */
  if (!(form && form.dataset.edit)) {
    var params = null;
    try { params = new URLSearchParams(location.search); } catch (e) { params = null; }
    var preset = params && params.get("pull");
    if (preset) {
      input.value = preset;
      pull();
      dropQueryParams(["pull"]);
    }
  }
}

/** Зарежда редове от Excel файл — СЪЩИЯТ файлов формат като импорта в
 *  палетната карта. Качва се през fetch, а не с обикновен submit на
 *  формата, защото формата на фактурата вече съдържа въведени данни
 *  (получател, номер, редове), които обикновен submit към друг адрес би
 *  загубил. Виж routes_invoices.invoice_import_items. */
/* Одит (05.09.2026, подобрение): пренася вече въведените данни от основната
   форма към ОТДЕЛНАТА форма за качване на Excel. Двете са съседни <form>-и
   на една страница, тоест браузърът изпраща само своята — всичко въведено в
   другата се губеше при качването. Полетата се четат в момента на изпращане,
   за да носят и последната промяна. */
function bindCarryOverForms() {
  Array.prototype.forEach.call(
    document.querySelectorAll("form[data-carry-from][data-carry-fields]"),
    function (form) {
      form.addEventListener("submit", function () {
        var source = document.getElementById(form.dataset.carryFrom);
        if (!source) return;
        form.dataset.carryFields.split(",").forEach(function (name) {
          name = name.trim();
          if (!name) return;
          var src = source.querySelector('[name="' + name + '"]');
          if (!src) return;
          var hidden = form.querySelector('input[type="hidden"][name="' + name + '"]');
          if (!hidden) {
            hidden = document.createElement("input");
            hidden.type = "hidden";
            hidden.name = name;
            form.appendChild(hidden);
          }
          hidden.value = src.value || "";
        });
      });
    });
}


function bindInvoiceExcelImport(box, tableApi, onChanged) {
  var btn = box.querySelector(".invoice-excel-btn");
  var input = box.querySelector(".invoice-excel-file");
  var msg = box.querySelector(".invoice-excel-msg");
  if (!btn || !input || !tableApi) return;
  var form = btn.closest("form");
  var csrfInput = form ? form.querySelector('[name="csrf_token"]') : null;

  /* Одит (03.09.2026, находка №16): пазач срещу повторно натискане, докато
     заявката лети (два клика → редовете влизат ДВА ПЪТИ). */
  var loadInFlight = false;

  function load(poNo, fromCache) {
    if (loadInFlight) return;
    var useFile = !fromCache && input.files && input.files.length;
    if (!useFile && !(fromCache && cacheData)) {
      setImportMsg(msg, t("pick_xlsx_first", "Първо изберете .xlsx файл."), "err");
      return;
    }
    loadInFlight = true;
    var busyBtn = fromCache && panel ? panel.querySelector(".invoice-excel-load-po") : btn;
    busyBtn.classList.add("btn-busy");
    setImportMsg(msg, t("loading", "Зареждане…"));
    var body = new FormData();
    if (useFile) body.append("excel_file", input.files[0]);
    else body.append("use_cache", "1");
    body.append("csrf_token", csrfInput ? csrfInput.value : "");
    if (poNo !== undefined) body.append("po_no", poNo);
    fetchJsonSafe(btn.dataset.url, { method: "POST", body: body })
      .then(function (data) {
        if (!data.ok) { setImportMsg(msg, data.error || t("generic_error", "Грешка."), "err"); return; }
        if (data.cache && panel) {
          cacheData = data.cache;
          input.value = "";
          renderCache();
        }
        if (data.choose_po) {
          if (data.cache && panel) {
            setImportMsg(msg, panel.dataset.tChosen, "ok");
            if (poSelect) poSelect.focus();
          } else {
            // НЕ чистим input — повторното зареждане праща същия файл.
            setImportMsg(msg, "");
            renderInvoicePoChoice(msg, data, function (po) { load(po); });
          }
          return;
        }
        data.rows.forEach(function (row) { tableApi.addRow(row); });
        var loadedText = invoiceLoadedMessage(
          tfp("loaded_from_file_one", "Зареден {count} ред от „{filename}“",
              "loaded_from_file", "Заредени {count} реда от „{filename}“",
             { count: data.count, filename: data.filename }) +
          (data.loaded_po !== undefined
            ? " " + tf("loaded_for_po", "за поръчка {po}", { po: invoicePoLabel(data.loaded_po) })
            : "") + ".",
          data);
        // Одит (16.08.2026, находка №18): предупрежденията от сървъра се
        // добавят към съобщението, вместо да се губят тихо.
        if (data.warnings && data.warnings.length) {
          loadedText += " " + data.warnings.join(" ");
        }
        setImportMsg(msg, loadedText, "ok");
        input.value = "";
        if (onChanged) onChanged();
      })
      .catch(function (err) {
        setImportMsg(msg, (err && err.sessionExpired)
          ? SESSION_EXPIRED_MSG : t("request_error", "Грешка при заявката."), "err");
      })
      .then(function () {
        loadInFlight = false;
        busyBtn.classList.remove("btn-busy");
      });
  }

  /* Заявка (16.11.2026): „като се зареди файл от Excel във фактури да остава
     зареден и само да се избира съответната поръчка“ — сървърът помни
     последния файл (invoice_import_cache.py); тук е панелът „Запомнен файл“
     с избор на поръчка. Текстовете идват от data-t-* (_invoice_macros.html). */
  var panel = box.querySelector(".invoice-excel-cached");
  var poSelect = panel ? panel.querySelector(".invoice-excel-po") : null;
  var cacheData = null;
  if (panel) {
    try { cacheData = JSON.parse(panel.getAttribute("data-cache") || "{}"); } catch (e) { cacheData = null; }
    if (!cacheData || !cacheData.pos || !cacheData.pos.length) cacheData = null;
  }
  function fill(template, values) {
    return String(template || "").replace(/\{(\w+)\}/g, function (m, key) {
      return values[key] !== undefined ? values[key] : m;
    });
  }
  function renderCache() {
    if (!panel || !poSelect) return;
    panel.hidden = !cacheData;
    if (!cacheData) return;
    panel.querySelector("[data-cache-label]").textContent = fill(panel.dataset.tLabel, {
      filename: cacheData.filename, date: cacheData.uploaded_at, count: cacheData.pos.length });
    var keep = poSelect.value;
    poSelect.textContent = "";
    var firstOpen = null;
    cacheData.pos.forEach(function (p) {
      var opt = document.createElement("option");
      opt.value = p.po_no;
      var text = invoicePoLabel(p.po_no) + " — " +
        tfp("po_rows_count_one", "{count} ред", "po_rows_count", "{count} реда", { count: p.count });
      if (p.invoiced && p.invoiced.length) {
        text += " · ✓ " + fill(panel.dataset.tInvoiced, { numbers: p.invoiced.join(", ") });
      } else if (firstOpen === null) {
        firstOpen = p.po_no;
      }
      opt.textContent = text;
      poSelect.appendChild(opt);
    });
    var values = cacheData.pos.map(function (p) { return p.po_no; });
    // Подразбира се първата поръчка без издадена фактура.
    poSelect.value = values.indexOf(keep) >= 0 && keep !== "" ? keep : (firstOpen !== null ? firstOpen : values[0]);
  }

  btn.addEventListener("click", function () { load(); });
  if (panel && poSelect) {
    panel.querySelector(".invoice-excel-load-po").addEventListener("click", function () {
      load(poSelect.value, true);
    });
    panel.querySelector(".invoice-excel-forget").addEventListener("click", function () {
      var body = new FormData();
      body.append("csrf_token", csrfInput ? csrfInput.value : "");
      fetchJsonSafe(panel.dataset.clearUrl, { method: "POST", body: body })
        .then(function (data) {
          if (!data.ok) return;
          cacheData = null;
          renderCache();
          setImportMsg(msg, panel.dataset.tForgotten, "ok");
        })
        .catch(function () {
          setImportMsg(msg, t("request_error", "Грешка при заявката."), "err");
        });
    });
    renderCache();
  }
}

/** Избор от адресната книга за фактури — попълва И блока за доставка
 *  (Consignee), И блока за фактуриране (Bill To) наведнъж, защото записът
 *  пази и двата адреса (виж invoice_clients_module). */
/* Одит (05.09.2026, находка №12): търсачка над падащия списък с адресната
   книга ЗА ФАКТУРИ — огледална на attachClientSearch за общата книга.

   Формата вграждаше ЦЯЛАТА книга в HTML-а: измерено 357 KB при 500 записа и
   1 103 KB при 2 000, на всяко отваряне. Общата адресна книга получи таван
   и сървърно търсене на 19.08 (находка №25); тази остана непокрита — същият
   повтарящ се дефектен клас в проекта.

   Търсачката се появява САМО когато има какво да се търси (вградените са
   по-малко от общия брой), тоест при типична инсталация нищо не се променя.
   `entries` се допълва на място, за да може попълването на двата адресни
   блока след избор да работи и за намерените сървърно записи. */
function attachInvoiceClientSearch(select, entries) {
  var total = parseInt(select.dataset.total, 10);
  var url = select.dataset.lookupUrl;
  if (!url || !isFinite(total) || total <= entries.length) return;

  var box = document.createElement("div");
  box.style.margin = "0 0 6px";
  var input = document.createElement("input");
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = t("invoice_client_search_placeholder",
    "Търсене в адресната книга за фактури…");
  input.setAttribute("aria-label", input.placeholder);
  /* Enter тук значи „покажи намереното“, не „издай фактурата“ — същата
     причина като при attachClientSearch (находка №2 от 31.08). */
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") e.preventDefault();
  });
  var status = document.createElement("div");
  status.setAttribute("aria-live", "polite");
  status.style.cssText = "color:var(--fg-soft);font-size:12.5px;margin-top:4px";

  function partialText() {
    return tf("invoice_client_search_partial",
      "Показани са първите {shown} от {total} записа — напишете няколко букви, за да намерите останалите.",
      { shown: entries.length, total: total });
  }
  status.textContent = partialText();
  box.appendChild(input);
  box.appendChild(status);
  select.parentNode.insertBefore(box, select);

  var placeholder = select.options.length ? select.options[0] : null;
  var timer = null;
  var seq = 0;

  function renderOptions(list) {
    var keep = select.value;
    select.innerHTML = "";
    if (placeholder) select.appendChild(placeholder);
    list.forEach(function (e) {
      var opt = document.createElement("option");
      opt.value = e.id;
      opt.textContent = invoiceClientLabel(e);
      select.appendChild(opt);
    });
    select.value = keep;
    if (!select.value && placeholder) select.value = placeholder.value;
  }

  function mergeEntries(list) {
    var byId = {};
    entries.forEach(function (e) { byId[e.id] = true; });
    list.forEach(function (e) { if (!byId[e.id]) entries.push(e); });
  }

  input.addEventListener("input", function () {
    var q = input.value.trim();
    if (timer) clearTimeout(timer);
    if (!q) {
      seq++;
      renderOptions(entries.slice(0, total));
      status.textContent = partialText();
      return;
    }
    status.textContent = t("searching", "Търсене…");
    timer = setTimeout(function () {
      var mine = ++seq;
      fetchJsonSafe(url + "?q=" + encodeURIComponent(q))
        .then(function (data) {
          if (mine !== seq) return;   // закъснял отговор от старо търсене
          var list = (data && data.clients) || [];
          mergeEntries(list);
          renderOptions(list);
          if (!list.length) {
            status.textContent = t("invoice_client_search_none",
              "Няма намерени записи по това търсене.");
          } else if (data.truncated) {
            status.textContent = tf("client_search_truncated",
              "Показани са първите {count} съвпадения — уточнете търсенето.",
              { count: list.length });
          } else {
            status.textContent = tf("client_search_found",
              "Намерени: {count}", { count: list.length });
          }
        })
        .catch(function (err) {
          if (mine !== seq) return;
          status.textContent = err && err.sessionExpired
            ? SESSION_EXPIRED_MSG
            : t("client_search_failed",
                "Търсенето не успя (бавна или прекъсната връзка) — опитайте пак.");
        });
    }, 300);
  });
}


/* Одит (04.10.2026, Б10/Д4): в менюто се виждаше само краткото име на
   записа („WEG BR“) — лесно се избира грешният клиент. Показваме и пълното
   име на фирмата (за доставка, иначе за фактуриране), ако е различно —
   същото като <option>-ите от сървъра (_invoice_macros.html). */
function invoiceClientLabel(e) {
  var name = (e && e.name) || "";
  var full = ((e && (e.delivery_name || e.billing_name)) || "").trim();
  return full && full !== name.trim() ? name + " — " + full : name;
}

function bindInvoiceClientSelect(form) {
  var select = form.querySelector(".invoice-client-select");
  if (!select) return;
  var entries = [];
  try { entries = JSON.parse(select.dataset.entries || "[]"); } catch (e) { entries = []; }
  attachInvoiceClientSearch(select, entries);

  select.addEventListener("change", function () {
    var id = parseInt(select.value, 10);
    var entry = entries.find(function (e) { return e.id === id; });
    // Дребни (одит): СЪЩИЯТ проблем като bindClientSelect по-горе — при
    // празен избор (parseInt("",10)=NaN, entry не се намира) кодът
    // преди поправката просто спираше, оставяйки данните на ПРЕДИШНО
    // избрания клиент от адресната книга видимо попълнени във фактурата.
    var map = entry ? {
      consignee_name: entry.delivery_name,
      consignee_address: entry.delivery_address,
      consignee_phone: entry.delivery_phone,
      billto_name: entry.billing_name,
      billto_address: entry.billing_address,
      billto_phone: entry.billing_phone
    } : {
      consignee_name: "", consignee_address: "", consignee_phone: "",
      billto_name: "", billto_address: "", billto_phone: ""
    };
    Object.keys(map).forEach(function (name) {
      var el = form.querySelector('[name="' + name + '"]');
      if (el) {
        el.value = map[name] || "";
        if (el.value) markAutofilled(el);
      }
    });
    /* Одит (04.10.2026, UX-5): запис само с данни за фактуриране оставяше
       „Получател“ празен, а задължителното поле спираше „Издай“ без видима
       причина. Празният получател се попълва от Bill To. */
    if (entry) copyInvoiceParty(form, "billto", "consignee", true);
  });
}

/* Копира фирма/адрес/телефон между блоковете „Получател“ и „Bill To“;
   onlyIfEmpty — само ако името на целевия блок е празно. */
function copyInvoiceParty(form, from, to, onlyIfEmpty) {
  var toName = form.querySelector('[name="' + to + '_name"]');
  var fromName = form.querySelector('[name="' + from + '_name"]');
  if (!toName || !fromName) return false;
  if (onlyIfEmpty && (toName.value.trim() || !fromName.value.trim())) return false;
  ["name", "address", "phone"].forEach(function (part) {
    var src = form.querySelector('[name="' + from + "_" + part + '"]');
    var dst = form.querySelector('[name="' + to + "_" + part + '"]');
    if (src && dst) {
      dst.value = src.value;
      if (dst.value) markAutofilled(dst);
    }
  });
  return true;
}

function bindCopyBillToToConsignee(form) {
  var btn = document.getElementById("copy-billto-to-consignee-btn");
  if (!btn) return;
  btn.addEventListener("click", function () { copyInvoiceParty(form, "billto", "consignee", false); });
}

/* Одит (04.10.2026, UX-4): ръчно въведен код на материал с малки букви
   оставаше с малки на фактурата, а Excel импортът го нормализира — сега
   кодът се нормализира (без интервали в краищата, главни букви) още при
   въвеждане и още веднъж преди изпращане. Регистрира се ПРЕДИ справочника,
   за да търси той вече нормализирания код. */
function bindMaterialCodeNormalize(table) {
  var key = table.dataset.lookupKey || "material_code";
  function norm(input) {
    var v = input.value.trim().toUpperCase();
    if (v !== input.value) input.value = v;
  }
  table.addEventListener("change", function (e) {
    if (e.target && e.target.dataset && e.target.dataset.field === key) norm(e.target);
  });
  var form = table.closest("form");
  if (form) {
    form.addEventListener("submit", function () {
      Array.prototype.forEach.call(table.querySelectorAll('input[data-field="' + key + '"]'), norm);
    }, true);
  }
}

/* Одит (04.10.2026, UX-11): отрицателни „Брой колети“ (ЧМР) и
   „Допълнителни разходи“ (товарителница) минаваха без дума. Полетата с
   data-nonneg отказват отрицателно число със стандартното съобщение на
   браузъра (като min="0"), без да сменят типа си (стари документи може да
   пазят текст в тях). */
/* Одит (04.10.2026, Б2): „Опаковъчен лист от тези карти“ подава получателя
   и номера на поръчката в адреса. Попълват се САМО изброените в
   data-query-prefill полета, само на нов документ и само ако са празни;
   после параметрите се махат от адреса (F5 не ги прилага повторно). */
function initQueryPrefill(form) {
  var allowed = (form.dataset.queryPrefill || "").split(",").filter(Boolean);
  if (!allowed.length || form.dataset.edit) return;
  var params = null;
  try { params = new URLSearchParams(location.search); } catch (e) { return; }
  var used = [];
  allowed.forEach(function (name) {
    var value = params.get(name);
    if (value === null) return;
    used.push(name);
    var el = form.querySelector('[name="' + name + '"]');
    if (el && !el.value.trim() && value.trim()) { el.value = value; markAutofilled(el); }
  });
  if (used.length) {
    restoreClientSelects(form);
    dropQueryParams(used);
  }
}

/* Одит (04.10.2026, Б5): прегледът след импорт (pallet_bulk_review.html)
   искаше височина, размер и вид опаковка ПООТДЕЛНО за всяка карта — при 20
   палета това са 60 полета, обикновено с еднакви стойности. „Попълни за
   всички“ прилага попълнените от трите полета към всяка карта (празно поле
   = без промяна); след това всяка карта си остава редактируема поотделно. */
function initBulkFillAll() {
  var box = document.getElementById("bulk-fill-all");
  var form = document.getElementById("bulk-form");
  if (!box || !form) return;
  var btn = box.querySelector("[data-fill-apply]");
  var msg = box.querySelector("[data-fill-msg]");
  if (!btn) return;
  btn.addEventListener("click", function () {
    var applied = 0;
    Array.prototype.forEach.call(box.querySelectorAll("[data-fill]"), function (src) {
      var value = (src.value || "").trim();
      if (!value || value === "__other__") return;
      var field = src.dataset.fill;
      Array.prototype.forEach.call(form.querySelectorAll('[name^="' + field + '_"]'), function (el) {
        if (!/_\d+$/.test(el.name) || el.name !== field + "_" + el.name.split("_").pop()) return;
        if (el.tagName === "SELECT") injectAndSelectOption(el, value); else el.value = value;
        // PALLET-7: „input“ — нетото на картата следва новото бруто (bindPalletNetAuto).
        if (el.tagName === "INPUT") el.dispatchEvent(new Event("input", { bubbles: true }));
        markAutofilled(el);
        applied++;
      });
    });
    if (msg) {
      msg.textContent = applied
        ? tf("fill_all_done", "Приложено към всички карти ({count} полета).", { count: applied })
        : t("fill_all_empty", "Попълнете поне едно от полетата отляво.");
    }
  });
}

function initNonNegativeFields(form) {
  Array.prototype.forEach.call(form.querySelectorAll("input[data-nonneg]"), function (input) {
    function check() {
      var v = input.value.trim();
      var negative = /^-\s*\d/.test(v) && !/^-\s*0*([.,]0*)?$/.test(v);
      input.setCustomValidity(negative
        ? t("negative_not_allowed", "Стойността не може да е отрицателна.") : "");
      return !negative;
    }
    input.addEventListener("input", check);
    input.addEventListener("change", function () { if (!check()) input.reportValidity(); });
    check();
  });
}

/** Копира данните на получателя в блока „Bill To“ — обичайният случай е
 *  фактурата да се плаща от същата фирма (виж образците, където двата
 *  блока често съвпадат). */
function bindCopyConsigneeToBillTo(form) {
  var btn = document.getElementById("copy-consignee-to-billto-btn");
  if (!btn) return;
  btn.addEventListener("click", function () {
    [["consignee_name", "billto_name"],
     ["consignee_address", "billto_address"],
     ["consignee_phone", "billto_phone"]].forEach(function (pair) {
      var from = form.querySelector('[name="' + pair[0] + '"]');
      var to = form.querySelector('[name="' + pair[1] + '"]');
      if (from && to) to.value = from.value;
    });
  });
}

function initInvoiceForm(form, itemsTables) {
  var tables = form.querySelectorAll("table.invoice-items");
  if (!tables.length) return;
  bindCopyConsigneeToBillTo(form);
  bindCopyBillToToConsignee(form);
  bindInvoiceClientSelect(form);
  Array.prototype.forEach.call(tables, function (table) {
    var tableApi = itemsTables[table.id];
    bindMaterialCodeNormalize(table);
    /* bindInvoiceTotals ПЪРВО — връща `update`, който справочникът ползва,
       за да преизчисли живите суми след програмно попълване (находка №16). */
    var update = bindInvoiceTotals(table, tableApi);
    bindInvoiceMaterialLookup(table, update);
    attachMaterialCodeSearch(table);
    var pullBtn = form.querySelector('.invoice-pull-btn[data-table="' + table.id + '"]');
    if (pullBtn) bindInvoicePullPallet(pullBtn.closest(".card"), tableApi, update);
    var excelBtn = form.querySelector('.invoice-excel-btn[data-table="' + table.id + '"]');
    if (excelBtn) bindInvoiceExcelImport(excelBtn.closest(".card"), tableApi, update);
  });
}

// ---------------------------------------------------------------- предупреждение за автоматичен рестарт (В6)
// Одит (находка В6, висок риск): автоматичното обновяване преди тази
// поправка рестартираше програмата (os._exit) без НИКАКВО предупреждение
// — потребител, попълващ форма в момента, губеше всичко незапазено.
// Сървърът вече изчаква updater.AUTO_RESTART_WARNING_SECONDS, преди
// реално да рестартира; тук показваме видим (не блокиращ) банер с
// обратно броене, за да има потребителят шанс да довърши/запази.
function initPendingRestartBanner() {
  var banner = document.getElementById("pending-restart-banner");
  var textEl = document.getElementById("pending-restart-text");
  if (!banner || !textEl) return;

  var secondsLeft = null;
  var pollTimer = null;

  function render() {
    if (secondsLeft === null) { banner.style.display = "none"; return; }
    banner.style.display = "flex";
    textEl.textContent = tf("pending_restart",
      "Програмата ще се рестартира автоматично след {seconds} сек. поради обновяване —"
      + " запазете текущата си работа.", { seconds: Math.max(0, secondsLeft) });
  }

  function poll() {
    fetch("/update/pending-restart", {credentials: "same-origin"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        secondsLeft = (data && data.pending) ? data.seconds_left : null;
        render();
      })
      .catch(function () { /* мълчаливо — банерът просто не се обновява този път */ });
  }

  // Първоначалната стойност идва СЪРВЪРНО рендирана (без забавяне при
  // презареждане на страница по средата на изчакването) — вижте
  // data-pending на банера в base.html; полингът поема нататъшното
  // обратно броене и покрива случая на потребител, останал на една и
  // съща страница през целия прозорец на предупреждението.
  // Одит (13.10.2026, S3): от атрибут, не от вграден <script> (CSP).
  var initialPending = null;
  try { initialPending = JSON.parse(banner.getAttribute("data-pending") || "null"); } catch (e) {}
  if (initialPending) {
    secondsLeft = initialPending.seconds_left;
    render();
  }
  pollTimer = setInterval(poll, 15000);
  if (secondsLeft === null) poll();
  // Одит (16.08.2026, находка №41): преди тази поправка тук стоеше
  // window.addEventListener("beforeunload", ...) само за да спре
  // setInterval при напускане на страницата — БЕЗУСЛОВНО регистриран
  // beforeunload listener обаче прави страницата НЕГОДНА за browser back-
  // forward cache (bfcache) в повечето съвременни браузъри (Chrome/Edge
  // изрично документират това), дори когато listener-ът НЕ вика
  // preventDefault()/не показва диалог за потвърждение — самото му
  // присъствие е достатъчно. Практическата полза от clearInterval тук е
  // нулева: при истинско напускане на страницата ЦЕЛИЯТ JS контекст (вкл.
  // самия таймер) се унищожава от браузъра, независимо дали сме го
  // "спрели" ръчно — премахнат е изцяло, вместо да плащаме цената на
  // изгубения bfcache за несъществуваща полза.
}

/* ============================================================================
   ДВИЖЕНИЕ И ГРАФИКА (одит 13.10.2026, Г1–Г3, П11)
   ----------------------------------------------------------------------------
   Всичко тук е прогресивно подобрение: без JS програмата работи както преди.
   Времената на CSS анимациите са в style.css (жетоните --dur-*); тук е само
   поведението. prefers-reduced-motion се уважава (без броене, без плавно
   превъртане).
   ========================================================================== */
function prefersReducedMotion() {
  return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

function sessionJson(key, value) {
  // sessionStorage може да хвърли (частен режим, забранено хранилище) —
  // тогава просто няма памет между страниците.
  try {
    if (value === undefined) return JSON.parse(window.sessionStorage.getItem(key) || "null");
    window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch (e) { /* без памет */ }
  return null;
}

/* Г2: лента за прогрес горе при навигация по линк/изпращане на форма към
   същия адрес. Класът се слага чак след 150ms — бързите локални преходи не
   мигат изобщо. НЕ се показва за: прихванати събития (defaultPrevented —
   модал за потвърждение, живо търсене), изтегляния (download, data-pdf-export,
   .pdf/.xlsx/export./attachments — страницата не се сменя и лентата би
   увиснала), target=_blank и кликове с модификатор (нов раздел). */
var NAV_PROGRESS_DELAY_MS = 150;
var NAV_DOWNLOAD_RE = /\/export\.|\.(pdf|xlsx|xls|csv|zip|svg|png|jpe?g)(?:[?#]|$)|\/download|\/attachments\/\d+(?:[?#]|$)|\/logo\.img/i;

function initNavProgress() {
  if (!document.body || document.getElementById("ph-progress")) return;
  var bar = document.createElement("div");
  bar.id = "ph-progress";
  bar.setAttribute("aria-hidden", "true");
  document.body.appendChild(bar);
  var timer = null;

  function stop() {
    clearTimeout(timer);
    timer = null;
    bar.classList.remove("is-active");
  }
  function start() {
    stop();
    timer = setTimeout(function () {
      void bar.offsetWidth;   // анимацията тръгва отначало
      bar.classList.add("is-active");
    }, NAV_PROGRESS_DELAY_MS);
  }
  function isNavigableUrl(url) {
    if (!url) return false;
    var u;
    try { u = new URL(url, window.location.href); } catch (e) { return false; }
    if (u.origin !== window.location.origin) return false;
    if (!/^https?:$/.test(u.protocol)) return false;
    return !NAV_DOWNLOAD_RE.test(u.pathname + u.search);
  }

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download") ||
        a.hasAttribute("data-pdf-export")) return;
    var href = a.getAttribute("href") || "";
    if (href.charAt(0) === "#" || /^(mailto|tel|javascript):/i.test(href)) return;
    // Само смяна на котвата в същата страница — няма навигация.
    if (a.pathname === window.location.pathname && a.search === window.location.search && a.hash) return;
    if (!isNavigableUrl(a.href)) return;
    // Слушателите след нас (в същата фаза) още могат да откажат събитието.
    setTimeout(function () { if (!e.defaultPrevented) start(); }, 0);
  });
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var submitter = e.submitter;
    var target = (submitter && submitter.getAttribute("formtarget")) || form.getAttribute("target");
    if (target && target !== "_self") return;
    if ((form.getAttribute("method") || "").toLowerCase() === "dialog") return;
    var action = (submitter && submitter.getAttribute("formaction")) || form.getAttribute("action") ||
      window.location.href;
    if (!isNavigableUrl(action)) return;
    setTimeout(function () { if (!e.defaultPrevented) start(); }, 0);
  });
  // „Назад“/„Напред“ от bfcache връща страницата „замразена“ с лентата.
  window.addEventListener("pageshow", stop);
}

/* Одит (15.10.2026, PALLET-8): след издаване/запис документът се отваря в
   изгледа си (/doc/<id>), не в списъка. Подаването на формата оставя бележка
   (sessionStorage, ≤ 2 мин.); ако следващата заредена страница е изгледът на
   документ, той се помни като „последно издаден/записан“ за 10 мин. и
   списъкът му (/docs или /invoices), отворен и от менюто, премигва реда
   веднъж. Само по id; всяка друга страница изчиства бележката. */
var SAVED_DOC_PENDING_KEY = "ph-doc-save-pending";
var SAVED_DOC_KEY = "ph-last-saved-doc";
var SAVED_DOC_PENDING_MS = 2 * 60 * 1000;
var SAVED_DOC_TTL_MS = 10 * 60 * 1000;

function savedDocStorage() {
  try { return window.sessionStorage; } catch (e) { return null; }
}

function initSavedDocMemory() {
  var storage = savedDocStorage();
  if (!storage) return;
  var pending = null;
  try {
    pending = JSON.parse(storage.getItem(SAVED_DOC_PENDING_KEY) || "null");
    storage.removeItem(SAVED_DOC_PENDING_KEY);
  } catch (e) { pending = null; }
  var link = document.querySelector("a[data-doc-list-link][data-doc-id]");
  if (pending && link && Date.now() - (pending.time || 0) < SAVED_DOC_PENDING_MS) {
    try {
      storage.setItem(SAVED_DOC_KEY, JSON.stringify({
        id: link.getAttribute("data-doc-id"),
        list: new URL(link.href, window.location.href).pathname,
        time: Date.now()
      }));
    } catch (e) { /* пълно/забранено хранилище — без памет */ }
  }
  // Формата на документа и „Издай“/„Запази“ от прегледа (лентата .doc-toolbar).
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (e.defaultPrevented || !form || !form.closest) return;
    if (form.id !== "main-doc-form" && !form.closest(".doc-toolbar")) return;
    try { storage.setItem(SAVED_DOC_PENDING_KEY, JSON.stringify({ time: Date.now() })); } catch (e2) {}
  });
}

/* id за премигване от паметта — само на страницата на неговия списък и
   само веднъж (там паметта се изчиства, както и когато е изтекла). */
function takeSavedDocId(hl) {
  var storage = savedDocStorage();
  if (!storage) return null;
  var saved = null;
  try { saved = JSON.parse(storage.getItem(SAVED_DOC_KEY) || "null"); } catch (e) { saved = null; }
  if (!saved || !saved.id) return null;
  var fresh = Date.now() - (saved.time || 0) < SAVED_DOC_TTL_MS;
  var here = saved.list === window.location.pathname;
  if (!fresh || here) {
    try { storage.removeItem(SAVED_DOC_KEY); } catch (e) {}
  }
  return (fresh && here && hl === null) ? String(saved.id) : null;
}

/* Г3: току-що записаният ред. Маршрутите за запис пренасочват към списъка с
   ?hl=<id> (routes_clients/routes_materials/routes_invoices/routes_admin), а
   редовете в списъците носят data-row-id. Редът премигва (1600ms, акцент
   вляво), превърта се до средата, ако е извън екрана, и hl изчезва от адреса
   (презареждане/споделяне не премигва пак). Без познаване по текст. */
function initRowHighlight() {
  var params;
  try { params = new URLSearchParams(window.location.search); } catch (e) { return; }
  var id = params.get("hl");
  // PALLET-8: без ?hl — последно издаденият/записан документ (takeSavedDocId).
  var remembered = takeSavedDocId(id);
  if (id === null) id = remembered;
  if (id === null) return;
  params.delete("hl");
  try {
    var qs = params.toString();
    window.history.replaceState(window.history.state, "",
      window.location.pathname + (qs ? "?" + qs : "") + window.location.hash);
  } catch (e) { /* стар браузър — адресът остава */ }
  var rows = document.querySelectorAll("tr[data-row-id]");
  var row = null;
  for (var i = 0; i < rows.length; i++) {
    if (rows[i].getAttribute("data-row-id") === id) { row = rows[i]; break; }
  }
  if (!row) return;   // на друга страница от списъка — нищо не гадаем
  var reduce = prefersReducedMotion();
  row.classList.add("ph-row-flash");
  var r = row.getBoundingClientRect();
  if (r.top < 0 || r.bottom > (window.innerHeight || document.documentElement.clientHeight)) {
    try { row.scrollIntoView({block: "center", behavior: reduce ? "auto" : "smooth"}); }
    catch (e) { row.scrollIntoView(); }
  }
  setTimeout(function () { row.classList.remove("ph-row-flash"); }, reduce ? 2500 : 1700);
}

/* Г1: броячите на таблото. При ПЪРВОТО отваряне в сесията се „отброяват“ от
   0 (420ms); при следващите са статични, а плочка, чиято стойност е
   нараснала оттогава, показва значка „+N“. Паметта е в sessionStorage. */
var TILE_COUNT_MS = 420;

function initTileCounters() {
  var nums = document.querySelectorAll(".tile .num");
  if (!nums.length) return;
  var key = "ph-tiles:" + window.location.pathname;
  var prev = sessionJson(key);
  var reduce = prefersReducedMotion();
  var next = [];
  Array.prototype.forEach.call(nums, function (el, i) {
    var raw = el.textContent.trim();
    next.push(raw);
    var m = /^([+-]?)(\d+)$/.exec(raw);
    if (!m) return;
    var to = parseInt(m[2], 10) * (m[1] === "-" ? -1 : 1);
    if (prev) {
      // Знаковата плочка („промяна спрямо…“) е разлика, не брояч — без значка.
      var was = parseInt(prev[i], 10);
      if (!m[1] && !isNaN(was) && to > was) {
        var badge = document.createElement("span");
        badge.className = "ph-delta";
        badge.textContent = "+" + (to - was);
        badge.setAttribute("aria-hidden", "true");
        el.parentNode.appendChild(badge);
        setTimeout(function () { if (badge.parentNode) badge.parentNode.removeChild(badge); },
          reduce ? 4000 : 2700);
      }
      return;
    }
    if (reduce || to === 0 || typeof window.requestAnimationFrame !== "function") return;
    var t0 = null;
    function fmt(v) { return (m[1] === "+" && v >= 0 ? "+" : "") + v; }
    el.textContent = fmt(0);
    function tick(t) {
      if (t0 === null) t0 = t;
      var p = Math.min(1, (t - t0) / TILE_COUNT_MS);
      var eased = 1 - Math.pow(1 - p, 3);
      el.textContent = p < 1 ? fmt(Math.round(to * eased)) : raw;
      if (p < 1) window.requestAnimationFrame(tick);
    }
    window.requestAnimationFrame(tick);
  });
  sessionJson(key, next);
}

/* Г1: подсказка над стълба при посочване с мишката и при фокус от
   клавиатурата (стрелки ←/→, Home/End). Самата графика е SVG от сървъра. */
function initMonthlyChart() {
  Array.prototype.forEach.call(document.querySelectorAll(".ph-chart-svg"), function (svg) {
    var plot = svg.parentNode;
    var tip = plot.querySelector(".ph-tip");
    var cols = svg.querySelectorAll(".col");
    if (!tip || !cols.length) return;
    var active = -1;
    function show(i) {
      if (active >= 0 && cols[active]) cols[active].classList.remove("is-hot");
      active = i;
      var col = cols[i];
      col.classList.add("is-hot");
      tip.textContent = col.getAttribute("data-tip");
      var x = parseFloat(col.getAttribute("data-x")) / 100 * svg.getBoundingClientRect().width;
      tip.style.left = x + "px";
      tip.style.top = (parseFloat(col.getAttribute("data-y")) - 8) + "px";
      tip.classList.add("is-on");
    }
    function hide() {
      if (active >= 0 && cols[active]) cols[active].classList.remove("is-hot");
      active = -1;
      tip.classList.remove("is-on");
    }
    Array.prototype.forEach.call(cols, function (col, i) {
      col.addEventListener("mouseenter", function () { show(i); });
    });
    svg.addEventListener("mouseleave", function () {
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
  });
}

/* П11: предварително изтегляне (Speculation Rules) САМО за пунктовете в
   страничната лента и „Преглед“ — GET страници без странични ефекти. При
   задържане на мишката (~200ms, eagerness „moderate“) HTML-ът вече е готов и
   кликът е почти мигновен. PDF/Excel/копиране/изтриване/изход — никога.
   Сървърът разпознава заявката по Sec-Purpose: prefetch и НЕ изразходва
   flash съобщенията (виж appcore.is_prefetch_request).
   Бележка за CSP: вграденото <script type="speculationrules"> минава
   благодарение на 'inline-speculation-rules' в script-src (appcore._BASE_CSP). */
function initPrefetchRules() {
  if (!document.getElementById("sidebar")) return;
  if (!(window.HTMLScriptElement && typeof HTMLScriptElement.supports === "function" &&
        HTMLScriptElement.supports("speculationrules"))) return;
  var never = ["/logout", "/*/pdf*", "/*.pdf", "/*.xlsx", "/*/export*", "/*copy*",
               "/*delete*", "/*download*", "/*attachments*"];
  var rules = {prefetch: [{
    source: "document",
    eagerness: "moderate",
    where: {and: [{selector_matches: "#sidebar a.nav-item, a.btn-view"}].concat(
      never.map(function (p) { return {not: {href_matches: p}}; }))}
  }]};
  var s = document.createElement("script");
  s.type = "speculationrules";
  s.textContent = JSON.stringify(rules);
  document.head.appendChild(s);
}

document.addEventListener("DOMContentLoaded", function () {
  initNavProgress();
  initSavedDocMemory();
  initRowHighlight();
  initTileCounters();
  initMonthlyChart();
  initPrefetchRules();
});

document.addEventListener("DOMContentLoaded", function () {
  initToasts();
  initConfirmModal();
  initBusyForms();
  initPdfExportBusy();
  initLiveSearch();
  initDocumentForm();
  initEnterGuards();       // одит 26.09.2026, находка №1
  initBulkFillAll();       // одит 04.10.2026, Б5
  initPendingRestartBanner();
  initCmrPrintFit();
  initWaybillPrintFit();   // одит 04.10.2026, P8
  initPalletLabelFit();    // одит 21.10.2026, PRINT-2
  bindCarryOverForms();   // одит 05.09.2026 — виж функцията


  Array.prototype.forEach.call(
    document.querySelectorAll("select.client-select"),
    bindClientSelect
  );
  var scan = document.getElementById("scan-input");
  if (scan) scan.focus();

  // мобилно меню (странична навигация)
  var sidebar = document.getElementById("sidebar");
  var toggle = document.getElementById("sidebar-toggle");
  var backdrop = document.getElementById("sidebar-backdrop");
  function closeSidebar() {
    if (sidebar) sidebar.classList.remove("open");
    if (backdrop) backdrop.classList.remove("open");
  }
  if (toggle && sidebar) {
    toggle.addEventListener("click", function () {
      sidebar.classList.toggle("open");
      if (backdrop) backdrop.classList.toggle("open");
    });
  }
  if (backdrop) backdrop.addEventListener("click", closeSidebar);
  Array.prototype.forEach.call(
    document.querySelectorAll("#sidebar .nav-item"),
    function (a) { a.addEventListener("click", closeSidebar); }
  );

  // Глобално сканиране на баркод — работи от ВСЯКА страница, дори без
  // фокус в конкретно поле. Физическите баркод скенери „пишат“ символите
  // много бързо (клавиатурна емулация) и завършват с Enter. Засичаме този
  // модел и автоматично зареждаме съответния документ. Ако потребителят в
  // момента реално пише в поле за въвеждане (форма, търсене и т.н.), НЕ
  // се намесваме — само в противен случай сканирането се обработва глобално.
  var globalForm = document.getElementById("global-scan-form");
  var globalCode = document.getElementById("global-scan-code");
  if (globalForm && globalCode) {
    var buffer = "";
    var lastTime = 0;
    var MAX_GAP_MS = 60; // между символи при сканиране — обикновено <20мс
    var MAX_BUFFER_LEN = 64; // достатъчно за най-дългия реалистичен баркод/номер

    function isEditableFocus() {
      var el = document.activeElement;
      if (!el) return false;
      var tag = el.tagName;
      return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
    }

    function isVisibleModal(modal) {
      return !!(modal && modal.style.display !== "none" && modal.style.display !== "");
    }

    function isModalOpen() {
      // Одит (находка С4, среден риск): преди поправката тук се проверяваше
      // САМО камерният модал — сканиране, докато е отворен диалогът за
      // потвърждение (#confirm-modal, виж initConfirmModal по-горе),
      // изобщо не биваше блокирано, а буферът/Enter-ът минаваше „под“
      // модала и отвеждаше страницата другаде, без потребителят изобщо да
      // разбере защо диалогът внезапно изчезна.
      // Одит (16.08.2026, находка №40): третият модал в приложението
      // (#pallet-type-modal — „Друг“ размер на палет) липсваше тук —
      // сканиран баркод при отворен модал за размери (фокус извън
      // текстовите полета му, напр. клик върху заглавието/тялото) би
      // навигирал страницата и изхвърлил оператора от формата с
      // всичко въведено, вместо да остане блокиран както при другите два.
      return isVisibleModal(document.getElementById("camera-scan-modal")) ||
             isVisibleModal(document.getElementById("confirm-modal")) ||
             isVisibleModal(document.getElementById("pallet-type-modal")) ||
             // Одит (05.10.2026): и диалогът „Печат на цялата пратка“.
             isVisibleModal(document.getElementById("shipment-modal"));
    }

    // Одит (находка С4, среден риск): физическа клавиша -> знакът, който
    // латинска (US QWERTY) подредба би дала на СЪЩАТА физическа позиция.
    // e.code съобщава ТОЧНО тази физическа позиция (напр. "KeyC") и е
    // НАПЪЛНО НЕЗАВИСИМ от текущо активната подредба на клавиатурата на
    // операционната система — за разлика от e.key (предишния код), чиято
    // стойност Windows превежда според активната подредба. Физическите
    // баркод скенери емулират клавиатура на латинска (US) подредба
    // независимо какво в момента е избрано в Windows, затова при кирилска
    // подредба e.key за физическия клавиш „C“ дава кирилска буква (напр.
    // „ъ“), докато e.code за СЪЩИЯ клавиш винаги остава „KeyC“ — точно
    // затова само глобалният буфер тук е напълно имунизиран към подредбата
    // (вижте bg_keyboard.py за ВТОРА линия защита в самите текстови полета
    // за сканиране, където това не важи — там символите вече идват
    // преведени от браузъра/ОС, преди JS изобщо да ги види).
    var CODE_TO_CHAR = {
      Minus: "-", Equal: "=", BracketLeft: "[", BracketRight: "]",
      Semicolon: ";", Quote: "'", Backslash: "\\", Comma: ",", Period: ".",
      Slash: "/", Backquote: "`", Space: " "
    };
    "0123456789".split("").forEach(function (d, i) { CODE_TO_CHAR["Digit" + d] = d; });
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").forEach(function (ch) { CODE_TO_CHAR["Key" + ch] = ch; });

    function codeToChar(e) {
      var base = CODE_TO_CHAR[e.code];
      if (base === undefined) return null;
      if (base.length === 1 && base >= "A" && base <= "Z") return e.shiftKey ? base : base.toLowerCase();
      return base;
    }

    document.addEventListener("keydown", function (e) {
      if (isEditableFocus() || isModalOpen()) { buffer = ""; return; }

      // Игнорираме комбинации с модификатор (Ctrl/Alt/Meta) — иначе браузърни
      // клавишни комбинации с еднобуквен клавиш (Ctrl+A, Cmd+R и т.н.) биха
      // замърсили буфера с случайни символи, различни от реално сканиран код.
      if (e.ctrlKey || e.altKey || e.metaKey) { buffer = ""; return; }

      // Одит (находка С4): задържан клавиш (auto-repeat) НИКОГА не идва от
      // реален скенер — той изпраща по едно keydown събитие на символ.
      // Задържане (напр. случайно притиснат Enter от служител) преди
      // поправката можеше да замърси/преждевременно да изпрати буфера.
      if (e.repeat) return;

      var now = Date.now();
      if (now - lastTime > MAX_GAP_MS) buffer = "";
      lastTime = now;

      if (e.key === "Enter") {
        if (buffer.length >= 4) {
          globalCode.value = buffer;
          globalForm.submit();
        }
        buffer = "";
        return;
      }
      var ch = codeToChar(e);
      if (ch !== null) {
        buffer += ch;
        if (buffer.length > MAX_BUFFER_LEN) buffer = buffer.slice(-MAX_BUFFER_LEN);
      }
    });
  }

  // Сканиране на баркод с камерата на телефон/компютър — използва
  // вградения в браузъра BarcodeDetector API (без външни библиотеки).
  // Изисква сигурна връзка (https:// или localhost) — иначе браузърите
  // блокират достъпа до камерата.
  var camBtn = document.getElementById("camera-scan-btn");
  var camModal = document.getElementById("camera-scan-modal");
  var camVideo = document.getElementById("camera-scan-video");
  var camClose = document.getElementById("camera-scan-close");
  var camMsg = document.getElementById("camera-scan-msg");
  if (camBtn && camModal && camVideo) {
    var camStream = null;
    var camDetecting = false;
    var camRaf = null;
    // Одит (16.08.2026, находка №29, средна): "поколение" на текущия
    // отворен опит за камера — СЪЩИЯТ модел, ползван в remote_tunnel.py
    // (находка №12) за аналогично надбягване между асинхронен старт и
    // междинно спиране. getUserMedia() чака РЕАЛНО РАЗРЕШЕНИЕ от
    // потребителя (диалогът на браузъра) — може да отнеме произволно
    // дълго, докато потребителят реши. Ако модалът бъде затворен
    // (Escape/✕/клик извън него) ПРЕДИ .then() да се изпълни, преди тази
    // поправка callback-ът въпреки това презаписваше camStream с НОВ,
    // РЕАЛНО активен поток, палеше видеото в СКРИТ модал и стартираше
    // разпознаването — камерата оставаше включена (индикаторът на
    // устройството свети) без видим начин потребителят да я спре.
    var camGeneration = 0;
    // Одит (19.08.2026, находка №37, дребна): таймер за подсказката „не
    // откривам код“ — виж startCamHintTimer по-долу.
    var camHintTimer = null;
    // Одит (19.08.2026, находка №33): виж activateModal — функцията за
    // връщане на фокуса, докато камерният модал е отворен.
    var camDeactivate = null;

    // Дребни (одит): камерният модал се затваряше само с ✕ — нямаше
    // Escape/клик по фона (за разлика от #confirm-modal, който вече
    // поддържа и двете). Достъпност: клавиатурен потребител, попаднал в
    // модала, беше „заклещен“ — единственият изход е мишка върху ✕.
    function onCamKey(e) { if (e.key === "Escape") stopCamera(); }

    function stopCamera() {
      camGeneration++;  // виж находка №29 — обезсилва вече изпратен getUserMedia() опит
      camDetecting = false;
      if (camRaf) cancelAnimationFrame(camRaf);
      camRaf = null;
      if (camHintTimer) { clearTimeout(camHintTimer); camHintTimer = null; }
      if (camStream) {
        camStream.getTracks().forEach(function (t) { t.stop(); });
        camStream = null;
      }
      camVideo.srcObject = null;
      camModal.style.display = "none";
      document.removeEventListener("keydown", onCamKey);
      // Одит (19.08.2026, находка №33): връща фокуса на бутона „Сканирай с
      // камера“ и „отпуска“ фона (виж activateModal по-горе).
      if (camDeactivate) { camDeactivate(); camDeactivate = null; }
    }

    function submitScanned(code) {
      stopCamera();
      if (globalForm && globalCode) {
        globalCode.value = code;
        globalForm.submit();
      }
    }

    // Одит (15.10.2026, QR): QR кодовете на бланките и публичният адрес
    // /p/<token> са спрени — сканиран адрес вече не се отваря.

    // Одит (19.08.2026, находка №37): дотук при неразпознат код НЕ се
    // случваше НИЩО — безкрайно, без съобщение и без таймаут; операторът
    // няма как да разбере дали камерата работи, дали кодът не се вижда,
    // или програмата е забила. След ~10 сек. без разпознат код показваме
    // конкретна подсказка какво да опита.
    function startCamHintTimer() {
      if (camHintTimer) clearTimeout(camHintTimer);
      camHintTimer = setTimeout(function () {
        camHintTimer = null;
        if (camDetecting) {
          camMsg.textContent = t("camera_no_code_yet",
            "Още не откривам код — доближете телефона на 10–20 см от кода, "
            + "задръжте неподвижно и се уверете, че е добре осветен.");
        }
      }, 10000);
    }

    function tick(detector) {
      if (!camDetecting) return;
      detector.detect(camVideo).then(function (codes) {
        if (codes && codes.length) {
          var value = (codes[0].rawValue || "").trim();
          if (/^https?:\/\//i.test(value)) {
            // Адрес вместо код (реклама, опаковка, друга система) — НЕ го
            // подаваме като код за търсене и НЕ го отваряме; казваме го и
            // продължаваме да сканираме.
            camMsg.textContent = t("camera_foreign_code",
              "Сканираният код не е баркод на документ от тази програма.");
            startCamHintTimer();
            camRaf = requestAnimationFrame(function () { tick(detector); });
            return;
          }
          if (value) { submitScanned(value); return; }
        }
        camRaf = requestAnimationFrame(function () { tick(detector); });
      }).catch(function () {
        camRaf = requestAnimationFrame(function () { tick(detector); });
      });
    }

    camModal.addEventListener("click", function (e) { if (e.target === camModal) stopCamera(); });

    camBtn.addEventListener("click", function () {
      camMsg.textContent = "";
      camModal.style.display = "flex";
      document.addEventListener("keydown", onCamKey);
      // Одит (19.08.2026, находка №33): фокус върху ✕ (единственият
      // управляващ елемент в този модал — самото сканиране е автоматично),
      // Tab затворен в модала, фонът inert, а при затваряне фокусът се
      // връща на бутона „Сканирай с камера“ в страничната лента.
      camDeactivate = activateModal(camModal, camClose);
      if (!window.isSecureContext) {
        camMsg.textContent = t("camera_needs_https",
          "Камерата изисква сигурна връзка (https://). "
          + "Ако сканирате от телефон извън офиса, използвайте отдалечения "
          + "адрес от „⚙ Настройки“ (само за администратори).");
        return;
      }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        camMsg.textContent = t("camera_unsupported", "Този браузър не поддържа достъп до камера.");
        return;
      }
      if (!("BarcodeDetector" in window)) {
        camMsg.textContent = t("camera_no_detector",
          "Този браузър не поддържа вградено разпознаване "
          + "на баркод (напр. Safari на по-стар iPhone). Използвайте "
          + "физически скенер или полето за въвеждане.");
        return;
      }
      var myCamGen = camGeneration;
      navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } }
      }).then(function (stream) {
        // Одит (находка №29): модалът е бил затворен (stopCamera()),
        // докато чакахме разрешение от потребителя — НЕ палим камерата
        // изобщо, веднага спираме новополучения поток.
        if (myCamGen !== camGeneration) {
          stream.getTracks().forEach(function (t) { t.stop(); });
          return;
        }
        camStream = stream;
        camVideo.srcObject = stream;
        // Одит (19.08.2026, находка №37, дребна): `code_128` (баркодът на
        // бланките) и `ean_13` (стандартен търговски баркод по опаковките).
        // Одит (15.10.2026, QR): `qr_code` е махнат — програмата вече не
        // печата QR кодове.
        //
        // Форматите се пресяват спрямо това, което конкретният браузър
        // реално поддържа: конструкторът на BarcodeDetector хвърля, ако
        // сред `formats` има неподдържан — а тогава сканирането отново не
        // би тръгнало изобщо. Ако проверката не е налична/не успее,
        // конструираме БЕЗ `formats` (по подразбиране = всички поддържани).
        var wanted = ["code_128", "ean_13"];
        var startDetecting = function (detector) {
          if (myCamGen !== camGeneration) return;  // виж находка №29
          camDetecting = true;
          startCamHintTimer();
          camRaf = requestAnimationFrame(function () { tick(detector); });
        };
        if (window.BarcodeDetector.getSupportedFormats) {
          window.BarcodeDetector.getSupportedFormats().then(function (supported) {
            var use = wanted.filter(function (f) { return (supported || []).indexOf(f) >= 0; });
            startDetecting(use.length
              ? new window.BarcodeDetector({ formats: use })
              : new window.BarcodeDetector());
          }).catch(function () {
            startDetecting(new window.BarcodeDetector());
          });
        } else {
          startDetecting(new window.BarcodeDetector({ formats: wanted }));
        }
      }).catch(function (err) {
        if (myCamGen !== camGeneration) return;  // виж находка №29 по-горе
        camMsg.textContent = tf("camera_denied",
          "Достъпът до камерата е отказан или неуспешен: {error}", { error: err.message });
      });
    });
    if (camClose) camClose.addEventListener("click", stopCamera);
  }
});

/* ==========================================================================
   Одит (04.10.2026, P3/B3) — група UI: превключватели във филтърната лента
   (напр. „Групирай по клиент“ в /docs). Отметката е част от формата за
   търсене, затова състоянието ѝ не застоява при живото търсене; тук само
   пускаме търсенето веднага при смяна (както при падащите менюта). При
   форма без живо търсене — обикновено изпращане. Без JS важи при „Търси“.
   ========================================================================== */
function initFilterToggles() {
  Array.prototype.forEach.call(
    document.querySelectorAll("input[data-live-toggle]"),
    function (box) {
      box.addEventListener("change", function () {
        var form = box.form;
        if (!form) return;
        if (typeof form.requestSubmit === "function") form.requestSubmit();
        else form.submit();
      });
    }
  );
}
document.addEventListener("DOMContentLoaded", initFilterToggles);

/* ==========================================================================
   Одит (05.10.2026): „Печат на цялата пратка“.
   initShipmentPrint — диалогът от лентата на документа (_macros.html,
   shipment_dialog): отметки, брой екземпляри, подредба (плъзгане, бутоните
   ↑/↓ или Alt+↑/↓), „+ добави документ по номер или баркод“
   (/shipment/lookup — същото търсене като сканирането) и обобщение.
   „Печат / PDF“ отваря /shipment/print в нов раздел; в настолния прозорец
   (pywebview/WebView2 — новите прозорци там отиват в системния браузър, без
   вход) и при блокиран изскачащ прозорец — в същия прозорец; страницата има
   „← Назад към документа“.
   initShipmentBundle — самата страница: товарителниците се напасват по
   отделно (fitWaybillPages(root)), после прозорецът за печат се отваря
   веднъж (?autoprint=1), след като напасването е минало.
   ========================================================================== */
function shipmentRowCopies(row) {
  var sel = row.querySelector(".ship-copies");
  return sel ? parseInt(sel.value, 10) || 1 : 1;
}

function shipmentPrintUrl(modal) {
  var parts = [];
  Array.prototype.forEach.call(modal.querySelectorAll(".ship-row"), function (row) {
    if (!row.querySelector(".ship-check").checked) return;
    var copies = shipmentRowCopies(row);
    row.getAttribute("data-ids").split(",").forEach(function (id) {
      if (id) parts.push(id + ":" + copies);
    });
  });
  if (!parts.length) return null;
  var cover = modal.querySelector(".ship-cover-check");
  return modal.getAttribute("data-print-url") + "?ids=" + parts.join(",") +
    "&cover=" + (cover && cover.checked ? "1" : "0") +
    "&from=" + encodeURIComponent(modal.getAttribute("data-start-id")) + "&autoprint=1";
}

function shipmentOpenPrint(url) {
  var desktop = !!(window.pywebview || (window.chrome && window.chrome.webview));
  if (!desktop) {
    var w = null;
    try { w = window.open(url, "_blank"); } catch (e) { w = null; }
    if (w) return;
  }
  window.location.href = url;
}

function initShipmentPrint() {
  var modal = document.getElementById("shipment-modal");
  var openBtn = document.querySelector("[data-shipment-open]");
  if (!modal || !openBtn) return;
  // Лентата е sticky с backdrop-filter (би „хванала“ position:fixed), а
  // activateModal прави .app-shell inert — диалогът трябва да е извън нея.
  document.body.appendChild(modal);
  var list = modal.querySelector(".ship-list");
  var tpl = modal.querySelector("#shipment-row-template");
  var summary = modal.querySelector(".ship-summary");
  var coverCheck = modal.querySelector(".ship-cover-check");
  var input = modal.querySelector(".ship-add-input");
  var addBtn = modal.querySelector(".ship-add-btn");
  var msg = modal.querySelector(".ship-add-msg");
  var printBtn = modal.querySelector(".ship-print");
  var deactivate = null;
  var dragging = null;

  function update() {
    var items = [];
    if (coverCheck.checked) items.push(modal.getAttribute("data-t-cover"));
    Array.prototype.forEach.call(list.querySelectorAll(".ship-row"), function (row) {
      var on = row.querySelector(".ship-check").checked;
      row.classList.toggle("is-off", !on);
      if (!on) return;
      var copies = shipmentRowCopies(row);
      items.push(row.getAttribute("data-title") + (copies > 1 ? " ×" + copies : ""));
    });
    var any = !!list.querySelector(".ship-check:checked");
    summary.textContent = any ? modal.getAttribute("data-t-summary") + " " + items.join(" · ")
                              : modal.getAttribute("data-t-empty");
    printBtn.disabled = !any;
  }

  function onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); close(); }
  }
  function open() {
    msg.textContent = "";
    update();
    modal.style.display = "flex";
    document.addEventListener("keydown", onKey);
    deactivate = activateModal(modal, printBtn, openBtn);
  }
  function close() {
    modal.style.display = "none";
    document.removeEventListener("keydown", onKey);
    if (deactivate) { deactivate(); deactivate = null; }
  }

  function move(row, dir) {
    if (dir < 0 && row.previousElementSibling) list.insertBefore(row, row.previousElementSibling);
    else if (dir > 0 && row.nextElementSibling) list.insertBefore(row.nextElementSibling, row);
    update();
  }

  openBtn.addEventListener("click", open);
  modal.querySelector(".ship-close").addEventListener("click", close);
  modal.querySelector(".ship-cancel").addEventListener("click", close);
  modal.addEventListener("click", function (e) { if (e.target === modal) close(); });
  coverCheck.addEventListener("change", update);
  list.addEventListener("change", update);
  list.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest(".ship-up, .ship-down") : null;
    if (!btn) return;
    var row = btn.closest(".ship-row");
    move(row, btn.classList.contains("ship-up") ? -1 : 1);
    btn.focus();
  });
  // Клавиатурна алтернатива на плъзгането: Alt+↑/↓ върху който и да е
  // елемент от реда; фокусът остава на същия елемент.
  list.addEventListener("keydown", function (e) {
    if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
    var row = e.target.closest ? e.target.closest(".ship-row") : null;
    if (!row) return;
    e.preventDefault();
    var focused = document.activeElement;
    move(row, e.key === "ArrowUp" ? -1 : 1);
    if (focused && focused.focus) focused.focus();
  });

  function clearDrop() {
    Array.prototype.forEach.call(list.querySelectorAll(".drop-before, .drop-after"), function (r) {
      r.classList.remove("drop-before", "drop-after");
    });
  }
  list.addEventListener("dragstart", function (e) {
    var row = e.target.closest ? e.target.closest(".ship-row") : null;
    if (!row) return;
    dragging = row;
    row.classList.add("is-dragging");
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", row.getAttribute("data-ids")); } catch (err) { /* IE */ }
    }
  });
  list.addEventListener("dragover", function (e) {
    if (!dragging) return;
    var row = e.target.closest ? e.target.closest(".ship-row") : null;
    e.preventDefault();
    clearDrop();
    if (!row || row === dragging) return;
    var rect = row.getBoundingClientRect();
    row.classList.add(e.clientY < rect.top + rect.height / 2 ? "drop-before" : "drop-after");
  });
  list.addEventListener("drop", function (e) {
    if (!dragging) return;
    e.preventDefault();
    var row = list.querySelector(".drop-before, .drop-after");
    if (row) {
      list.insertBefore(dragging, row.classList.contains("drop-before") ? row : row.nextElementSibling);
    }
    clearDrop();
    update();
  });
  list.addEventListener("dragend", function () {
    if (dragging) dragging.classList.remove("is-dragging");
    dragging = null;
    clearDrop();
    update();
  });

  function hasDoc(ids) {
    var rows = list.querySelectorAll(".ship-row");
    for (var i = 0; i < rows.length; i++) {
      var have = rows[i].getAttribute("data-ids").split(",");
      for (var j = 0; j < ids.length; j++) {
        if (have.indexOf(String(ids[j])) >= 0) return rows[i];
      }
    }
    return null;
  }

  function appendRow(data) {
    var existing = hasDoc(data.ids);
    if (existing) {
      existing.querySelector(".ship-check").checked = true;
      msg.textContent = modal.getAttribute("data-t-duplicate");
      update();
      return;
    }
    var row = tpl.content.firstElementChild.cloneNode(true);
    row.setAttribute("data-ids", data.ids.join(","));
    row.setAttribute("data-type", data.doc_type);
    row.setAttribute("data-title", data.title);
    var title = row.querySelector(".ship-title");
    title.textContent = data.title;
    title.className = "doc-type doc-type--" + data.doc_type + " ship-title";
    row.querySelector(".ship-reason").textContent =
      [data.reason, data.client_name, data.date].filter(Boolean).join(" · ");
    // Достъпните имена в шаблона завършват с „: “ — добавяме заглавието.
    Array.prototype.forEach.call(row.querySelectorAll("[aria-label]"), function (el) {
      el.setAttribute("aria-label", el.getAttribute("aria-label") + data.title);
    });
    var sel = row.querySelector(".ship-copies");
    if (!data.copies_options) {
      var a4 = document.createElement("span");
      a4.className = "ship-a4";
      a4.textContent = "A4";
      sel.parentNode.replaceChild(a4, sel);
    } else {
      var sample = sel.options[0].text;
      sel.innerHTML = "";
      data.copies_options.forEach(function (n) {
        var opt = document.createElement("option");
        opt.value = String(n);
        opt.text = sample.replace(/^\d+/, String(n));
        if (n === data.default_copies) opt.selected = true;
        sel.appendChild(opt);
      });
    }
    list.appendChild(row);
    msg.textContent = "";
    update();
  }

  function lookup() {
    var code = input.value.trim();
    if (!code) return;
    msg.textContent = "";
    var url = modal.getAttribute("data-lookup-url") + "?code=" + encodeURIComponent(code);
    // Одит (13.10.2026, SHIP-8): fetchJsonSafe — изтекла сесия (пренасочване
    // към /login) дава ясното „Сесията е изтекла…“, не „проверете връзката“.
    fetchJsonSafe(url, { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (res) {
        if (!res || !res.ok) {
          msg.textContent = (res && res.error) || modal.getAttribute("data-t-lookup-failed");
          return;
        }
        input.value = "";
        if (res.rows.length === 1) { appendRow(res.rows[0]); return; }
        // Един номер в няколко типа документи/клиента — изборът е на
        // оператора; бутонът показва и клиента, и датата (SHIP-UX).
        res.rows.forEach(function (data) {
          var b = document.createElement("button");
          b.type = "button";
          b.className = "btn-secondary btn-small ship-choice";
          b.textContent = [data.title, data.client_name, data.date].filter(Boolean).join(" · ");
          b.addEventListener("click", function () { appendRow(data); input.focus(); });
          msg.appendChild(b);
        });
      })
      .catch(function (err) {
        msg.textContent = (err && err.sessionExpired) ? SESSION_EXPIRED_MSG
          : ((err && err.serverMessage) || modal.getAttribute("data-t-lookup-failed"));
      });
  }
  addBtn.addEventListener("click", lookup);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); lookup(); }
  });

  printBtn.addEventListener("click", function () {
    var url = shipmentPrintUrl(modal);
    if (!url) return;
    close();
    shipmentOpenPrint(url);
  });
  update();
}

function initShipmentBundle() {
  var bar = document.querySelector("[data-shipment-bundle]");
  if (!bar) return;
  function fitEach() {
    Array.prototype.forEach.call(document.querySelectorAll(".shipment-doc"), function (sec) {
      if (sec.querySelector(".print-page > .twb")) fitWaybillPages(sec);
    });
  }
  fitEach();
  window.addEventListener("load", fitEach);
  if (bar.getAttribute("data-autoprint") !== "1") return;
  var done = false;
  function go() {
    if (done) return;
    done = true;
    // След load-напасването на ЧМР/товарителниците (те се закачат по-рано).
    setTimeout(function () {
      try {
        var q = window.location.search.replace(/([?&])autoprint=1(&|$)/, function (m, a, b) {
          return b ? a : "";
        });
        window.history.replaceState(null, "", window.location.pathname + q);
      } catch (e) { /* без history API — нищо */ }
      window.print();
    }, 300);
  }
  if (document.readyState === "complete") go();
  else window.addEventListener("load", go);
}
document.addEventListener("DOMContentLoaded", function () {
  initShipmentPrint();
  initShipmentBundle();
});

// ---------------------------------------------------------------- CSP: бившите вградени <script>
/* Одит (13.10.2026, S3): Content-Security-Policy вече е script-src 'self' —
   вградените <script> блокове на шаблоните (полингът на отдалечения достъп,
   прегледът на импорт от справка, пунктовете за разтоварване на клиента,
   пренасочването след обновяване) са тук, задвижени от data-* атрибути.
   initCspPageScripts се вика веднага при зареждане на app.js (той е в края
   на <body>) — в същия момент, в който се изпълняваха вградените блокове,
   т.е. ПРЕДИ DOMContentLoaded (window.CLIENTS трябва да е готов за
   bindClientSelect). */
function initRemoteStatusBox() {
  var statusBox = document.getElementById("remote-status-box");
  if (!statusBox || !statusBox.dataset.statusUrl) return;
  var statusUrl = statusBox.dataset.statusUrl;
  var i18n = {};
  try { i18n = JSON.parse(statusBox.dataset.i18n || "{}"); } catch (e) {}
  // Без innerHTML (текстовете и адресът идват отвън) — само DOM възли.
  function show(cls, text) {
    statusBox.textContent = "";
    var dotEl = document.createElement("span");
    dotEl.className = "status-dot " + cls;
    statusBox.appendChild(dotEl);
    statusBox.appendChild(document.createTextNode(" " + text));
  }
  function render(s) {
    if (s.status === "running" && s.url) {
      show("status-dot--ok", (i18n.active || "") + " ");
      var link = document.createElement("a");
      link.href = s.url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = s.url;
      statusBox.appendChild(link);
      statusBox.appendChild(document.createTextNode(" "));
      var copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.id = "remote-copy-btn";
      copyBtn.className = "btn-secondary btn-small";
      copyBtn.style.marginLeft = "8px";
      copyBtn.textContent = i18n.copy || "";
      copyBtn.addEventListener("click", function () {
        if (navigator.clipboard) navigator.clipboard.writeText(s.url);
      });
      statusBox.appendChild(copyBtn);
    } else if (s.status === "starting") {
      show("status-dot--warn", i18n.starting || "");
    } else if (s.status === "error") {
      show("status-dot--error", (i18n.errorPrefix || "") + " " + (s.error || i18n.unknownError || ""));
    } else {
      show("status-dot--muted", i18n.notActive || "");
    }
  }
  var stopped = false;
  function poll() {
    fetchJsonSafe(statusUrl).then(render).catch(function (err) {
      if (err && err.sessionExpired) {
        // Изтекла сесия — спираме полинга и показваме ясно съобщение.
        stopped = true;
        show("status-dot--error", i18n.sessionExpired || "");
      }
      /* друга мрежова грешка — следващият полинг ще опита пак */
    });
  }
  poll();
  var timer = setInterval(function () { if (!stopped) poll(); else clearInterval(timer); }, 3000);
}

/* Одит (01.10.2026, U10): маркира редовете с неразчитаемо количество (същата
   проверка като parseDecimal при сумата) и показва предупреждението на картата. */
function markBadQtyRows(table, warn, message) {
  var bad = [];
  Array.prototype.forEach.call(table.querySelectorAll("tbody tr"), function (tr, i) {
    var input = tr.querySelector('input[data-field="qty"]');
    if (!input) return;
    var invalid = input.value.trim() !== "" && parseDecimal(input.value) === null;
    input.style.borderColor = invalid ? "var(--danger)" : "";
    input.style.background = invalid ? "color-mix(in srgb, var(--danger) 12%, transparent)" : "";
    if (invalid) { input.setAttribute("aria-invalid", "true"); bad.push(i + 1); }
    else input.removeAttribute("aria-invalid");
  });
  if (!warn) return;
  warn.style.display = bad.length ? "" : "none";
  warn.querySelector("span").textContent = bad.length ? message.replace("{rows}", bad.join(", ")) : "";
}

function initPalletBulkReview() {
  var form = document.getElementById("bulk-form");
  if (!form) return;
  if (form.dataset.clients) {
    try { window.CLIENTS = JSON.parse(form.dataset.clients); } catch (e) { window.CLIENTS = []; }
  }
  /* Одит (04.10.2026, F6): страницата е отговор на POST (импорта) — „Назад“
     от резултата даваше ERR_CACHE_MISS, а F5 там повтаряше импорта. Адресът в
     историята става GET адрес на същия преглед (същият еднократен токен). */
  if (form.dataset.reviewUrl) {
    try { history.replaceState(history.state, "", form.dataset.reviewUrl); } catch (e) {}
  }
  var message = form.dataset.badQtyMsg || "";
  Array.prototype.forEach.call(form.querySelectorAll("table.items[data-bulk-group]"), function (table) {
    var group = table.dataset.bulkGroup;
    var items = [];
    try { items = JSON.parse(table.dataset.items || "[]"); } catch (e) {}
    var api = initItemsTable(table, table.dataset.columns.split(","), items, table.dataset.hiddenField);
    var out = form.querySelector('.pallet-total-qty[data-group="' + group + '"]');
    var warn = form.querySelector('.pallet-qty-warn[data-group="' + group + '"]');
    function update() {
      if (out) out.textContent = sumQtyForDisplay(api.collect());
      markBadQtyRows(table, warn, message);
    }
    table.addEventListener("input", update);
    table.addEventListener("click", function () { setTimeout(update, 0); });
    update();
  });
  Array.prototype.forEach.call(form.querySelectorAll("select.pallet-type-select"), initPalletTypeSelect);
  // Одит (15.10.2026, PALLET-7): нето = бруто − тара на всяка карта.
  Array.prototype.forEach.call(form.querySelectorAll('input[name^="gross_"]'), function (gross) {
    var group = gross.name.slice("gross_".length);
    bindPalletNetAuto(gross, form.querySelector('input[name="net_' + group + '"]'), form.dataset.palletTare);
  });
  initNonNegativeFields(form);
}

function initDataItemsTables() {
  // Таблици с артикули извън формите за документи (напр. пунктовете за
  // разтоварване на клиента) — <table data-init-items data-columns data-items>.
  Array.prototype.forEach.call(document.querySelectorAll("table.items[data-init-items]"), function (table) {
    var items = [];
    try { items = JSON.parse(table.dataset.items || "[]"); } catch (e) {}
    initItemsTable(table, table.dataset.columns.split(","), items, table.dataset.hiddenField);
  });
}

function initCspPageScripts() {
  initRemoteStatusBox();
  initPalletBulkReview();
  initDataItemsTables();
  var redirect = document.querySelector("[data-redirect-after]");
  if (redirect) {
    setTimeout(function () { location.href = redirect.getAttribute("data-redirect-url") || "/"; },
      parseInt(redirect.getAttribute("data-redirect-after"), 10) || 15000);
  }
  // Бивши href="javascript:window.print()" и onchange="this.form.submit()".
  document.addEventListener("click", function (e) {
    var el = e.target && e.target.closest ? e.target.closest("[data-print]") : null;
    if (!el) return;
    e.preventDefault();
    window.print();
  });
  document.addEventListener("change", function (e) {
    var el = e.target;
    if (el && el.hasAttribute && el.hasAttribute("data-autosubmit") && el.form) el.form.submit();
  });
}
initCspPageScripts();
