# -*- coding: utf-8 -*-
"""Заявка (10.12.2026): „подготви програмата да отговаря на новите изисквания“ —
задължителното електронно фактуриране (ЗИД на ЗДДС, обн. ДВ бр. 110 от
08.12.2026 г.; структурирана фактура по EN 16931, XML UBL 2.1 или CII, от
01.07.2028 г.). Виж docs/Е-ФАКТУРИРАНЕ_2028.md.

Тук: четене на структурирана електронна фактура (EN 16931) в двата допустими
синтаксиса — UBL 2.1 (Invoice / CreditNote) и UN/CEFACT CII — до един общ
речник, и проверка по ОСНОВНИТЕ правила на стандарта (задължителни полета и
аритметика: BR-01…BR-16, BR-21…BR-26, BR-CO-10/13/14/15/16/17, правилата за
категориите S/Z/E/AE/K/G/O). Ползва се за:
- самопроверка на е-фактурите, които програмата създава (einvoice.py);
- преглед на ПОЛУЧЕНА структурирана фактура (от 01.07.2028 г. българските
  доставчици/превозвачи ще издават само такива — PDF не е фактура).

Това НЕ е официалният валидатор (CEN schematron / бъдещата система на НАП) —
хваща най-честите грешки, без мрежа. Файлът е чужд вход: DTD/ENTITY се
отказват преди разбора, размерът е ограничен."""
import decimal
import re
from xml.etree import ElementTree as ET  # nosec B405 -- DTD/ENTITY се отказват в parse() преди разбора

from appcore import N_

MAX_BYTES = 5 * 1024 * 1024
MAX_LINES = 5000
EN16931_MARK = "urn:cen.eu:en16931:2017"
D = decimal.Decimal
_CENT = D("0.01")
#: Допуск при сравняване на суми (закръгляване на редове) — 1 цент на сбор.
_TOL = D("0.01")

VAT_CATEGORY_NAMES = {
    "S": N_("стандартна ставка"), "Z": N_("нулева ставка"), "E": N_("освободена"),
    "AE": N_("обратно начисляване"), "K": N_("вътреобщностна доставка"), "G": N_("износ извън ЕС"),
    "O": N_("извън обхвата на ДДС"), "L": "IGIC", "M": "IPSI",
}
TYPE_NAMES = {"380": N_("Фактура"), "381": N_("Кредитно известие"), "383": N_("Дебитно известие"),
              "384": N_("Коригираща фактура"), "386": N_("Фактура за аванс"), "389": N_("Самофактуриране"),
              "751": N_("Фактура (информация за счетоводството)")}


class EInvoiceReadError(ValueError):
    """Файлът не е четима структурирана фактура. `code`: too_big, empty, dtd,
    xml, unknown_root."""

    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------- помощни

def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kids(el, name):
    return [c for c in el if _local(c.tag) == name] if el is not None else []


def _kid(el, *path):
    """Първият наследник по пътя от локални имена (без значение от префикса)."""
    cur = el
    for name in path:
        nxt = _kids(cur, name)
        if not nxt:
            return None
        cur = nxt[0]
    return cur


def _txt(el, *path):
    node = _kid(el, *path) if path else el
    return (node.text or "").strip() if node is not None else ""


def _attr(el, attr, *path):
    node = _kid(el, *path) if path else el
    return (node.get(attr) or "").strip() if node is not None else ""


