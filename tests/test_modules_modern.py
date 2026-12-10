# -*- coding: utf-8 -*-
"""Заявка (10.12.2026, PH Logistics Modern, група MODS): „Автопарк“ (fleet.py)
и „Поръчки“ (orders_overview.py) + полировката на модулите в новия дизайн
(static/modern-modules.css) — класическият вид остава непроменен."""
import json
import re
import time

import pytest

from conftest import e2e_login, read_source


# ---------------------------------------------------------------- помощни

def _doc(con, doc_type, data, created_at=None, number=None):
    """Документ направо в базата (тригерите попълват client_name и индекса)."""
    import db
    seq = con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM documents WHERE doc_type = ?",
                      (doc_type,)).fetchone()[0]
    number = number or "%04d/2026" % seq
    barcode = "%s-T-%06d" % (db.DOC_TYPES[doc_type]["prefix"], seq)
    data = dict(data, number=number, barcode=barcode)
    cols = "doc_type, number, year, seq, barcode, data"
    vals = [doc_type, number, 2026, seq, barcode, json.dumps(data, ensure_ascii=False)]
    if created_at:
        cols += ", created_at"
        vals.append(created_at)
    cur = con.execute("INSERT INTO documents (%s) VALUES (?, ?, ?, ?, ?, ?%s)"
                      % (cols, ", ?" if created_at else ""), vals)
    return cur.lastrowid


def _carrier(con, name, trucks=(), trailers=(), drivers=()):
    cid = con.execute("INSERT INTO carriers (name) VALUES (?)", (name,)).lastrowid
    pos = 0
    for kind, plates in (("truck", trucks), ("trailer", trailers)):
        for plate in plates:
            pos += 1
            con.execute("INSERT INTO carrier_vehicles (carrier_id, kind, plate, note, position)"
                        " VALUES (?, ?, ?, '', ?)", (cid, kind, plate, pos))
    for i, d in enumerate(drivers, 1):
        con.execute("INSERT INTO carrier_drivers (carrier_id, name, position) VALUES (?, ?, ?)",
                    (cid, d, i))
    return cid


def _ship(con, anchor_id, status, members=()):
    cols = {"loaded": ("loaded_at",), "delivered": ("loaded_at", "delivered_at"),
            "pod": ("loaded_at", "delivered_at", "pod_at"),
            "invoiced": ("loaded_at", "delivered_at", "pod_at", "invoiced_at")}.get(status, ())
    con.execute("INSERT INTO shipment_status (document_id, status%s) VALUES (?, ?%s)"
                % ("".join(", " + c for c in cols), ", '2026-12-01'" * len(cols)), (anchor_id, status))
    for m in set(members) | {anchor_id}:
        con.execute("INSERT OR REPLACE INTO shipment_members (member_id, anchor_id) VALUES (?, ?)",
                    (m, anchor_id))


# ---------------------------------------------------------------- Автопарк: чисти функции

def test_norm_plate_ignores_spaces_case_and_cyrillic_lookalikes():
    import fleet
    assert fleet.norm_plate("СА 1234 ВХ") == "CA1234BX"      # кирилица
    assert fleet.norm_plate("ca-1234-bx") == "CA1234BX"
    assert fleet.plates_in("CA1234BX / CB 5678 EE") == {"CA1234BX", "CB5678EE"}
    assert fleet.plates_in("") == set()


@pytest.mark.parametrize("step, expected", [
    ("loaded", "on_trip"), ("delivered", "free"), ("pod", "free"), ("invoiced", "free"),
    ("draft", "planned"), (None, "planned"),
])
def test_fleet_status_from_shipment_step(step, expected):
    import fleet
    assert fleet.status_from_step(step) == expected


