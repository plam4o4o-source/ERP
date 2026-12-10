# -*- coding: utf-8 -*-
"""Фактури — отделен тип за Бразилия (invoice_br) и за Норвегия
(invoice_no), плюс зареждането на редове от вече издадена палетна карта.

Издаването/прегледът минават през СЪЩИТЕ generic функции като останалите
документи (appcore.DOCUMENT_FLOWS → routes_documents._document_new/
_document_preview) — тук са само тънките wrapper-и с точните endpoint
имена, и специфичното за фактурите: изтеглянето на редове от палетна
карта с автоматично попълване на теглото/описанието от справочника
материали.

Защо отделни типове, а не един с поле „държава“: самите бланки се
различават по заглавие И по колони на таблицата със стоките (Бразилия:
Net weight, без описание; Норвегия: Material Description + Pallet Number,
без тегло; Дубай: нито едното, нито другото — виж приложените образци).
Общ тип би означавал разклонения във всяка бланка, всеки износ и всяка
форма; отделните типове следват вече установения в програмата модел
„един тип = една бланка“.
"""
from flask import (abort, flash, jsonify, redirect, render_template, request,
                   session, url_for)
from flask_babel import gettext as _

import applog
import db
import invoice_clients_module
import invoice_import_cache
import materials
import xlsx_import
from appcore import (XlsxTooLargeError, admin_required, document_text_search, get_db,
                     login_required, paginate_documents, read_snapshot, safe_json_data)
from routes_documents import (PAGE_SIZE, client_filter_sql, document_new, document_preview,
                              swap_reversed_dates)
from routes_pallet_extra import (GROUP_HEADERS, PULL_MAX_CODES, document_lang,
                                  expand_pallet_codes, find_pallet_by_code,
                                  pallet_no_in_lang)

# Лимитите на импорта — собствено копие на модулно ниво (виж xlsx_import).
_HEADER_SCAN_ROWS = xlsx_import.HEADER_SCAN_ROWS
_MAX_IMPORT_DATA_ROWS = xlsx_import.MAX_IMPORT_DATA_ROWS
_cellstr = xlsx_import.cellstr


#: Одит (26.09.2026, находка №8): таван на ?page= — виж _page_arg.
_MAX_PAGE = 1000000


def _page_arg():
    """Одит (26.09.2026, находка №8): `?page=99999999999999999999` стигаше
    до OFFSET в SQLite и вдигаше OverflowError (302 с „неочаквана грешка“);
    отрицателна страница даваше отрицателен OFFSET. Страницата се държи в
    1…_MAX_PAGE — извън диапазона пагинацията и без това показва последната."""
    page = request.args.get("page", 1, type=int) or 1
    return max(1, min(page, _MAX_PAGE))


def register(app):
    app.add_url_rule("/invoice-br/new", "invoice_br_new", invoice_br_new,
                     methods=["GET", "POST"])
    app.add_url_rule("/invoice-br/preview", "invoice_br_preview", invoice_br_preview,
                     methods=["POST"])
    app.add_url_rule("/invoice-no/new", "invoice_no_new", invoice_no_new,
                     methods=["GET", "POST"])
    app.add_url_rule("/invoice-no/preview", "invoice_no_preview", invoice_no_preview,
                     methods=["POST"])
    app.add_url_rule("/invoice-dubai/new", "invoice_dubai_new", invoice_dubai_new,
                     methods=["GET", "POST"])
    app.add_url_rule("/invoice-dubai/preview", "invoice_dubai_preview", invoice_dubai_preview,
                     methods=["POST"])
    app.add_url_rule("/invoice/pull-pallet", "invoice_pull_pallet", invoice_pull_pallet,
                     methods=["POST"])
    app.add_url_rule("/invoice/import-items", "invoice_import_items",
                     invoice_import_items, methods=["POST"])
    # Заявка (16.11.2026): запомненият Excel файл във фактурите.
    app.add_url_rule("/invoice/import-cache/clear", "invoice_import_cache_clear",
                     invoice_import_cache_clear, methods=["POST"])
    app.add_template_global(invoice_import_cache.info_for_session, name="invoice_import_cache_info")
    app.add_url_rule("/invoices", "invoices_list", invoices_list)
    app.add_url_rule("/invoices/export.xlsx", "invoices_export_xlsx", invoices_export_xlsx)
    app.add_url_rule("/invoices/clients", "invoice_clients_list", invoice_clients_list)
    # Одит (05.09.2026, находка №12): сървърно автодовършване за формите —
    # огледално на /clients/lookup за общата адресна книга.
    app.add_url_rule("/invoices/clients/lookup", "invoice_clients_lookup",
                     invoice_clients_lookup)
    app.add_url_rule("/invoices/clients/new", "invoice_client_edit", invoice_client_edit,
                     methods=["GET", "POST"])
    app.add_url_rule("/invoices/clients/<int:entry_id>/edit", "invoice_client_edit",
                     invoice_client_edit, methods=["GET", "POST"])
    app.add_url_rule("/invoices/clients/<int:entry_id>/delete", "invoice_client_delete",
                     invoice_client_delete, methods=["POST"])
    # Заявка (06.11.2026, FIN): износ към счетоводството, е-фактура и имейл —
    # маршрутите са във finance_export.py (регистрират се оттук, без app.py).
    import finance_export
    finance_export.register(app)
    # Заявка (10.12.2026): готовност за задължителното е-фактуриране (ЗДДС, ДВ бр. 110/2026)
    # — страницата „Е-фактури 2028“, проверка и преглед на структурирани фактури.
    import einvoice_ready
    einvoice_ready.register(app)
    # Заявка (10.12.2026): фактура с ДДС към получател в България.
    import invoice_bg
    invoice_bg.register(app)


