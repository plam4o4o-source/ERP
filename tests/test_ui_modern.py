# -*- coding: utf-8 -*-
"""Заявка (10.12.2026): „PH LOGISTICS – COMPLETE MODERN UI/UX REDESIGN“ — новите
теми, горната лента, свиваемото меню, смяната на тема и запазването на
класическия дизайн (static/modern.css, ui_modern.py, templates/_topbar.html)."""
import os
import re

import pytest

from conftest import ROOT, post_with_csrf

MODERN = ("modern-hybrid", "modern-light", "modern-dark")


def _set_theme(client, theme):
    return post_with_csrf(client, "/ui/theme", {"theme": theme}, csrf_source_url="/my-settings")


def test_new_user_gets_hybrid_modern_layout(admin_client, db_module):
    assert db_module.DEFAULT_THEME == "modern-hybrid"
    page = admin_client.get("/").get_data(as_text=True)
    assert 'data-theme="modern-hybrid" data-ui="modern"' in page
    assert 'class="topbar' in page and 'id="sidebar-collapse-btn"' in page
    assert "modern.css" in page and "ui-boot.js" in page and "modern.js" in page


@pytest.mark.parametrize("theme", ["light", "dark", "blue", "green", "contrast", "sepia"])
def test_classic_themes_keep_the_old_layout(admin_client, theme):
    assert _set_theme(admin_client, theme).get_json() == {"ok": True, "theme": theme, "ui": "classic"}
    page = admin_client.get("/").get_data(as_text=True)
    assert 'data-theme="%s" data-ui="classic"' % theme in page
    assert 'class="topbar' not in page and "sidebar-collapse-btn" not in page
    assert 'id="gs-form"' in page  # търсенето остава в страничното меню


@pytest.mark.parametrize("theme", MODERN)
def test_modern_theme_is_saved_for_the_user(admin_client, db_module, theme):
    assert _set_theme(admin_client, theme).get_json()["ui"] == "modern"
    con = db_module.get_db()
    uid = con.execute("SELECT id FROM users WHERE username = 'test_admin'").fetchone()["id"]
    assert db_module.get_user_theme(con, uid) == theme
    assert 'data-theme="%s"' % theme in admin_client.get("/docs").get_data(as_text=True)


def test_unknown_theme_is_rejected(admin_client):
    resp = _set_theme(admin_client, "neon-pink")
    assert resp.status_code == 400 and resp.get_json()["ok"] is False


def test_theme_endpoint_requires_login_and_csrf(client, admin_client):
    assert client.post("/ui/theme", data={"theme": "modern-dark"}).status_code in (302, 400)
    assert admin_client.post("/ui/theme", data={"theme": "modern-dark"}).status_code == 400


def test_theme_survives_a_new_login(flask_app, admin_client):
    """Изборът е в user_settings — нов вход (рестарт на програмата) го зарежда."""
    from conftest import get_csrf_token
    _set_theme(admin_client, "modern-dark")
    fresh = flask_app.test_client()
    token = get_csrf_token(fresh, "/login")
    fresh.post("/login", data={"username": "test_admin", "password": "test-password-123", "csrf_token": token})
    assert 'data-theme="modern-dark"' in fresh.get("/").get_data(as_text=True)


def test_settings_show_three_modern_previews_and_classic(admin_client):
    page = admin_client.get("/my-settings").get_data(as_text=True)
    assert page.count("theme-card-modern") == 3 and page.count('class="tp"') == 3
    for key in MODERN + ("light", "dark", "blue", "green", "contrast", "sepia"):
        assert 'value="%s"' % key in page
    assert 'id="appearance"' in page and "Classic" in page and "data-theme-choice" in page


def test_settings_form_still_saves_without_js(admin_client):
    resp = post_with_csrf(admin_client, "/my-settings", {"theme": "modern-light"}, csrf_source_url="/my-settings")
    assert resp.status_code == 302
    assert 'data-theme="modern-light"' in admin_client.get("/").get_data(as_text=True)


def test_breadcrumb_section_and_page_title(admin_client):
    page = admin_client.get("/invoices").get_data(as_text=True)
    crumbs = page[page.index('class="topbar-crumbs"'):page.index("</nav>", page.index('class="topbar-crumbs"'))]
    assert "Фактури" in crumbs and 'aria-current="page"' in crumbs


