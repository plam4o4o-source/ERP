# -*- coding: utf-8 -*-
"""Заявка (10.12.2026): готовност за задължителното електронно фактуриране
(ЗИД на ЗДДС, ДВ бр. 110/2026; структурирани фактури EN 16931 от 01.07.2028 г.)
— einvoice_read.py (четец и проверка UBL/CII), einvoice_ready.py (страница
„Е-фактури 2028“), docs/Е-ФАКТУРИРАНЕ_2028.md."""
import io
import os

import pytest

from conftest import ROOT, post_with_csrf
from test_fin_v383 import _brazil, _italy, _seller, _xml

CII = """<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
  xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
  xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
 <rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter>
   <ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>
 <rsm:ExchangedDocument><ram:ID>0000004521</ram:ID><ram:TypeCode>380</ram:TypeCode>
   <ram:IssueDateTime><udt:DateTimeString format="102">20280703</udt:DateTimeString></ram:IssueDateTime>
   <ram:IncludedNote><ram:Content>Транспорт София – Варна</ram:Content></ram:IncludedNote></rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction>
  <ram:IncludedSupplyChainTradeLineItem>
   <ram:AssociatedDocumentLineDocument><ram:LineID>1</ram:LineID></ram:AssociatedDocumentLineDocument>
   <ram:SpecifiedTradeProduct><ram:SellerAssignedID>TR-01</ram:SellerAssignedID><ram:Name>Транспортна услуга</ram:Name></ram:SpecifiedTradeProduct>
   <ram:SpecifiedLineTradeAgreement><ram:NetPriceProductTradePrice><ram:ChargeAmount>450.00</ram:ChargeAmount></ram:NetPriceProductTradePrice></ram:SpecifiedLineTradeAgreement>
   <ram:SpecifiedLineTradeDelivery><ram:BilledQuantity unitCode="C62">2</ram:BilledQuantity></ram:SpecifiedLineTradeDelivery>
   <ram:SpecifiedLineTradeSettlement><ram:ApplicableTradeTax><ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>20</ram:RateApplicablePercent></ram:ApplicableTradeTax>
    <ram:SpecifiedTradeSettlementLineMonetarySummation><ram:LineTotalAmount>900.00</ram:LineTotalAmount></ram:SpecifiedTradeSettlementLineMonetarySummation></ram:SpecifiedLineTradeSettlement>
  </ram:IncludedSupplyChainTradeLineItem>
  <ram:ApplicableHeaderTradeAgreement><ram:BuyerReference>PO-77</ram:BuyerReference>
   <ram:SellerTradeParty><ram:Name>Балкан Карго ООД</ram:Name>
    <ram:SpecifiedLegalOrganization><ram:ID>201234567</ram:ID></ram:SpecifiedLegalOrganization>
    <ram:PostalTradeAddress><ram:PostcodeCode>1000</ram:PostcodeCode><ram:LineOne>ул. Товарна 1</ram:LineOne><ram:CityName>София</ram:CityName><ram:CountryID>BG</ram:CountryID></ram:PostalTradeAddress>
    <ram:URIUniversalCommunication><ram:URIID schemeID="9926">BG201234567</ram:URIID></ram:URIUniversalCommunication>
    <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">BG201234567</ram:ID></ram:SpecifiedTaxRegistration></ram:SellerTradeParty>
   <ram:BuyerTradeParty><ram:Name>BBS Bulgaria Ltd</ram:Name>
    <ram:PostalTradeAddress><ram:PostcodeCode>5300</ram:PostcodeCode><ram:LineOne>ul. Industrialna 5</ram:LineOne><ram:CityName>Gabrovo</ram:CityName><ram:CountryID>BG</ram:CountryID></ram:PostalTradeAddress>
    <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">BG123456789</ram:ID></ram:SpecifiedTaxRegistration></ram:BuyerTradeParty>
  </ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeDelivery/>
  <ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
   <ram:SpecifiedTradeSettlementPaymentMeans><ram:TypeCode>30</ram:TypeCode>
    <ram:PayeePartyCreditorFinancialAccount><ram:IBANID>BG80BNBG96611020345678</ram:IBANID></ram:PayeePartyCreditorFinancialAccount></ram:SpecifiedTradeSettlementPaymentMeans>
   <ram:ApplicableTradeTax><ram:CalculatedAmount>180.00</ram:CalculatedAmount><ram:TypeCode>VAT</ram:TypeCode><ram:BasisAmount>900.00</ram:BasisAmount><ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>20</ram:RateApplicablePercent></ram:ApplicableTradeTax>
   <ram:SpecifiedTradePaymentTerms><ram:Description>30 дни</ram:Description><ram:DueDateDateTime><udt:DateTimeString format="102">20280802</udt:DateTimeString></ram:DueDateDateTime></ram:SpecifiedTradePaymentTerms>
   <ram:SpecifiedTradeSettlementHeaderMonetarySummation><ram:LineTotalAmount>900.00</ram:LineTotalAmount><ram:TaxBasisTotalAmount>900.00</ram:TaxBasisTotalAmount>
    <ram:TaxTotalAmount currencyID="EUR">180.00</ram:TaxTotalAmount><ram:GrandTotalAmount>1080.00</ram:GrandTotalAmount><ram:DuePayableAmount>1080.00</ram:DuePayableAmount></ram:SpecifiedTradeSettlementHeaderMonetarySummation>
  </ram:ApplicableHeaderTradeSettlement>
 </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>""".encode("utf-8")