@login_required
def invoice_br_new():
    return document_new("invoice_br")


@login_required
def invoice_br_preview():
    return document_preview("invoice_br")


@login_required
def invoice_no_new():
    return document_new("invoice_no")


@login_required
def invoice_no_preview():
    return document_preview("invoice_no")


@login_required
def invoice_dubai_new():
    return document_new("invoice_dubai")


@login_required
def invoice_dubai_preview():
    return document_preview("invoice_dubai")


#: Тарифният код е един и същ за всички редове в приложените образци и
#: рядко се сменя — попълва се по подразбиране на всеки изтеглен ред, за
#: да не се преписва на ръка, но си остава редактируем във формата.
DEFAULT_HS_CODE = "85389099"


def _split_rows_by_po(rows, requested_po):
    """Групира готовите редове за фактура по номер на поръчка (P.O NO) —
    заявка: „във фактури един номер на поръчка да бъде на една фактура
    (пример: 4700201619 една фактура за всички материали с този номер
    поръчка, 4700223566 друга фактура)“.

    Палетната карта/Excel файлът често съдържат редове от НЯКОЛКО поръчки
    наведнъж, а една фактура трябва да покрива ЕДНА. Затова:

    - източник с 0 или 1 различни поръчки → редовете се зареждат направо,
      както досега (връща (None, rows));
    - няколко поръчки И операторът още не е избрал (requested_po is None)
      → връща ({"choose_po": True, "pos": [...]}, None) — формата показва
      избор на поръчка (виж renderInvoicePoChoice в app.js), НИЩО не се
      зарежда още;
    - избрана поръчка (requested_po, може и празен низ — групата „редове
      без поръчка №“) → връща само НЕЙНИТЕ редове + списък „remaining“ с
      останалите поръчки, които операторът трябва да издаде на ОТДЕЛНИ
      фактури (показва се в съобщението под бутона).

    Редовете с празен P.O NO са собствена група — не се разпределят
    мълчаливо към някоя поръчка, нито се губят."""
    order = []
    counts = {}
    for r in rows:
        po = (r.get("po_no") or "").strip()
        if po not in counts:
            counts[po] = 0
            order.append(po)
        counts[po] += 1

    if requested_po is None and len(order) <= 1:
        return None, rows
    if requested_po is None:
        return {"choose_po": True,
                "pos": [{"po_no": po, "count": counts[po]} for po in order]}, None
    wanted = requested_po.strip()
    filtered = [r for r in rows if (r.get("po_no") or "").strip() == wanted]
    remaining = [{"po_no": po, "count": counts[po]} for po in order if po != wanted]
    return {"loaded_po": wanted, "remaining": remaining}, filtered


@login_required
def invoice_pull_pallet():
    """Издърпва ВСИЧКИ редове на вече издадена палетна карта, преобразувани
    в редове за фактура — заявка: „фактурата да може да се зарежда, както
    се зареждат палетните карти в опаковъчния лист, но само със
    съответните данни, които са необходими за фактура“.

    За разлика от packing_pull_pallet (издърпва ЕДИН обобщен ред, защото
    опаковъчният лист описва колети, не отделни артикули), фактурата има
    нужда от всеки материал поотделно — колоните на палетната карта във
    формат „поръчки“ съвпадат почти едно към едно с тези на фактурата:

        Order No       → P.O NO
        Pos            → Pos
        Reference      → Material code
        Reference Desc → Material Description
        Open Qty       → Quantity

    Липсващото нето тегло (и описанието, ако картата няма попълнено) се
    допълва от справочника материали по кода — това е самото „автоматично
    извличане на килограмите“ от заявката. Кодове, които ги няма в
    справочника, просто остават с празно тегло за ръчно попълване; редът
    НЕ се пропуска. Единичната цена винаги остава празна — тя се въвежда
    ръчно (виж отговора на въпроса при заданието).
    """
    raw = (request.form.get("code") or "").strip()
    if not raw:
        return {"ok": False, "error": _("Въведете номер или баркод на палетна карта.")}
    # Одит (04.10.2026, Б6/Д2): „Pallet Number“ на реда — на езика на фактурата.
    lang = document_lang(request.form.get("lang"), "invoice_no")

    con = get_db()
    # Одит (04.10.2026, Б2/Б3): и диапазон/списък от карти („1-20“, „1,3,5“) —
    # редовете на всички намерени карти, после същото разделяне по поръчка.
    # Одит (13.10.2026, FORMS-UX): диапазон над тавана — ясна причина; всички
    # ненамерени карти — в ЕДНО съобщение и остават в полето (`missing`).
    from routes_pallet_extra import oversized_ranges, pull_not_found_summary, range_too_large_error
    big = oversized_ranges(raw)
    if big:
        return {"ok": False, "error": range_too_large_error(big)}
    codes, too_many = expand_pallet_codes(raw)
    codes = codes or [raw]
    rows, numbers, errors, seen, missing = [], [], [], set(), []
    shipment_clients = []
    for code in codes:
        found_row = find_pallet_by_code(con, code)
        if found_row is None:
            if len(codes) == 1:
                errors.append(_pull_not_found(con, code))
            missing.append(code)
            continue
        if found_row["id"] in seen:
            continue
        seen.add(found_row["id"])
        card_rows = _invoice_rows_from_pallet(con, found_row, lang)
        if not card_rows:
            errors.append(_("Палетна карта № %s няма редове за прехвърляне.") % found_row["number"])
            continue
        numbers.append(found_row["number"])
        rows.extend(card_rows)
        # Заявка (06.11.2026, BOOK): клиентът на пратката — за предупреждението
        # „фактурата е за друг клиент“ (address_book.check_mismatch, static/book.js).
        shipment_client = (found_row["client_name"] or "").strip()
        if shipment_client and shipment_client not in shipment_clients:
            shipment_clients.append(shipment_client)
    if missing and len(codes) > 1:
        errors.insert(0, pull_not_found_summary(con, missing))
    if too_many:
        errors.append(_("Най-много %d палетни карти наведнъж — останалите не са добавени.") % PULL_MAX_CODES)
    if not rows:
        return {"ok": False, "error": " ".join(errors) or _("Няма намерени палетни карти.")}
    if len(numbers) > 3:
        number = "%s … %s (%d)" % (numbers[0], numbers[-1], len(numbers))
    else:
        number = ", ".join(numbers)
    response = _invoice_pull_response(rows, number)
    if errors and response.get("ok"):
        response["errors"] = errors
    if missing:
        response["missing"] = missing
    if shipment_clients:
        response["shipment_clients"] = shipment_clients
    return response


