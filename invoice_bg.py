# -*- coding: utf-8 -*-
"""Фактура с ДДС към получател в България (вид документ invoice_bg).

Заявка (10.12.2026): „Добави издаване на фактури с ДДС към български
получатели“. Досегашните фактури (Бразилия/Норвегия/Дубай) са за износ и ВОД
— без ДДС и на английски. Тази е на български и следва реквизитите по
чл. 114 ЗДДС: наименование „Фактура“, пореден 10-цифрен номер (чл. 78 ППЗДДС,
общата номерация с останалите фактури), дата на издаване, доставчик и
получател с адрес, ЕИК и ДДС №, вид и количество на стоката/услугата, дата на
данъчното събитие, единична цена без ДДС, данъчна основа по ставки, ставка,
размер на ДДС и основание при неначисляване. От 01.01.2026 г. фактурите са в
евро — без двойно обозначаване в лева (становище на НАП).

Тук е само логиката (ставки, суми по ставки, проверки, предложен номер);
формата/бланката са invoice_bg_form.html / invoice_bg_print.html, а общото
издаване минава през routes_documents като при другите фактури.

Суми: всеки ред = количество × ед. цена, закръглено до цент (както на
бланката); основата на ставка = сборът на закръглените редове с тази ставка;
ДДС на ставка = основа × ставка, закръглено до цент веднъж (EN 16931
BR-CO-17 — същото смята и static/invoice-bg.js на живо във формата)."""
import decimal
import re

from flask import url_for
from flask_babel import gettext as _
# Преводи на низове от променливи (етикетите на ставките, заглавията на видовете
# документи) — под друго име, за да не ги взима `pybabel extract` за литерали.
from flask_babel import gettext as _dyn

import db
from appcore import N_, _parse_decimal_exact, invoice_row_total, login_required

DOC_TYPE = "invoice_bg"
CURRENCY = "EUR"

_CENT = decimal.Decimal("0.01")

#: Ставките във формата: ключ → (категория по EN 16931, процент, етикет).
#: S — стандартна/намалена ставка; Z — нулева ставка; E — освободена доставка;
#: AE — обратно начисляване (данъкът е изискуем от получателя; на фактурата
#: не се посочват ставка и размер на данъка — чл. 114, ал. 4 ЗДДС).
VAT_OPTIONS = (
    ("20", "S", 20, N_("20 %")),
    ("9", "S", 9, N_("9 %")),
    ("0", "Z", 0, N_("0 % (нулева ставка)")),
    ("exempt", "E", 0, N_("освободена доставка")),
    ("reverse", "AE", 0, N_("обратно начисляване")),
)
DEFAULT_VAT = "20"
_BY_KEY = {key: (cat, rate, label) for key, cat, rate, label in VAT_OPTIONS}

#: Пореден номер от 10 цифри (чл. 78 ППЗДДС).
NUMBER_RE = re.compile(r"^\d{10}$")


def vat_key(item):
    """Ставката на реда (непозната/липсваща → 20 %)."""
    key = str((item or {}).get("vat") or "").strip()
    return key if key in _BY_KEY else DEFAULT_VAT


def vat_label(key):
    return _dyn(_BY_KEY.get(key, _BY_KEY[DEFAULT_VAT])[2])


def vat_category(key):
    return _BY_KEY.get(key, _BY_KEY[DEFAULT_VAT])[0]


def vat_rate(key):
    return _BY_KEY.get(key, _BY_KEY[DEFAULT_VAT])[1]


def _money(value):
    return str(decimal.Decimal(value).quantize(_CENT, rounding=decimal.ROUND_HALF_UP))


def _items(data):
    return [it for it in ((data or {}).get("items") or []) if isinstance(it, dict)]


