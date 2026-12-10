# -*- coding: utf-8 -*-
"""Автопарк — визуални карти на камионите и ремаркетата от регистъра на
превозвачите (carriers.py) със статус от РЕАЛНИТЕ ЧМР.

Заявка (10.12.2026, PH Logistics Modern, група MODS): „Автопарк“ — карта на
всяко превозно средство: рег. №, вид (влекач/ремарке), превозвач, шофьор,
текущ статус, последен маршрут и последното ЧМР.

Източници (нищо не се измисля):
  * превозните средства — carrier_vehicles (kind truck/trailer) + carriers;
  * последното ЧМР с този рег. № — полетата truck_reg/trailer_reg на ЧМР-то
    (сравнение без интервали/тирета, кирилските двойници → латиница);
  * статусът — етапът на пратката на това ЧМР (shipment_status, котвата на
    пратката е самото ЧМР): натоварена → „На курс“; доставена / POD /
    фактурирана → „Свободен“; ЧМР без отбелязан етап → „Предстои курс“;
    без ЧМР → „Няма курсове“;
  * шофьорът — от последното ЧМР; ако там няма, а превозвачът има точно един
    шофьор в регистъра — той (с бележка „от регистъра“).
Марка/модел НЕ съществуват в регистъра — не се показват (само бележката към
превозното средство, ако има).

Производителност (споделена база по мрежата): една заявка за превозните
средства, една за шофьорите и ЕДИН курсор по ЧМР-тата от най-новото назад
по индекса idx_documents_type_year — от JSON-а се вадят само шестте нужни
полета (json_extract в SQLite, без json.loads на целия документ), а
обхождането спира, щом всички номера са намерени, или при CMR_SCAN_LIMIT."""
import re
import sqlite3

from flask import render_template, request
from flask_babel import gettext as _

import db
from appcore import get_db, login_required, read_snapshot

N_ = db.N_

#: Статусите на превозното средство (ключ → етикет) по реда на показване.
STATUS_ON_TRIP = "on_trip"
STATUS_PLANNED = "planned"
STATUS_FREE = "free"
STATUS_NO_TRIPS = "no_trips"
STATUS_ORDER = (STATUS_ON_TRIP, STATUS_PLANNED, STATUS_FREE, STATUS_NO_TRIPS)
STATUS_LABELS = {
    STATUS_ON_TRIP: N_("На курс"),
    STATUS_PLANNED: N_("Предстои курс"),
    STATUS_FREE: N_("Свободен"),
    STATUS_NO_TRIPS: N_("Няма курсове"),
}
STATUS_HINTS = {
    STATUS_ON_TRIP: N_("Последното ЧМР е отбелязано като натоварено — пратката е на път."),
    STATUS_PLANNED: N_("Има издадено ЧМР, но натоварването още не е отбелязано."),
    STATUS_FREE: N_("Последната пратка е доставена (или с POD / фактурирана)."),
    STATUS_NO_TRIPS: N_("Няма ЧМР с този регистрационен номер."),
}
#: Етап на пратката (shipment_status.status) → статус на превозното средство.
_STEP_TO_STATUS = {"loaded": STATUS_ON_TRIP, "delivered": STATUS_FREE, "pod": STATUS_FREE,
                   "invoiced": STATUS_FREE}
KIND_LABELS = {"truck": N_("Влекач"), "trailer": N_("Ремарке")}

#: Най-много толкова ЧМР (от най-новото назад) се преглеждат за последния
#: курс — номер без ЧМР в тях е „Няма курсове“ (бележка под филтрите).
CMR_SCAN_LIMIT = 3000
_FETCH = 200

#: Кирилските букви, които на регистрационната табела са латински.
_CYR_TO_LAT = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")
_PLATE_SPLIT_RE = re.compile(r"[/,;+|\n]")


def norm_plate(text):
    """„СА 1234 ВХ“ / „ca-1234-bx“ → „CA1234BX“ (за сравнение)."""
    s = str(text or "").upper().translate(_CYR_TO_LAT)
    return re.sub(r"[^0-9A-Z]", "", s)