def test_section_mapping():
    import ui_modern
    from flask import Flask
    app = Flask(__name__)
    with app.test_request_context():
        assert ui_modern.section_for("global_search") is None
        assert ui_modern.section_for(None) is None
    keys = {prefix: key for prefix, key in ui_modern._SECTION_BY_PREFIX}
    assert keys["invoice"] == "invoices" and keys["cmr"] == "docs" and keys["admin"] == "admin"


def test_notifications_count_real_shipments(admin_client, db_module):
    assert admin_client.get("/ui/notifications").get_json() == {"count": 0, "items": []}
    con = db_module.get_db()
    did = con.execute("INSERT INTO documents (doc_type, number, year, seq, barcode, data)"
                      " VALUES ('cmr', '0000000001', 2026, 1, 'CMR-T-1', '{}')").lastrowid
    con.execute("INSERT INTO shipment_status (document_id, status, delivered_at) VALUES (?, 'delivered', '2026-12-01')",
                (did,))
    con.commit()
    data = admin_client.get("/ui/notifications").get_json()
    labels = {i["label"]: i["count"] for i in data["items"]}
    assert labels.get("Доставени пратки чакат POD") == 1
    assert labels.get("Доставени, но нефактурирани пратки") == 1
    assert all(i["url"].startswith("/docs?ship=") for i in data["items"])


def test_notifications_require_login(client):
    assert client.get("/ui/notifications").status_code == 302


def test_login_page_uses_the_default_theme(client):
    page = client.get("/login").get_data(as_text=True)
    assert 'data-theme="modern-hybrid" data-ui="modern"' in page
    assert 'class="topbar' not in page  # гостът няма горна лента


def test_modern_css_never_restyles_the_classic_design():
    """Пазач: всеки селектор в modern.css или е под :root[data-ui="modern"]/
    :root[data-theme="modern-…"], или е нов клас на новото оформление — така
    класическите теми изглеждат точно както преди."""
    css = open(os.path.join(ROOT, "static", "modern.css"), encoding="utf-8").read()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@font-face\s*\{[^}]*\}", "", css)
    css = re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^}]*\})*[^}]*\}", "", css)
    allowed_new = (".topbar", ".tb-", ".tp", ".settings-", ".theme-", ".skeleton", ".sidebar-collapse-btn",
                   ":root.theme-switching", "@media", "@supports")
    bad = []
    for block in re.findall(r"([^{}]+)\{", css):
        for sel in block.split(","):
            sel = sel.strip()
            if not sel or sel.startswith(("@media", "from", "to", "0%", "60%", "100%")):
                continue
            if sel.startswith((':root[data-ui="modern"]', ':root[data-theme="modern-')) or sel.startswith(allowed_new):
                continue
            bad.append(sel)
    assert not bad, "селектори без обхват на новата тема: %r" % bad[:10]


def test_inter_font_is_bundled_with_its_license():
    folder = os.path.join(ROOT, "static", "fonts", "inter")
    files = os.listdir(folder)
    assert "OFL.txt" in files and sum(f.endswith(".woff2") for f in files) == 4
    css = open(os.path.join(ROOT, "static", "modern.css"), encoding="utf-8").read()
    for f in files:
        if f.endswith(".woff2"):
            assert "fonts/inter/" + f in css


# ---------------------------------------------------------------- e2e