def summary(items):
    """Сумите по ставки и общо. Връща речник с Decimal стойности и текстове:

        groups: [{key, category, rate, label, base, vat, base_text, vat_text}]
                (по реда на VAT_OPTIONS, само ставките с поне един ред)
        net, vat, total (+ *_text), needs_basis (има ред без начислен ДДС)."""
    bases = {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        row = invoice_row_total(it)
        if not row:
            continue
        key = vat_key(it)
        bases[key] = bases.get(key, decimal.Decimal("0")) + decimal.Decimal(row)
    groups = []
    net = vat = decimal.Decimal("0.00")
    for key, cat, rate, label in VAT_OPTIONS:
        if key not in bases:
            continue
        base = bases[key].quantize(_CENT)
        tax = (base * rate / 100).quantize(_CENT, rounding=decimal.ROUND_HALF_UP)
        groups.append({"key": key, "category": cat, "rate": rate, "label": _dyn(label),
                       "base": base, "vat": tax, "base_text": _money(base),
                       "vat_text": _money(tax)})
        net += base
        vat += tax
    total = net + vat
    return {
        "groups": groups, "net": net, "vat": vat, "total": total,
        "net_text": _money(net), "vat_text": _money(vat), "total_text": _money(total),
        "needs_basis": any(g["category"] != "S" for g in groups),
        "reverse": any(g["category"] == "AE" for g in groups),
    }


def summary_for(data):
    return summary(_items(data))


def _all_invoice_numbers(con, exclude_doc_id=None):
    sql = ("SELECT id, doc_type, number, year FROM documents WHERE doc_type IN (%s)"
           % ",".join("?" for _t in db.INVOICE_DOC_TYPES))  # nosec B608 -- само „?“ плейсхолдъри
    params = list(db.INVOICE_DOC_TYPES)
    if exclude_doc_id is not None:
        sql += " AND id <> ?"
        params.append(exclude_doc_id)
    return con.execute(sql, params).fetchall()


def suggest_number(con):
    """Следващият 10-цифрен номер — по ВСИЧКИ фактури от всички години
    (номерацията по ЗДДС е една и не започва отначало всяка година)."""
    best = 0
    for r in _all_invoice_numbers(con):
        number = str(r["number"] or "").strip()
        if NUMBER_RE.match(number):
            best = max(best, int(number))
    if not best:
        return ""
    return "%010d" % (best + 1) if best + 1 < 10 ** 10 else ""


def number_taken(con, number, exclude_doc_id=None):
    """Документите (вид, година), които вече носят този номер — от всяка
    година и всеки вид фактура."""
    number = str(number or "").strip()
    return [r for r in _all_invoice_numbers(con, exclude_doc_id)
            if str(r["number"] or "").strip() == number]


def _is_bg_vat(vat):
    text = re.sub(r"[\s.\-]", "", str(vat or "")).upper()
    return not text or text.startswith("BG") or text.isdigit()


def problems(con, data, check_number=True, exclude_doc_id=None):
    """Блокиращите грешки преди издаване/запис (преведени текстове)."""
    out = []
    number = str(data.get("invoice_number") or "").strip()
    if check_number:
        if not NUMBER_RE.match(number):
            out.append(_("Номерът на фактурата трябва да е точно 10 цифри (чл. 78 ППЗДДС), "
                         "напр. 0000000001."))
        else:
            taken = number_taken(con, number, exclude_doc_id)
            if taken:
                titles = sorted({_dyn(db.DOC_TYPES[r["doc_type"]]["title"]) for r in taken})
                out.append(_("Номер %(number)s вече е използван (%(types)s). Номерът на "
                             "фактурата е уникален — изберете следващия свободен.")
                           % {"number": number, "types": ", ".join(titles)})
    for key, label in (("sender_name", N_("Доставчик — име")),
                       ("sender_address", N_("Доставчик — адрес")),
                       ("sender_eik", N_("Доставчик — ЕИК")),
                       ("sender_vat", N_("Доставчик — ДДС №")),
                       ("consignee_name", N_("Получател — име")),
                       ("consignee_address", N_("Получател — адрес"))):
        if not str(data.get(key) or "").strip():
            out.append(_("Липсва „%(field)s“ (чл. 114 ЗДДС).") % {"field": _dyn(label)})
    if not (str(data.get("consignee_eik") or "").strip()
            or str(data.get("consignee_vat") or "").strip()):
        out.append(_("Попълнете ЕИК или ДДС № на получателя (чл. 114 ЗДДС)."))
    items = _items(data)
    priced = [it for it in items if invoice_row_total(it)]
    if not priced:
        out.append(_("Фактурата няма нито един ред с количество и единична цена."))
    for idx, it in enumerate(items, 1):
        has_any = any(str(it.get(k) or "").strip() for k in ("description", "qty", "unit_price"))
        if has_any and not str(it.get("description") or "").strip():
            out.append(_("Ред %(n)d: липсва наименованието на стоката/услугата.") % {"n": idx})
        if has_any and not invoice_row_total(it):
            out.append(_("Ред %(n)d: липсва количество или единична цена.") % {"n": idx})
        qty = _parse_decimal_exact(it.get("qty"))
        price = _parse_decimal_exact(it.get("unit_price"))
        if (qty is not None and qty < 0) or (price is not None and price < 0):
            out.append(_("Ред %(n)d: отрицателни стойности не се допускат — за намаление "
                         "се издава кредитно известие.") % {"n": idx})
    if summary(items)["needs_basis"] and not str(data.get("vat_basis") or "").strip():
        out.append(_("Има редове без начислен ДДС (нулева ставка, освободена доставка или "
                     "обратно начисляване) — попълнете „Основание за неначисляване на ДДС“ "
                     "(чл. 114 ЗДДС)."))
    return out


def warnings(data):
    """Неблокиращи предупреждения (получател с чуждестранен ДДС №)."""
    out = []
    if not _is_bg_vat(data.get("consignee_vat")):
        out.append(_("ДДС номерът на получателя не е български — за доставка към друга "
                     "държава от ЕС или извън ЕС използвайте фактурите за износ."))
    return out


@login_required
def invoice_bg_new():
    from routes_documents import document_new
    return document_new(DOC_TYPE)


@login_required
def invoice_bg_preview():
    from routes_documents import document_preview
    return document_preview(DOC_TYPE)


def vat_options():
    return [(key, _dyn(label)) for key, _cat, _rate, label in VAT_OPTIONS]


def vat_rates():
    """За живите суми във формата (static/invoice-bg.js): [ключ, етикет, %, категория]."""
    return [(key, _dyn(label), rate, cat) for key, cat, rate, label in VAT_OPTIONS]


def register(app):
    app.add_url_rule("/invoice-bg/new", "invoice_bg_new", invoice_bg_new,
                     methods=["GET", "POST"])
    app.add_url_rule("/invoice-bg/preview", "invoice_bg_preview", invoice_bg_preview,
                     methods=["POST"])
    app.add_template_global(summary_for, name="invoice_bg_summary")
    app.add_template_global(vat_label, name="invoice_bg_vat_label")
    app.add_template_global(vat_options, name="invoice_bg_vat_options")
    app.add_template_global(vat_rates, name="invoice_bg_vat_rates_list")