def plates_in(text):
    """Нормализираните номера в поле на ЧМР — „CA1234BX / CB5678EE“ дава два."""
    out = set()
    for part in _PLATE_SPLIT_RE.split(str(text or "")):
        p = norm_plate(part)
        if len(p) >= 3:
            out.add(p)
    return out


def status_from_step(step):
    """Етапът на пратката на последното ЧМР → статус (ЧМР има — значи поне
    „Предстои курс“)."""
    return _STEP_TO_STATUS.get(step or "", STATUS_PLANNED)


def _vehicles(con):
    try:
        return [dict(r) for r in con.execute(
            "SELECT v.id, v.kind, v.plate, v.note, v.carrier_id, c.name AS carrier_name"
            " FROM carrier_vehicles v JOIN carriers c ON c.id = v.carrier_id"
            " WHERE trim(v.plate) <> ''"
            " ORDER BY c.name COLLATE NOCASE, v.position, v.id").fetchall()]
    except sqlite3.OperationalError as exc:   # база отпреди миграцията _m016
        if "no such" in str(exc):
            return []
        raise


def _drivers_by_carrier(con, carrier_ids):
    out = {}
    if not carrier_ids:
        return out
    ids = sorted(carrier_ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        sql = ("SELECT carrier_id, name FROM carrier_drivers WHERE carrier_id IN (%s)"  # nosec B608 -- само „?“
               " AND trim(name) <> '' ORDER BY carrier_id, position, id" % ",".join("?" * len(chunk)))
        for r in con.execute(sql, chunk):
            out.setdefault(r["carrier_id"], []).append(r["name"])
    return out


_CMR_SQL = (
    "SELECT d.id, d.number, d.created_at,"
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.truck_reg') END AS truck_reg,"
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.trailer_reg') END AS trailer_reg,"
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.driver') END AS driver,"
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.place_loading') END AS place_loading,"
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.place_delivery') END AS place_delivery,"
    " CASE WHEN json_valid(d.data) THEN json_extract(d.data, '$.date_loading') END AS date_loading"
    " FROM documents d WHERE d.doc_type = 'cmr'"
    " ORDER BY d.year DESC, d.seq DESC, d.id DESC LIMIT ?")


def last_cmrs(con, wanted, limit=CMR_SCAN_LIMIT):
    """{(вид, номер): ред на последното ЧМР} за търсените двойки `wanted`
    (вид 'truck' → поле truck_reg, 'trailer' → trailer_reg). Връща
    (резултат, прегледани ЧМР, стигнат ли е таванът)."""
    found = {}
    scanned = 0
    remaining = set(wanted)
    if not remaining:
        return found, 0, False
    cur = con.execute(_CMR_SQL, (limit,))
    try:
        while remaining:
            rows = cur.fetchmany(_FETCH)
            if not rows:
                break
            for r in rows:
                scanned += 1
                for kind, field in (("truck", "truck_reg"), ("trailer", "trailer_reg")):
                    for plate in plates_in(r[field]):
                        key = (kind, plate)
                        if key in remaining:
                            found[key] = dict(r)
                            remaining.discard(key)
    finally:
        cur.close()
    return found, scanned, bool(remaining) and scanned >= limit


def _ship_steps(con, cmr_ids):
    """{id на ЧМР: етап на пратката} — ЧМР-то е котвата на пратката си."""
    out = {}
    ids = sorted(cmr_ids)
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        sql = ("SELECT document_id, status FROM shipment_status WHERE document_id IN (%s)"  # nosec B608 -- само „?“
               % ",".join("?" * len(chunk)))
        try:
            for r in con.execute(sql, chunk):
                out[r["document_id"]] = r["status"]
        except sqlite3.OperationalError as exc:  # база без _m015
            if "no such" in str(exc):
                return {}
            raise
    return out


def _route(cmr):
    a = " ".join(str(cmr.get("place_loading") or "").split())
    b = " ".join(str(cmr.get("place_delivery") or "").split())
    if a and b:
        return "%s → %s" % (a, b)
    return a or b


def build_fleet(con):
    """Списъкът карти (речници) + броят прегледани ЧМР и дали е стигнат
    таванът. Чиста функция върху връзката — тестват се директно."""
    vehicles = _vehicles(con)
    wanted = set()
    for v in vehicles:
        v["kind"] = "trailer" if v["kind"] == "trailer" else "truck"
        v["norm"] = norm_plate(v["plate"])
        if len(v["norm"]) >= 3:
            wanted.add((v["kind"], v["norm"]))
    found, scanned, capped = last_cmrs(con, wanted)
    steps = _ship_steps(con, {c["id"] for c in found.values()})
    drivers = _drivers_by_carrier(con, {v["carrier_id"] for v in vehicles})
    for v in vehicles:
        cmr = found.get((v["kind"], v["norm"]))
        v["cmr"] = cmr
        if cmr:
            v["status"] = status_from_step(steps.get(cmr["id"]))
            v["step"] = steps.get(cmr["id"]) or "draft"
            v["route"] = _route(cmr)
        else:
            v["status"] = STATUS_NO_TRIPS
            v["step"] = ""
            v["route"] = ""
        v["driver"] = " ".join(str((cmr or {}).get("driver") or "").split())
        v["driver_from_register"] = False
        reg = drivers.get(v["carrier_id"], [])
        if not v["driver"] and len(reg) == 1:
            v["driver"] = reg[0]
            v["driver_from_register"] = True
    return vehicles, scanned, capped


def _fold(text):
    return " ".join(str(text or "").casefold().split())


def filter_fleet(vehicles, status="", carrier_id=None, query="", kind=""):
    q = _fold(query)
    qp = norm_plate(query)
    out = []
    for v in vehicles:
        if status and v["status"] != status:
            continue
        if carrier_id and v["carrier_id"] != carrier_id:
            continue
        if kind and v["kind"] != kind:
            continue
        if q:
            hay = _fold(" ".join((v["plate"], v["carrier_name"], v["driver"], v["route"], v["note"] or "",
                                  (v["cmr"] or {}).get("number") or "")))
            if q not in hay and not (len(qp) >= 2 and qp in v["norm"]):
                continue
        out.append(v)
    return out


def status_counts(vehicles):
    counts = {k: 0 for k in STATUS_ORDER}
    for v in vehicles:
        counts[v["status"]] = counts.get(v["status"], 0) + 1
    return counts


def register(app):
    app.add_url_rule("/fleet", "fleet", fleet_view)


@login_required
@read_snapshot
def fleet_view():
    con = get_db()
    status = request.args.get("status", "")
    if status not in STATUS_LABELS:
        status = ""
    kind = request.args.get("kind", "")
    if kind not in KIND_LABELS:
        kind = ""
    carrier_id = request.args.get("carrier", type=int)
    query = request.args.get("q", "").strip()[:100]
    vehicles, scanned, capped = build_fleet(con)
    carriers_opts = sorted({(v["carrier_id"], v["carrier_name"]) for v in vehicles},
                           key=lambda c: (c[1] or "").casefold())
    if carrier_id not in {c[0] for c in carriers_opts}:
        carrier_id = None
    # Броячите по статус — за избрания превозвач/вид/търсене, без самия
    # статус (иначе чиповете показват 0 за всички останали).
    base = filter_fleet(vehicles, "", carrier_id, query, kind)
    shown = [v for v in base if not status or v["status"] == status]
    return render_template(
        "fleet.html", vehicles=shown, total=len(vehicles), counts=status_counts(base),
        base_count=len(base), status=status, kind=kind, carrier_id=carrier_id, q=query,
        carriers_opts=carriers_opts, status_order=STATUS_ORDER,
        status_labels={k: _(v) for k, v in STATUS_LABELS.items()},
        status_hints={k: _(v) for k, v in STATUS_HINTS.items()},
        kind_labels={k: _(v) for k, v in KIND_LABELS.items()},
        scanned=scanned, capped=capped, scan_limit=CMR_SCAN_LIMIT)