@pytest.mark.e2e
def test_modern_shell_in_the_browser(page, live_server):
    pytest.importorskip("playwright.sync_api")
    from conftest import e2e_login
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.set_viewport_size({"width": 1366, "height": 900})
    e2e_login(page, live_server)
    page.goto(live_server + "/my-settings")
    url = page.url
    page.click("label.theme-card-modern:has(input[value='modern-dark'])")
    page.wait_for_function("document.documentElement.dataset.theme === 'modern-dark'")
    assert page.url == url  # без презареждане
    # Свиване на менюто — помни се след презареждане.
    page.goto(live_server + "/")
    page.click("#sidebar-collapse-btn")
    assert page.evaluate("document.documentElement.dataset.sidebar") == "collapsed"
    page.reload()
    assert page.evaluate("document.documentElement.dataset.sidebar") == "collapsed"
    assert page.is_visible(".topbar #gs-form")  # търсенето остава в горната лента
    page.click("#sidebar-collapse-btn")
    # Ctrl+K отваря търсенето в горната лента.
    page.click("main h1")
    page.keyboard.press("Control+k")
    assert page.evaluate("document.activeElement.id") == "gs-input"
    assert page.evaluate("!!document.activeElement.closest('.topbar')")
    # Известия и бързи действия.
    page.click("[data-tb-toggle='tb-notes']")
    page.wait_for_selector("#tb-notes .tb-note:not(:has(.skeleton))")
    page.click("[data-tb-toggle='tb-new']")
    assert page.is_visible("#tb-new") and not page.is_visible("#tb-notes")
    page.keyboard.press("Escape")
    assert not page.is_visible("#tb-new")
    for theme in ("modern-hybrid", "modern-light", "modern-dark"):
        page.goto(live_server + "/my-settings")
        page.click("label.theme-card-modern:has(input[value='%s'])" % theme)
        page.wait_for_function("document.documentElement.dataset.theme === '%s'" % theme)
        for path in ("/", "/docs", "/cmr/new", "/invoices"):
            page.goto(live_server + path)
            assert page.evaluate("document.documentElement.scrollWidth") <= 1366, (theme, path)
    # Телефон: търсенето се връща в менюто.
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(live_server + "/")
    assert page.evaluate("!!document.getElementById('gs-form').closest('.sidebar')")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    # Обратно към Classic — без горна лента.
    page.set_viewport_size({"width": 1366, "height": 900})
    page.goto(live_server + "/my-settings")
    page.click("label.theme-card:has(input[value='light'])")
    page.wait_for_function("document.documentElement.dataset.ui === 'classic'")
    assert page.locator(".topbar").count() == 0
    assert not errors


def test_overdue_filter_and_notification(admin_client, db_module):
    """Известието „Просрочени доставки“ води към точен филтър в /docs."""
    import json
    con = db_module.get_db()

    def cmr(number, due):
        did = con.execute("INSERT INTO documents (doc_type, number, year, seq, barcode, data, client_name)"
                          " VALUES ('cmr', ?, 2026, ?, ?, ?, 'Клиент')",
                          (number, int(number[:4]), "CMR-OD-" + number,
                           json.dumps({"to_date_delivery": due, "consignee_name": "Клиент"}))).lastrowid
        con.execute("INSERT INTO shipment_status (document_id, status, loaded_at) VALUES (?, 'loaded', '2026-01-02')",
                    (did,))
    cmr("0901/2026", "2020-01-01")   # просрочена
    cmr("0902/2026", "2099-01-01")   # в срок
    cmr("0903/2026", "")             # без договорена дата
    con.commit()
    html = admin_client.get("/docs?ship=overdue").get_data(as_text=True)
    assert "0901/2026" in html and "0902/2026" not in html and "0903/2026" not in html
    items = admin_client.get("/ui/notifications").get_json()["items"]
    overdue = [i for i in items if i["url"].endswith("ship=overdue")]
    assert overdue and overdue[0]["count"] == 1


def test_page_fade_in_leaves_no_stacking_context():
    """Появяването на блоковете е с „backwards“ — с „both“ всеки блок оставаше
    отделен слой и следващият покриваше падащите менюта (напр. „За
    счетоводството“ във фактурите) — менюто не можеше да се натисне."""
    css = open(os.path.join(ROOT, "static", "modern.css"), encoding="utf-8").read()
    assert "modern-fade-up var(--dur-4) var(--ease-out) backwards" in css
    assert "modern-fade-up var(--dur-4) var(--ease-out) both" not in css


def test_print_sheets_keep_the_classic_typography():
    """Бланките се измерват на екрана (колко листа) — шрифтът и заглавията в
    тях са класическите и в новите теми; компонентите са само @media screen."""
    css = open(os.path.join(ROOT, "static", "modern.css"), encoding="utf-8").read()
    assert ':root[data-ui="modern"] .print-page { font-family: "Segoe UI"' in css
    assert 'h1:not(.print-page *)' in css and 'h2:not(.print-page *)' in css
    assert "@media screen {" in css