def test_build_fleet_derives_status_driver_and_route_from_the_latest_cmr(db_module):
    import fleet
    con = db_module.get_db()
    cid = _carrier(con, "Транс ЕООД", trucks=("CA 1234 BX", "CB 1111 AA", "CB 2222 AA"),
                   trailers=("CA 9001 EE",), drivers=("Иван Петров",))
    other = _carrier(con, "Друг ООД", trucks=("PB 4455 AM",), drivers=("А", "Б"))
    # По-старо ЧМР (доставено) и по-ново (натоварено) за същия влекач — важи новото.
    old = _doc(con, "cmr", {"truck_reg": "CA1234BX", "driver": "Стар Шофьор",
                            "place_loading": "Русе", "place_delivery": "Дубай"})
    _ship(con, old, "delivered")
    new = _doc(con, "cmr", {"truck_reg": "са 1234 вх", "trailer_reg": "CA 9001 EE",
                            "driver": "Георги Иванов", "place_loading": "София, BG",
                            "place_delivery": "Осло, NO"})
    _ship(con, new, "loaded")
    delivered = _doc(con, "cmr", {"truck_reg": "CB 1111 AA"})
    _ship(con, delivered, "pod")
    _doc(con, "cmr", {"truck_reg": "PB4455AM"})          # без етап → предстои курс
    con.commit()
    cards, scanned, capped = fleet.build_fleet(con)
    by_plate = {c["plate"]: c for c in cards}
    truck = by_plate["CA 1234 BX"]
    assert truck["status"] == "on_trip" and truck["cmr"]["id"] == new
    assert truck["driver"] == "Георги Иванов" and not truck["driver_from_register"]
    assert truck["route"] == "София, BG → Осло, NO"
    assert by_plate["CA 9001 EE"]["status"] == "on_trip" and by_plate["CA 9001 EE"]["kind"] == "trailer"
    assert by_plate["CB 1111 AA"]["status"] == "free"
    # Без ЧМР: „Няма курсове“; шофьорът — единственият в регистъра.
    idle = by_plate["CB 2222 AA"]
    assert idle["status"] == "no_trips" and idle["cmr"] is None
    assert idle["driver"] == "Иван Петров" and idle["driver_from_register"]
    planned = by_plate["PB 4455 AM"]
    assert planned["status"] == "planned" and planned["carrier_id"] == other
    assert planned["driver"] == ""           # двама шофьори в регистъра — не се гадае
    assert truck["carrier_id"] == cid and not capped and scanned == 4
    counts = fleet.status_counts(cards)
    assert counts == {"on_trip": 2, "planned": 1, "free": 1, "no_trips": 1}
    assert [c["plate"] for c in fleet.filter_fleet(cards, query="ca1234")] == ["CA 1234 BX"]
    assert {c["plate"] for c in fleet.filter_fleet(cards, kind="trailer")} == {"CA 9001 EE"}
    con.close()


def test_trailer_plate_in_truck_field_does_not_count(db_module):
    """Ремаркето се търси само в полето „Рег. № ремарке“ и обратно."""
    import fleet
    con = db_module.get_db()
    _carrier(con, "X", trailers=("CA 9001 EE",))
    _doc(con, "cmr", {"truck_reg": "CA9001EE"})
    con.commit()
    cards, _scanned, _capped = fleet.build_fleet(con)
    assert cards[0]["status"] == "no_trips"
    con.close()


# ---------------------------------------------------------------- Автопарк: страница и права

def test_fleet_requires_login(client):
    resp = client.get("/fleet")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]


def test_fleet_empty_state_links_to_the_carrier_register(employee_client):
    html = employee_client.get("/fleet").get_data(as_text=True)
    assert "В регистъра на превозвачите няма камиони и ремаркета" in html
    assert 'href="/carriers"' in html


