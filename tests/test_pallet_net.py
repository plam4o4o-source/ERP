# -*- coding: utf-8 -*-
"""Заявка (30.11.2026): „добави като нова функция изчисляването на нетно на
материали на палет“ (pallet_net.py, _pallet_net.html, app.js bindPalletNetMaterials)."""
import json

import pytest

from conftest import post_with_csrf
from test_invoices import _load_catalog

ITEMS = [
    {"order_no": "4700201619", "pos": "10", "reference": "GLBK400002P0012", "reference_desc": "", "qty": "20"},
    {"order_no": "4700201619", "pos": "20", "reference": "GLBK400001P0200", "reference_desc": "C-Profile 2", "qty": "400"},
]


def _calc(client, items, gross="", items_format="orders"):
    return post_with_csrf(client, "/pallet/net-from-materials",
                          {"items": json.dumps(items), "items_format": items_format, "gross": gross},
                          csrf_source_url="/pallet/new").get_json()


def test_compute_sums_qty_times_catalog_net(flask_app, db_module, admin_client):
    import pallet_net
    _load_catalog(admin_client)
    with flask_app.app_context():
        r = pallet_net.compute(db_module.get_db(), ITEMS, "orders", gross="250")
    # 20 × 2,21 + 400 × 0,383 = 44,2 + 153,2 = 197,4
    assert r["complete"] and r["total"] == "197.4"
    assert [x["net_row"] for x in r["rows"]] == ["44.2", "153.2"]
    assert r["rows"][0]["description"] == "C-PROFILE 3   1150MM"  # от справочника, когато редът е без описание
    assert r["packaging"] == "52.6" and not r["over_gross"]


def test_missing_material_makes_the_result_incomplete(flask_app, db_module, admin_client):
    import pallet_net
    _load_catalog(admin_client)
    items = ITEMS + [{"reference": "NEMA-TAKAV", "qty": "3"}, {"reference": "", "qty": "1"},
                     {"reference": "GLBK400002P0012", "qty": "абв"}, {"reference": "", "qty": ""}]
    with flask_app.app_context():
        r = pallet_net.compute(db_module.get_db(), items, "orders")
    assert not r["complete"] and r["problems"] == 3
    assert [x["status"] for x in r["rows"]] == ["ok", "ok", "not_found", "no_code", "bad_qty"]
    assert r["total"] == "197.4"  # само редовете с данни — показва се като непълно


def test_manual_format_uses_code_column(flask_app, db_module, admin_client):
    import pallet_net
    _load_catalog(admin_client)
    with flask_app.app_context():
        r = pallet_net.compute(db_module.get_db(), [{"code": "GLBK400001P0200", "qty": "10"}], "manual")
    assert r["total"] == "3.83" and r["complete"]


def test_net_over_gross_is_flagged(admin_client):
    _load_catalog(admin_client)
    payload = _calc(admin_client, ITEMS, gross="150")
    assert payload["ok"] and payload["complete"]
    assert "по-голямо от брутото" in payload["html"]
    assert "data-pnet-fill" not in payload["html"]  # не се предлага за попълване


def test_endpoint_returns_breakdown_and_fill_button(admin_client):
    _load_catalog(admin_client)
    payload = _calc(admin_client, ITEMS, gross="250")
    assert payload["total"] == "197.4"
    html = payload["html"]
    assert 'data-pnet-fill="197.4"' in html and "палет и опаковка" in html
    assert "GLBK400001P0200" in html and "Общо нето" in html


def test_incomplete_result_offers_no_fill_and_links_the_catalog(admin_client):
    payload = _calc(admin_client, [{"reference": "NEMA-TAKAV", "qty": "3"}])
    assert payload["ok"] and not payload["complete"] and payload["total"] == ""
    assert "data-pnet-fill" not in payload["html"]
    assert "няма го в справочника" in payload["html"] and "/materials" in payload["html"]


def test_employee_can_calculate(employee_client):
    assert _calc(employee_client, ITEMS)["ok"] is True


def test_requires_login(client):
    assert client.post("/pallet/net-from-materials").status_code in (302, 400)


def test_pallet_form_has_the_button_on_every_card(admin_client):
    page = admin_client.get("/pallet/new").get_data(as_text=True)
    assert page.count("data-pnet-calc") == 2  # основната карта + шаблонът за следваща карта


def _issue_pallet(client, items, net=""):
    data = {"client_name": "Клиент ЕООД", "gross": "250", "net": net, "items_format": "orders",
            "items_json": json.dumps(items)}
    resp = post_with_csrf(client, "/pallet/new", data, csrf_source_url="/pallet/new")
    return int(resp.headers["Location"].rstrip("/").rsplit("/", 1)[-1])


def test_pallet_view_shows_the_breakdown_and_compares_with_recorded_net(admin_client):
    _load_catalog(admin_client)
    doc_id = _issue_pallet(admin_client, ITEMS, net="197.4")
    page = admin_client.get("/doc/%d" % doc_id).get_data(as_text=True)
    assert "pallet-net-panel" in page and "197.4" in page
    assert "съвпада" in page
    other = _issue_pallet(admin_client, ITEMS, net="230")
    assert "различава се" in admin_client.get("/doc/%d" % other).get_data(as_text=True)
    # Етикетът 100×150 не показва панела.
    assert "pallet-net-panel" not in admin_client.get("/doc/%d?format=label" % doc_id).get_data(as_text=True)


@pytest.mark.e2e
def test_net_from_materials_fills_the_net_field(page, live_server):
    pytest.importorskip("playwright.sync_api")
    from conftest import e2e_login
    import db as dbm
    con = dbm.get_db()
    for code, desc, net in (("GLBK400002P0012", "C-PROFILE 3", "2.21"), ("GLBK400001P0200", "C-PROFILE 2", "0.383")):
        con.execute("INSERT INTO materials (code, description, net_weight) VALUES (?, ?, ?)", (code, desc, net))
    con.commit()
    e2e_login(page, live_server)
    page.goto(live_server + "/pallet/new")
    page.fill("#f-gross", "250")
    rows = page.locator("#pallet-cards .pallet-card").first.locator("table.items tbody tr")
    for i, it in enumerate(ITEMS):
        if i >= rows.count():
            page.locator("#pallet-cards .pallet-card").first.locator("[data-add-row]").click()
        row = rows.nth(i)
        row.locator('[data-field="reference"]').fill(it["reference"])
        row.locator('[data-field="qty"]').fill(it["qty"])
    page.click("[data-pnet-calc]")
    page.wait_for_selector("[data-pnet-fill]")
    assert "197.4" in page.inner_text(".pnet-summary")
    page.click("[data-pnet-fill]")
    assert page.input_value("#f-net") == "197.4"
    # Промяна в редовете маха остарелия резултат.
    rows.nth(0).locator('[data-field="qty"]').fill("21")
    assert page.locator("[data-pnet-fill]").count() == 0
