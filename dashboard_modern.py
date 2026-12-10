# -*- coding: utf-8 -*-
"""Заявка (10.12.2026, PH Logistics Modern, DASH): новото табло за модерните
теми (data-ui="modern") — само от РЕАЛНИ данни в базата.

Източници (нищо не се измисля):
  * Пратки — shipment_status (котвата е ЧМР-то, без ЧМР — опаковъчният лист):
    „натоварена“ = status 'loaded' (натоварена, още не е доставена);
    „доставена“ = delivered_at, а без него — pod_at (POD получен);
    „чернова“ — същото правило като филтъра /docs?ship=draft.
  * Превозни средства в движение — различните рег. № на влекача (truck_reg)
    в ЧМР-тата на натоварените пратки; автопаркът — камионите (kind 'truck')
    в регистъра на превозвачите (carrier_vehicles). Номерата се сравняват
    без интервали/тирета и с кирилските букви, които изглеждат като
    латински („СА 1234 ВН“ = „CA1234BH“).
  * Просрочени — натоварени пратки с договорена дата на доставка от
    поръчката за превоз (to_date_delivery в ЧМР-то) преди днес.
  * Приходи — сборът на фактурите (EUR) по дата на издаване, като Справки
    (routes_reports.invoice_cents); разходи — разходът по пратките от
    shipment_status (въведеният, иначе договорената цена от ЧМР-то) по
    датата на котвата, пак като Справки (shipment_status.report_rows).
    Двете карти и графиката „Приходи и разходи“ — само за потребителите,
    които виждат парите (shipment_status.money_visible).

Карта с местоположение НЯМА — в системата няма GPS/позиционни данни."""
import functools
import math
import re
from datetime import date, timedelta

from flask import url_for
from flask_babel import gettext as _

import db

#: Периодите на показателите (?period=…): този месец, последните 30 дни, тази година.
PERIODS = ("month", "30d", "year")
DEFAULT_PERIOD = "month"
#: Колко месеца показват графиките (текущият е последен).
CHART_MONTHS = 12
#: „Чакат товарене“ — черновите от последните толкова дни (иначе в стара
#: база, в която етапите не са ползвани, всяко старо ЧМР би „чакало“).
WAITING_DAYS = 30
#: Колко просрочени пратки се изброяват в картата.
OVERDUE_LIST_LIMIT = 6

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
#: Кирилски букви, които на регистрационния номер изглеждат като латински.
_PLATE_LOOKALIKES = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")
_PLATE_JUNK_RE = re.compile(r"[\W_]+")


# ---------------------------------------------------------------- помощни

@functools.lru_cache(maxsize=4096)
def _norm_plate_text(s):
    return _PLATE_JUNK_RE.sub("", s.upper().translate(_PLATE_LOOKALIKES))


def norm_plate(text):
    """Рег. № за сравнение: главни букви, кирилските „двойници“ → латиница,
    без интервали, тирета и точки. Празен низ, ако няма номер."""
    return _norm_plate_text(str(text or ""))


def _valid_date(value):
    text = str(value or "").strip()
    if not _DATE_RE.match(text):
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        return None
    return text


def _rows(con, sql, params=()):
    """Като shipment_status._rows: база без новите таблици → празен резултат."""
    import shipment_status  # pylint: disable=import-outside-toplevel
    return shipment_status._rows(con, sql, params)  # pylint: disable=protected-access


def _iso(d):
    return d.isoformat()


def _shift_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def _same_day_in(month_start, day):
    """Денят `day` в месеца `month_start` (31-ви → последния ден на месеца)."""
    last = (_shift_months(month_start, 1) - timedelta(days=1)).day
    return month_start.replace(day=min(day, last))