def _pull_not_found(con, code):
    other = con.execute(
        "SELECT doc_type FROM documents WHERE barcode = ? OR number = ?"
        " ORDER BY id DESC LIMIT 1",
        (code, code),
    ).fetchone()
    if other is not None:
        # Одит (19.08.2026, находка №13): заглавието на типа е маркирано
        # с db.N_() и се превежда ТУК, на мястото на показване.
        title = _(db.DOC_TYPES.get(other["doc_type"], {}).get("title", other["doc_type"]))
        return _("Намереният документ не е палетна карта (%s).") % title
    return _("Няма документ с номер/баркод „%s“.") % code


def _invoice_rows_from_pallet(con, row, lang):
    """Редовете за фактура от една палетна карта (с флаг _hit за броенето
    на намерените в справочника — маха се в _invoice_pull_response)."""
    d = safe_json_data(row["data"])
    # Одит (01.09.2026, девети одит, находка №6): непокритата третина на
    # находка №3 (29.08). Тя добави филтъра при ВХОДА (appcore.parse_items) и
    # втора защита в ИЗНОСА (_export_fields_and_items) — изрично „за вече
    # записани документи с развален ред“. Този маршрут чете ТОЧНО такива вече
    # записани данни и вика it.get() без проверка: карта, издадена преди
    # поправката (или пипната ръчно в .db), дава AttributeError → 500 →
    # операторът вижда само „Грешка при заявката“ и картата остава
    # непрехвърляема във фактура завинаги, без втора врата като при износа.
    items = [it for it in (d.get("items") or []) if isinstance(it, dict)]
    if not items:
        return []

    orders_format = d.get("items_format") == "orders"
    # Кодът на материала е "reference" при формат „поръчки“ и "code" при
    # обикновения формат — и в двата случая това е ключът към справочника.
    codes = [(it.get("reference") if orders_format else it.get("code")) or "" for it in items]
    found = materials.lookup_many(con, codes)

    pallet_no = pallet_no_in_lang(d.get("pallet_no") or "", lang)
    rows = []
    for it, material_code in zip(items, codes):
        entry = found.get(material_code)
        if orders_format:
            description = it.get("reference_desc") or ""
            po_no, pos, qty = it.get("order_no") or "", it.get("pos") or "", it.get("qty") or ""
        else:
            description = it.get("description") or ""
            po_no, pos, qty = "", "", it.get("qty") or ""
        rows.append({
            "hs_code": DEFAULT_HS_CODE,
            "po_no": po_no,
            "pos": pos,
            # Кодът във фактурата е КАНОНИЧНИЯТ от справочника, когато е
            # намерен там — заявка: „референция 1TGB110025P1204-RAS да се
            # вмъкне като 1TGB110025P1204“. Справките за поръчки понякога
            # добавят суфикс след тире към ABB кода; lookup_many го маха
            # (виж materials.code_candidates) и тук записваме изчистения
            # код, за да съвпада с ценоразписа и занапред. Ненамерен код
            # остава както е в палетната карта (одит 04.10.2026, UX-4: само
            # с главни букви — както е и в справочника/при Excel импорта).
            "material_code": entry["code"] if entry else normalize_material_code(material_code),
            # Описанието от палетната карта има предимство пред това от
            # справочника (операторът може да го е уточнил за конкретната
            # пратка); справочникът е резервният източник.
            "description": description or (entry["description"] if entry else ""),
            "pallet_no": pallet_no,
            "qty": qty,
            "net_weight": entry["net_weight"] if entry else "",
            "unit_price": "",
            # служебен флаг за броенето на "matched" СЛЕД филтрирането по
            # поръчка — маха се преди отговора (pop по-долу).
            "_hit": entry is not None,
        })
    return rows