def test_fleet_page_for_employee_and_admin(employee_client, admin_client, db_module):
    con = db_module.get_db()
    cid = _carrier(con, "Транс ЕООД", trucks=("CA 1234 BX",), trailers=("CB 7 EE",))
    cmr = _doc(con, "cmr", {"truck_reg": "CA1234BX", "place_loading": "Пловдив",
                            "place_delivery": "Истанбул"}, number="0042/2026")
    _ship(con, cmr, "loaded")
    con.commit()
    con.close()
    for c in (employee_client, admin_client):
        html = c.get("/fleet").get_data(as_text=True)
        assert "CA 1234 BX" in html and "fleet-card--on_trip" in html
        assert "/carriers/%d/edit" % cid in html and "/doc/%d" % cmr in html
        assert "Пловдив → Истанбул" in html and "0042/2026" in html
        assert "fleet-card--no_trips" in html             # ремаркето без ЧМР
    filtered = employee_client.get("/fleet?status=no_trips").get_data(as_text=True)
    assert "CB 7 EE" in filtered and "CA 1234 BX" not in filtered
    none = employee_client.get("/fleet?q=zzzz").get_data(as_text=True)
    assert "Няма превозни средства по тези филтри." in none
    # Непознат статус/превозвач не чупи страницата.
    assert employee_client.get("/fleet?status=x&carrier=abc&kind=z").status_code == 200


# ---------------------------------------------------------------- Поръчки

def test_split_po_keys():
    import orders_overview as oo
    assert oo.split_po("4500077001, 4500 077 002") == [("4500077001", "4500077001"),
                                                       ("4500077002", "4500 077 002")]
    assert oo.split_po("765/2026") == [("765/2026", "765/2026")]
    assert oo.split_po("10") == [] and oo.split_po(None) == []
    assert oo.split_po("0045001 / 0045002") == [("45001", "0045001"), ("45002", "0045002")]


def _po_fixture(con, po="4500077001", client="WEG S.A."):
    p1 = _doc(con, "pallet", {"client_name": client, "gross": "250,5",
                              "items": [{"order_no": po, "qty": "1"}, {"order_no": po, "qty": "2"}]})
    p2 = _doc(con, "pallet", {"client_name": client, "gross": "100", "order_no": "",
                              "items": [{"order_no": "00" + po}]})          # водещи нули
    pk = _doc(con, "packing", {"receiver_name": client, "order_no": po, "total_gross": "999"})
    inv = _doc(con, "invoice_br", {"consignee_name": client,
                                   "items": [{"po_no": po, "qty": "2", "unit_price": "1234.56"}]})
    return p1, p2, pk, inv


def test_orders_aggregation_pallets_packing_invoice_and_delivery(db_module):
    import orders_overview as oo
    con = db_module.get_db()
    p1, p2, pk, inv = _po_fixture(con)
    _doc(con, "pallet", {"client_name": "Друг", "gross": "10", "items": [{"order_no": "4500099999"}]})
    cmr = _doc(con, "cmr", {"consignee_name": "WEG S.A."}, number="0077/2026")
    con.commit()
    found, counts, capped, scanned = oo.overview(con, "all")
    by_key = {g["key"]: g for g in found}
    g = by_key["4500077001"]
    assert g["pallets"] == 2 and g["gross"] == pytest.approx(350.5) and g["gross_text"] == "350.5"
    assert [d["id"] for d in g["docs"]["packing"]] == [pk]
    assert [d["id"] for d in g["docs"]["invoice"]] == [inv]
    assert g["client"] == "WEG S.A."
    assert g["stage"] == "invoice" and not g["done"]["delivered"] and g["docs"]["cmr"] == []
    assert by_key["4500099999"]["stage"] == "pallets"
    assert counts == {"invoice": 1, "pallets": 1} and not capped and scanned == 5
    # Пратката (ЧМР-котва с опаковъчния лист) е доставена → етап „Доставена“, ЧМР-то е в списъка.
    _ship(con, cmr, "delivered", members=(pk,))
    con.commit()
    g = {x["key"]: x for x in oo.overview(con, "all")[0]}["4500077001"]
    assert g["stage"] == "delivered" and g["done"]["delivered"]
    assert g["docs"]["cmr"] == [{"id": cmr, "number": "0077/2026", "doc_type": "cmr", "created_at": ""}]
    # Търсене и филтър по етап.
    assert [x["key"] for x in oo.overview(con, "all", query="77001")[0]] == ["4500077001"]
    assert [x["key"] for x in oo.overview(con, "all", query="друг")[0]] == ["4500099999"]
    assert [x["key"] for x in oo.overview(con, "all", stage="pallets")[0]] == ["4500099999"]
    con.close()