def period_bounds(period, today=None):
    """Текущият и предходният период като полуотворени интервали от ISO дати
    [начало, край) — сравнимият предходен период е със същата дължина:
      * month — от 1-во число до днес срещу същите дни на предходния месец;
      * 30d — последните 30 дни срещу предходните 30;
      * year — от 1 януари до днес срещу същия период на миналата година."""
    today = today or date.today()
    if period not in PERIODS:
        period = DEFAULT_PERIOD
    end = today + timedelta(days=1)
    if period == "30d":
        start = today - timedelta(days=29)
        prev_start, prev_end = start - timedelta(days=30), start
    elif period == "year":
        start = today.replace(month=1, day=1)
        prev_start = start.replace(year=start.year - 1)
        prev_end = _same_day_in(today.replace(year=today.year - 1, day=1), today.day) + timedelta(days=1)
    else:
        start = today.replace(day=1)
        prev_start = _shift_months(start, -1)
        prev_end = _same_day_in(prev_start, today.day) + timedelta(days=1)
    return {"period": period, "start": start, "end": end, "prev_start": prev_start, "prev_end": prev_end}


def _range_text(start, end_exclusive):
    last = end_exclusive - timedelta(days=1)
    if start == last:
        return last.strftime("%d.%m.%Y")
    if start.year == last.year:
        return "%s – %s" % (start.strftime("%d.%m"), last.strftime("%d.%m.%Y"))
    return "%s – %s" % (start.strftime("%d.%m.%Y"), last.strftime("%d.%m.%Y"))


def pct_change(cur, prev):
    """Процент промяна или None, когато няма база за сравнение (няма данни
    за предходния период или там е 0) — никога измислено число."""
    if cur is None or not prev:
        return None
    return _round_half_up((cur - prev) * 100.0 / prev)


def _round_half_up(x):
    """Закръгляне „от нулата“ (16,5 → 17), не банковото на round()."""
    return int(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)


def _euros(cents):
    return _round_half_up(cents / 100.0)


def fmt_int(value):
    """1234567 → „1 234 567“ (неделим интервал, както сумите в програмата)."""
    return "{:,}".format(int(value)).replace(",", " ")


def fmt_eur(cents):
    """Сума в цели евро за картите („12 345 €“); None → „—“."""
    if cents is None:
        return "—"
    euros = _euros(cents)
    return ("−" if euros < 0 else "") + fmt_int(abs(euros)) + " €"


# ---------------------------------------------------------------- показатели

def active_count(con):
    """Активни пратки — натоварени и още не доставени."""
    rows = _rows(con, "SELECT COUNT(*) AS c FROM shipment_status WHERE status = 'loaded'")
    return rows[0]["c"] if rows else 0


def _loaded_cmr_rows(con):
    return _rows(con, "SELECT d.id, d.number, d.client_name,"
                      " json_extract(d.data, '$.truck_reg') AS truck,"
                      " json_extract(d.data, '$.to_date_delivery') AS due"
                      " FROM shipment_status s JOIN documents d ON d.id = s.document_id"
                      " WHERE s.status = 'loaded' AND d.doc_type = 'cmr' AND json_valid(d.data)")


def trucks_in_transit(con):
    """Множеството нормализирани рег. № на влекачите на натоварените пратки."""
    return {p for p in (norm_plate(r["truck"]) for r in _loaded_cmr_rows(con)) if p}


def waiting_loading_count(con, today=None):
    """Чакат товарене — черновите (правилото на /docs?ship=draft) от
    последните WAITING_DAYS дни."""
    import shipment_status  # pylint: disable=import-outside-toplevel
    since = (today or date.today()) - timedelta(days=WAITING_DAYS - 1)
    cond, params = shipment_status.list_filter_sql("draft")
    rows = _rows(con, "SELECT COUNT(*) AS c FROM documents d WHERE d.created_at >= ? AND "  # nosec B608 -- условието е от shipment_status (литерал)
                 + cond, [_iso(since)] + params)
    return (rows[0]["c"] if rows else 0), since


def overdue_rows(con, today=None):
    """Натоварените пратки (ЧМР) с договорена дата на доставка преди днес —
    [(id, номер, клиент, дата, дни закъснение)], най-старите първи."""
    today = today or date.today()
    out = []
    for r in _loaded_cmr_rows(con):
        due = _valid_date(r["due"])
        if due and due < _iso(today):
            out.append({"id": r["id"], "number": r["number"], "client": r["client_name"] or "",
                        "due": due, "days": (today - date.fromisoformat(due)).days})
    out.sort(key=lambda x: (x["due"], x["id"]))
    return out


