# -*- coding: utf-8 -*-
"""Заявка (10.12.2026): „PH LOGISTICS – COMPLETE MODERN UI/UX REDESIGN“ —
обвивката на новото оформление (PH Logistics Modern).

- Темата на текущия потребител и „семейството“ ѝ (modern / classic) за
  base.html (data-theme, data-ui) — класическите теми остават същите.
- Breadcrumb в горната лента: раздел (по endpoint) › заглавие на страницата.
- Известия в горната лента (/ui/notifications) — само реални данни:
  пратки, които чакат POD или фактура (shipment_status.waiting_counts).
- Смяна на темата на място (/ui/theme) — запазва се за потребителя
  (user_settings, както досега), без презареждане на страницата.

Нищо тук не променя бизнес логиката, удостоверяването или данните."""
from flask import jsonify, request, session, url_for
from flask_babel import gettext as _
from flask_babel import gettext as _dyn  # превод на готов msgid (не се извлича от pybabel)

import applog
import db
from appcore import N_, get_db, login_required

#: Раздели за breadcrumb: ключ → (етикет, endpoint на началната страница на раздела).
SECTIONS = {
    "docs": (N_("Документи"), "documents"),
    "invoices": (N_("Фактури"), "invoices_list"),
    "manage": (N_("Управление"), "clients_list"),
    "admin": (N_("Администрация"), "admin_users"),
    "settings": (N_("Настройки"), "my_settings"),
}
_SECTION_BY_PREFIX = (
    ("invoice", "invoices"), ("einvoice", "invoices"), ("finance", "invoices"), ("email_", "docs"),
    ("customs", "docs"), ("load_plan", "docs"), ("shipment", "docs"), ("reports", "docs"),
    ("cmr", "docs"), ("packing", "docs"), ("pallet_account", "manage"), ("pallet", "docs"),
    ("waybill", "docs"), ("dualuse", "docs"), ("export_it", "docs"), ("documents", "docs"),
    ("view_document", "docs"), ("edit_document", "docs"), ("copy_document", "docs"),
    ("clients", "manage"), ("client_", "manage"), ("carrier", "manage"), ("fleet", "manage"),
    ("orders", "manage"), ("materials", "manage"), ("settings_page", "manage"),
    ("admin", "admin"), ("system_settings", "admin"), ("update", "admin"),
    ("my_settings", "settings"), ("global_search", None),
)


def current_theme():
    """Темата на потребителя (сесията) или подразбиращата се."""
    theme = session.get("theme")
    return theme if theme in db.THEMES else db.DEFAULT_THEME


def section_for(endpoint):
    """(етикет, url) на раздела за breadcrumb или None."""
    for prefix, key in _SECTION_BY_PREFIX:
        if endpoint and endpoint.startswith(prefix):
            if key is None:
                return None
            label, ep = SECTIONS[key]
            try:
                return _dyn(label), url_for(ep)
            except Exception:  # pylint: disable=broad-except
                return _dyn(label), None
    return None


@login_required
def notifications():
    """Известията в горната лента — броят на пратките, които чакат действие.
    Връща {"count", "items": [{"label", "count", "url"}]}."""
    items = []
    try:
        import shipment_status  # pylint: disable=import-outside-toplevel
        counts = shipment_status.waiting_counts()
        if counts.get("wait_pod"):
            items.append({"label": _("Доставени пратки чакат POD"), "count": counts["wait_pod"],
                          "url": url_for("documents", ship="wait_pod")})
        if counts.get("uninvoiced"):
            items.append({"label": _("Доставени, но нефактурирани пратки"), "count": counts["uninvoiced"],
                          "url": url_for("documents", ship="uninvoiced")})
    except Exception:  # pylint: disable=broad-except
        applog.log_exception("ui_modern.notifications: броят на пратките не се прочете")
    try:
        import dashboard_modern  # pylint: disable=import-outside-toplevel
        overdue = dashboard_modern.overdue_count(get_db())
        if overdue:
            items.append({"label": _("Просрочени доставки"), "count": overdue,
                          "url": url_for("documents", ship="overdue")})
    except Exception:  # pylint: disable=broad-except
        applog.log_exception("ui_modern.notifications: просрочените доставки не се прочетоха")
    return jsonify({"count": sum(i["count"] for i in items), "items": items})


@login_required
def set_theme():
    """POST theme=… — запазва темата за потребителя и връща семейството ѝ
    (страницата сменя data-theme/data-ui на място, без презареждане)."""
    theme = request.form.get("theme", "")
    if theme not in db.THEMES:
        return jsonify({"ok": False, "error": _("Непозната тема.")}), 400
    con = get_db()
    db.save_user_settings(con, session["user_id"], {"theme": theme})
    con.commit()
    session["theme"] = theme
    return jsonify({"ok": True, "theme": theme, "ui": "modern" if db.is_modern_theme(theme) else "classic"})


def register(app):
    app.add_url_rule("/ui/notifications", "ui_notifications", notifications)
    app.add_url_rule("/ui/theme", "ui_set_theme", set_theme, methods=["POST"])

    @app.context_processor
    def _ui_context():
        theme = current_theme()
        return {"ui_theme": theme, "ui_modern": db.is_modern_theme(theme),
                "ui_section": section_for(request.endpoint) if request else None}