def test_orders_period_filter_and_gross_from_packing(db_module):
    import orders_overview as oo
    con = db_module.get_db()
    _doc(con, "pallet", {"items": [{"order_no": "OLD123"}]}, created_at="2020-01-05 10:00:00")
    _doc(con, "packing", {"order_no": "PK555", "total_gross": "1 200,5"})
    con.commit()
    assert {g["key"] for g in oo.overview(con, "90")[0]} == {"PK555"}
    found = {g["key"]: g for g in oo.overview(con, "all")[0]}
    assert set(found) == {"OLD123", "PK555"}
    assert found["PK555"]["gross_source"] == "packing" and found["PK555"]["gross"] == pytest.approx(1200.5)
    assert oo.period_start("year")[5:] == "01-01" and oo.period_start("all") == ""
    con.close()


def test_orders_scan_limit_caps_the_work(db_module, monkeypatch):
    import orders_overview as oo
    con = db_module.get_db()
    for i in range(5):
        _doc(con, "pallet", {"items": [{"order_no": "PO%04d" % i}]})
    con.commit()
    monkeypatch.setattr(oo, "SCAN_LIMIT", 3)
    rows, capped = oo.scan_documents(con, "", limit=3)
    assert len(rows) == 3 and capped
    con.close()


def test_orders_requires_login(client):
    resp = client.get("/orders")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]


def test_orders_page_for_employee_shows_links_and_no_money(employee_client, admin_client, db_module):
    con = db_module.get_db()
    p1, p2, pk, inv = _po_fixture(con)
    con.commit()
    con.close()
    for c in (employee_client, admin_client):
        html = c.get("/orders").get_data(as_text=True)
        assert "4500077001" in html and "WEG S.A." in html
        for doc_id in (p1, p2, pk, inv):
            assert 'href="/doc/%d"' % doc_id in html
        assert "350.5" in html
        assert "2469" not in html and "1234.56" not in html      # без суми от фактурата
    html = employee_client.get("/orders?stage=delivered").get_data(as_text=True)
    assert "Няма поръчки по тези филтри." in html
    assert employee_client.get("/orders?period=bad&stage=bad&page=abc").status_code == 200


def test_orders_empty_state(employee_client):
    html = employee_client.get("/orders").get_data(as_text=True)
    assert "Няма документи с номер на поръчка в избрания период." in html


def test_orders_overview_is_fast_with_thousands_of_documents(db_module):
    """Перф: 4 000 документа (палетни карти/опаковъчни листове/фактури) —
    един преглед под 2 s (измерено тук ~0.1–0.2 s; таванът е с голям запас)."""
    import orders_overview as oo
    con = db_module.get_db()
    for i in range(1000):
        po = "45%08d" % i
        items = [{"order_no": po, "pos": str(k), "reference": "3HAC%05d" % k, "qty": "1"} for k in range(6)]
        for _k in range(2):
            _doc(con, "pallet", {"client_name": "Клиент %d" % (i % 30), "gross": "321,5", "items": items})
        _doc(con, "packing", {"receiver_name": "Клиент", "order_no": po})
        _doc(con, "invoice_no", {"consignee_name": "Клиент", "items": [{"po_no": po}] * 4})
    con.commit()
    start = time.perf_counter()
    found, counts, capped, scanned = oo.overview(con, "all", query="")
    elapsed = time.perf_counter() - start
    assert scanned == 4000 and len(found) == 1000 and counts["invoice"] == 1000
    assert elapsed < 2.0, elapsed
    con.close()


# ---------------------------------------------------------------- навигация, стил, класически вид

def test_nav_has_both_modules_in_management_section(employee_client):
    html = employee_client.get("/fleet").get_data(as_text=True)
    nav = html[html.index("Управление"):]
    assert nav.index('href="/carriers"') < nav.index('href="/fleet"') < nav.index('href="/orders"')