def normalize_material_code(code):
    """Одит (04.10.2026, UX-4): кодът на материал — без интервали в краищата
    и с ГЛАВНИ букви (справочникът и ABB/WEG кодовете са с главни; ръчно
    въведено „1vl100001“ иначе оставаше с малки на фактурата)."""
    return (code or "").strip().upper()


def _invoice_pull_response(rows, number):
    # Една поръчка = една фактура (виж _split_rows_by_po): при няколко
    # поръчки в картата операторът първо избира коя да зареди.
    requested_po = request.form["po_no"] if "po_no" in request.form else None
    extra, filtered = _split_rows_by_po(rows, requested_po)
    if filtered is None:
        return dict({"ok": True, "number": number}, **extra)

    matched = sum(1 for r in filtered if r.pop("_hit"))
    result = {
        "ok": True,
        "number": number,
        "count": len(filtered),
        "matched": matched,
        "rows": filtered,
    }
    if extra:
        result.update(extra)
    return result


# ---------------------------------------------------------------- импорт от Excel
# Заявка: „зареждането на материалите във фактурата могат да се зареждат и
# от Excel файл; давам ти пример, както е в палетната карта — по същия
# начин да се вмъкват и за фактури“.
#
# Ползва СЪЩИЯ файлов формат като импорта в палетната карта (справка за
# поръчки: Order No, Pos, Reference, Reference Desc, Open Qty), затова един
# и същ файл върши работа и на двете места. Разликата е, че палетната карта
# РАЗДЕЛЯ редовете по номер на палет в последната колона, а фактурата ги
# взима всичките наред — тя описва една пратка, не отделни палети.
#
# Допълнително чете и колона с единична цена, ако файлът има такава
# (изрично избрано от потребителя) — иначе цената остава празна за ръчно
# въвеждане.

_PRICE_HEADERS = ("unit price", "price", "unit price (euro)", "unit price(euro)",
                  "единична цена", "цена")


def _parse_invoice_items_xlsx(ws):
    """Чете справка за поръчки и връща (rows, warnings): `rows` е списък
    от редове за фактура, или None ако колоните не се разпознават;
    `warnings` е списък от низове за flash (орязване/заглавен ред не на
    позиция 0 — виж находка №18).

    Колоните се търсят по ЗАГЛАВИЕ (не по позиция) — както в палетната
    карта. Ред без нито един попълнен от интересните ни полета се
    пропуска (файловете редовно имат празни редове най-отдолу)."""
    warnings = []
    rows, exhausted = xlsx_import.read_limited_rows(ws, _HEADER_SCAN_ROWS, _MAX_IMPORT_DATA_ROWS)
    if not rows:
        return None, warnings

    header_idx, raw_header = xlsx_import.locate_header(
        rows, (xlsx_import.ORDER_HEADERS, xlsx_import.QTY_HEADERS), _HEADER_SCAN_ROWS)
    header = [h.lower() for h in raw_header]
    if header_idx > 0:
        warnings.append(xlsx_import.header_found_warning(header_idx + 1))

    data_rows = rows[header_idx + 1:]
    # Одит (26.09.2026, находка №4): редовете над тавана трябва да имат ДАННИ.
    if (any(xlsx_import.row_has_data(r) for r in data_rows[_MAX_IMPORT_DATA_ROWS:])
            or not exhausted):
        warnings.append(_("Файлът съдържа повече от %d реда данни — заредени са само "
                          "първите %d, останалите са пропуснати. Разделете файла на "
                          "части до %d реда и ги качете една след друга — всяко "
                          "следващо качване се добавя към вече заредените.")
                        % (_MAX_IMPORT_DATA_ROWS, _MAX_IMPORT_DATA_ROWS,
                           _MAX_IMPORT_DATA_ROWS))
        data_rows = data_rows[:_MAX_IMPORT_DATA_ROWS]

    def find_col(*names):
        return xlsx_import.find_col(header, *names)

    col_order = find_col(*xlsx_import.ORDER_HEADERS)
    col_pos = find_col(*xlsx_import.POS_HEADERS)
    col_ref = find_col(*xlsx_import.REFERENCE_HEADERS)
    col_desc = find_col("reference desc", "reference description", "ref desc",
                        "description", "material description")
    col_qty = find_col(*xlsx_import.QTY_HEADERS)
    col_price = find_col(*_PRICE_HEADERS)
    if col_order is None or col_qty is None:
        return None, warnings
    # Одит (04.10.2026, UX-3): номерът на палета (колоната, по която
    # импортът в палетната карта разделя картите) отива в „Pallet Number“ —
    # досега оставаше празен във фактурата за Норвегия. Същото разпознаване
    # като в routes_pallet_extra._parse_order_export: заглавие „Pallet“/
    # „Палет №“… или безименна колона с данни, отдясно наляво.
    col_pallet = None
    for i, h in enumerate(header):
        if " ".join(h.split()) in GROUP_HEADERS:
            col_pallet = i
            break
    if col_pallet is None:
        width = max([len(raw_header)] + [len(r) for r in data_rows if r])
        for i in range(width - 1, -1, -1):
            if (i >= len(raw_header) or raw_header[i] == "") and any(
                    i < len(r) and _cellstr(r[i]) for r in data_rows if r):
                col_pallet = i
                break
    if col_ref is None:
        warnings.append(xlsx_import.missing_code_column_warning(raw_header))

    def cell(row, idx):
        return _cellstr(row[idx]) if idx is not None and idx < len(row) else ""

    out = []
    for row in data_rows:
        values = {
            "po_no": cell(row, col_order),
            "pos": cell(row, col_pos),
            "material_code": cell(row, col_ref),
            "description": cell(row, col_desc),
            "qty": cell(row, col_qty),
            "unit_price": cell(row, col_price),
        }
        if not any(values.values()):
            continue
        values["pallet_no"] = cell(row, col_pallet)
        out.append(values)
    return (out or None), warnings


