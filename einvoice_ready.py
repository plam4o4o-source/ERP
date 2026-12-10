# -*- coding: utf-8 -*-
"""Заявка (10.12.2026): „разгледай информацията, потърси изискванията и
подготви програмата да отговаря на новите изисквания“ — задължителното
електронно фактуриране в България (ЗИД на ЗДДС, приет на 27.11.2026 г., обн.
ДВ бр. 110 от 08.12.2026 г.; структурирани фактури от 01.07.2028 г.).
Изискванията и източниците: docs/Е-ФАКТУРИРАНЕ_2028.md.

Страницата „Е-фактури 2028“ (/einvoice):
- сроковете и обхватът по закона (с бележка кое още не е известно —
  наредбата с техническите изисквания се очаква до 01.07.2027 г.);
- „Засяга ли ме?“ — по реалните клиенти и фактури: получател в България
  (в обхвата), в друга държава от ЕС (ВОД — извън задължението) или извън ЕС
  (износ — извън задължението);
- проверка на данните на фирмата и на клиентите, нужни за EN 16931;
- самопроверка на последните фактури: създава ли се структурирана фактура
  и минава ли основните правила на стандарта (einvoice_read.validate);
- преглед на ПОЛУЧЕНА структурирана фактура (XML UBL 2.1 / CII) в четим вид.

Нищо не се изпраща никъде — програмата е офлайн; връзката с НАП/доставчик
ще може да се направи едва след като излязат техническите изисквания."""
import decimal

from flask import abort, flash, redirect, render_template, request, url_for
from flask_babel import gettext as _
from flask_babel import gettext as _dyn  # превод на готов msgid (не се извлича от pybabel)

import applog
import db
import einvoice
import einvoice_read
import fin_data
from appcore import N_, fetch_document, get_db, login_required

#: Колко от последните фактури се проверяват на страницата.
RECENT_INVOICES = 60
#: Обхват на получателя.
SCOPE_BG, SCOPE_EU, SCOPE_THIRD, SCOPE_UNKNOWN = "bg", "eu", "third", "unknown"
SCOPE_LABELS = {
    SCOPE_BG: N_("България — задължителна структурирана фактура от 01.07.2028 г."),
    SCOPE_EU: N_("Друга държава от ЕС (ВОД) — извън задължението; европейските правила (ViDA) — от 01.07.2030 г."),
    SCOPE_THIRD: N_("Извън ЕС (износ) — извън задължението"),
    SCOPE_UNKNOWN: N_("Държавата не е разпозната"),
}
SCOPE_SHORT = {SCOPE_BG: N_("България"), SCOPE_EU: N_("ЕС (ВОД)"), SCOPE_THIRD: N_("Извън ЕС"),
               SCOPE_UNKNOWN: N_("Неясно")}

#: Сроковете по закона (дата, текст). Източници и степен на сигурност — в
#: docs/Е-ФАКТУРИРАНЕ_2028.md; окончателният текст е в ДВ бр. 110/2026.
TIMELINE = (
    ("27.11.2026", N_("Народното събрание приема промените в ЗДДС (обн. ДВ бр. 110 от 08.12.2026 г.).")),
    ("01.01.2027", N_("Законът влиза в сила. Прагът за регистрация по ДДС става 60 000 евро "
                      "(70 000 от 2028 г., 75 000 от 2029 г.).")),
    ("01.07.2027", N_("Срок за наредбата с техническите изисквания: данните по БДС EN 16931, "
                      "връзката с НАП, сертифицирането на софтуера и акредитацията на доставчиците.")),
    ("01.01.2028", N_("Тестова среда на НАП и национален регистър на електронните адреси за "
                      "получаване на фактури (до 30.06.2028 г. — пробен период).")),
    ("01.07.2028", N_("Задължителни структурирани електронни фактури (EN 16931, XML UBL 2.1 или CII) "
                      "за доставки с място на изпълнение в България към получатели, установени в "
                      "България; данните отиват към НАП при издаването. PDF и хартия не са фактура "
                      "за тези доставки.")),
    ("01.07.2030", N_("Европейските правила ViDA: структурирани фактури и отчитане и за "
                      "вътреобщностните доставки между фирми.")),
)


def recipient_scope(country):
    """Обхватът по държавата на получателя (двубуквен код)."""
    code = (country or "").upper()
    if not code:
        return SCOPE_UNKNOWN
    if code == "BG":
        return SCOPE_BG
    if code in fin_data.EU_COUNTRIES:
        return SCOPE_EU
    return SCOPE_THIRD


# ---------------------------------------------------------------- фирмата

