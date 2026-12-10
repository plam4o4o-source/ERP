# -*- coding: utf-8 -*-
"""Поръчки — преглед по номер на поръчка (P.O NO / Order No), събран от
РЕАЛНИТЕ документи.

Заявка (10.12.2026, PH Logistics Modern, група MODS): „Поръчки“ — по
поръчка: клиент, брой палетни карти, бруто кг, опаковъчен лист(ове),
фактура(и) с номера и връзки, етапи Палетни карти → Опаковъчен лист →
Фактура → Доставена; търсене, филтър по етап и период, страници.

Откъде идва номерът на поръчката (същите полета като „Печат на пратката“ —
shipment._facts):
  * палетна карта — order_no на картата и на редовете (routes_pallet_extra.
    pallet_order_numbers);
  * опаковъчен лист — полето order_no;
  * фактури — po_no на редовете.
Сравнението е по shipment.norm_no (без интервали и водещи нули).
„Доставена“ идва от статуса на пратката (shipment_status) на котвата, в
която са документите на поръчката (shipment_members) — ЧМР-то на тази
пратка се показва сред свързаните документи. ЧМР няма собствено поле за
поръчка, затова се свързва само през пратката.

Производителност (споделена база по мрежата): една заявка по индекса на
created_at за избрания период и видовете документи; от JSON-а SQLite вади
само номерата на поръчки и брутото (json_extract/json_each — без json.loads
на целия документ в Python); прегледът спира на SCAN_LIMIT документа (най-
новите) с бележка да се стесни периодът. Статусите на пратките — заявки по
първичния ключ на shipment_members на партиди от по 500."""
import re
import sqlite3
from collections import Counter
from datetime import date, timedelta

from flask import render_template, request
from flask_babel import gettext as _
# Преводи на низове, които идват от променлива (заглавия на документи от
# db.DOC_TYPES) — под друго име, за да не ги взима `pybabel extract` за литерали.
from flask_babel import gettext as _dyn

import db
from appcore import _parse_decimal, get_db, login_required, read_snapshot
from shipment import norm_no

N_ = db.N_

PO_TYPES = ("pallet", "packing") + db.INVOICE_DOC_TYPES
#: Етапите по ред (ключ → етикет).
STAGES = ("pallets", "packing", "invoice", "delivered")
STAGE_LABELS = {
    "pallets": N_("Палетни карти"),
    "packing": N_("Опаковъчен лист"),
    "invoice": N_("Фактура"),
    "delivered": N_("Доставена"),
}
#: Периоди (ключ → дни назад; None — без долна граница или от 1 януари).
PERIODS = ("30", "90", "365", "year", "all")
PERIOD_LABELS = {
    "30": N_("Последните 30 дни"),
    "90": N_("Последните 90 дни"),
    "365": N_("Последните 12 месеца"),
    "year": N_("Тази година"),
    "all": N_("Всички"),
}
DEFAULT_PERIOD = "90"
PAGE_SIZE = 40
#: Най-много толкова документа (най-новите в периода) се обработват при
#: едно отваряне — над това се показва бележка да се стесни периодът.
SCAN_LIMIT = 20000
_FETCH = 500
_SHIP_DELIVERED = ("delivered", "pod", "invoiced")
_SHIP_ORDER = ("draft", "loaded", "delivered", "pod", "invoiced")
#: Разделители между няколко поръчки в едно поле („4500077001, 4500077002“);
#: „/“ без интервали е част от номера („765/2026“).
_PO_SPLIT_RE = re.compile(r"[,;\n|]+|\s+/\s+")

_SQL = (
    "SELECT d.id, d.doc_type, d.number, d.created_at, d.client_name,"  # nosec B608 -- %s е само от константата PO_TYPES
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.order_no') END AS po_head,"
    " CASE WHEN json_valid(d.data) THEN (SELECT group_concat(CAST(COALESCE("
    "   json_extract(j.value, '$.order_no'), json_extract(j.value, '$.po_no')) AS TEXT), char(30))"
    "   FROM json_each(d.data, '$.items') AS j WHERE j.type = 'object') END AS po_items,"
    " CASE WHEN json_valid(d.data) THEN COALESCE(json_extract(d.data, '$.gross'),"
    "   json_extract(d.data, '$.total_gross')) END AS gross"
    # „+d.doc_type“ — планировчикът води по индекса на created_at (периодът и
    # подредбата идват наготово от него), не по doc_type (всички карти от години).
    " FROM documents d WHERE +d.doc_type IN (%s) AND d.created_at >= ?"
    " ORDER BY d.created_at DESC LIMIT ?" % ",".join("'%s'" % t for t in PO_TYPES))