@login_required
def invoice_import_items():
    """Зарежда редове във фактурата от качен Excel файл и ги връща като
    JSON (формата ги добавя в таблицата, без да губи вече въведеното).

    Нето теглото се допълва от справочника материали по кода — точно
    както при зареждането от палетна карта."""
    file = request.files.get("excel_file")
    con = get_db()
    user_id = session.get("user_id")
    # Заявка (16.11.2026): без нов файл — от запомнения (invoice_import_cache).
    if (not file or not file.filename) and request.form.get("use_cache"):
        cached = invoice_import_cache.load(con, user_id)
        if not cached:
            return {"ok": False, "error": _("Няма запомнен Excel файл — изберете файл (.xlsx).")}
        return _import_items_response(con, cached["rows"], list(cached["warnings"]),
                                      cached["filename"], cached)
    if not file or not file.filename:
        return {"ok": False, "error": _("Изберете Excel файл (.xlsx).")}
    file_bytes = file.read()
    # Одит (31.08.2026, находка №7): таванът на разархивирания размер се
    # проверява в xlsx_import.open_workbook преди всяко четене на архива.
    try:
        wb = xlsx_import.open_workbook(file_bytes)
    except XlsxTooLargeError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception:
        applog.log_exception("routes_invoices: неуспешно четене на качен .xlsx файл")
        return {"ok": False,
                "error": _("Файлът не може да бъде прочетен. Уверете се, че е валиден .xlsx файл.")}

    warnings = []
    if xlsx_import.has_merged_cells(file_bytes):
        warnings.append(xlsx_import.merged_cells_warning())

    # Одит (19.08.2026, находка №29): всички листове, не само първият.
    parsed, parse_warnings, _sheet = xlsx_import.parse_sheets(wb, _parse_invoice_items_xlsx)
    warnings.extend(parse_warnings)
    if not parsed:
        return {"ok": False,
                "error": xlsx_import.orders_not_recognized_error(file_bytes, _HEADER_SCAN_ROWS)}

    # Одит (19.08.2026, находка №39): колоната с количествата е изцяло
    # празна, а файлът съдържа формули без запазени стойности — иначе
    # отговорът изглежда напълно успешен („заредени N реда“) с нула
    # използваеми количества.
    if not any((r.get("qty") or "").strip() for r in parsed) and xlsx_import.has_formulas(file_bytes):
        warnings.append(xlsx_import.formula_hint())

    # Заявка (16.11.2026): файлът се запомня за потребителя — следващата
    # фактура само избира поръчка (без ново качване).
    cached = None
    if user_id:
        invoice_import_cache.save(con, user_id, file.filename, parsed, warnings)
        con.commit()
        cached = {"filename": file.filename, "rows": parsed, "warnings": warnings,
                  "uploaded_at": invoice_import_cache.now_text()}
    return _import_items_response(con, parsed, warnings, file.filename, cached)


def _import_items_response(con, parsed, warnings, filename, cached):
    """Общата част на invoice_import_items — справочникът, разделянето по
    поръчки и отговорът (с данните за панела „Запомнен файл“)."""
    found = materials.lookup_many(con, [r["material_code"] for r in parsed])
    rows = []
    for r in parsed:
        entry = found.get(r["material_code"])
        rows.append({
            "hs_code": DEFAULT_HS_CODE,
            "po_no": r["po_no"],
            "pos": r["pos"],
            # Каноничният код от справочника, когато е намерен — суфикси
            # като „-RAS“ се махат (виж коментара в invoice_pull_pallet и
            # materials.code_candidates); ненамерен код остава от файла.
            # Одит (04.10.2026, UX-4): ненамереният код — с главни букви.
            "material_code": entry["code"] if entry else normalize_material_code(r["material_code"]),
            # Описанието от файла има предимство; справочникът е резервен.
            "description": r["description"] or (entry["description"] if entry else ""),
            "pallet_no": r.get("pallet_no", ""),
            "qty": r["qty"],
            "net_weight": entry["net_weight"] if entry else "",
            "unit_price": r["unit_price"],
            "_hit": entry is not None,
        })

    # Една поръчка = една фактура — същият механизъм като при зареждането
    # от палетна карта (виж _split_rows_by_po): при няколко поръчки във
    # файла операторът първо избира коя да зареди, останалите отиват на
    # отделни фактури.
    requested_po = request.form["po_no"] if "po_no" in request.form else None
    extra, filtered = _split_rows_by_po(rows, requested_po)
    cache_info = invoice_import_cache.info(con, None, cached) if cached else None
    if filtered is None:
        return dict({"ok": True, "filename": filename, "cache": cache_info}, **extra)

    matched = sum(1 for r in filtered if r.pop("_hit"))
    result = {"ok": True, "count": len(filtered), "matched": matched,
              "filename": filename, "rows": filtered, "cache": cache_info}
    if warnings:
        result["warnings"] = warnings
    if extra:
        result.update(extra)
    return result


