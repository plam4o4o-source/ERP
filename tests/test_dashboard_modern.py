# -*- coding: utf-8 -*-
"""Заявка (10.12.2026, PH Logistics Modern, DASH): новото табло за модерните
теми (dashboard_modern.py, templates/dashboard_modern.html,
static/dashboard-modern.js) — показатели само от реални данни, пари само за
потребителите с право, превключвател на периода, просрочени доставки,
избор на шаблона по темата; e2e — изчертаване без грешки и без
хоризонтално превъртане."""
import json
from datetime import date

import pytest

from conftest import e2e_login, post_with_csrf

TODAY = date(2026, 12, 10)


# ---------------------------------------------------------------- помощни

_SEQ = [0]


def _doc(con, doc_type, data, created, client="Клиент ЕООД"):
    _SEQ[0] += 1
    n = _SEQ[0]
    data = dict(data)
    if doc_type == "cmr" or doc_type.startswith("invoice"):
        data.setdefault("consignee_name", client)
    elif doc_type == "packing":
        data.setdefault("receiver_name", client)
    cur = con.execute(
        "INSERT INTO documents (doc_type, number, year, seq, barcode, data, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (doc_type, "%04d/%s" % (n, created[:4]), int(created[:4]), n,
         "T-%s-%06d" % (doc_type, n), json.dumps(data), created + " 10:00:00"))
    return cur.lastrowid