def test_modern_modules_css_scopes_existing_modules_to_modern():
    """Полировката на съществуващите модули е само под data-ui="modern";
    неограничените правила са само за новите класове (fleet-/ord-/mod-)."""
    css = read_source("static", "modern-modules.css")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@media[^{]*\{", "", css)
    for selector_group in re.findall(r"([^{}]+)\{[^{}]*\}", css):
        for sel in selector_group.split(","):
            sel = sel.strip()
            if not sel or sel.startswith(("from", "to")):
                continue
            assert sel.startswith(':root[data-ui="modern"]') or sel.startswith(':root[data-theme="modern-') \
                or re.match(r"^a?\.(fleet|ord|mod)-", sel), sel


def _set_theme(c, theme):
    from conftest import post_with_csrf
    resp = post_with_csrf(c, "/ui/theme", {"theme": theme}, csrf_source_url="/fleet")
    assert resp.status_code in (200, 204, 302), resp.status_code


@pytest.mark.parametrize("path", ["/fleet", "/orders", "/docs", "/carriers", "/reports"])
def test_classic_theme_pages_still_render(admin_client, path):
    _set_theme(admin_client, "light")
    html = admin_client.get(path).get_data(as_text=True)
    assert 'data-ui="classic"' in html
    assert "modern-modules.css" in html


# ---------------------------------------------------------------- e2e

def _e2e_theme(pg, base, theme):
    tok = pg.eval_on_selector('input[name="csrf_token"]', "e => e.value")
    resp = pg.request.post(base + "/ui/theme", form={"theme": theme, "csrf_token": tok})
    assert resp.status in (200, 204, 302)


def _seed_e2e(db_module):
    con = db_module.get_db()
    _carrier(con, "Транс Експрес ЕООД с много дълго име за проверка на пренасянето",
             trucks=("CA 1234 BX", "CB 5678 KH"), trailers=("CA 9001 EE",), drivers=("Иван Петров",))
    cmr = _doc(con, "cmr", {"truck_reg": "CA1234BX", "place_loading": "София, България",
                            "place_delivery": "Сао Пауло, Бразилия", "driver": "Георги Иванов"})
    _, _, pk, _ = _po_fixture(con)
    _ship(con, cmr, "loaded", members=(pk,))
    con.commit()
    con.close()


@pytest.mark.e2e
@pytest.mark.parametrize("theme", ["modern-hybrid", "modern-dark"])
@pytest.mark.parametrize("width", [1366, 390])
def test_e2e_fleet_and_orders_modern(live_server, e2e_context_factory, db_module, theme, width):
    _seed_e2e(db_module)
    ctx = e2e_context_factory(viewport={"width": width, "height": 900})
    pg = ctx.new_page()
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    e2e_login(pg, live_server)
    _e2e_theme(pg, live_server, theme)
    pg.goto(live_server + "/fleet")
    assert pg.get_attribute("html", "data-ui") == "modern"
    assert pg.locator(".fleet-card").count() == 3
    assert pg.locator(".fleet-card--on_trip .fleet-plate").inner_text() == "CA 1234 BX"
    assert pg.evaluate("document.documentElement.scrollWidth") <= width
    # Живо търсене по рег. № (без презареждане).
    pg.fill("#f-fleet-q", "5678")
    pg.wait_for_function("document.querySelectorAll('.fleet-card').length === 1")
    pg.goto(live_server + "/orders")
    row = pg.locator("details.ord-row").first
    assert "4500077001" in row.inner_text()
    row.locator("summary").click()
    assert row.get_attribute("open") is not None
    assert row.locator(".ord-detail a").count() >= 4
    assert pg.evaluate("document.documentElement.scrollWidth") <= width
    assert errors == []


@pytest.mark.e2e
def test_e2e_fleet_and_orders_classic(page, live_server, db_module):
    _seed_e2e(db_module)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    e2e_login(page, live_server)
    _e2e_theme(page, live_server, "light")
    for path in ("/fleet", "/orders", "/docs"):
        page.goto(live_server + path)
        assert page.get_attribute("html", "data-ui") == "classic"
        assert page.evaluate("document.documentElement.scrollWidth") <= page.viewport_size["width"]
    assert errors == []