def _rules(findings, level="error"):
    return {f["rule"] for f in findings if f["level"] == level}


# ---------------------------------------------------------------- четец и проверка

def test_own_ubl_einvoice_parses_and_passes_the_core_rules(admin_client, db_module):
    import einvoice_read
    _seller(db_module)
    inv = einvoice_read.parse(_xml(admin_client, _brazil(admin_client)))
    assert inv["syntax"] == "UBL" and inv["number"] == "BR-0001" and inv["currency"] == "EUR"
    assert inv["seller"]["vat"] == "BG123456789" and inv["seller"]["country"] == "BG"
    assert inv["buyer"]["country"] == "BR" and len(inv["lines"]) == 2
    assert inv["tax_subtotals"][0]["category"] == "G" and inv["tax_subtotals"][0]["exemption_code"]
    findings = einvoice_read.validate(inv)
    assert einvoice_read.summary(findings) == {"errors": 0, "warnings": 0, "ok": True}, findings


def test_intra_community_einvoice_passes_including_delivery_rules(admin_client, db_module):
    import einvoice_read
    _seller(db_module)
    inv = einvoice_read.parse(_xml(admin_client, _italy(admin_client)))
    assert inv["tax_subtotals"][0]["category"] == "K" and inv["buyer"]["vat"].startswith("IT")
    assert inv["delivery"]["country"] == "IT" and inv["delivery"]["date"]
    assert not _rules(einvoice_read.validate(inv))


def test_cii_domestic_invoice_with_vat_parses_and_validates():
    import einvoice_read
    inv = einvoice_read.parse(CII)
    assert inv["syntax"] == "CII" and inv["number"] == "0000004521"
    assert inv["issue_date"] == "2028-07-03" and inv["due_date"] == "2028-08-02"
    assert inv["seller"]["name"] == "Балкан Карго ООД" and inv["seller"]["vat"] == "BG201234567"
    assert inv["seller"]["endpoint_scheme"] == "9926" and inv["buyer"]["vat"] == "BG123456789"
    assert str(inv["totals"]["payable"]) == "1080.00" and inv["payment"]["iban"].startswith("BG80")
    assert inv["lines"][0]["name"] == "Транспортна услуга" and str(inv["lines"][0]["net"]) == "900.00"
    assert not einvoice_read.validate(inv)