def overdue_count(con, today=None):
    """Брой просрочени доставки (за картата и за известията в горната лента —
    ui_modern.notifications)."""
    return len(overdue_rows(con, today))


def delivered_count(con, start, end):
    rows = _rows(con, "SELECT COUNT(*) AS c FROM shipment_status"
                      " WHERE COALESCE(delivered_at, pod_at) >= ? AND COALESCE(delivered_at, pod_at) < ?",
                 (_iso(start), _iso(end)))
    return rows[0]["c"] if rows else 0


def documents_count(con, start, end):
    """Документи без фактурите (както класическото табло)."""
    marks = ",".join("?" for _t in db.INVOICE_DOC_TYPES)
    return con.execute("SELECT COUNT(*) AS c FROM documents WHERE created_at >= ? AND created_at < ?"
                       " AND doc_type NOT IN (%s)" % marks,  # nosec B608 -- само „?“ плейсхолдъри
                       [_iso(start), _iso(end)] + list(db.INVOICE_DOC_TYPES)).fetchone()["c"]


def revenue_by_day(con, start, end):
    """{„ГГГГ-ММ-ДД“: центове} — фактурите по дата на издаване, сумата както
    в Справки (routes_reports.invoice_cents; None — фактури без ред с цена)."""
    import routes_reports  # pylint: disable=import-outside-toplevel
    routes_reports._register_sql_functions(con)  # pylint: disable=protected-access
    marks = ",".join("?" for _t in db.INVOICE_DOC_TYPES)
    return {r[0]: r[1] for r in con.execute(
        "SELECT substr(created_at, 1, 10), SUM(rep_invoice_cents(data)) FROM documents"
        " WHERE doc_type IN (%s) AND created_at >= ? AND created_at < ? GROUP BY 1" % marks,  # nosec B608 -- само „?“ плейсхолдъри
        list(db.INVOICE_DOC_TYPES) + [_iso(start), _iso(end)]).fetchall()}


def costs_by_day(con, start, end):
    """{„ГГГГ-ММ-ДД“: центове} — разходът по пратките по датата на котвата, по
    правилото на shipment_status.report_rows (Справки): въведеният разход за
    превоз, иначе договорената цена от ЧМР-то (to_price_eur), плюс другите
    разходи. Само пратките с въведен разход. Една заявка за целия диапазон —
    таблото сумира от нея периода, предходния период и месеците на графиката."""
    import shipment_status  # pylint: disable=import-outside-toplevel
    out, prices = {}, {}
    for r in _rows(con, "SELECT substr(d.created_at, 1, 10) AS day,"
                        " s.transport_cost_cents AS t, s.other_cost_cents AS o,"
                        " CASE WHEN s.transport_cost_cents IS NULL AND d.doc_type = 'cmr' AND json_valid(d.data)"
                        " THEN json_extract(d.data, '$.to_price_eur') END AS to_price"
                        " FROM documents d CROSS JOIN shipment_status s ON s.document_id = d.id"
                        " WHERE d.created_at >= ? AND d.created_at < ? AND +d.doc_type IN ('cmr', 'packing')",
                   (_iso(start), _iso(end))):
        transport = r["t"]
        if transport is None and r["to_price"] is not None:
            text = str(r["to_price"])
            if text not in prices:
                prices[text] = shipment_status.contract_price_cents({"to_price_eur": text})
            transport = prices[text]
        if transport is None and r["o"] is None:
            continue
        out[r["day"]] = out.get(r["day"], 0) + (transport or 0) + (r["o"] or 0)
    return out


def sum_range(by_day, start, end):
    """Сборът на дните в [start, end) или None, ако няма нито една стойност."""
    lo, hi = _iso(start), _iso(end)
    values = [v for k, v in by_day.items() if lo <= k < hi and v is not None]
    return sum(values) if values else None


