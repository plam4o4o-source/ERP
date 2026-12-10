# -*- coding: utf-8 -*-
"""Заявка (10.12.2026): „Добави издаване на фактури с ДДС към български
получатели“ — invoice_bg.py, invoice_bg_form.html / invoice_bg_print.html,
ДДС по ставки в fin_data/einvoice, проверки по чл. 114 ЗДДС."""
import decimal
import json
import xml.etree.ElementTree as ET

import pytest

from conftest import post_with_csrf
from test_fin_v383 import SELLER, _brazil, _seller

URL = "/invoice-bg/new"
NS = {"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
      "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"}

ITEMS = [
    {"description": "Транспорт Габрово – София", "unit": "курс", "qty": "2", "unit_price": "450",
     "vat": "20"},
    {"description": "Хотелска услуга", "unit": "нощ", "qty": "3", "unit_price": "33.335", "vat": "9"},
]


def _form(number="0000000101", items=None, **extra):
    data = {
        "invoice_number": number, "doc_date": "2026-12-10", "tax_date": "2026-12-09",
        "place": "Габрово",
        "sender_name": SELLER["sender_name"], "sender_address": "ул. Индустриална 5, 5300 Габрово",
        "sender_eik": "123456789", "sender_vat": "BG123456789", "sender_mol": "Иван Иванов",
        "consignee_name": "Балкан Карго ООД", "consignee_address": "ул. Товарна 1",
        "consignee_city": "1000 София", "consignee_eik": "201234567",
        "consignee_vat": "BG201234567", "consignee_contact": "Петър Петров",
        "payment_method": "По банков път", "payment_due": "2027-01-09",
        "sender_iban": "BG80BNBG96611020345678", "sender_bic": "BNBGBGSD",
        "sender_bank": "Postbank Gabrovo", "compiled_by": "Админ",
        "items_json": json.dumps(items if items is not None else ITEMS),
    }
    data.update(extra)
    return data


def _issue(client, **kw):
    resp = post_with_csrf(client, URL, _form(**kw), csrf_source_url=URL, follow_redirects=False)
    return resp


def _issued_id(resp):
    assert resp.status_code == 302 and "/doc/" in resp.headers["Location"], resp.headers.get("Location")
    return int(resp.headers["Location"].split("?")[0].rstrip("/").rsplit("/", 1)[-1])


def _flashes(client):
    with client.session_transaction() as s:
        return [m for _c, m in s.get("_flashes", [])]


# ---------------------------------------------------------------- суми по ставки

def test_summary_rounds_rows_then_vat_per_rate_once():
    import invoice_bg
    s = invoice_bg.summary(ITEMS + [
        {"description": "Превоз", "qty": "1", "unit_price": "100", "vat": "0"},
        {"description": "Застраховка", "qty": "1", "unit_price": "10", "vat": "exempt"},
        {"description": "Отпадъци", "qty": "1", "unit_price": "5", "vat": "reverse"},
        {"description": "без ставка", "qty": "1", "unit_price": "1"}])
    by = {g["key"]: g for g in s["groups"]}
    # 3 × 33.335 = 100.005 → 100.01 (ред) → ДДС 9 % = 9.0009 → 9.00
    assert by["9"]["base_text"] == "100.01" and by["9"]["vat_text"] == "9.00"
    # ред без ставка → 20 %; 900 + 1 = 901 → ДДС 180.20
    assert by["20"]["base_text"] == "901.00" and by["20"]["vat_text"] == "180.20"
    assert by["0"]["vat_text"] == by["exempt"]["vat_text"] == by["reverse"]["vat_text"] == "0.00"
    assert s["net_text"] == "1116.01" and s["vat_text"] == "189.20" and s["total_text"] == "1305.21"
    assert s["needs_basis"] and s["reverse"]
    assert [g["key"] for g in s["groups"]] == ["20", "9", "0", "exempt", "reverse"]


def test_suggest_number_runs_across_years_and_types(con, db_module):
    import invoice_bg
    assert invoice_bg.suggest_number(con) == ""
    for number, year, doc_type in (("0000012957", 2025, "invoice_dubai"), ("BR-0099", 2026, "invoice_br"),
                                   ("0000000101", 2026, "invoice_bg")):
        con.execute("INSERT INTO documents (doc_type, number, year, seq, barcode, data, created_by)"
                    " VALUES (?, ?, ?, 1, ?, '{}', 1)", (doc_type, number, year, "B" + number))
    assert invoice_bg.suggest_number(con) == "0000012958"
    assert [r["doc_type"] for r in invoice_bg.number_taken(con, "0000012957")] == ["invoice_dubai"]


# ---------------------------------------------------------------- издаване и бланка

