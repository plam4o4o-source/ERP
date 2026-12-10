/* Заявка (10.12.2026, PH Logistics Modern): свитото странично меню се прилага
   ПРЕДИ изчертаването на страницата (иначе менюто „подскача“ при всяко
   отваряне). Изборът е удобство за този браузър (localStorage), не данни. */
(function () {
  "use strict";
  try {
    if (window.localStorage.getItem("ph.sidebar.collapsed") === "1") {
      document.documentElement.setAttribute("data-sidebar", "collapsed");
    }
  } catch (e) { /* без localStorage — менюто е разгънато */ }
})();