def _by_month(by_day, keys):
    out = dict.fromkeys(keys, 0)
    for k, v in by_day.items():
        if k[:7] in out and v is not None:
            out[k[:7]] += v
    return out


def revenue_cents(con, start, end):
    """Приходи за периода (EUR центове) или None, ако няма фактура със сума."""
    return sum_range(revenue_by_day(con, start, end), start, end)


def costs_cents(con, start, end):
    """Разходи по пратките за периода (EUR центове) или None, ако няма въведени."""
    return sum_range(costs_by_day(con, start, end), start, end)


def fleet(con):
    """Натовареност на автопарка: камионите в движение спрямо камионите в
    регистъра на превозвачите. pct е None, когато регистърът е празен."""
    register = {p for p in (norm_plate(r["plate"]) for r in _rows(
        con, "SELECT plate FROM carrier_vehicles WHERE kind = 'truck' AND TRIM(plate) <> ''")) if p}
    moving = trucks_in_transit(con)
    in_register = moving & register
    return {"register": len(register), "moving": len(moving), "moving_registered": len(in_register),
            "outside": len(moving - register),
            "pct": _round_half_up(len(in_register) * 100.0 / len(register)) if register else None}


def top_clients(con, start, end, limit=5):
    """Най-активните клиенти за периода (документи без фактурите) — по
    същото правило като класическото табло (без регистър)."""
    marks = ",".join("?" for _t in db.INVOICE_DOC_TYPES)
    return [(r["client_name"], r["c"]) for r in con.execute(
        "SELECT MIN(TRIM(client_name)) AS client_name, COUNT(*) AS c FROM documents"
        " WHERE created_at >= ? AND created_at < ? AND TRIM(client_name) <> ''"
        " AND doc_type NOT IN (%s)" % marks +  # nosec B608 -- само „?“ плейсхолдъри
        " GROUP BY ci_lower(TRIM(client_name)) ORDER BY c DESC, client_name ASC LIMIT ?",
        [_iso(start), _iso(end)] + list(db.INVOICE_DOC_TYPES) + [limit]).fetchall()]


# ---------------------------------------------------------------- графики

def _months(today):
    first = today.replace(day=1)
    return [_shift_months(first, -back) for back in range(CHART_MONTHS - 1, -1, -1)]


def nice_ticks(max_value, integer=True):
    """Кръгли деления на оста: 0 … горна граница (2–5 деления)."""
    if max_value <= 0:
        return [0, 1] if integer else [0, 100]
    raw = max_value / 3.0
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 1
    step = mag
    for mult in (1, 2, 2.5, 5, 10):
        step = mag * mult
        if step >= raw:
            break
    if integer:
        step = max(1, int(round(step)))
    top = step
    while top < max_value:
        top += step
    ticks, v = [], 0
    while v <= top + 1e-9:
        ticks.append(int(v) if integer or float(v).is_integer() else v)
        v += step
    return ticks


#: Геометрията на графиките (px): място за етикет над стълба, площ, ос X.
PLOT_TOP = 16
PLOT_H = 168
AXIS_H = 24
BASELINE = PLOT_TOP + PLOT_H
SVG_H = BASELINE + AXIS_H


def _tick_label(value, top):
    """Деление на оста: цяло число, а при ос до 10 000 и нагоре — кратко (15K)."""
    if top >= 10000:
        return ("%g" % (value / 1000.0)) + "K" if value else "0"
    return fmt_int(value)