def test_issue_and_print_has_the_article_114_elements(admin_client, db_module):
    _seller(db_module)
    doc_id = _issued_id(_issue(admin_client))
    page = admin_client.get("/doc/%d" % doc_id).get_data(as_text=True)
    for text in ("ФАКТУРА", "№ 0000000101", "Дата на издаване", "10.12.2026",
                 "Дата на данъчното събитие", "09.12.2026", "ДОСТАВЧИК", "ПОЛУЧАТЕЛ",
                 "Балкан Карго ООД", "201234567", "BG201234567", "123456789", "BG123456789",
                 "Транспорт Габрово – София", "Ед. цена без ДДС", "Данъчна основа 20 %",
                 "Данъчна основа 9 %", "ДДС 20 %", "180.00", "9.00",
                 "Общо данъчна основа", "1000.01", "Общо ДДС", "189.00",
                 "Сума за плащане", "1189.01 EUR", "BG80BNBG96611020345678"):
        assert text in page, text
    assert "Основание за неначисляване" not in page  # само при 0 %/освободена/обратно


def test_invalid_number_and_missing_recipient_ids_block_issuing(admin_client, db_module):
    _seller(db_module)
    resp = _issue(admin_client, number="BG-12", consignee_eik="", consignee_vat="")
    assert resp.status_code == 302 and "restore=" in resp.headers["Location"]
    msgs = " ".join(_flashes(admin_client))
    assert "10 цифри" in msgs and "ЕИК или ДДС № на получателя" in msgs
    assert db_module.get_db().execute(
        "SELECT COUNT(*) FROM documents WHERE doc_type='invoice_bg'").fetchone()[0] == 0


def test_number_used_by_an_export_invoice_is_blocked(admin_client, db_module):
    _seller(db_module)
    _brazil(admin_client, number="0000000500")
    resp = _issue(admin_client, number="0000000500")
    assert "restore=" in resp.headers["Location"]
    assert "вече е използван" in " ".join(_flashes(admin_client))


def test_zero_rate_needs_basis_and_prints_it(admin_client, db_module):
    _seller(db_module)
    items = [{"description": "Международен превоз", "unit": "курс", "qty": "1",
              "unit_price": "1200", "vat": "0"}]
    resp = _issue(admin_client, items=items)
    assert "restore=" in resp.headers["Location"]
    assert "Основание за неначисляване на ДДС" in " ".join(_flashes(admin_client))
    doc_id = _issued_id(_issue(admin_client, items=items, vat_basis="чл. 21, ал. 2 ЗДДС"))
    page = admin_client.get("/doc/%d" % doc_id).get_data(as_text=True)
    assert "Основание за неначисляване на ДДС:" in page and "чл. 21, ал. 2 ЗДДС" in page
    assert "Данъчна основа 0 %" in page and "1200.00 EUR" in page


def test_form_renders_with_suggested_number_and_vat_select(admin_client, db_module):
    _seller(db_module)
    _brazil(admin_client, number="0000000777")
    page = admin_client.get(URL).get_data(as_text=True)
    assert 'value="0000000778"' in page
    assert 'data-select-columns=' in page and "обратно начисляване" in page
    assert 'pattern="\\d{10}"' in page and "invoice-vat-totals" in page
    assert "BG123456789" in page  # доставчикът от Настройки


def test_edit_keeps_checks(admin_client, db_module):
    _seller(db_module)
    doc_id = _issued_id(_issue(admin_client))
    url = "/doc/%d/edit" % doc_id
    data = _form(consignee_address="")
    resp = post_with_csrf(admin_client, url, data, csrf_source_url=url, follow_redirects=False)
    assert "restore=" in resp.headers["Location"]
    data = _form(consignee_address="ул. Нова 2")
    resp = post_with_csrf(admin_client, url, data, csrf_source_url=url, follow_redirects=False)
    assert "restore=" not in resp.headers["Location"]
    assert "ул. Нова 2" in admin_client.get("/doc/%d" % doc_id).get_data(as_text=True)


def test_listed_with_invoices_not_in_all_documents(admin_client, db_module):
    _seller(db_module)
    _issued_id(_issue(admin_client))
    assert "0000000101" in admin_client.get("/invoices").get_data(as_text=True)
    assert "0000000101" not in admin_client.get("/docs").get_data(as_text=True)


# ---------------------------------------------------------------- е-фактура и счетоводство