def _status(con, doc_id, loaded=None, delivered=None, pod=None, transport=None, other=None):
    status = "pod" if pod else ("delivered" if delivered else ("loaded" if loaded else "draft"))
    con.execute("INSERT INTO shipment_status (document_id, status, loaded_at, delivered_at, pod_at,"
                " transport_cost_cents, other_cost_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (doc_id, status, loaded, delivered, pod, transport, other))
    con.execute("INSERT OR REPLACE INTO shipment_members (member_id, anchor_id) VALUES (?, ?)",
                (doc_id, doc_id))


def _trucks(con, *plates):
    cid = con.execute("INSERT INTO carriers (name) VALUES ('Превозвач ООД')").lastrowid
    for i, p in enumerate(plates):
        con.execute("INSERT INTO carrier_vehicles (carrier_id, kind, plate, position) VALUES (?, 'truck', ?, ?)",
                    (cid, p, i))
    con.execute("INSERT INTO carrier_vehicles (carrier_id, kind, plate, position) VALUES (?, 'trailer', 'TR0001', 99)",
                (cid,))


@pytest.fixture
def seeded(con):
    """Пратки, ЧМР с договорена дата, фактури и регистър с камиони."""
    # Натоварени (активни): две с изтекла дата (едната на кирилица, същия
    # камион като латинския), една в срок, една без дата.
    a1 = _doc(con, "cmr", {"truck_reg": "СА 1234 ВН", "to_date_delivery": "2026-12-05"}, "2026-12-01")
    a2 = _doc(con, "cmr", {"truck_reg": "CA1234BH", "to_date_delivery": "2026-12-09"}, "2026-12-02")
    a3 = _doc(con, "cmr", {"truck_reg": "PB 5678 AK", "to_date_delivery": "2026-12-20"}, "2026-12-03")
    a4 = _doc(con, "cmr", {"truck_reg": "X 1 Y", "to_date_delivery": "не е дата"}, "2026-12-04")
    for a in (a1, a2, a3, a4):
        _status(con, a, loaded="2026-12-0%d" % (a % 9 + 1))
    # Доставени: две този месец (в срок и със закъснение), една миналия месец
    # (без договорена дата — опаковъчен лист), една отпреди 30+ дни със срок.
    d1 = _doc(con, "cmr", {"truck_reg": "B1111AA", "to_date_delivery": "2026-12-06",
                           "to_price_eur": "1000"}, "2026-12-01")
    _status(con, d1, loaded="2026-12-02", delivered="2026-12-05", other=5000)
    d2 = _doc(con, "cmr", {"truck_reg": "B1111AA", "to_date_delivery": "2026-12-03"}, "2026-12-01")
    _status(con, d2, loaded="2026-12-01", pod="2026-12-04", transport=20000)
    d3 = _doc(con, "packing", {}, "2026-11-02")
    _status(con, d3, loaded="2026-11-02", delivered="2026-11-04", transport=30000)
    # Изтекла дата, но вече доставена — НЕ е просрочена.
    d4 = _doc(con, "cmr", {"truck_reg": "B2222AA", "to_date_delivery": "2026-10-01"}, "2026-09-28")
    _status(con, d4, loaded="2026-09-28", delivered="2026-10-03")
    # Чернови: една нова (чака товарене) и една стара (извън 30-те дни).
    _doc(con, "cmr", {}, "2026-12-08")
    _doc(con, "cmr", {}, "2026-10-01")
    # Фактури: 2×100 € + 50,50 € този месец, 300 € миналия месец.
    _doc(con, "invoice_br", {"items": [{"qty": "2", "unit_price": "100"}]}, "2026-12-05")
    _doc(con, "invoice_no", {"items": [{"qty": "1", "unit_price": "50.50"}]}, "2026-12-06")
    _doc(con, "invoice_br", {"items": [{"qty": "3", "unit_price": "100"}]}, "2026-11-05")
    _trucks(con, "CA 1234 BH", "CB0001AA", "CB0002AA", "CB0003AA")
    con.commit()
    return con


# ---------------------------------------------------------------- чисти функции

def test_period_bounds_same_length_previous_period():
    import dashboard_modern as dm
    b = dm.period_bounds("month", TODAY)
    assert (b["start"], b["end"], b["prev_start"], b["prev_end"]) == (
        date(2026, 12, 1), date(2026, 12, 11), date(2026, 11, 1), date(2026, 11, 11))
    b = dm.period_bounds("30d", TODAY)
    assert (b["end"] - b["start"]).days == 30 and b["prev_end"] == b["start"]
    assert (b["prev_end"] - b["prev_start"]).days == 30
    b = dm.period_bounds("year", TODAY)
    assert (b["start"], b["prev_start"], b["prev_end"]) == (date(2026, 1, 1), date(2025, 1, 1), date(2025, 12, 11))
    # 31 март → предходният месец свършва на 28 февруари (включително).
    b = dm.period_bounds("month", date(2026, 3, 31))
    assert b["prev_end"] == date(2026, 3, 1)
    # Непознат период → този месец.
    assert dm.period_bounds("weird", TODAY)["period"] == "month"


def test_pct_change_never_invents_a_baseline():
    import dashboard_modern as dm
    assert dm.pct_change(12, 10) == 20
    assert dm.pct_change(5, 10) == -50
    assert dm.pct_change(5, 0) is None
    assert dm.pct_change(5, None) is None
    assert dm.pct_change(None, 10) is None


def test_plate_normalisation_and_ticks():
    import dashboard_modern as dm
    assert dm.norm_plate("СА 1234 ВН") == dm.norm_plate("ca-1234-bh") == "CA1234BH"
    assert dm.norm_plate("  ") == ""
    assert dm.nice_ticks(0) == [0, 1]
    assert dm.nice_ticks(3) == [0, 1, 2, 3]
    assert dm.nice_ticks(10) == [0, 5, 10]
    assert dm.nice_ticks(12345)[-1] == 15000


# ---------------------------------------------------------------- показатели

def test_kpis_from_seeded_data(seeded, flask_app):
    import dashboard_modern as dm
    con = seeded
    assert dm.active_count(con) == 4
    # Кирилският и латинският запис на един номер са един камион; „X 1 Y“ е трети.
    assert dm.trucks_in_transit(con) == {"CA1234BH", "PB5678AK", "X1Y"}
    waiting, since = dm.waiting_loading_count(con, TODAY)
    assert waiting == 1 and since == date(2026, 11, 11)
    rows = dm.overdue_rows(con, TODAY)
    assert [r["due"] for r in rows] == ["2026-12-05", "2026-12-09"]
    assert [r["days"] for r in rows] == [5, 1]
    assert dm.overdue_count(con, TODAY) == 2
    assert dm.overdue_count(con, date(2026, 12, 6)) == 1
    # Денят на договорената дата още не е закъснение.
    assert dm.overdue_count(con, date(2026, 12, 5)) == 0
    assert dm.overdue_count(con, date(2026, 12, 9)) == 1
    b = dm.period_bounds("month", TODAY)
    assert dm.delivered_count(con, b["start"], b["end"]) == 2
    assert dm.delivered_count(con, b["prev_start"], b["prev_end"]) == 1
    assert dm.revenue_cents(con, b["start"], b["end"]) == 25050
    assert dm.revenue_cents(con, b["prev_start"], b["prev_end"]) == 30000
    # Разходи: 1000 € по договор + 50 € други (d1) + 200 € превоз (d2).
    assert dm.costs_cents(con, b["start"], b["end"]) == 125000
    assert dm.costs_cents(con, date(2025, 1, 1), date(2025, 2, 1)) is None
    f = dm.fleet(con)
    assert (f["register"], f["moving"], f["moving_registered"], f["outside"], f["pct"]) == (4, 3, 1, 2, 25)


def test_empty_database_gives_zeros_and_no_fake_values(con, flask_app):
    import dashboard_modern as dm
    assert dm.active_count(con) == 0
    assert dm.overdue_count(con) == 0
    assert dm.fleet(con)["pct"] is None
    with flask_app.test_request_context("/"):
        ctx = dm.build(con, "month", money=True, today=TODAY)
    kpis = {k["key"]: k for k in ctx["now_kpis"] + ctx["period_kpis"]}
    assert kpis["revenue"]["text"] == "—" and kpis["revenue"]["delta"] is None
    assert kpis["fleet"]["text"] == "—"
    assert all(c["empty"] for c in ctx["charts"])
    assert ctx["any_shipments"] is False


def test_build_money_cards_only_when_allowed(seeded, flask_app):
    import dashboard_modern as dm
    with flask_app.test_request_context("/"):
        hidden = dm.build(seeded, "month", money=False, today=TODAY)
        shown = dm.build(seeded, "month", money=True, today=TODAY)
    keys = [k["key"] for k in hidden["period_kpis"]]
    assert "revenue" not in keys and "costs" not in keys
    assert [c["key"] for c in hidden["charts"]] == ["activity", "deliveries", "fleet"]
    money = {k["key"]: k for k in shown["period_kpis"]}
    assert money["revenue"]["text"] == "251 €"
    assert money["revenue"]["delta"]["text"] == "−17 %" and money["revenue"]["delta"]["tone"] == "bad"
    # Разходи: 1 250 € срещу 300 € (опаковъчният лист от 2 ноември) → процент
    # без оценка „добре/зле“ (повече разходи при повече пратки не е „зле“).
    assert money["costs"]["delta"]["text"] == "+317\u00a0%" and money["costs"]["delta"]["tone"] == "neutral"
    assert [c["key"] for c in shown["charts"]] == ["activity", "money", "deliveries", "fleet"]
    # Доставени: 2 срещу 1 → +100 %.
    assert money["delivered"]["delta"]["text"] == "+100 %"


def test_deliveries_chart_classifies_against_agreed_date(seeded, flask_app):
    import dashboard_modern as dm
    # Доставена точно на договорената дата — в срок.
    exact = _doc(seeded, "cmr", {"to_date_delivery": "2026-12-07"}, "2026-12-05")
    _status(seeded, exact, loaded="2026-12-05", delivered="2026-12-07")
    with flask_app.test_request_context("/"):
        charts = {c["key"]: c for c in dm.charts(seeded, TODAY, money=False)}
    dec = charts["deliveries"]["cols"][-1]["rows"]
    assert [(r[0], r[1]) for r in dec] == [("В срок", "2"), ("Със закъснение", "1"), ("Без договорена дата", "0")]
    nov = charts["deliveries"]["cols"][-2]["rows"]
    assert nov[2][1] == "1"
    fleet = charts["fleet"]
    assert fleet["ref"] is not None and fleet["cols"][-1]["rows"][0][1] == "4"
    assert len(fleet["cols"]) == 12


def test_period_switch_changes_bounds(seeded, flask_app):
    import dashboard_modern as dm
    with flask_app.test_request_context("/"):
        year = dm.build(seeded, "year", money=True, today=TODAY)
        thirty = dm.build(seeded, "30d", money=True, today=TODAY)
    y = {k["key"]: k for k in year["period_kpis"]}
    t = {k["key"]: k for k in thirty["period_kpis"]}
    assert y["delivered"]["count"] == 4 and t["delivered"]["count"] == 2
    assert y["revenue"]["count"] == 551
    assert [p["key"] for p in year["periods"] if p["active"]] == ["year"]
    assert t["costs"]["href"] is None  # Справки са по месеци — без връзка за 30 дни


# ---------------------------------------------------------------- маршрутът

def _set_theme(c, theme):
    return post_with_csrf(c, "/ui/theme", {"theme": theme}, csrf_source_url="/my-settings")


def _seed_via_db(db_module):
    con = db_module.get_db()
    a = _doc(con, "cmr", {"truck_reg": "CA1234BH", "to_date_delivery": "2020-01-01"}, date.today().isoformat())
    _status(con, a, loaded=date.today().isoformat())
    _doc(con, "invoice_br", {"items": [{"qty": "1", "unit_price": "123"}]}, date.today().isoformat())
    con.commit()
    con.close()


def test_modern_theme_renders_new_dashboard_classic_keeps_old(admin_client, db_module):
    _seed_via_db(db_module)
    _set_theme(admin_client, "modern-hybrid")
    page = admin_client.get("/").get_data(as_text=True)
    assert 'data-ui="modern"' in page and 'class="md-dash"' in page
    assert "Приходи за периода" in page and "Разходи за периода" in page
    assert "dashboard-modern.js" in page and "ph-chart-svg" not in page
    # Запазени функции от класическото табло.
    for needle in ('id="scan-input"', "/cmr/new", "Последни документи", "ship=wait_pod", "ship=uninvoiced",
                   "Не е зададена папка за архив"):
        assert needle in page, needle
    assert "Просрочени доставки" in page and "закъснение:" in page
    _set_theme(admin_client, "light")
    classic = admin_client.get("/").get_data(as_text=True)
    assert 'data-ui="classic"' in classic and "ph-chart-svg" in classic and "md-dash" not in classic
    assert "Статистика за текущия месец" in classic


@pytest.mark.parametrize("theme", ["modern-hybrid", "modern-light", "modern-dark"])
def test_every_modern_theme_uses_new_dashboard(admin_client, theme):
    _set_theme(admin_client, theme)
    assert 'class="md-dash"' in admin_client.get("/").get_data(as_text=True)


def test_employee_does_not_see_money_unless_allowed(employee_client, db_module):
    import shipment_status
    _seed_via_db(db_module)
    _set_theme(employee_client, "modern-light")
    page = employee_client.get("/").get_data(as_text=True)
    assert "md-dash" in page
    assert "Приходи за периода" not in page and "Разходи за периода" not in page
    assert "Приходи и разходи по месеци" not in page
    assert "Активни пратки" in page and "Просрочени доставки" in page
    con = db_module.get_db()
    con.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')",
                (shipment_status.MONEY_FOR_EMPLOYEES_KEY,))
    con.commit()
    con.close()
    page = employee_client.get("/").get_data(as_text=True)
    assert "Приходи за периода" in page and "Приходи и разходи по месеци" in page


