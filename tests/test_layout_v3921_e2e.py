# -*- coding: utf-8 -*-
"""Заявка (24.12.2026): „Всички документи“ не излиза извън картата си, а
заглавията на „Автопарк“ и „Поръчки“ не са залепени за филтъра.

Причината за второто беше счупен коментар в modern-modules.css (вмъкнато
„/* … */“ в средата му) — браузърът изхвърляше първото правило след него.
`python3 -m pytest -m e2e tests/test_layout_v3921_e2e.py`"""
import glob
import json
import os
import re

import pytest

pytest.importorskip("playwright.sync_api")

from test_e2e_smoke import _login, live_server, page  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LONG_AUTHOR = "Константина-Александрина Преображенска"


def test_no_comment_text_leaks_into_css_selectors():
    """Без браузър: извън коментарите в стиловете няма останал край на коментар
    и няма кирилица в селектор."""
    for path in sorted(glob.glob(os.path.join(ROOT, "static", "*.css"))):
        with open(path, encoding="utf-8") as fh:
            css = re.sub(r"/\*.*?\*/", "", fh.read(), flags=re.S)
        assert "*/" not in css, path
        assert css.count("{") == css.count("}"), path
        for selector in re.findall(r"([^{};]+)\{", css):
            assert not re.search("[а-яА-Я]", re.sub(r"\"[^\"]*\"|'[^']*'", "", selector)), (path, selector.strip()[:80])


def _seed(db_module, author):
    con = db_module.get_db()
    try:
        uid = con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
        con.execute("UPDATE users SET full_name = ? WHERE id = ?", (author, uid))
        for seq, doc_type in enumerate(("cmr", "packing", "pallet"), 1):
            con.execute("INSERT INTO documents (doc_type, number, year, seq, barcode, data, created_by, created_at)"
                        " VALUES (?, ?, 2026, ?, ?, ?, ?, '2026-12-24 08:50:00')",
                        (doc_type, "%04d/2026" % seq, seq, "TST-24122026-%04d" % seq,
                         json.dumps({"consignee_name": "Пример ООД", "receiver_name": "Пример ООД",
                                     "client_name": "Пример ООД"}, ensure_ascii=False), uid))
        con.execute("INSERT INTO shipment_status (document_id, status)"
                    " SELECT id, 'invoiced' FROM documents WHERE doc_type = 'cmr'")
        con.commit()
    finally:
        con.close()


_TABLE = """() => { const t = document.querySelector('#docs-results table.list'), w = t.parentElement;
  const c = t.closest('.card').getBoundingClientRect(), b = t.getBoundingClientRect();
  const th = t.querySelector('th').getBoundingClientRect(), td = t.querySelector('td').getBoundingClientRect();
  return {page: document.documentElement.scrollWidth - innerWidth, spill: b.right - c.right,
          wide: w.classList.contains('is-wide'), overflow: getComputedStyle(w).overflowX, headGap: td.top - th.bottom}; }"""


@pytest.mark.e2e
@pytest.mark.parametrize("width", [1280, 1366, 1600])
def test_documents_table_fits_its_card(page, live_server, db_module, width):
    _seed(db_module, "Мария Примерова")
    page.set_viewport_size({"width": width, "height": 800})
    _login(page, live_server)
    page.goto(live_server + "/docs")
    m = page.evaluate(_TABLE)
    assert m["page"] <= 0 and m["spill"] <= 0 and not m["wide"], m


@pytest.mark.e2e
def test_too_wide_table_scrolls_inside_the_card(page, live_server, db_module):
    _seed(db_module, LONG_AUTHOR.replace(" ", "-") * 3)
    page.set_viewport_size({"width": 1280, "height": 800})
    _login(page, live_server)
    page.goto(live_server + "/docs")
    page.wait_for_function("document.querySelector('#docs-results .is-wide')")
    m = page.evaluate(_TABLE)
    assert m["page"] <= 0 and m["overflow"] == "auto", m
    assert abs(m["headGap"]) <= 2, m                       # заглавието не покрива първия ред
    # след живо търсене резултатите са нови възли — пазачът мери пак
    page.fill("#f-q", "TST")
    page.wait_for_function("new URLSearchParams(location.search).get('q') === 'TST'")
    page.wait_for_function("document.querySelector('#docs-results .is-wide')")


@pytest.mark.e2e
@pytest.mark.parametrize("path", ["/fleet", "/orders"])
@pytest.mark.parametrize("width", [390, 1280])
def test_page_head_is_separated_from_the_filter(page, live_server, db_module, path, width):
    con = db_module.get_db()
    cid = con.execute("INSERT INTO carriers (name) VALUES ('Пример Транс')").lastrowid
    con.execute("INSERT INTO carrier_vehicles (carrier_id, kind, plate) VALUES (?, 'truck', 'СВ 0101 ХХ')", (cid,))
    con.commit()
    con.close()
    page.set_viewport_size({"width": width, "height": 800})
    _login(page, live_server)
    page.goto(live_server + path)
    m = page.evaluate("""() => { const h = document.querySelector('.mod-page-head');
      return {gap: h.nextElementSibling.getBoundingClientRect().top - h.getBoundingClientRect().bottom,
              display: getComputedStyle(h).display, page: document.documentElement.scrollWidth - innerWidth}; }""")
    assert m["gap"] >= 12 and m["display"] == "flex" and m["page"] <= 0, m
