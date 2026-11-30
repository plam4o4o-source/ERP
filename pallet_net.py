# -*- coding: utf-8 -*-
"""Заявка (30.11.2026): „добави като нова функция изчисляването на нетно на
материали на палет“.

Нетото на материалите на палета = Σ (брой × нето тегло за брой от
справочника „Материали“) по редовете на палетната карта — с разбивка по
редове, за да се вижда кой материал колко тежи и кой липсва в справочника.

- Във формата на палетната карта (бутон „Нето от материалите“ до „Нето, кг“)
  — разбивката за текущите редове и бутон, който попълва „Нето, кг“.
- В изгледа на издадена карта — същото изчисление по записаните редове,
  сравнено със записаното нето и с брутото.

Пълно е само изчисление, при което ВСЕКИ ред с материал има разчетен брой и
материал с нето тегло в справочника — частичен сбор не се попълва (би бил
грешно число), а липсващите редове се показват. Нищо не се записва само."""
import decimal
import json

from flask import render_template, request

import materials
from appcore import _fmt_amount_exact, _parse_decimal_exact, get_db, login_required

#: Таван на редовете, които се изчисляват наведнъж (палетна карта има десетки).
MAX_ROWS = 500

STATUS_OK = "ok"
STATUS_NO_CODE = "no_code"        # ред с брой, но без код на материал
STATUS_NOT_FOUND = "not_found"    # кодът го няма в справочника
STATUS_NO_WEIGHT = "no_weight"    # материалът е в справочника, но без нето тегло
STATUS_BAD_QTY = "bad_qty"        # броят не се разчита / е отрицателен / липсва


def _row_fields(item, orders_format):
    if orders_format:
        return (str(item.get("reference") or "").strip(),
                str(item.get("reference_desc") or "").strip(),
                str(item.get("qty") or "").strip())
    return (str(item.get("code") or "").strip(),
            str(item.get("description") or "").strip(),
            str(item.get("qty") or "").strip())


def compute(con, items, items_format="orders", gross=None):
    """Разбивката и сборът. Връща речник:
    rows: [{"no", "code", "description", "qty", "net_pc", "net_row", "status"}],
    total (текст, кг), complete (bool), problems (брой редове с проблем),
    gross (текст или ""), packaging (бруто − нето или ""), over_gross (bool)."""
    orders_format = items_format != "manual"
    rows = []
    for item in (items or [])[:MAX_ROWS]:
        if not isinstance(item, dict):
            continue
        code, desc, qty = _row_fields(item, orders_format)
        if not (code or desc or qty):
            continue  # празен ред на таблицата
        rows.append({"code": code, "description": desc, "qty": qty})
    found = materials.lookup_many(con, [r["code"] for r in rows if r["code"]])
    total = decimal.Decimal("0")
    problems = 0
    for no, r in enumerate(rows, 1):
        r["no"] = no
        entry = found.get(r["code"]) if r["code"] else None
        if entry is not None and not r["description"]:
            r["description"] = entry["description"] or ""
        qty = _parse_decimal_exact(r["qty"])
        net_pc = _parse_decimal_exact(entry["net_weight"]) if entry is not None else None
        r["net_pc"] = _fmt_amount_exact(net_pc, decimals=3) if net_pc is not None else ""
        r["net_row"] = ""
        if not r["code"]:
            r["status"] = STATUS_NO_CODE
        elif entry is None:
            r["status"] = STATUS_NOT_FOUND
        elif net_pc is None or net_pc < 0:
            r["status"] = STATUS_NO_WEIGHT
        elif qty is None or qty < 0:
            r["status"] = STATUS_BAD_QTY
        else:
            r["status"] = STATUS_OK
            row_net = qty * net_pc
            r["net_row"] = _fmt_amount_exact(row_net, decimals=3)
            total += row_net
        if r["status"] != STATUS_OK:
            problems += 1
    gross_num = _parse_decimal_exact(gross)
    if gross_num is not None and gross_num <= 0:
        gross_num = None
    complete = bool(rows) and not problems
    packaging = ""
    over_gross = False
    if complete and gross_num is not None:
        if total > gross_num:
            over_gross = True
        else:
            packaging = _fmt_amount_exact(gross_num - total, decimals=3)
    return {"rows": rows, "total": _fmt_amount_exact(total, decimals=3) if rows else "",
            "complete": complete, "problems": problems,
            "gross": _fmt_amount_exact(gross_num, decimals=3) if gross_num is not None else "",
            "packaging": packaging, "over_gross": over_gross}


def for_document(d):
    """Шаблонна функция за изгледа на издадена палетна карта (данните `d`)."""
    items = [it for it in (d.get("items") or []) if isinstance(it, dict)]
    if not items:
        return None
    result = compute(get_db(), items, d.get("items_format") or "orders", d.get("gross"))
    if not result["rows"]:
        return None
    recorded = _parse_decimal_exact(d.get("net"))
    result["recorded"] = _fmt_amount_exact(recorded, decimals=3) if recorded is not None else ""
    total = _parse_decimal_exact(result["total"])
    result["matches_recorded"] = (recorded is not None and total is not None
                                  and abs(recorded - total) < decimal.Decimal("0.001"))
    return result


@login_required
def pallet_net_from_materials():
    """POST от формата на палетната карта: items (JSON), items_format, gross →
    {"ok", "html", "complete", "total"} — разбивката като HTML фрагмент."""
    try:
        items = json.loads(request.form.get("items") or "[]")
    except ValueError:
        items = []
    if not isinstance(items, list):
        items = []
    result = compute(get_db(), items, request.form.get("items_format") or "orders",
                     request.form.get("gross"))
    html = render_template("_pallet_net.html", net=result, in_form=True)
    return {"ok": True, "html": html, "complete": result["complete"],
            "total": result["total"] if result["complete"] else ""}


def register(app):
    app.add_url_rule("/pallet/net-from-materials", "pallet_net_from_materials",
                     pallet_net_from_materials, methods=["POST"])
    app.add_template_global(for_document, name="pallet_net_breakdown")