def _chart(key, title, sub, kind, months, series, values, fmt, empty_text, ref=None, label_last=False):
    """Готова за шаблона графика: стълбове/линии по месеци (x в % от ширината,
    y в px), деления на оста, подсказки и таблица. `values[series_key]` е
    списък по месеци; `fmt` форматира стойност за текст."""
    n = len(months)
    cw = 100.0 / n
    if kind == "stack":
        peak = max([sum(values[s["key"]][i] or 0 for s in series) for i in range(n)] + [0])
    else:
        peak = max([v or 0 for s in series for v in values[s["key"]]] + [0])
    if ref is not None:
        peak = max(peak, ref["value"])
    ticks = nice_ticks(peak, integer=all(isinstance(v, int) for s in series for v in values[s["key"]] if v is not None))
    top = ticks[-1] or 1

    def y_of(v):
        return BASELINE - PLOT_H * float(v or 0) / top

    cols, lines = [], {s["key"]: [] for s in series}
    for i, m in enumerate(months):
        x0 = i * cw
        cx = x0 + cw / 2
        col = {"x0": "%.3f" % x0, "w": "%.3f" % cw, "cx": "%.3f" % cx, "short": m["short"],
               "long": m["long"], "current": i == n - 1, "marks": [], "label": None,
               # Всеки втори етикет на оста се скрива на тесен екран (телефон).
               "alt": (n - 1 - i) % 2 == 1,
               "rows": [[s["label"], fmt(values[s["key"]][i]), s["cls"]] for s in series]}
        if kind == "bars":
            bw = min(cw * 0.34, cw * 0.8 / len(series))
            gap = cw * 0.04
            span = bw * len(series) + gap * (len(series) - 1)
            for j, s in enumerate(series):
                v = values[s["key"]][i] or 0
                if v <= 0:
                    continue
                h = max(2.0, BASELINE - y_of(v))
                col["marks"].append({"x": "%.3f" % (cx - span / 2 + j * (bw + gap)), "w": "%.3f" % bw,
                                     "y": "%.1f" % (BASELINE - h), "h": "%.1f" % (h + 4), "cls": s["cls"],
                                     "round": True})
        elif kind == "stack":
            bw = cw * 0.5
            y = float(BASELINE)
            parts = [(s, values[s["key"]][i] or 0) for s in series]
            parts = [(s, v) for s, v in parts if v > 0]
            for j, (s, v) in enumerate(parts):
                h = PLOT_H * float(v) / top
                is_top = j == len(parts) - 1
                gap = 2.0 if j > 0 else 0.0
                col["marks"].append({"x": "%.3f" % (cx - bw / 2), "w": "%.3f" % bw,
                                     "y": "%.1f" % (y - h), "h": "%.1f" % max(1.0, h - gap + (4 if is_top else 0)),
                                     "cls": s["cls"], "round": is_top})
                y -= h
            total = sum(v for _s, v in parts)
            if label_last and i == n - 1 and total:
                col["label"] = {"y": "%.1f" % (y - 5), "text": fmt(total)}
        if kind == "line":
            col["dots"] = []
            for s in series:
                lines[s["key"]].append((cx, y_of(values[s["key"]][i])))
                col["dots"].append({"y": "%.1f" % y_of(values[s["key"]][i]), "cls": s["cls"]})
        elif label_last and kind == "bars" and i == n - 1 and len(series) == 1:
            v = values[series[0]["key"]][i]
            if v:
                col["label"] = {"y": "%.1f" % (y_of(v) - 5), "text": fmt(v)}
        cols.append(col)
    line_marks = []
    if kind == "line":
        for s in series:
            pts = lines[s["key"]]
            line_marks.append({"cls": s["cls"],
                               "segments": [("%.3f" % a[0], "%.1f" % a[1], "%.3f" % b[0], "%.1f" % b[1])
                                            for a, b in zip(pts, pts[1:])],
                               "last": ("%.3f" % pts[-1][0], "%.1f" % pts[-1][1])})
    total = sum((v or 0) for s in series for v in values[s["key"]])
    return {
        "key": key, "title": title, "sub": sub, "kind": kind, "series": series,
        "cols": cols, "lines": line_marks,
        "ticks": [{"y": "%.1f" % y_of(t), "label": _tick_label(t, top)} for t in ticks],
        "ref": ({"y": "%.1f" % y_of(ref["value"]), "label": ref["label"]} if ref else None),
        "svg_h": SVG_H, "baseline": BASELINE, "axis_y": BASELINE + 17,
        "empty": total == 0, "empty_text": empty_text,
        "table": {"head": [_("Месец")] + [s["label"] for s in series],
                  "rows": [[m["long"]] + [fmt(values[s["key"]][i]) for s in series]
                           for i, m in enumerate(months)]},
    }