def seller_checks(settings):
    """Данните на фирмата, нужни за структурирана фактура → [{"label", "value",
    "ok", "required", "hint"}]."""
    s = fin_data.seller_info(settings)
    vat = s["vat"] or ""
    vat_ok = bool(vat) and vat[:2].isalpha() and len(vat) >= 4
    iban = s["iban"] or ""
    rows = [
        (_("Име на фирмата"), s["legal_name"] or s["name"], bool(s["name"]), True, ""),
        (_("ДДС номер (с код на държавата)"), vat, vat_ok, True,
         _("Напр. BG123456789 — идентификаторът на продавача в структурираната фактура.")),
        (_("ЕИК"), s["eik"], bool(s["eik"]), True, ""),
        (_("Адрес"), s["street"], bool(s["street"]), True, ""),
        (_("Град"), s["city"], bool(s["city"]), True, ""),
        (_("Пощенски код"), s["postcode"], bool(s["postcode"]), False, ""),
        (_("Държава"), s["country"], bool(s["country"]), True, ""),
        (_("IBAN"), iban, len(iban) >= 15, False,
         _("При плащане по банков път сметката се вписва в структурираната фактура.")),
        (_("Имейл на фирмата"), s["email"], fin_data.valid_email(s["email"]), False,
         _("Електронният адрес за получаване на фактури ще се вписва в националния регистър — "
           "форматът му ще е в наредбата (до 01.07.2027 г.).")),
    ]
    return [{"label": r[0], "value": r[1], "ok": r[2], "required": r[3], "hint": r[4]} for r in rows]


# ---------------------------------------------------------------- клиентите