def is_po_key(key):
    """Годен ключ (като shipment._is_key): поне 3 знака и поне една цифра."""
    return len(key) >= 3 and any(ch.isdigit() for ch in key)


def split_po(text):
    """[(ключ, както е изписан)] от поле с един или няколко номера."""
    out = []
    for part in _PO_SPLIT_RE.split(str(text if text is not None else "")):
        raw = " ".join(part.split())
        key = norm_no(raw)
        if raw and is_po_key(key):
            out.append((key, raw))
    return out


def period_start(period, today=None):
    today = today or date.today()
    if period == "year":
        return "%04d-01-01" % today.year
    if period == "all":
        return ""
    return (today - timedelta(days=int(period))).isoformat()


def _doc_group(doc_type):
    return "invoice" if doc_type in db.INVOICE_DOC_TYPES else doc_type


def scan_documents(con, since, limit=SCAN_LIMIT):
    """Редовете (речници) с номерата на поръчки на документите от периода —
    (редове, стигнат ли е таванът)."""
    rows = []
    cur = con.execute(_SQL, (since, limit + 1))
    try:
        while True:
            chunk = cur.fetchmany(_FETCH)
            if not chunk:
                break
            rows.extend(dict(r) for r in chunk)
    finally:
        cur.close()
    capped = len(rows) > limit
    return rows[:limit], capped