def test_einvoice_has_vat_breakdown_and_passes_core_rules(admin_client, db_module):
    import einvoice_read
    _seller(db_module)
    items = ITEMS + [{"description": "Освободена", "qty": "1", "unit_price": "10", "vat": "exempt"}]
    doc_id = _issued_id(_issue(admin_client, items=items, vat_basis="чл. 45 ЗДДС"))
    resp = admin_client.get("/doc/%d/einvoice.xml" % doc_id)
    assert resp.status_code == 200, resp.headers.get("Location")
    root = ET.fromstring(resp.data)
    assert root.find("cbc:TaxPointDate", NS).text == "2026-12-09"
    assert root.find("cbc:DueDate", NS).text == "2027-01-09"
    subs = root.findall("cac:TaxTotal/cac:TaxSubtotal", NS)
    got = [(s.find("cac:TaxCategory/cbc:ID", NS).text, s.find("cac:TaxCategory/cbc:Percent", NS).text,
            s.find("cbc:TaxableAmount", NS).text, s.find("cbc:TaxAmount", NS).text) for s in subs]
    assert got == [("S", "20", "900.00", "180.00"), ("S", "9", "100.01", "9.00"),
                   ("E", "0", "10.00", "0.00")]
    assert root.find("cac:TaxTotal/cbc:TaxAmount", NS).text == "189.00"
    assert root.find("cac:LegalMonetaryTotal/cbc:PayableAmount", NS).text == "1199.01"
    buyer = root.find("cac:AccountingCustomerParty/cac:Party", NS)
    assert buyer.find("cac:PartyTaxScheme/cbc:CompanyID", NS).text == "BG201234567"
    inv = einvoice_read.parse(resp.data)
    findings = einvoice_read.validate(inv)
    assert einvoice_read.summary(findings)["errors"] == 0, findings


def test_einvoice_check_page_reports_ok(admin_client, db_module):
    _seller(db_module)
    doc_id = _issued_id(_issue(admin_client))
    page = admin_client.get("/doc/%d/einvoice-check" % doc_id).get_data(as_text=True)
    assert "Проверката по основните правила на EN 16931 минава" in page


def test_accounting_record_has_real_vat(admin_client, db_module):
    import fin_data
    _seller(db_module)
    doc_id = _issued_id(_issue(admin_client))
    con = db_module.get_db()
    row = con.execute("SELECT d.*, '' AS author FROM documents d WHERE id = ?", (doc_id,)).fetchone()
    rec = fin_data.invoice_record(con, row)
    assert rec["net"] == decimal.Decimal("1000.01") and rec["vat"] == decimal.Decimal("189.00")
    assert rec["total"] == decimal.Decimal("1189.01") and rec["vat_category"] == "S"
    assert rec["buyer"]["eik"] == "201234567" and rec["buyer"]["country"] == "BG"
    assert rec["buyer"]["city"] == "София" and rec["buyer"]["postcode"] == "1000"
    assert [ln["vat_rate"] for ln in rec["lines"]] == [20, 9]


def test_excel_export_of_the_invoice_has_vat_totals(admin_client, db_module):
    import io as _io
    import openpyxl
    _seller(db_module)
    doc_id = _issued_id(_issue(admin_client))
    resp = admin_client.get("/doc/%d/export.xlsx" % doc_id)
    assert resp.status_code == 200
    ws = openpyxl.load_workbook(_io.BytesIO(resp.data)).active
    values = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    joined = " | ".join(values)
    assert "Сума за плащане, EUR" in joined and "1189.01" in joined and "189.00" in joined
    assert "9 %" in joined


# ---------------------------------------------------------------- в браузъра

@pytest.mark.e2e
@pytest.mark.parametrize("width", [1366, 390])
def test_form_live_vat_totals_and_issue_in_the_browser(page, live_server, db_module, width):
    pytest.importorskip("playwright.sync_api")
    from conftest import e2e_login
    _seller(db_module)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_viewport_size({"width": width, "height": 900})
    e2e_login(page, live_server)
    page.goto(live_server + URL)
    page.fill("#f-invoice_number", "0000000042")
    page.fill("#f-consignee_name", "Балкан Карго ООД")
    page.fill("#f-consignee_address", "ул. Товарна 1")
    page.fill("#f-consignee_eik", "201234567")
    row = page.locator("#invoice-bg-items tbody tr").first
    row.locator('[data-field="description"]').fill("Транспорт")
    row.locator('[data-field="qty"]').fill("2")
    row.locator('[data-field="unit_price"]').fill("450")
    box = page.locator(".invoice-vat-totals")
    assert "900.00" in box.inner_text() and "180.00" in box.inner_text()
    assert "1080.00" in box.inner_text()
    page.click('[data-add-row="invoice-bg-items"]')
    row2 = page.locator("#invoice-bg-items tbody tr").nth(1)
    row2.locator('[data-field="description"]').fill("Международен превоз")
    row2.locator('[data-field="qty"]').fill("1")
    row2.locator('[data-field="unit_price"]').fill("100")
    row2.locator('select[data-field="vat"]').select_option("0")
    assert page.evaluate("document.getElementById('f-vat_basis').required")
    assert "1180.00" in box.inner_text()
    page.fill("#f-vat_basis", "чл. 21, ал. 2 ЗДДС")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.locator("#main-doc-form button[type=submit]").first.click()
    page.wait_for_selector(".invbg")
    text = page.inner_text(".invbg")
    assert "№ 0000000042" in text and "1180.00 EUR" in text and "чл. 21, ал. 2 ЗДДС" in text
    assert not errors