@login_required
def invoice_import_cache_clear():
    """„Забрави файла“ — изтрива запомнения Excel файл на потребителя."""
    con = get_db()
    invoice_import_cache.clear(con, session.get("user_id"))
    con.commit()
    return {"ok": True}


# ---------------------------------------------------------------- издадени фактури

def _invoices_list_filter():
    """Филтърът на „Издадени фактури“ (тип, търсене, период, страница) —
    общ за списъка и Excel износа му."""
    doc_type = request.args.get("type", "")
    # Одит (03.09.2026, находка №9): непознат тип се НУЛИРА веднага, не само
    # за SQL филтъра. Шаблонът прави `doc_types[sel_type].title` — суровата
    # стойност от адреса стигаше дотам и вдигаше UndefinedError, тоест
    # анонимно съставим линк (/docs?type=') гарантирано сваляше 500-ка и
    # задействаше пренасочването по Referer (виж и поправката в appcore).
    # Одит (05.09.2026, находка №4): пазачът беше срещу ГРЕШНИЯ речник.
    # Копиран е дословно от routes_documents.documents, но ТОЗИ шаблон
    # получава СТЕСНЕН речник `invoice_types` (само фактурните типове, виж
    # по-долу). Шестте нефактурни типа минаваха проверката и гърмяха в
    # шаблона. Проверено с изпълнение: /invoices?type=cmr → UndefinedError
    # („'dict object' has no attribute 'cmr'“) → 302 с „Възникна неочаквана
    # грешка“; тоест точно съставимият отвън линк, който находка №9 трябваше
    # да затвори, оставаше отворен — при това с по-невинен на вид адрес от
    # този в теста ѝ.
    if doc_type not in db.INVOICE_DOC_TYPES:
        doc_type = ""
    query = request.args.get("q", "").strip()
    page = _page_arg()
    # Одит (12.08.2026, находка №20): филтър по диапазон от дати — липсваше
    # тук, макар списъкът с всички документи (routes_documents.documents)
    # да го има, при иначе визуално еднакви интерфейси за търсене (двата
    # копирани един от друг). Същата логика (по d.created_at, включва целия
    # ден на date_to) — вижте documents() за пълния разказ.
    date_from = request.args.get("from", "").strip()
    date_to = request.args.get("to", "").strip()
    # Одит (21.10.2026, APPFIX-11/5): обърнат период се разменя; филтър „Клиент“
    # по ключа на Справки — виж routes_documents.client_filter_sql.
    date_from, date_to = swap_reversed_dates(date_from, date_to)
    client = " ".join(request.args.get("client", "").split())

    where = ("WHERE d.doc_type IN (%s)"
            % ",".join("?" for _ in db.INVOICE_DOC_TYPES))  # nosec B608 -- само „?“ плейсхолдъри по брой
    params = list(db.INVOICE_DOC_TYPES)
    if doc_type in db.INVOICE_DOC_TYPES:
        where += " AND d.doc_type = ?"
        params.append(doc_type)
    if query:
        # В7: ci_contains (db._ci_contains) — вижте routes_documents.py.
        # Одит (26.09.2026, находка №11): стойностите, не суровият JSON —
        # виж appcore.json_value_search.
        # Одит (13.10.2026, PERF-1): през триграмния индекс — appcore.document_text_search.
        search_sql, search_params = document_text_search(query, ("d.number",))
        where += " AND " + search_sql
        params += search_params
    # Одит (16.08.2026, находка №22): sargable сравнение directno върху
    # текста на created_at (вижте пълния разказ в routes_documents.
    # documents()), вместо `date(d.created_at) >= date(?)` — обвиването на
    # КОЛОНАТА в date() пречи на idx_documents_created_at.
    if date_from:
        where += " AND d.created_at >= ?"
        params.append(date_from)
    if date_to:
        where += " AND d.created_at < date(?, '+1 day')"
        params.append(date_to)
    if client:
        where, params = client_filter_sql(where, params, client)
    return {"doc_type": doc_type, "query": query, "page": page, "date_from": date_from,
            "date_to": date_to, "client": client, "where": where, "params": params}


@login_required
@read_snapshot  # Одит (13.10.2026, PERF-5): една четяща транзакция
def invoices_list():
    """Списък САМО с издадените фактури — заявка: „в раздела Фактури да има
    издадени документи и само там да се появяват издадените фактури“.
    Общият списък „Всички документи“ ги изключва (виж
    routes_documents.documents и db.INVOICE_DOC_TYPES)."""
    # Одит (13.10.2026, FORMS-UX): филтърът е в _invoices_list_filter — общ
    # със invoices_export_xlsx (износът = точно показаният списък).
    f = _invoices_list_filter()
    doc_type, query, page = f["doc_type"], f["query"], f["page"]
    date_from, date_to = f["date_from"], f["date_to"]
    where, params = f["where"], f["params"]

    con = get_db()
    # В15/находка №20: истинска пагинация чрез общия appcore.paginate_documents
    # helper (вижте документацията там — преди тази поправка кодът тук беше
    # копие на почти идентичния блок в routes_documents.documents()).
    docs, page, total_pages, total_count = paginate_documents(
        con, where, params, page, page_size=PAGE_SIZE)
    return render_template(
        "invoices.html", docs=docs, metas=[safe_json_data(d["data"]) for d in docs],
        invoice_types={k: v for k, v in db.DOC_TYPES.items() if k in db.INVOICE_DOC_TYPES},
        sel_type=doc_type, q=query, date_from=date_from, date_to=date_to, client=f["client"],
        page=page, total_pages=total_pages, total_count=total_count)