def test_period_query_param(admin_client):
    _set_theme(admin_client, "modern-dark")
    page = admin_client.get("/?period=year").get_data(as_text=True)
    assert 'class="is-active" aria-current="page">Тази година<' in page
    page = admin_client.get("/?period=nonsense").get_data(as_text=True)
    assert 'class="is-active" aria-current="page">Този месец<' in page


def test_notifications_include_overdue(admin_client, db_module):
    import dashboard_modern
    _seed_via_db(db_module)
    con = db_module.get_db()
    assert dashboard_modern.overdue_count(con) == 1
    con.close()
    data = admin_client.get("/ui/notifications").get_json()
    labels = {i["label"]: i["count"] for i in data["items"]}
    assert labels.get("Просрочени доставки") == 1


def test_assets_follow_csp_and_reduced_motion():
    from conftest import read_source
    js = read_source("static", "dashboard-modern.js")
    css = read_source("static", "modern-dashboard.css")
    tpl = read_source("templates", "dashboard_modern.html")
    assert "prefers-reduced-motion" in js and "prefers-reduced-motion" in css
    assert "innerHTML" not in js  # етикетите са данни — само textContent
    assert "<script>" not in tpl and "onclick" not in tpl
    # Всеки селектор е с префикс .md- (не пипа класическото табло).
    assert ".tile" not in css and ".ph-chart" not in css