@pytest.mark.parametrize("old,new,rule", [
    (b"<ram:GrandTotalAmount>1080.00", b"<ram:GrandTotalAmount>1090.00", "BR-CO-15"),
    (b"<ram:CalculatedAmount>180.00", b"<ram:CalculatedAmount>150.00", "BR-CO-17"),
    (b"<ram:TaxBasisTotalAmount>900.00", b"<ram:TaxBasisTotalAmount>950.00", "BR-CO-13"),
    (b"<ram:ID>0000004521</ram:ID>", b"<ram:ID></ram:ID>", "BR-02"),
    (b'<ram:BilledQuantity unitCode="C62">2', b'<ram:BilledQuantity unitCode="">2', "BR-23"),
    (b"<ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>20</ram:RateApplicablePercent></ram:ApplicableTradeTax>\n   <ram:SpecifiedTradePaymentTerms>",
     b"<ram:CategoryCode>S</ram:CategoryCode><ram:RateApplicablePercent>0</ram:RateApplicablePercent></ram:ApplicableTradeTax>\n   <ram:SpecifiedTradePaymentTerms>", "BR-S-05"),
    (b'<ram:ID schemeID="VA">BG123456789</ram:ID>', b'<ram:ID schemeID="VA">123456789</ram:ID>', "BR-CO-09"),
    (b"<ram:LineTotalAmount>900.00</ram:LineTotalAmount></ram:SpecifiedTradeSettlementLineMonetarySummation>",
     b"<ram:LineTotalAmount>800.00</ram:LineTotalAmount></ram:SpecifiedTradeSettlementLineMonetarySummation>", "BR-CO-10"),
])
def test_validator_catches_broken_invoices(old, new, rule):
    import einvoice_read
    assert old in CII
    findings = einvoice_read.validate(einvoice_read.parse(CII.replace(old, new, 1)))
    assert rule in _rules(findings), findings


def test_zero_rated_category_needs_a_reason_and_zero_percent(admin_client, db_module):
    import einvoice_read
    _seller(db_module)
    xml = _xml(admin_client, _brazil(admin_client))
    inv = einvoice_read.parse(xml)
    inv["tax_subtotals"][0]["exemption_code"] = inv["tax_subtotals"][0]["exemption_reason"] = ""
    assert "BR-EX-10" in _rules(einvoice_read.validate(inv))
    inv = einvoice_read.parse(xml)
    inv["tax_subtotals"][0]["percent"] = einvoice_read.D("20")
    assert "BR-0-05" in _rules(einvoice_read.validate(inv))