@login_required
def invoices_export_xlsx():
    """Одит (13.10.2026, FORMS-UX): Excel износ на „Издадени фактури“ —
    ТОЧНО показаният списък (тип/търсене/период от _invoices_list_filter,
    всички страници, до тавана на документите), по един ред на фактура и ред
    „Общо“. Сумите — в евро, като числа. БЕЗ колона за тегло: фактурата за
    Бразилия е без „Total weight“, а другите две нямат тегло изобщо.
    Стилът е общ с износа на документите (routes_documents._list_*)."""
    import io
    from datetime import date

    from flask import send_file
    from openpyxl import Workbook

    import appcore
    from routes_documents import (_DATE_NUMBER_FORMAT, _LIST_EXPORT_MAX_ROWS,
                                  _list_number_format, _list_row_styler,
                                  _list_sheet_finish, _list_sheet_header, _list_total_row,
                                  _xlsx_append, _xlsx_date, _xlsx_number, _xlsx_styles)

    f = _invoices_list_filter()
    con = get_db()
    rows = con.execute(
        "SELECT d.id, d.doc_type, d.number, d.created_at, d.data, u.full_name AS author"
        " FROM documents d LEFT JOIN users u ON u.id = d.created_by %s"
        " ORDER BY d.id DESC LIMIT ?" % f["where"],  # nosec B608 -- where е с „?“ плейсхолдъри (_invoices_list_filter)
        list(f["params"]) + [_LIST_EXPORT_MAX_ROWS + 1]).fetchall()
    truncated = len(rows) > _LIST_EXPORT_MAX_ROWS
    rows = rows[:_LIST_EXPORT_MAX_ROWS]
    st = _xlsx_styles()
    headers = [_("Дата"), _("Вид"), _("Фактура №"), _("Получател"), _("Условие"),
               _("Поръчка №"), _("Количество"), _("Сума, EUR"), _("Издал")]
    qty_col, money_col = 7, 8
    money_cols = (money_col,)
    wb = Workbook()
    ws = wb.active
    ws.title = _("Фактури")[:31]
    last = _list_sheet_header(ws, headers, st)
    style_row = _list_row_styler(ws, st, len(headers))
    totals = {qty_col: 0.0, money_col: 0.0}
    for r in rows:
        data = safe_json_data(r["data"])
        items = [it for it in (data.get("items") or []) if isinstance(it, dict)]
        doc_day = _xlsx_date(data.get("doc_date")) or _xlsx_date(r["created_at"])
        orders = []
        for it in items:
            order = str(it.get("po_no") or "").strip()
            if order and order not in orders:
                orders.append(order)
        sums = appcore.invoice_totals(items)
        values = [doc_day or "", _(db.DOC_TYPES.get(r["doc_type"], {}).get("title", r["doc_type"])),
                  r["number"], data.get("consignee_name") or "", data.get("terms_delivery") or "",
                  ", ".join(orders)]
        formats = {}
        for col, raw in ((qty_col, sums["qty"]), (money_col, sums["price"])):
            num = _xlsx_number(raw)
            values.append("" if num is None else num)
            if num is not None:
                totals[col] += num
                formats[col] = _list_number_format(col, raw, num, money_cols)
        values.append(r["author"] or "")
        last = _xlsx_append(ws, values)
        style_row(last)
        if doc_day:
            ws.cell(row=last, column=1).number_format = _DATE_NUMBER_FORMAT
        for col, fmt in formats.items():
            ws.cell(row=last, column=col).number_format = fmt
    total_sums = {c: round(v, 6) for c, v in totals.items()}
    _list_total_row(ws, st, len(headers),
                    [_("Общо"), "", len(rows), "", "", "", total_sums[qty_col],
                     total_sums[money_col], ""], total_sums, money_cols)
    if truncated:
        _xlsx_append(ws, [_("Показани са първите %(count)d документа — стеснете филтъра, "
                            "за да изнесете останалите.") % {"count": _LIST_EXPORT_MAX_ROWS}])
    _list_sheet_finish(ws, len(headers), [12, 24, 16, 34, 12, 22, 12, 16, 20], last)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    applog.log_audit("износ на списъка с фактури в Excel", "%d фактури" % len(rows))
    return send_file(buf, as_attachment=True,
                     download_name="invoices_%s.xlsx" % date.today().strftime("%Y-%m-%d"),
                     mimetype="application/vnd.openxmlformats-officedocument"
                              ".spreadsheetml.sheet")


# ---------------------------------------------------------------- адресна книга за фактури