# ---------------------------------------------------------------- e2e

def _e2e_seed(db_module):
    con = db_module.get_db()
    today = date.today()
    for back in range(0, 300, 9):
        d = date.fromordinal(today.toordinal() - back)
        a = _doc(con, "cmr", {"truck_reg": "CA%04dBH" % (back % 5), "to_date_delivery": d.isoformat()},
                 d.isoformat(), client="Клиент %d" % (back % 4))
        if back > 20:
            _status(con, a, loaded=d.isoformat(), delivered=d.isoformat(), other=12345)
            _doc(con, "invoice_br", {"items": [{"qty": "1", "unit_price": "999"}]}, d.isoformat())
        else:
            _status(con, a, loaded=d.isoformat())
    _trucks(con, "CA0000BH", "CA0001BH", "CA0002BH")
    con.commit()
    con.close()


@pytest.mark.e2e
@pytest.mark.parametrize("theme,width", [("modern-hybrid", 1366), ("modern-light", 1920),
                                         ("modern-dark", 390), ("modern-hybrid", 390)])
def test_e2e_modern_dashboard_renders_cleanly(live_server, page, db_module, theme, width):
    _e2e_seed(db_module)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_viewport_size({"width": width, "height": 900})
    e2e_login(page, live_server)
    token = page.eval_on_selector('input[name="csrf_token"]', "e => e.value")
    assert page.request.post(live_server + "/ui/theme", form={"theme": theme, "csrf_token": token}).ok
    page.goto(live_server + "/")
    page.wait_for_load_state("networkidle")
    assert page.locator(".md-dash").count() == 1
    assert page.locator(".md-chart .md-svg").count() == 4
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    # Подсказка от клавиатурата: фокус върху графиката → последният месец.
    svg = page.locator(".md-chart[data-chart=activity] .md-svg")
    svg.focus()
    tip = page.locator(".md-chart[data-chart=activity] .md-tip")
    assert "is-on" in (tip.get_attribute("class") or "")
    assert "Издадени ЧМР" in tip.inner_text()
    page.keyboard.press("ArrowLeft")
    assert page.locator(".md-chart[data-chart=activity] .md-col.is-hot").count() == 1
    # Числата в картите стигат крайната стойност (отброяването не ги оставя на 0).
    page.wait_for_timeout(900)
    active = page.locator(".md-kpi .md-kpi-value").first.inner_text()
    assert active.strip() == page.locator(".md-kpi .md-kpi-value").first.get_attribute("data-count")
    assert errors == []