@pytest.mark.parametrize("data,code", [
    (b"", "empty"), (b"   ", "empty"), (b"<a><b></a>", "xml"), (b"<Order/>", "unknown_root"),
    (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><Invoice/>', "dtd"),
], ids=["empty", "blank", "broken", "unknown_root", "dtd"])
def test_reader_rejects_unsafe_or_foreign_files(data, code):
    import einvoice_read
    with pytest.raises(einvoice_read.EInvoiceReadError) as exc:
        einvoice_read.parse(data)
    assert exc.value.code == code


def test_reader_rejects_a_file_over_the_size_limit(monkeypatch):
    """Заявка (10.12.2026): границата се проверява с намален таван, не с
    5-мегабайтов параметър — тестът с такъв параметър увисваше машината на
    Windows в GitHub Actions (изданията 3.91.0 и 3.92.0 не се изграждаха)."""
    import einvoice_read
    monkeypatch.setattr(einvoice_read, "MAX_BYTES", 1000)
    with pytest.raises(einvoice_read.EInvoiceReadError) as exc:
        einvoice_read.parse(b"<Invoice>" + b"x" * 1000 + b"</Invoice>")
    assert exc.value.code == "too_big"
    with pytest.raises(einvoice_read.EInvoiceReadError) as exc:
        einvoice_read.parse(b"<Order>" + b"x" * 900 + b"</Order>")
    assert exc.value.code == "unknown_root", "под тавана файлът стига до разбора"


def test_ubl_credit_note_is_read():
    import einvoice_read
    xml = ("""<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
      xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
      xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
      <cbc:CustomizationID>urn:cen.eu:en16931:2017</cbc:CustomizationID><cbc:ID>KI-9</cbc:ID>
      <cbc:IssueDate>2028-07-10</cbc:IssueDate><cbc:CreditNoteTypeCode>381</cbc:CreditNoteTypeCode>
      <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
      <cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>0000004521</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>
      <cac:CreditNoteLine><cbc:ID>1</cbc:ID><cbc:CreditedQuantity unitCode="C62">1</cbc:CreditedQuantity>
        <cbc:LineExtensionAmount currencyID="EUR">10.00</cbc:LineExtensionAmount>
        <cac:Item><cbc:Name>Отстъпка</cbc:Name><cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>20</cbc:Percent></cac:ClassifiedTaxCategory></cac:Item>
        <cac:Price><cbc:PriceAmount currencyID="EUR">10.00</cbc:PriceAmount></cac:Price></cac:CreditNoteLine>
      </CreditNote>""").encode("utf-8")
    inv = einvoice_read.parse(xml)
    assert inv["credit_note"] and inv["type_code"] == "381" and inv["preceding_invoice"] == "0000004521"
    assert str(inv["lines"][0]["qty"]) == "1"
    assert {"BR-06", "BR-07", "BR-12", "BR-CO-18"} <= _rules(einvoice_read.validate(inv))


# ---------------------------------------------------------------- обхват и страницата

def test_recipient_scope():
    import einvoice_ready as er
    assert er.recipient_scope("BG") == "bg" and er.recipient_scope("bg") == "bg"
    assert er.recipient_scope("IT") == "eu" and er.recipient_scope("NO") == "third"
    assert er.recipient_scope("BR") == "third" and er.recipient_scope("") == "unknown"


def test_page_says_exports_are_outside_the_mandate(admin_client, db_module):
    _seller(db_module)
    _brazil(admin_client)
    _italy(admin_client)
    page = admin_client.get("/einvoice").get_data(as_text=True)
    assert "01.07.2028" in page and "ДВ бр. 110" in page
    assert "Всички разпознати получатели са извън България" in page
    assert "ei-verdict--ok" in page and "2 / 2" in page  # и двете фактури минават самопроверката
    assert 'name="xml_file"' in page


def test_page_warns_about_bulgarian_recipients(admin_client, db_module):
    _seller(db_module)
    con = db_module.get_db()
    con.execute("INSERT INTO invoice_clients (name, billing_name, billing_address) VALUES (?, ?, ?)",
                ("Местен Клиент ЕООД", "Местен Клиент ЕООД", "ул. Първа 1\n4000 Пловдив\nBulgaria"))
    con.execute("INSERT INTO invoice_clients (name, billing_name, billing_address) VALUES (?, ?, ?)",
                ("ABB Norway AS", "ABB Norway AS", "Bergerveien 12\n1375 Billingstad\nNorway"))
    con.commit()
    page = admin_client.get("/einvoice").get_data(as_text=True)
    assert "Имате получатели в България (клиенти: 1," in page and "ei-verdict--warn" in page
    assert "ei-scope--bg" in page and "ei-scope--third" in page
    assert "ДДС номер" in page  # липсващ ДДС № на българския клиент


def test_seller_checks_flag_missing_company_data(flask_app, db_module):
    import einvoice_ready as er
    with flask_app.test_request_context():
        checks = {c["label"]: c for c in er.seller_checks({})}
        assert not checks["ДДС номер (с код на държавата)"]["ok"] and checks["ДДС номер (с код на държавата)"]["required"]
        full = er.seller_checks({"sender_name": "BBS", "sender_vat": "BG123456789", "sender_eik": "123456789",
                                 "sender_address": "ул. 1", "sender_city": "Габрово", "sender_postcode": "5300",
                                 "sender_country": "България", "sender_iban": "BG80BNBG96611020345678",
                                 "sender_email": "a@b.bg"})
        assert all(c["ok"] for c in full), [c for c in full if not c["ok"]]


def test_invoice_with_missing_seller_vat_is_listed_as_a_problem(admin_client, db_module):
    _brazil(admin_client)  # без данни на фирмата
    page = admin_client.get("/einvoice").get_data(as_text=True)
    assert "0 / 1" in page and "Липсва ДДС № на фирмата изпращач" in page


def test_upload_shows_a_received_structured_invoice(admin_client):
    resp = post_with_csrf(admin_client, "/einvoice/view", {"xml_file": (io.BytesIO(CII), "faktura.xml")},
                          csrf_source_url="/einvoice", content_type="multipart/form-data")
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Балкан Карго ООД" in page and "0000004521" in page and "1 080.00" in page
    assert "BG80BNBG96611020345678" in page and "CII" in page
    assert "Проверката по основните правила на EN 16931 минава" in page


def test_upload_reports_rule_violations_and_bad_files(admin_client):
    broken = CII.replace(b"<ram:GrandTotalAmount>1080.00", b"<ram:GrandTotalAmount>1090.00", 1)
    page = post_with_csrf(admin_client, "/einvoice/view", {"xml_file": (io.BytesIO(broken), "f.xml")},
                          csrf_source_url="/einvoice", content_type="multipart/form-data").get_data(as_text=True)
    assert "BR-CO-15" in page and "ei-check is-bad" in page
    resp = post_with_csrf(admin_client, "/einvoice/view", {"xml_file": (io.BytesIO(b"not xml"), "f.xml")},
                          csrf_source_url="/einvoice", content_type="multipart/form-data", follow_redirects=True)
    assert "Файлът не е валиден XML" in resp.get_data(as_text=True)
    resp = post_with_csrf(admin_client, "/einvoice/view", {}, csrf_source_url="/einvoice", follow_redirects=True)
    assert "Изберете XML файл" in resp.get_data(as_text=True)


def test_invoice_view_has_the_check_button_and_check_page(admin_client, employee_client, db_module):
    _seller(db_module)
    doc_id = _brazil(admin_client)
    assert "/doc/%d/einvoice-check" % doc_id in admin_client.get("/doc/%d" % doc_id).get_data(as_text=True)
    page = employee_client.get("/doc/%d/einvoice-check" % doc_id).get_data(as_text=True)
    assert "BR-0001" in page and "ABB ELETRIFICACAO LTDA" in page and "ei-check is-ok" in page


def test_check_is_only_for_invoices_and_needs_login(admin_client, client):
    from conftest import issue_cmr
    cmr = issue_cmr(admin_client)
    assert admin_client.get("/doc/%d/einvoice-check" % cmr).status_code == 404
    assert "einvoice-check" not in admin_client.get("/doc/%d" % cmr).get_data(as_text=True)
    assert client.get("/einvoice").status_code == 302
    assert client.post("/einvoice/view").status_code in (302, 400)


def test_menu_has_the_page_and_requirements_document_exists(employee_client):
    assert 'href="/einvoice"' in employee_client.get("/").get_data(as_text=True)
    doc = open(os.path.join(ROOT, "docs", "Е-ФАКТУРИРАНЕ_2028.md"), encoding="utf-8").read()
    for needle in ("ДВ бр. 110", "01.07.2028", "EN 16931", "UBL 2.1", "Източници"):
        assert needle in doc


# ---------------------------------------------------------------- e2e

@pytest.mark.e2e
@pytest.mark.parametrize("width", [1366, 390])
def test_readiness_page_and_upload_in_the_browser(page, live_server, tmp_path, width):
    pytest.importorskip("playwright.sync_api")
    from conftest import e2e_login
    path = tmp_path / "faktura.xml"
    path.write_bytes(CII)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_viewport_size({"width": width, "height": 900})
    e2e_login(page, live_server)
    page.goto(live_server + "/einvoice")
    assert page.locator("#timeline tr").count() == 6
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.set_input_files("#f-ei-xml", str(path))
    page.click("#incoming button[type=submit]")
    page.wait_for_selector(".ei-doc")
    assert "Балкан Карго ООД" in page.inner_text(".ei-parties")
    assert "1 080.00" in page.inner_text(".ei-totals")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert not errors