def _month_labels(months):
    import routes_dashboard  # pylint: disable=import-outside-toplevel
    return [{"key": m.strftime("%Y-%m"), "short": routes_dashboard._month_name(m, "LLL"),  # pylint: disable=protected-access
             "long": routes_dashboard._month_name(m, "LLLL y")} for m in months]


def charts(con, today=None, money=False, money_days=None):
    """Графиките за последните CHART_MONTHS месеца. money_days — готовите
    (приходи, разходи) по дни от build (иначе се четат тук)."""
    today = today or date.today()
    months = _months(today)
    labels = _month_labels(months)
    keys = [m["key"] for m in labels]
    start, end = months[0], _shift_months(months[-1], 1)
    s_iso, e_iso = _iso(start), _iso(end)

    # Пратки: издадени ЧМР и отбелязани като натоварени.
    issued = dict(con.execute("SELECT substr(created_at, 1, 7), COUNT(*) FROM documents"
                              " WHERE doc_type = 'cmr' AND created_at >= ? AND created_at < ? GROUP BY 1",
                              (s_iso, e_iso)).fetchall())
    loaded = {r[0]: r[1] for r in _rows(con, "SELECT substr(loaded_at, 1, 7), COUNT(*) FROM shipment_status"
                                             " WHERE loaded_at >= ? AND loaded_at < ? GROUP BY 1", (s_iso, e_iso))}
    out = [_chart(
        "activity", _("Пратки по месеци"), _("Издадени ЧМР и отбелязани като натоварени"), "line", labels,
        [{"key": "issued", "label": _("Издадени ЧМР"), "cls": "c1"},
         {"key": "loaded", "label": _("Натоварени"), "cls": "c2"}],
        {"issued": [issued.get(k, 0) for k in keys], "loaded": [loaded.get(k, 0) for k in keys]},
        fmt_int, _("Още няма издадени ЧМР през последните 12 месеца."))]

    if money:
        rev_days, cost_days = money_days or (revenue_by_day(con, start, end), costs_by_day(con, start, end))
        rev, cost = _by_month(rev_days, keys), _by_month(cost_days, keys)
        out.append(_chart(
            "money", _("Приходи и разходи по месеци"), _("EUR · приходи по фактурите, разходи по пратките"),
            "bars", labels,
            [{"key": "rev", "label": _("Приходи"), "cls": "c1"},
             {"key": "cost", "label": _("Разходи"), "cls": "c2"}],
            {"rev": [_euros(rev.get(k) or 0) for k in keys],
             "cost": [_euros(cost.get(k) or 0) for k in keys]},
            lambda v: fmt_int(v or 0) + " €",
            _("Още няма фактури или разходи по пратките през последните 12 месеца.")))

    # Доставки: в срок / със закъснение / без договорена дата.
    on_time = dict.fromkeys(keys, 0)
    late = dict.fromkeys(keys, 0)
    no_date = dict.fromkeys(keys, 0)
    for r in _rows(con, "SELECT COALESCE(s.delivered_at, s.pod_at) AS dd,"
                        " CASE WHEN d.doc_type = 'cmr' AND json_valid(d.data)"
                        " THEN json_extract(d.data, '$.to_date_delivery') END AS due"
                        " FROM shipment_status s JOIN documents d ON d.id = s.document_id"
                        " WHERE COALESCE(s.delivered_at, s.pod_at) >= ? AND COALESCE(s.delivered_at, s.pod_at) < ?",
                   (s_iso, e_iso)):
        ym = str(r["dd"])[:7]
        if ym not in on_time:
            continue
        due = _valid_date(r["due"])
        if not due:
            no_date[ym] += 1
        elif str(r["dd"])[:10] <= due:
            on_time[ym] += 1
        else:
            late[ym] += 1
    out.append(_chart(
        "deliveries", _("Доставки по месеци"), _("Спрямо договорената дата на доставка в ЧМР"), "stack", labels,
        [{"key": "on_time", "label": _("В срок"), "cls": "c1"},
         {"key": "late", "label": _("Със закъснение"), "cls": "c2"},
         {"key": "no_date", "label": _("Без договорена дата"), "cls": "neutral"}],
        {"on_time": [on_time[k] for k in keys], "late": [late[k] for k in keys],
         "no_date": [no_date[k] for k in keys]},
        fmt_int, _("Още няма доставени пратки през последните 12 месеца."), label_last=True))

    # Автопарк: различни влекачи с натоварване през месеца.
    trucks = {k: set() for k in keys}
    for r in _rows(con, "SELECT substr(s.loaded_at, 1, 7) AS ym, json_extract(d.data, '$.truck_reg') AS truck"
                        " FROM shipment_status s JOIN documents d ON d.id = s.document_id"
                        " WHERE s.loaded_at >= ? AND s.loaded_at < ? AND d.doc_type = 'cmr' AND json_valid(d.data)",
                   (s_iso, e_iso)):
        plate = norm_plate(r["truck"])
        if plate and r["ym"] in trucks:
            trucks[r["ym"]].add(plate)
    f = fleet(con)
    ref = ({"value": f["register"], "label": _("В регистъра: %(n)s", n=f["register"])}
           if f["register"] else None)
    out.append(_chart(
        "fleet", _("Използвани камиони по месеци"), _("Различни влекачи (рег. №) в натоварените пратки"),
        "bars", labels, [{"key": "trucks", "label": _("Камиони"), "cls": "c1"}],
        {"trucks": [len(trucks[k]) for k in keys]}, fmt_int,
        _("Още няма натоварени пратки с рег. № на влекача."), ref=ref, label_last=True))
    return out