def _dec(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = D(text)
    except decimal.InvalidOperation:
        return None
    return value if value.is_finite() else None


def _date(text, fmt=""):
    """ISO дата; CII „102“ (ГГГГММДД) → ГГГГ-ММ-ДД."""
    text = (text or "").strip()
    if re.fullmatch(r"\d{8}", text) and fmt in ("102", ""):
        return "%s-%s-%s" % (text[:4], text[4:6], text[6:])
    return text[:10]


def _party(name="", legal_name="", vat="", company_id="", endpoint="", endpoint_scheme="", street="",
           city="", postcode="", country="", email="", phone=""):
    return {"name": name, "legal_name": legal_name, "vat": vat, "company_id": company_id,
            "endpoint": endpoint, "endpoint_scheme": endpoint_scheme, "street": street, "city": city,
            "postcode": postcode, "country": country.upper(), "email": email, "phone": phone}


# ---------------------------------------------------------------- UBL 2.1

def _ubl_party(node):
    party = _kid(node, "Party")
    if party is None:
        return _party()
    addr = _kid(party, "PostalAddress")
    vat = ""
    for pts in _kids(party, "PartyTaxScheme"):
        if _txt(pts, "TaxScheme", "ID").upper() in ("VAT", ""):
            vat = _txt(pts, "CompanyID")
            break
    street = " ".join(p for p in (_txt(addr, "StreetName"), _txt(addr, "AdditionalStreetName")) if p)
    return _party(
        name=_txt(party, "PartyName", "Name") or _txt(party, "PartyLegalEntity", "RegistrationName"),
        legal_name=_txt(party, "PartyLegalEntity", "RegistrationName"), vat=vat,
        company_id=_txt(party, "PartyLegalEntity", "CompanyID") or _txt(party, "PartyIdentification", "ID"),
        endpoint=_txt(party, "EndpointID"), endpoint_scheme=_attr(party, "schemeID", "EndpointID"),
        street=street, city=_txt(addr, "CityName"), postcode=_txt(addr, "PostalZone"),
        country=_txt(addr, "Country", "IdentificationCode"),
        email=_txt(party, "Contact", "ElectronicMail"), phone=_txt(party, "Contact", "Telephone"))


def _parse_ubl(root, credit):
    line_tag, qty_tag = ("CreditNoteLine", "CreditedQuantity") if credit else ("InvoiceLine", "InvoicedQuantity")
    totals_node = _kid(root, "LegalMonetaryTotal")
    subtotals = []
    tax_total = None
    currency = _txt(root, "DocumentCurrencyCode")
    for tt in _kids(root, "TaxTotal"):
        amount = _kid(tt, "TaxAmount")
        # BT-110 е TaxTotal във валутата на документа (другият е във валутата за ДДС, BT-111).
        if tax_total is None or (amount is not None and amount.get("currencyID") == currency):
            if _kids(tt, "TaxSubtotal") or tax_total is None:
                tax_total = _dec(_txt(tt, "TaxAmount"))
        for sub in _kids(tt, "TaxSubtotal"):
            cat = _kid(sub, "TaxCategory")
            subtotals.append({"category": _txt(cat, "ID").upper(), "percent": _dec(_txt(cat, "Percent")),
                              "taxable": _dec(_txt(sub, "TaxableAmount")), "tax": _dec(_txt(sub, "TaxAmount")),
                              "exemption_code": _txt(cat, "TaxExemptionReasonCode"),
                              "exemption_reason": _txt(cat, "TaxExemptionReason")})
    lines = []
    for ln in _kids(root, line_tag)[:MAX_LINES]:
        item = _kid(ln, "Item")
        cat = _kid(item, "ClassifiedTaxCategory")
        base_qty = _dec(_txt(ln, "Price", "BaseQuantity"))
        lines.append({"id": _txt(ln, "ID"), "name": _txt(item, "Name"), "description": _txt(item, "Description"),
                      "qty": _dec(_txt(ln, qty_tag)), "unit": _attr(ln, "unitCode", qty_tag),
                      "price": _dec(_txt(ln, "Price", "PriceAmount")), "base_qty": base_qty,
                      "net": _dec(_txt(ln, "LineExtensionAmount")),
                      "category": _txt(cat, "ID").upper(), "percent": _dec(_txt(cat, "Percent")),
                      "seller_item_id": _txt(item, "SellersItemIdentification", "ID"),
                      "allowances": bool(_kids(ln, "AllowanceCharge"))})
    means = _kid(root, "PaymentMeans")
    delivery = _kid(root, "Delivery")
    return {
        "syntax": "UBL", "credit_note": credit,
        "customization_id": _txt(root, "CustomizationID"), "profile_id": _txt(root, "ProfileID"),
        "number": _txt(root, "ID"), "issue_date": _date(_txt(root, "IssueDate")),
        "due_date": _date(_txt(root, "DueDate") or _txt(root, "PaymentMeans", "PaymentDueDate")),
        "type_code": _txt(root, "CreditNoteTypeCode" if credit else "InvoiceTypeCode"),
        "currency": currency, "note": " | ".join(_txt(n) for n in _kids(root, "Note") if _txt(n)),
        "buyer_reference": _txt(root, "BuyerReference"), "order_reference": _txt(root, "OrderReference", "ID"),
        "preceding_invoice": _txt(root, "BillingReference", "InvoiceDocumentReference", "ID"),
        "seller": _ubl_party(_kid(root, "AccountingSupplierParty")),
        "buyer": _ubl_party(_kid(root, "AccountingCustomerParty")),
        "delivery": {"date": _date(_txt(delivery, "ActualDeliveryDate")),
                     "country": _txt(delivery, "DeliveryLocation", "Address", "Country", "IdentificationCode").upper(),
                     "city": _txt(delivery, "DeliveryLocation", "Address", "CityName"),
                     "name": _txt(delivery, "DeliveryParty", "PartyName", "Name")},
        "payment": {"means_code": _txt(means, "PaymentMeansCode"),
                    "iban": _txt(means, "PayeeFinancialAccount", "ID"),
                    "bic": _txt(means, "PayeeFinancialAccount", "FinancialInstitutionBranch", "ID"),
                    "terms": _txt(root, "PaymentTerms", "Note")},
        "tax_subtotals": subtotals,
        "totals": {"line_ext": _dec(_txt(totals_node, "LineExtensionAmount")),
                   "tax_exclusive": _dec(_txt(totals_node, "TaxExclusiveAmount")),
                   "tax_total": tax_total,
                   "tax_inclusive": _dec(_txt(totals_node, "TaxInclusiveAmount")),
                   "allowance": _dec(_txt(totals_node, "AllowanceTotalAmount")),
                   "charge": _dec(_txt(totals_node, "ChargeTotalAmount")),
                   "prepaid": _dec(_txt(totals_node, "PrepaidAmount")),
                   "rounding": _dec(_txt(totals_node, "PayableRoundingAmount")),
                   "payable": _dec(_txt(totals_node, "PayableAmount"))},
        "lines": lines,
    }


# ---------------------------------------------------------------- UN/CEFACT CII

def _cii_party(node):
    if node is None:
        return _party()
    addr = _kid(node, "PostalTradeAddress")
    vat = ""
    for reg in _kids(node, "SpecifiedTaxRegistration"):
        if _attr(reg, "schemeID", "ID").upper() in ("VA", ""):
            vat = _txt(reg, "ID")
            break
    street = " ".join(p for p in (_txt(addr, "LineOne"), _txt(addr, "LineTwo")) if p)
    contact = _kid(node, "DefinedTradeContact")
    return _party(
        name=_txt(node, "Name"), legal_name=_txt(node, "SpecifiedLegalOrganization", "TradingBusinessName")
        or _txt(node, "Name"), vat=vat,
        company_id=_txt(node, "SpecifiedLegalOrganization", "ID") or _txt(node, "ID"),
        endpoint=_txt(node, "URIUniversalCommunication", "URIID"),
        endpoint_scheme=_attr(node, "schemeID", "URIUniversalCommunication", "URIID"),
        street=street, city=_txt(addr, "CityName"), postcode=_txt(addr, "PostcodeCode"),
        country=_txt(addr, "CountryID"),
        email=_txt(contact, "EmailURIUniversalCommunication", "URIID"),
        phone=_txt(contact, "TelephoneUniversalCommunication", "CompleteNumber"))


def _cii_date(node, *path):
    target = _kid(node, *path)
    return _date(_txt(target, "DateTimeString"), _attr(target, "format", "DateTimeString")) if target is not None else ""


def _parse_cii(root):
    doc = _kid(root, "ExchangedDocument")
    trade = _kid(root, "SupplyChainTradeTransaction")
    agreement = _kid(trade, "ApplicableHeaderTradeAgreement")
    delivery = _kid(trade, "ApplicableHeaderTradeDelivery")
    settlement = _kid(trade, "ApplicableHeaderTradeSettlement")
    summ = _kid(settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")
    currency = _txt(settlement, "InvoiceCurrencyCode")
    subtotals = []
    for tax in _kids(settlement, "ApplicableTradeTax"):
        subtotals.append({"category": _txt(tax, "CategoryCode").upper(),
                          "percent": _dec(_txt(tax, "RateApplicablePercent")),
                          "taxable": _dec(_txt(tax, "BasisAmount")), "tax": _dec(_txt(tax, "CalculatedAmount")),
                          "exemption_code": _txt(tax, "ExemptionReasonCode"),
                          "exemption_reason": _txt(tax, "ExemptionReason")})
    tax_total = None
    for node in _kids(summ, "TaxTotalAmount"):
        if tax_total is None or node.get("currencyID") == currency:
            tax_total = _dec(_txt(node))
    lines = []
    for ln in _kids(trade, "IncludedSupplyChainTradeLineItem")[:MAX_LINES]:
        product = _kid(ln, "SpecifiedTradeProduct")
        ls = _kid(ln, "SpecifiedLineTradeSettlement")
        tax = _kid(ls, "ApplicableTradeTax")
        price = _kid(ln, "SpecifiedLineTradeAgreement", "NetPriceProductTradePrice")
        lines.append({"id": _txt(ln, "AssociatedDocumentLineDocument", "LineID"), "name": _txt(product, "Name"),
                      "description": _txt(product, "Description"),
                      "qty": _dec(_txt(ln, "SpecifiedLineTradeDelivery", "BilledQuantity")),
                      "unit": _attr(ln, "unitCode", "SpecifiedLineTradeDelivery", "BilledQuantity"),
                      "price": _dec(_txt(price, "ChargeAmount")), "base_qty": _dec(_txt(price, "BasisQuantity")),
                      "net": _dec(_txt(ls, "SpecifiedTradeSettlementLineMonetarySummation", "LineTotalAmount")),
                      "category": _txt(tax, "CategoryCode").upper(),
                      "percent": _dec(_txt(tax, "RateApplicablePercent")),
                      "seller_item_id": _txt(product, "SellerAssignedID"),
                      "allowances": bool(_kids(ls, "SpecifiedTradeAllowanceCharge"))})
    means = _kid(settlement, "SpecifiedTradeSettlementPaymentMeans")
    terms = _kid(settlement, "SpecifiedTradePaymentTerms")
    type_code = _txt(doc, "TypeCode")
    return {
        "syntax": "CII", "credit_note": type_code == "381",
        "customization_id": _txt(root, "ExchangedDocumentContext", "GuidelineSpecifiedDocumentContextParameter", "ID"),
        "profile_id": _txt(root, "ExchangedDocumentContext", "BusinessProcessSpecifiedDocumentContextParameter", "ID"),
        "number": _txt(doc, "ID"), "issue_date": _cii_date(doc, "IssueDateTime"),
        "due_date": _cii_date(terms, "DueDateDateTime") if terms is not None else "",
        "type_code": type_code, "currency": currency,
        "note": " | ".join(_txt(n, "Content") for n in _kids(doc, "IncludedNote") if _txt(n, "Content")),
        "buyer_reference": _txt(agreement, "BuyerReference"),
        "order_reference": _txt(agreement, "BuyerOrderReferencedDocument", "IssuerAssignedID"),
        "preceding_invoice": _txt(settlement, "InvoiceReferencedDocument", "IssuerAssignedID"),
        "seller": _cii_party(_kid(agreement, "SellerTradeParty")),
        "buyer": _cii_party(_kid(agreement, "BuyerTradeParty")),
        "delivery": {"date": _cii_date(delivery, "ActualDeliverySupplyChainEvent", "OccurrenceDateTime"),
                     "country": _txt(delivery, "ShipToTradeParty", "PostalTradeAddress", "CountryID").upper(),
                     "city": _txt(delivery, "ShipToTradeParty", "PostalTradeAddress", "CityName"),
                     "name": _txt(delivery, "ShipToTradeParty", "Name")},
        "payment": {"means_code": _txt(means, "TypeCode"),
                    "iban": _txt(means, "PayeePartyCreditorFinancialAccount", "IBANID"),
                    "bic": _txt(means, "PayeeSpecifiedCreditorFinancialInstitution", "BICID"),
                    "terms": _txt(terms, "Description") if terms is not None else ""},
        "tax_subtotals": subtotals,
        "totals": {"line_ext": _dec(_txt(summ, "LineTotalAmount")),
                   "tax_exclusive": _dec(_txt(summ, "TaxBasisTotalAmount")),
                   "tax_total": tax_total,
                   "tax_inclusive": _dec(_txt(summ, "GrandTotalAmount")),
                   "allowance": _dec(_txt(summ, "AllowanceTotalAmount")),
                   "charge": _dec(_txt(summ, "ChargeTotalAmount")),
                   "prepaid": _dec(_txt(summ, "TotalPrepaidAmount")),
                   "rounding": _dec(_txt(summ, "RoundingAmount")),
                   "payable": _dec(_txt(summ, "DuePayableAmount"))},
        "lines": lines,
    }


# ---------------------------------------------------------------- вход

_FORBIDDEN_RE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def parse(xml_bytes):
    """Структурирана фактура (bytes) → общ речник. Вдига EInvoiceReadError."""
    if not xml_bytes or not xml_bytes.strip():
        raise EInvoiceReadError("empty")
    if len(xml_bytes) > MAX_BYTES:
        raise EInvoiceReadError("too_big")
    # Без DTD и ENTITY: нито външни обекти (XXE), нито „бомби“ от вложени обекти.
    if _FORBIDDEN_RE.search(xml_bytes):
        raise EInvoiceReadError("dtd")
    try:
        root = ET.fromstring(xml_bytes)  # nosec B314 -- DTD/ENTITY са отказани по-горе, размерът е ограничен
    except ET.ParseError as exc:
        raise EInvoiceReadError("xml", str(exc)) from exc
    name = _local(root.tag)
    if name == "Invoice":
        return _parse_ubl(root, False)
    if name == "CreditNote":
        return _parse_ubl(root, True)
    if name == "CrossIndustryInvoice":
        return _parse_cii(root)
    raise EInvoiceReadError("unknown_root", name)


# ---------------------------------------------------------------- проверка

#: Правило → текст (N_ — превежда се при показване с gettext).
RULE_TEXTS = {
    "BR-01": N_("Липсва идентификатор на спецификацията (EN 16931)."),
    "EN-ID": N_("Идентификаторът на спецификацията не сочи към EN 16931 — файлът може да е по друг стандарт."),
    "BR-02": N_("Липсва номер на фактурата."),
    "BR-03": N_("Липсва или е невалидна датата на издаване."),
    "BR-04": N_("Липсва код за вида на документа."),
    "BR-05": N_("Липсва валута на фактурата."),
    "BR-06": N_("Липсва име на продавача."),
    "BR-07": N_("Липсва име на купувача."),
    "BR-09": N_("Липсва държава в адреса на продавача."),
    "BR-11": N_("Липсва държава в адреса на купувача."),
    "BR-12": N_("Липсва сборът на редовете (без ДДС)."),
    "BR-13": N_("Липсва общата сума без ДДС."),
    "BR-14": N_("Липсва общата сума с ДДС."),
    "BR-15": N_("Липсва сумата за плащане."),
    "BR-16": N_("Фактурата няма нито един ред."),
    "BR-21": N_("Ред без идентификатор."),
    "BR-22": N_("Ред без количество."),
    "BR-23": N_("Ред без код на мерната единица."),
    "BR-24": N_("Ред без нетна сума."),
    "BR-25": N_("Ред без наименование на стоката/услугата."),
    "BR-26": N_("Ред без единична цена."),
    "BR-27": N_("Ред с отрицателна единична цена."),
    "BR-CO-04": N_("Ред без ДДС категория."),
    "BR-CO-09": N_("ДДС номерът не започва с код на държава (две букви)."),
    "BR-CO-10": N_("Сборът на редовете не е равен на сумата от нетните суми на редовете."),
    "BR-CO-13": N_("Сумата без ДДС не е равна на сбора на редовете − отстъпки + надбавки."),
    "BR-CO-14": N_("Общият ДДС не е равен на сбора на ДДС по категории."),
    "BR-CO-15": N_("Сумата с ДДС не е равна на сумата без ДДС + ДДС."),
    "BR-CO-16": N_("Сумата за плащане не е равна на сумата с ДДС − платено авансово + закръгляване."),
    "BR-CO-17": N_("ДДС по категория не е равен на основата × ставката."),
    "BR-CO-18": N_("Липсва разбивка на ДДС по категории."),
    "BR-CO-26": N_("Продавачът няма нито ДДС номер, нито регистрационен номер (ЕИК)."),
    "BR-LINE": N_("Нетната сума на реда не е равна на количество × цена (ред без отстъпки)."),
    "BR-S-05": N_("При стандартна ставка процентът на ДДС трябва да е по-голям от 0."),
    "BR-0-05": N_("При тази категория ставката на ДДС трябва да е 0."),
    "BR-EX-10": N_("Липсва основание за неначисляване на ДДС (код или текст)."),
    "BR-VAT-ID": N_("При тази категория продавачът трябва да има ДДС номер."),
    "BR-K-02": N_("При вътреобщностна доставка купувачът трябва да има ДДС номер."),
    "BR-IC-11": N_("При вътреобщностна доставка липсва дата на доставката."),
    "BR-IC-12": N_("При вътреобщностна доставка липсва държава на доставката."),
    "BR-CAT-SUM": N_("Основата по ДДС категория не е равна на сбора на редовете от тази категория."),
    "BR-CL-CUR": N_("Валутата не е трибуквен код по ISO 4217."),
}
WARNING_RULES = frozenset(("EN-ID", "BR-LINE"))
_ZERO_RATED = frozenset(("Z", "E", "AE", "K", "G", "O"))
_NEED_REASON = frozenset(("E", "AE", "K", "G", "O"))
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _close(a, b, tol=_TOL):
    return a is not None and b is not None and abs(a - b) <= tol


def _vat_id_ok(vat):
    return bool(re.match(r"^[A-Za-z]{2}", vat or ""))


def validate(inv):
    """Списък с находки [{"rule", "level": "error"|"warning", "where"}]."""
    out = []

    def add(rule, where=""):
        out.append({"rule": rule, "level": "warning" if rule in WARNING_RULES else "error", "where": where})

    if not inv["customization_id"]:
        add("BR-01")
    elif EN16931_MARK not in inv["customization_id"]:
        add("EN-ID")
    if not inv["number"]:
        add("BR-02")
    if not _DATE_RE.match(inv["issue_date"] or ""):
        add("BR-03")
    if not inv["type_code"]:
        add("BR-04")
    if not inv["currency"]:
        add("BR-05")
    elif not re.fullmatch(r"[A-Z]{3}", inv["currency"]):
        add("BR-CL-CUR")
    seller, buyer, totals = inv["seller"], inv["buyer"], inv["totals"]
    if not seller["name"]:
        add("BR-06")
    if not buyer["name"]:
        add("BR-07")
    if not seller["country"]:
        add("BR-09")
    if not buyer["country"]:
        add("BR-11")
    if not (seller["vat"] or seller["company_id"]):
        add("BR-CO-26")
    for party in (seller, buyer):
        if party["vat"] and not _vat_id_ok(party["vat"]):
            add("BR-CO-09", party["vat"])
    for key, rule in (("line_ext", "BR-12"), ("tax_exclusive", "BR-13"), ("tax_inclusive", "BR-14"),
                      ("payable", "BR-15")):
        if totals[key] is None:
            add(rule)
    lines = inv["lines"]
    if not lines:
        add("BR-16")
    by_cat = {}
    for ln in lines:
        where = ln["id"] or "?"
        if not ln["id"]:
            add("BR-21")
        if ln["qty"] is None:
            add("BR-22", where)
        if not ln["unit"]:
            add("BR-23", where)
        if ln["net"] is None:
            add("BR-24", where)
        if not ln["name"]:
            add("BR-25", where)
        if ln["price"] is None:
            add("BR-26", where)
        elif ln["price"] < 0:
            add("BR-27", where)
        if not ln["category"]:
            add("BR-CO-04", where)
        if (not ln["allowances"] and None not in (ln["qty"], ln["price"], ln["net"])):
            base = ln["base_qty"] if ln["base_qty"] else D(1)
            expected = (ln["qty"] * ln["price"] / base).quantize(_CENT, rounding=decimal.ROUND_HALF_UP)
            if not _close(expected, ln["net"]):
                add("BR-LINE", where)
        if ln["net"] is not None:
            key = (ln["category"], ln["percent"] or D(0))
            by_cat[key] = by_cat.get(key, D(0)) + ln["net"]
    net_sum = sum((ln["net"] for ln in lines if ln["net"] is not None), D(0))
    if lines and totals["line_ext"] is not None and not _close(net_sum, totals["line_ext"]):
        add("BR-CO-10")
    allowance, charge = totals["allowance"] or D(0), totals["charge"] or D(0)
    if None not in (totals["line_ext"], totals["tax_exclusive"]) and not _close(
            totals["line_ext"] - allowance + charge, totals["tax_exclusive"]):
        add("BR-CO-13")
    subs = inv["tax_subtotals"]
    if not subs:
        add("BR-CO-18")
    tax_total = totals["tax_total"] if totals["tax_total"] is not None else D(0)
    if subs and not _close(sum((s["tax"] or D(0) for s in subs), D(0)), tax_total):
        add("BR-CO-14")
    if None not in (totals["tax_exclusive"], totals["tax_inclusive"]) and not _close(
            totals["tax_exclusive"] + tax_total, totals["tax_inclusive"]):
        add("BR-CO-15")
    if None not in (totals["tax_inclusive"], totals["payable"]) and not _close(
            totals["tax_inclusive"] - (totals["prepaid"] or D(0)) + (totals["rounding"] or D(0)),
            totals["payable"]):
        add("BR-CO-16")
    no_doc_level = not allowance and not charge
    for s in subs:
        cat, pct = s["category"], s["percent"] or D(0)
        where = cat or "?"
        if s["taxable"] is not None and s["tax"] is not None:
            expected = (s["taxable"] * pct / D(100)).quantize(_CENT, rounding=decimal.ROUND_HALF_UP)
            if not _close(expected, s["tax"], D("0.02")):
                add("BR-CO-17", where)
        if cat == "S" and pct <= 0:
            add("BR-S-05", where)
        if cat in _ZERO_RATED and pct != 0:
            add("BR-0-05", where)
        if cat in _NEED_REASON and not (s["exemption_code"] or s["exemption_reason"]):
            add("BR-EX-10", where)
        if cat in ("S", "Z", "E", "AE", "K", "G") and not (seller["vat"] or seller["company_id"]):
            add("BR-VAT-ID", where)
        if cat == "K":
            if not buyer["vat"]:
                add("BR-K-02")
            if not inv["delivery"]["date"]:
                add("BR-IC-11")
            if not inv["delivery"]["country"]:
                add("BR-IC-12")
        if no_doc_level and s["taxable"] is not None and by_cat:
            lines_sum = by_cat.get((cat, pct))
            if lines_sum is not None and not _close(lines_sum, s["taxable"], D("0.02")):
                add("BR-CAT-SUM", where)
    return out


def summary(findings):
    errors = sum(1 for f in findings if f["level"] == "error")
    return {"errors": errors, "warnings": len(findings) - errors, "ok": errors == 0}