def client_rows(con, limit=500):
    """Клиентите от адресната книга за фактури с обхвата им и липсващите
    данни за структурирана фактура."""
    cols = fin_data._columns(con, "invoice_clients")  # pylint: disable=protected-access
    if not cols:
        return []
    extra = [c for c in ("vies_vat", "client_id") if c in cols]
    rows = con.execute("SELECT id, name, billing_name, billing_address, delivery_address%s"  # nosec B608 -- колоните са от PRAGMA
                       " FROM invoice_clients ORDER BY name COLLATE NOCASE LIMIT ?"
                       % "".join(", " + c for c in extra), (limit,)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        address = r["billing_address"] or r["delivery_address"] or ""
        book = fin_data._book_lookup(con, [r["billing_name"] or r["name"], r["name"]])  # pylint: disable=protected-access
        country = fin_data.country_from_text(address) or book["country"]
        vat = fin_data.normalize_vat(fin_data.vat_from_text(address) or r.get("vies_vat") or book["vat"])
        if not country and vat:
            country = fin_data.vat_country(vat)
        scope = recipient_scope(country)
        missing = []
        if not address.strip():
            missing.append(_("адрес"))
        if scope == SCOPE_UNKNOWN:
            missing.append(_("държава (последен ред на адреса)"))
        if scope in (SCOPE_BG, SCOPE_EU) and not vat:
            missing.append(_("ДДС номер"))
        out.append({"id": r["id"], "name": r["name"], "country": country, "vat": vat, "scope": scope,
                    "scope_short": _dyn(SCOPE_SHORT[scope]), "missing": missing})
    return out


# ---------------------------------------------------------------- фактурите

def _invoice_rows(con, limit):
    marks = ",".join("?" for _t in db.INVOICE_DOC_TYPES)
    return con.execute(
        "SELECT d.*, u.full_name AS author FROM documents d LEFT JOIN users u ON u.id = d.created_by"  # nosec B608 -- само „?“ плейсхолдъри
        " WHERE d.doc_type IN (%s) ORDER BY d.id DESC LIMIT ?" % marks,
        list(db.INVOICE_DOC_TYPES) + [limit]).fetchall()


def check_invoice(con, row, settings, cache=None):
    """Самопроверка на една фактура: обхват, създава ли се структурирана
    фактура, колко находки дава проверката по правилата."""
    import finance_export  # pylint: disable=import-outside-toplevel
    rec = fin_data.invoice_record(con, row, settings, cache=cache)
    scope = recipient_scope(rec["buyer"]["country"] or rec["consignee"]["country"])
    result = {"id": row["id"], "number": row["number"], "date": rec["date"], "buyer": rec["buyer"]["name"],
              "country": rec["buyer"]["country"], "scope": scope, "scope_short": _dyn(SCOPE_SHORT[scope]),
              "total": rec["total"], "ok": False, "error": "", "findings": [], "category": rec["vat_category"]}
    try:
        xml, _warnings = einvoice.build_invoice(rec, settings.get("fin_ei_endpoint_scheme", ""))
    except einvoice.EInvoiceError as exc:
        result["error"] = finance_export.einvoice_error_text(exc)
        return result
    findings = einvoice_read.validate(einvoice_read.parse(xml))
    result["findings"] = findings
    result["ok"] = einvoice_read.summary(findings)["ok"]
    return result


def invoice_checks(con, settings, limit=RECENT_INVOICES):
    cache = {}
    out = []
    for row in _invoice_rows(con, limit):
        try:
            out.append(check_invoice(con, row, settings, cache))
        except Exception:  # pylint: disable=broad-except
            applog.log_exception("einvoice_ready: проверката на фактура id=%s гръмна" % row["id"])
    return out


def _count(items, key="scope"):
    counts = {SCOPE_BG: 0, SCOPE_EU: 0, SCOPE_THIRD: 0, SCOPE_UNKNOWN: 0}
    for it in items:
        counts[it[key]] += 1
    return counts


def finding_text(finding):
    text = _dyn(einvoice_read.RULE_TEXTS.get(finding["rule"], finding["rule"]))
    return text


# ---------------------------------------------------------------- изгледи

def _settings(con):
    import finance_export  # pylint: disable=import-outside-toplevel
    raw, fin = finance_export.fin_settings(con)
    return dict(raw, **fin)


@login_required
def einvoice_ready_page():
    con = get_db()
    settings = _settings(con)
    seller = seller_checks(settings)
    clients = client_rows(con)
    invoices = invoice_checks(con, settings)
    return render_template(
        "einvoice_ready.html", timeline=[(d, _dyn(t)) for d, t in TIMELINE],
        seller=seller, seller_missing=[c for c in seller if c["required"] and not c["ok"]],
        clients=clients, client_counts=_count(clients),
        invoices=invoices, invoice_counts=_count(invoices),
        invoices_ok=sum(1 for i in invoices if i["ok"]),
        invoices_bad=[i for i in invoices if not i["ok"]],
        scope_labels={k: _dyn(v) for k, v in SCOPE_LABELS.items()},
        finding_text=finding_text, recent_limit=RECENT_INVOICES)


_READ_ERRORS = {
    "empty": N_("Файлът е празен."),
    "too_big": N_("Файлът е твърде голям (над 5 MB)."),
    "dtd": N_("Файлът съдържа DTD/ENTITY декларации — по съображения за сигурност не се отваря."),
    "xml": N_("Файлът не е валиден XML."),
    "unknown_root": N_("Файлът не е структурирана фактура (очаква се UBL Invoice/CreditNote или CII CrossIndustryInvoice)."),
}


def _view(inv, findings, source):
    money = sum((ln["net"] or decimal.Decimal(0) for ln in inv["lines"]), decimal.Decimal(0))
    return render_template(
        "einvoice_view.html", inv=inv, findings=findings, summary=einvoice_read.summary(findings),
        finding_text=finding_text, source=source, lines_sum=money,
        type_name=_dyn(einvoice_read.TYPE_NAMES.get(inv["type_code"], "")) if inv["type_code"] in einvoice_read.TYPE_NAMES else "",
        category_names={k: _dyn(v) for k, v in einvoice_read.VAT_CATEGORY_NAMES.items()},
        seller_scope=recipient_scope(inv["seller"]["country"]))


@login_required
def einvoice_view_upload():
    """Преглед на получена структурирана фактура (XML) — нищо не се записва."""
    file = request.files.get("xml_file")
    if not file or not file.filename:
        flash(_("Изберете XML файл със структурирана фактура."), "error")
        return redirect(url_for("einvoice_ready") + "#incoming")
    data = file.read(einvoice_read.MAX_BYTES + 1)
    try:
        inv = einvoice_read.parse(data)
    except einvoice_read.EInvoiceReadError as exc:
        flash(_dyn(_READ_ERRORS.get(exc.code, _READ_ERRORS["xml"])), "error")
        return redirect(url_for("einvoice_ready") + "#incoming")
    applog.log_audit("преглед на получена е-фактура", "файл=%s №%s" % (file.filename[:80], inv["number"][:40]))
    return _view(inv, einvoice_read.validate(inv), {"kind": "upload", "name": file.filename})


@login_required
def einvoice_check_document(doc_id):
    """Самопроверка на структурираната фактура на издадена фактура."""
    import finance_export  # pylint: disable=import-outside-toplevel
    con = get_db()
    row, _data = fetch_document(con, doc_id)
    if row["doc_type"] not in db.INVOICE_DOC_TYPES:
        abort(404)
    settings = _settings(con)
    rec = fin_data.invoice_record(con, row, settings)
    try:
        xml, _warnings = einvoice.build_invoice(rec, settings.get("fin_ei_endpoint_scheme", ""))
    except einvoice.EInvoiceError as exc:
        flash(_("Е-фактурата не е създадена: %(reason)s") % {"reason": finance_export.einvoice_error_text(exc)},
              "error")
        return redirect(url_for("view_document", doc_id=doc_id))
    inv = einvoice_read.parse(xml)
    return _view(inv, einvoice_read.validate(inv), {"kind": "document", "id": row["id"], "number": row["number"]})


def register(app):
    app.add_url_rule("/einvoice", "einvoice_ready", einvoice_ready_page)
    app.add_url_rule("/einvoice/view", "einvoice_view_upload", einvoice_view_upload, methods=["POST"])
    app.add_url_rule("/doc/<int:doc_id>/einvoice-check", "einvoice_check_document", einvoice_check_document)