# ---------------------------------------------------------------- контекст

def _delta(cur, prev, up_is_good=True):
    pct = pct_change(cur, prev)
    if pct is None:
        return None
    direction = "up" if pct > 0 else ("down" if pct < 0 else "flat")
    tone = "neutral" if direction == "flat" or up_is_good is None else (
        "good" if (direction == "up") == up_is_good else "bad")
    sign = "+" if pct > 0 else ("−" if pct < 0 else "±")
    return {"pct": pct, "text": "%s%d %%" % (sign, abs(pct)), "dir": direction, "tone": tone}


def build(con, period=None, money=False, today=None):
    """Целият контекст на модерното табло (без общите части на routes_dashboard)."""
    today = today or date.today()
    b = period_bounds(period, today)
    start, end, p_start, p_end = b["start"], b["end"], b["prev_start"], b["prev_end"]
    prev_text = _range_text(p_start, p_end)

    active = active_count(con)
    f = fleet(con)
    waiting, waiting_since = waiting_loading_count(con, today)
    overdue = overdue_rows(con, today)
    delivered, delivered_prev = delivered_count(con, start, end), delivered_count(con, p_start, p_end)
    docs, docs_prev = documents_count(con, start, end), documents_count(con, p_start, p_end)

    now_kpis = [
        {"key": "active", "icon": "truck", "tone": "c1", "label": _("Активни пратки"),
         "count": active, "text": fmt_int(active),
         "sub": _("натоварени, още не са доставени"), "href": url_for("documents", ship="loaded")},
        {"key": "vehicles", "icon": "route", "tone": "c7", "label": _("Превозни средства в движение"),
         "count": f["moving"], "text": fmt_int(f["moving"]),
         "sub": _("различни влекачи в натоварените пратки"), "href": url_for("documents", ship="loaded")},
        {"key": "waiting", "icon": "clock", "tone": "c4", "label": _("Чакат товарене"),
         "count": waiting, "text": fmt_int(waiting),
         "sub": _("чернови от последните %(n)s дни", n=WAITING_DAYS),
         "href": url_for("documents", ship="draft", **{"from": _iso(waiting_since)})},
        {"key": "overdue", "icon": "alert", "tone": "danger" if overdue else "c3",
         "label": _("Просрочени доставки"), "count": len(overdue), "text": fmt_int(len(overdue)),
         "sub": _("след договорената дата, още не са доставени"),
         "href": url_for("documents", ship="loaded")},
        {"key": "fleet", "icon": "layers", "tone": "c6", "label": _("Натовареност на автопарка"),
         "count": f["pct"], "text": ("%d %%" % f["pct"]) if f["pct"] is not None else "—",
         "suffix": " %",
         "sub": (_("%(moving)s от %(total)s камиона в регистъра", moving=f["moving_registered"], total=f["register"])
                 if f["register"] else _("Регистърът на превозвачите няма камиони")),
         "href": url_for("carriers_list"), "meter": f["pct"]},
    ]
    period_kpis = [
        {"key": "delivered", "icon": "check", "tone": "c3", "label": _("Доставени пратки"),
         "count": delivered, "text": fmt_int(delivered), "delta": _delta(delivered, delivered_prev)},
        {"key": "documents", "icon": "file-text", "tone": "c1", "label": _("Издадени документи"),
         "count": docs, "text": fmt_int(docs), "delta": _delta(docs, docs_prev),
         "href": url_for("documents", **{"from": _iso(start), "to": _iso(end - timedelta(days=1))})},
    ]
    money_days = None
    if money:
        # Една заявка за приходите и една за разходите — за периода, предходния
        # период и 12-те месеца на графиката.
        lo = min(p_start, _months(today)[0])
        money_days = (revenue_by_day(con, lo, end), costs_by_day(con, lo, end))
        rev, rev_prev = sum_range(money_days[0], start, end), sum_range(money_days[0], p_start, p_end)
        cost, cost_prev = sum_range(money_days[1], start, end), sum_range(money_days[1], p_start, p_end)
        period_kpis[0:0] = [
            {"key": "revenue", "icon": "euro", "tone": "c1", "label": _("Приходи за периода"),
             "count": _euros(rev) if rev is not None else None, "suffix": " €",
             "text": fmt_eur(rev), "delta": _delta(rev, rev_prev), "sub": _("сума на фактурите, EUR"),
             "href": url_for("invoices_list", **{"from": _iso(start), "to": _iso(end - timedelta(days=1))})},
            {"key": "costs", "icon": "wallet", "tone": "c2", "label": _("Разходи за периода"),
             "count": _euros(cost) if cost is not None else None, "suffix": " €",
             "text": fmt_eur(cost), "delta": _delta(cost, cost_prev, up_is_good=None),
             "sub": _("разходи по пратките, EUR"),
             "href": (url_for("reports", **{"from": start.strftime("%Y-%m"),
                                           "to": (end - timedelta(days=1)).strftime("%Y-%m")})
                      if b["period"] != "30d" else None)},
        ]
    for k in period_kpis:
        k.setdefault("sub", "")
        if k.get("delta") is None:
            k["no_delta"] = _("няма данни за %(range)s", range=prev_text)
    import shipment_status  # pylint: disable=import-outside-toplevel
    period_labels = {"month": _("Този месец"), "30d": _("Последните 30 дни"), "year": _("Тази година")}
    return {
        "period": b["period"],
        "periods": [{"key": p, "label": period_labels[p], "active": p == b["period"],
                     "url": url_for("dashboard", period=p)} for p in PERIODS],
        "range_text": _range_text(start, end), "prev_range_text": prev_text,
        "now_kpis": now_kpis, "period_kpis": period_kpis, "money": money,
        "charts": charts(con, today, money, money_days),
        "overdue": overdue[:OVERDUE_LIST_LIMIT], "overdue_more": max(0, len(overdue) - OVERDUE_LIST_LIMIT),
        "fleet": f, "waiting": shipment_status.waiting_counts(),
        "top_clients": top_clients(con, start, end),
        "any_shipments": bool(_rows(con, "SELECT 1 FROM shipment_status LIMIT 1")),
    }