def _ship_info(con, doc_ids):
    """{id на документ: (id на котвата, етап, вид на котвата, номер на котвата)}."""
    out = {}
    ids = sorted(doc_ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        sql = ("SELECT m.member_id AS doc_id, m.anchor_id, s.status, a.doc_type AS a_type,"  # nosec B608 -- само „?“
               " a.number AS a_number FROM shipment_members m"
               " JOIN shipment_status s ON s.document_id = m.anchor_id"
               " JOIN documents a ON a.id = m.anchor_id WHERE m.member_id IN (%s)"
               " UNION SELECT s.document_id, s.document_id, s.status, a.doc_type, a.number"
               " FROM shipment_status s JOIN documents a ON a.id = s.document_id"
               " WHERE s.document_id IN (%s)" % (marks, marks))
        try:
            for r in con.execute(sql, chunk + chunk):
                out[r["doc_id"]] = (r["anchor_id"], r["status"], r["a_type"], r["a_number"])
        except sqlite3.OperationalError as exc:  # база без _m015
            if "no such" in str(exc):
                return {}
            raise
    return out


def aggregate(con, rows):
    """{ключ: поръчка} от редовете на scan_documents (+ статусите на пратките)."""
    groups = {}
    for r in rows:
        entries = split_po(r.get("po_head"))
        for part in str(r.get("po_items") or "").split("\x1e"):
            entries.extend(split_po(part))
        seen = set()
        for key, raw in entries:
            if key in seen:
                continue
            seen.add(key)
            g = groups.get(key)
            if g is None:
                g = groups[key] = {"key": key, "po": raw, "docs": {"pallet": [], "packing": [], "invoice": [],
                                                                    "cmr": []},
                                   "clients": Counter(), "pallets": 0, "gross_pallets": 0.0,
                                   "gross_packing": 0.0, "last": "", "first": "", "ship": "", "doc_ids": set()}
            grp = _doc_group(r["doc_type"])
            g["docs"][grp].append({"id": r["id"], "number": r["number"], "doc_type": r["doc_type"],
                                   "created_at": r["created_at"]})
            g["doc_ids"].add(r["id"])
            if r.get("client_name"):
                g["clients"][" ".join(r["client_name"].split())] += 1
            gross = _parse_decimal(r.get("gross"))
            if r["doc_type"] == "pallet":
                g["pallets"] += 1
                g["gross_pallets"] += gross or 0.0
            elif r["doc_type"] == "packing":
                g["gross_packing"] += gross or 0.0
            created = str(r["created_at"] or "")
            if created > g["last"]:
                g["last"] = created
            if not g["first"] or created < g["first"]:
                g["first"] = created
    all_ids = set()
    for g in groups.values():
        all_ids |= g["doc_ids"]
    ship = _ship_info(con, all_ids) if all_ids else {}
    for g in groups.values():
        best = ""
        cmrs = {}
        for doc_id in g["doc_ids"]:
            info = ship.get(doc_id)
            if not info:
                continue
            anchor_id, status, a_type, a_number = info
            if status in _SHIP_ORDER and (not best or _SHIP_ORDER.index(status) > _SHIP_ORDER.index(best)):
                best = status
            if a_type == "cmr":
                cmrs[anchor_id] = a_number
        g["ship"] = best
        g["docs"]["cmr"] = [{"id": i, "number": n, "doc_type": "cmr", "created_at": ""}
                            for i, n in sorted(cmrs.items())]
        finish(g)
    return groups


def finish(g):
    """Клиент, бруто, етапи и текущ етап на една поръчка."""
    g["client"] = g["clients"].most_common(1)[0][0] if g["clients"] else ""
    if g["pallets"]:
        g["gross"], g["gross_source"] = g["gross_pallets"], "pallet"
    elif g["gross_packing"]:
        g["gross"], g["gross_source"] = g["gross_packing"], "packing"
    else:
        g["gross"], g["gross_source"] = None, ""
    g["gross_text"] = fmt_kg(g["gross"])
    for docs in g["docs"].values():
        docs.sort(key=lambda d: (str(d["created_at"]), d["id"]))
    done = {
        "pallets": bool(g["docs"]["pallet"]),
        "packing": bool(g["docs"]["packing"]),
        "invoice": bool(g["docs"]["invoice"]),
        "delivered": g["ship"] in _SHIP_DELIVERED,
    }
    g["done"] = done
    stage = ""
    for key in STAGES:
        if done[key]:
            stage = key
    g["stage"] = stage
    return g


def fmt_kg(value):
    """1234.5 → „1 234.5“ (като Справки — routes_reports._fmt_kg); None → „—“."""
    if value is None:
        return "—"
    text = ("%.3f" % value).rstrip("0").rstrip(".")
    whole, _sep, frac = text.partition(".")
    return "{:,}".format(int(whole)).replace(",", " ") + ("." + frac if frac else "")


def _fold(text):
    return " ".join(str(text or "").casefold().split())


def matches(g, query):
    """Търсене по номер на поръчка, клиент или номер на свързан документ."""
    q = _fold(query)
    if not q:
        return True
    qk = norm_no(query)
    if qk and qk in g["key"]:
        return True
    if any(q in _fold(c) for c in g["clients"]):
        return True
    return any(q in _fold(d["number"]) for docs in g["docs"].values() for d in docs)


def overview(con, period=DEFAULT_PERIOD, query="", stage=""):
    """(поръчки за филтъра, броячи по етап, стигнат ли е таванът, документи)."""
    rows, capped = scan_documents(con, period_start(period))
    groups = aggregate(con, rows)
    found = [g for g in groups.values() if matches(g, query)]
    counts = Counter(g["stage"] for g in found)
    if stage:
        found = [g for g in found if g["stage"] == stage]
    found.sort(key=lambda g: (g["last"], g["key"]), reverse=True)
    return found, counts, capped, len(rows)


def register(app):
    app.add_url_rule("/orders", "orders_overview", orders_view)


@login_required
@read_snapshot
def orders_view():
    con = get_db()
    period = request.args.get("period", DEFAULT_PERIOD)
    if period not in PERIOD_LABELS:
        period = DEFAULT_PERIOD
    stage = request.args.get("stage", "")
    if stage not in STAGE_LABELS:
        stage = ""
    query = request.args.get("q", "").strip()[:100]
    page = request.args.get("page", 1, type=int) or 1
    found, counts, capped, scanned = overview(con, period, query, stage)
    total = len(found)
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, total_pages))
    shown = found[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    return render_template(
        "orders_overview.html", orders=shown, total=total, page=page, total_pages=total_pages,
        counts=counts, all_count=sum(counts.values()), period=period, stage=stage, q=query,
        capped=capped, scanned=scanned, scan_limit=SCAN_LIMIT, stages=STAGES,
        stage_labels={k: _(v) for k, v in STAGE_LABELS.items()},
        periods=[(k, _(PERIOD_LABELS[k])) for k in PERIODS],
        doc_titles={k: _dyn(v["title"]) for k, v in db.DOC_TYPES.items()})