@pytest.mark.e2e
def test_e2e_empty_database_and_period_switch(live_server, page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.set_viewport_size({"width": 1366, "height": 900})
    e2e_login(page, live_server)
    token = page.eval_on_selector('input[name="csrf_token"]', "e => e.value")
    assert page.request.post(live_server + "/ui/theme", form={"theme": "modern-hybrid", "csrf_token": token}).ok
    page.goto(live_server + "/")
    assert page.locator(".md-empty").count() >= 4
    assert page.locator(".md-note").count() == 1
    page.click(".md-seg a:has-text('Тази година')")
    page.wait_for_load_state("networkidle")
    assert "period=year" in page.url
    assert page.locator(".md-seg a.is-active").inner_text() == "Тази година"
    assert page.evaluate("document.documentElement.scrollWidth") <= 1366
    assert errors == []


@pytest.mark.e2e
def test_e2e_reduced_motion_no_running_animations_and_final_numbers(live_server, db_module, e2e_context_factory):
    """При prefers-reduced-motion: reduce — без отброяване и без анимации:
    числата са крайните още при зареждане."""
    _e2e_seed(db_module)
    pg = e2e_context_factory(viewport={"width": 1366, "height": 900}, reduced_motion="reduce").new_page()
    e2e_login(pg, live_server)
    token = pg.eval_on_selector('input[name="csrf_token"]', "e => e.value")
    assert pg.request.post(live_server + "/ui/theme", form={"theme": "modern-dark", "csrf_token": token}).ok
    pg.goto(live_server + "/", wait_until="domcontentloaded")
    # Веднага след зареждането (отброяването би започнало от 0).
    values = pg.eval_on_selector_all(".md-kpi-value[data-count]",
                                     "els => els.map(e => [e.textContent.replace(/\\D/g, ''), e.dataset.count])")
    assert values and all(text == count for text, count in values), values
    pg.wait_for_load_state("networkidle")
    pg.wait_for_timeout(100)
    running = pg.evaluate("document.getAnimations().filter(a => a.playState === 'running')"
                          ".map(a => a.animationName || a.transitionProperty)")
    assert running == []


def test_costs_follow_the_reports_rule(seeded):
    """Разходите на таблото = колоната „Разход“ на Справки (shipment_status.report_rows)."""
    import dashboard_modern as dm
    import shipment_status
    start, end = date(2026, 1, 1), date(2027, 1, 1)
    expected = sum(c for _cl, _ym, c, _r, _co2 in shipment_status.report_rows(seeded, "2026-01-01", "2027-01-01")
                   if c is not None)
    assert dm.costs_cents(seeded, start, end) == expected == 155000