@login_required
def invoice_clients_lookup():
    """Одит (05.09.2026, находка №12): търси в адресната книга за фактури.

    ЗАЩО съществува: формите за фактура вграждаха ЦЯЛАТА книга в HTML-а —
    веднъж като <option>-и и втори път като JSON за автопопълването.
    Измерено: 500 записа = 357 KB HTML, 2 000 записа = 1 103 KB на всяко
    отваряне. Общата адресна книга получи същото лечение на 19.08 (находка
    №25); тази остана непокрита.

    Отговорът носи ПЪЛНИТЕ полета на записа, за да работи попълването на
    двата адресни блока еднакво, независимо дали записът е дошъл от
    вградения списък или от търсенето."""
    con = get_db()
    query = request.args.get("q", "").strip()
    rows = invoice_clients_module.search(con, query)
    truncated = len(rows) > invoice_clients_module.LOOKUP_LIMIT
    rows = rows[:invoice_clients_module.LOOKUP_LIMIT]
    return jsonify({"clients": [dict(r) for r in rows], "truncated": truncated})


@login_required
def invoice_clients_list():
    """Одит (19.08.2026, находка №25, средна): огледално на
    routes_clients.clients_list — списъкът рендираше ВСИЧКИ записи наведнъж
    и нямаше никакво сървърно търсене. Тук записите са едри (два пълни
    адресни блока на ред), затова липсата на пагинация тежи още повече."""
    query = request.args.get("q", "").strip()
    page = _page_arg()
    entries, page, total_pages, total_count = invoice_clients_module.paginate(
        get_db(), query, page)
    return render_template("invoice_clients.html", entries=entries, q=query,
                           page=page, total_pages=total_pages, total_count=total_count)


@login_required
def invoice_client_edit(entry_id=None):
    con = get_db()
    # Одит (01.09.2026, девети одит, находка №5): `is not None`, не truthiness.
    # `/invoices/clients/0/edit` маршрутизира с entry_id=0 (IntegerConverter е
    # \d+ без min) — при `if entry_id` нулата пада в клона „нов запис“, GET
    # даваше 200 с празна форма вместо 404, а POST → invoice_clients_module.
    # save(..., 0) → INSERT (там също `if entry_id`), тихо създаваше НОВ запис.
    # Огледалните client_edit (routes_clients) и invoice_client_delete вече
    # ползват `is not None`/дават 404 за id=0 — това беше непокритата половина.
    entry = invoice_clients_module.get(con, entry_id) if entry_id is not None else None
    if entry_id is not None and entry is None:
        abort(404)
    # Одит (01.09.2026, девети одит, находка №3): шаблонът вече чете
    # стойностите от `values`/`entry_values`, за да НЕ губи въведеното при
    # отказ от валидацията. Досега рендираше само от `entry`: при празно име
    # всичките осем полета (двата многоредови адреса, двата телефона, двете
    # имена, бележката) се връщаха празни при СЪЗДАВАНЕ, а при РЕДАКЦИЯ — със
    # старите стойности от базата, тоест редакциите на оператора тихо
    # изчезваха и изглеждаха „неприети“, без нищо да го каже.
    entry_values = dict(entry) if entry is not None else {}
    if request.method == "POST":
        if not (request.form.get("name") or "").strip():
            flash(_("Въведете име на записа."), "error")
            return render_template(
                "invoice_client_form.html", entry=entry,
                entry_values=entry_values,
                values={k: (request.form.get(k) or "")
                        for k in invoice_clients_module._FIELDS})
        # Одит (04.10.2026, R2): конфликт при едновременна редакция — въведеното
        # остава във формата, нищо не се презаписва тихо.
        try:
            saved_id = invoice_clients_module.save(con, request.form, entry_id)
        except invoice_clients_module.EditConflict as exc:
            flash(invoice_clients_module.conflict_message(exc), "error")
            if exc.current is None:
                return redirect(url_for("invoice_clients_list"))
            return render_template("invoice_client_form.html", entry=entry,
                                   entry_values=exc.current, orig_values=exc.current,
                                   values=exc.values)
        flash(_("Записът в адресната книга за фактури е запазен."), "success")
        # Одит (13.10.2026, Г3): ?hl= — списъкът откроява записания ред.
        return redirect(url_for("invoice_clients_list", hl=saved_id))
    # Одит (13.10.2026, FORMS-UX): формата, изпратена с изтекла сесия, се
    # връща попълнена след входа (appcore.rescue_post) — с ПОДАДЕНИТЕ
    # оригинали, за да работи проверката за чужда промяна.
    from appcore import take_form_rescue
    rescued = take_form_rescue("invoice_client_edit")
    if rescued is not None:
        fields = invoice_clients_module._FIELDS
        return render_template(
            "invoice_client_form.html", entry=entry, entry_values=entry_values,
            values={k: rescued.get(k, "") for k in fields},
            orig_values=({k: rescued.get("orig_" + k, "") for k in fields}
                         if entry is not None and any("orig_" + k in rescued for k in fields)
                         else None))
    return render_template("invoice_client_form.html", entry=entry,
                           entry_values=entry_values)


@admin_required
def invoice_client_delete(entry_id):
    # Одит (16.08.2026, находка №33): огледално на routes_clients.
    # client_delete/routes_documents.delete_document — DELETE ... WHERE
    # id=? за вече несъществуващ запис е no-op без грешка; преди тази
    # поправка операторът виждаше подвеждащото "Записът е изтрит" дори
    # когато нищо реално не е било изтрито.
    con = get_db()
    row = con.execute("SELECT id FROM invoice_clients WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        abort(404)
    invoice_clients_module.delete(con, entry_id)
    flash(_("Записът е изтрит от адресната книга за фактури."), "success")
    return redirect(url_for("invoice_clients_list"))
