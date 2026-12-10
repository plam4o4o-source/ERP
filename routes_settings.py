# -*- coding: utf-8 -*-
"""Настройки на фирмата изпращач (лого, данни) и лични настройки (тема),
плюс системните настройки вградени в „Моите настройки“ за администратори.
Извлечено от app.py (Фаза 3) без промяна в поведението."""
import os
import sys

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for
from flask_babel import gettext as _

import applog
import backup
import branding
import config as appconfig
import db
import legacy_migration
import updater
from version import EXE_NAME, LEGACY_EXE_NAME
from appcore import _select_locale, admin_required, get_db, get_runtime_port, login_required


def register(app):
    app.add_url_rule("/settings", "settings_page", settings_page, methods=["GET", "POST"])
    app.add_url_rule("/settings/logo", "settings_logo_upload",
                     settings_logo_upload, methods=["POST"])
    app.add_url_rule("/settings/logo/remove", "settings_logo_remove",
                     settings_logo_remove, methods=["POST"])
    app.add_url_rule("/logo.img", "company_logo_image", company_logo_image)
    app.add_url_rule("/my-settings", "my_settings", my_settings, methods=["GET", "POST"])
    app.url_defaults(_logo_url_version)


def _logo_url_version(endpoint, values):
    """Одит (01.10.2026, R2): всеки url_for('company_logo_image') получава
    v=<време на промяна на файла> — новокачено лого сменя адреса, иначе
    кешираното старо се показваше/печаташе до 5 мин."""
    if endpoint != "company_logo_image" or "v" in values:
        return
    path = branding.logo_path()
    if path:
        try:
            values["v"] = "%d" % os.stat(path).st_mtime_ns
        except OSError:
            pass


#: Одит (03.09.2026, находка №14): ключовете живеят на модулно ниво, за да
#: може шаблонът да рендира и „оригиналната“ стойност на всяко поле (виж
#: settings_page — записва се само реално промененото).
SENDER_SETTING_KEYS = ("sender_name", "sender_address", "sender_city", "sender_postcode",
    "sender_country", "sender_eik", "sender_vat", "sender_phone",
    "sender_email", "sender_person",
    # Лице за контакт — отделно от МОЛ (заявка по образеца
    # PL.xlsx: „добави лице за контакти... да се вмъква
    # автоматично както за клиент и за изпращач“). Зарежда се
    # автоматично в блока Изпращач на опаковъчния лист.
    "sender_contact",
    # Банкови данни — излизат на банковия ред на фактурите
    # (заявка: „във фирма изпращач добави IBAN-а на фирмата; да
    # се зарежда във фактурите“). Три отделни полета, защото
    # редът в приложените образци съдържа и трите:
    # „IBAN : … SWIFT : … / Postbank Gabrovo-Bulgaria /“.
    "sender_iban", "sender_swift", "sender_bank",
    # Английска версия — по избор, за БГ/EN превключвателя при
    # попълване на нов документ (виж routes_documents.py).
    "sender_name_en", "sender_address_en", "sender_postcode_en", "sender_city_en",
    "sender_country_en") + db.PACKING_PALLET_SETTING_KEYS


def _settings_with_defaults(settings):
    """Заявка (13.10.2026): липсващите описание/тара на палета се показват
    (и сравняват) с подразбиращите се стойности — db.packing_pallet_settings."""
    merged = dict(zip(db.PACKING_PALLET_SETTING_KEYS, db.packing_pallet_settings(settings)))
    merged.update(settings)
    return merged


def _mask_iban(value):
    """Одит (26.09.2026, находка №6): IBAN за одитния дневник — само
    последните 4 знака."""
    text = "".join((value or "").split())
    if not text:
        return "(празно)"
    return "…" + text[-4:]


@admin_required
def settings_page():
    # Одит (находка В4, висок риск): преди поправката ВСЕКИ логнат
    # служител (не само администратор) можеше да POST-не тук и да смени
    # фирмените данни на изпращача — включително банковите (sender_iban/
    # sender_swift), които после излизат директно на банковия ред на
    # всяка издадена фактура. Лично проверено при одита: служителски
    # акаунт успешно смени sender_iban през тази заявка.
    con = get_db()
    if request.method == "POST":
        keys = SENDER_SETTING_KEYS
        # Одит (03.09.2026, находка №14): записваме САМО реално променените
        # полета и отказваме онези, които някой друг е сменил, докато тази
        # форма е стояла отворена.
        #
        # Дотук формата изпращаше ВСИЧКИТЕ 21 ключа наведнъж, а
        # `save_settings` правеше безусловен upsert на всеки — тоест всеки
        # запис „замразяваше“ състоянието отпреди зареждането на страницата
        # и презаписваше чуждите промени между двете. Проверено с
        # изпълнение: админ Б отваря страницата, админ А поправя IBAN-а, Б
        # запазва само телефона → IBAN-ът се връща на празно, а Б вижда
        # зелено „запазени“. Оттам нататък всяка издадена фактура тръгва
        # към клиента с празен банков ред. Документите отдавна имат
        # оптимистично заключване; тази форма — не, макар да носи точно
        # банковите данни.
        current = _settings_with_defaults(db.get_settings(con))
        # Одит (21.10.2026, APPFIX-2): тарата се проверява — „abc“, „-5“, „1000“
        # се записваха тихо и после нетото на палета не се изчисляваше.
        tare_raw = request.form.get("packing_pallet_tare")
        tare = db.normalize_pallet_tare(tare_raw) if tare_raw is not None else ""
        if tare is None:
            flash(_("Не е записано: „Тара на палета“ (%(value)s) трябва да е число от 0 до "
                    "%(max)d кг, напр. 20 или 25,5. Въведеното е запазено — поправете "
                    "стойността и опитайте пак.")
                  % {"value": tare_raw.strip(), "max": db.PACKING_PALLET_TARE_MAX}, "error")
            s = dict(current)
            s.update({k: request.form[k] for k in keys if k in request.form})
            orig = {k: request.form.get("orig_" + k, current.get(k, "")) for k in keys}
            return render_template("settings.html", s=s, sender_keys=keys, orig=orig)
        changed, conflicts = {}, []
        for key in keys:
            if key in db.PACKING_PALLET_SETTING_KEYS and key not in request.form:
                continue  # стара форма/скрипт без тези полета — не ги нулираме
            value = request.form.get(key, "").strip()
            if key == "packing_pallet_tare":
                value = tare  # нормализирана: „20 кг“ → „20“
            original_raw = request.form.get("orig_" + key)
            if original_raw is None:
                # Полето с оригинала липсва (стара кеширана страница, скрипт,
                # тест) — третираме го като „не знам какво е било“ и записваме,
                # за да не счупим работещ поток. Същият подход като при
                # `expected_active` в админския панел (одит 31.08, находка №13).
                changed[key] = value
                continue
            original = original_raw.strip()
            if value == original:
                continue  # операторът не е пипал това поле
            if (current.get(key) or "").strip() != original:
                conflicts.append(key)
                continue
            changed[key] = value
        if changed:
            db.save_settings(con, changed)
            con.commit()
            # Одит (26.09.2026, находка №6): смяната на фирмените данни
            # (вкл. IBAN-а, който излиза на всяка фактура) досега не
            # оставяше следа. Записваме имената на полетата; IBAN-ът — само
            # маскиран (последните 4 знака), за да се види подмяната.
            detail = "полета=%s" % ", ".join(sorted(changed))
            if "sender_iban" in changed:
                detail += "; IBAN %s → %s" % (_mask_iban(current.get("sender_iban")),
                                              _mask_iban(changed["sender_iban"]))
            applog.log_audit("променени данни на фирмата изпращач", detail)
        if conflicts:
            flash(_("Полетата %(fields)s са били променени от друг потребител, "
                    "докато тази страница е била отворена — те НЕ са презаписани. "
                    "Проверете актуалните стойности и приложете промяната си "
                    "наново, ако още е нужна.")
                  % {"fields": ", ".join("„%s“" % k for k in conflicts)}, "warning")
        elif changed:
            flash(_("Данните на фирмата изпращач са запазени."), "success")
        else:
            flash(_("Няма променени данни."), "info")
        return redirect(url_for("settings_page"))
    s = _settings_with_defaults(db.get_settings(con))
    # Одит (13.10.2026, FORMS-UX): формата, изпратена с изтекла сесия, се
    # връща попълнена след входа (appcore.rescue_post). Оригиналите (orig_*)
    # са ПОДАДЕНИТЕ — иначе въведеното би изглеждало „непипнато“ и при
    # повторното „Запази“ нямаше да се запише (виж проверката по-горе).
    from appcore import take_form_rescue
    rescued = take_form_rescue("settings_page")
    orig = None
    if rescued is not None:
        orig = {k: rescued.get("orig_" + k, s.get(k, "")) for k in SENDER_SETTING_KEYS}
        s = dict(s)
        s.update({k: rescued[k] for k in SENDER_SETTING_KEYS if k in rescued})
    return render_template("settings.html", s=s, sender_keys=SENDER_SETTING_KEYS, orig=orig)


@admin_required
def settings_logo_upload():
    file = request.files.get("logo_file")
    if not file or not file.filename:
        flash(_("Моля, изберете файл с изображение."), "error")
        return redirect(url_for("settings_page"))
    try:
        branding.save_logo(file)
        applog.log_audit("качено лого на фирмата")  # Одит (26.09.2026, находка №6)
        flash(_("Логото на фирмата е качено успешно."), "success")
    except ValueError as exc:
        # Одит (04.10.2026, I3): branding вдига преводима грешка
        # (db.TranslatableError) — db.error_text дава текста на езика на
        # интерфейса, не суровия български.
        flash(_("Логото не бе прието: %s") % db.error_text(exc), "error")
    except OSError as exc:
        # Одит (04.10.2026, R3): пълен диск/липса на права — новото лого не е
        # записано, старото е непокътнато (branding.save_logo е атомарен).
        applog.log_exception("routes_settings: неуспешен запис на логото")
        flash(_("Логото НЕ е записано — грешка при запис на диска (%(reason)s). "
                "Досегашното лого е непокътнато.") % {"reason": exc.strerror or exc},
              "error")
    return redirect(url_for("settings_page"))


@admin_required
def settings_logo_remove():
    branding.remove_logo()
    applog.log_audit("премахнато лого на фирмата")  # Одит (26.09.2026, находка №6)
    flash(_("Логото на фирмата е премахнато."), "success")
    return redirect(url_for("settings_page"))


#: Одит (26.09.2026, находка №5 / 01.10.2026, R2): колко секунди браузърът
#: може да ползва логото от кеша — само за адрес с версия (?v=), който се
#: сменя при всяко ново лого; без версия — винаги проверка (no-cache).
LOGO_CACHE_SECONDS = 30 * 24 * 3600


@login_required
def company_logo_image():
    # Одит (15.10.2026, QR): отново само с вход — беше публично (находка №5,
    # 26.09.2026) единствено заради публичната страница /p/<token>, която е
    # спряна (вече само заглушка 410 без лого). Типът остава
    # твърдо image/png|jpeg|gif (файлът е приет само по магическите байтове
    # в branding.save_logo), X-Content-Type-Options: nosniff идва от
    # appcore._add_security_headers.
    path = branding.logo_path()
    if path is None:
        abort(404)
    versioned = bool(request.args.get("v"))
    response = send_file(path, mimetype=branding.logo_mimetype(path),
                         max_age=LOGO_CACHE_SECONDS if versioned else None,
                         conditional=True)
    if not versioned:
        response.headers["Cache-Control"] = "no-cache"
    return response


@login_required
def my_settings():
    con = get_db()
    if request.method == "POST":
        # Темата и езикът се подават от ДВЕ отделни форми на страницата
        # (темата автоизпраща при избор на радио бутон, езикът — при
        # натискане на "Запази") — POST заявката съдържа само полето на
        # формата, която реално е изпратена, затова липсващото поле пада
        # към ТЕКУЩАТА вече запазена стойност, не към подразбиращата се
        # (иначе смяната на темата би нулирала избрания преди това език,
        # и обратно).
        current_theme = db.get_user_theme(con, session["user_id"])
        current_lang = db.get_user_language(con, session["user_id"]) or _select_locale()
        theme = request.form.get("theme", current_theme)
        if theme not in db.THEMES:
            theme = db.DEFAULT_THEME
        lang = request.form.get("language", current_lang)
        if lang not in db.LANGUAGES:
            lang = db.DEFAULT_LANGUAGE
        db.save_user_settings(con, session["user_id"], {"theme": theme, "language": lang})
        con.commit()
        session["theme"] = theme
        session["lang"] = lang
        flash(_("Настройките са запазени."), "success")
        return redirect(url_for("my_settings"))
    ctx = personal_context(con)
    if session.get("role") == "admin":
        # Системните настройки (мрежа/архив) — и тук, и на страница „Система“.
        ctx.update(system_context(con))
    return render_template("my_settings.html", **ctx)


def personal_context(con):
    """Личните настройки (тема/език) за „Моите настройки“ — изнесено, за да
    може routes_admin да рендира страницата наново със сгрешения вход (R8)."""
    current_theme = db.get_user_theme(con, session["user_id"])
    current_lang = db.get_user_language(con, session["user_id"]) or _select_locale()
    return {"themes": db.THEMES, "current_theme": current_theme,
            "modern_themes": db.MODERN_THEMES, "classic_themes": db.CLASSIC_THEMES,
            "languages": db.LANGUAGES, "current_user_lang": current_lang}


def _runtime_port(cfg):
    """Одит (04.10.2026, UX-12): портът, на който програмата РЕАЛНО слуша
    сега — app.py го записва при старт (appcore.set_runtime_port; може да е
    различен от настроения, ако той е бил зает); без такъв запис —
    портът, на който WSGI сървърът е приел тази заявка (SERVER_PORT е
    локалният порт на сървъра и през тунел/прокси); накрая — настроеният."""
    configured = appconfig.get_network_port(cfg)
    port = get_runtime_port(None)
    if port is None:
        try:
            port = int(request.environ.get("SERVER_PORT") or 0) or None
        except (TypeError, ValueError):
            port = None
    return port or configured


def _exe_rename_hint():
    """Одит (07.10.2026): преносима инсталация, чието .exe още носи старото
    име — самото .exe не се преименува автоматично (преките пътища сочат към
    него); администраторът може да го направи ръчно."""
    if not getattr(sys, "frozen", False) or updater.is_legacy_local_install():
        return None
    name = os.path.basename(sys.executable)
    if name.lower() != LEGACY_EXE_NAME.lower():
        return None
    return {"old": name, "new": EXE_NAME}


def _display_datetime(raw):
    """„2026-10-13 15:07:20“ → „13.10.2026 15:07“; друго — непроменено."""
    from datetime import datetime
    text = str(raw or "").strip()
    try:
        return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return text


#: Одит (13.10.2026, FORMS-10): причини, които отпадат сами — преименуването
#: на място се опитва наново при всяко стартиране (legacy_migration.run_at_startup).
_LEGACY_RETRY_REASONS = ("running", "move_failed", "used_by_others")


def _legacy_names_reason():
    """Одит (13.10.2026, FORMS-10): защо файловете пазят старите имена — от
    прехода в този процес или от отчета ph_migration.json до конфигурацията.
    {"text": …, "retry": bool} или None (неизвестна причина)."""
    report = legacy_migration.last_result()
    if not (report and report.get("reason")):
        path = os.path.join(os.path.dirname(appconfig.CONFIG_PATH) or ".",
                            legacy_migration.REPORT_NAME)
        try:
            report = legacy_migration._read_json(path) if os.path.exists(path) else None
        except Exception:
            report = None
    code = (report or {}).get("reason")
    if not code or (report or {}).get("status") not in ("kept", "pointer", "pointer_runtime"):
        return None
    import routes_admin  # късно: routes_admin внася този модул
    return {"text": routes_admin.migration_reason_text(code),
            "retry": code in _LEGACY_RETRY_REASONS}


def system_context(con):
    """Данните за системните настройки (само за администратори) — общи за
    „Настройки“ и самостоятелната страница „Система“ (routes_admin)."""
    s = db.get_settings(con)
    folder = (s.get("backup_folder") or "").strip()
    pending = backup.pending_restore()
    cfg = appconfig.load_config()
    ctx = {"s": s, "cfg": cfg, "db_path": db.DB_PATH,
           # Одит (04.10.2026, UX-12): реалният порт за текста „браузър към
           # http://IP:порт“ (настроеният важи едва след рестарт).
           "runtime_port": _runtime_port(cfg),
           # Одит (01.10.2026, O1/O4/O9/P12): състояние на архива, наличните
           # архиви за възстановяване и предупреждение за място на диска.
           "backup_status": backup.status(con),
           "backups": backup.list_backups(folder) if folder and os.path.isdir(folder) else [],
           # pending_restore е общата контекстна променлива за банера
           # (appcore.pending_restore_banner) — суровият маркер е отделно.
           "restore_marker": pending,
           "pending_restore_name": str((pending or {}).get("backup") or "")
                                   .replace("\\", "/").rsplit("/", 1)[-1],
           "disk_warning": db.disk_space_warning(),
           # Одит (06.10.2026): старите имена на файловете остават (мрежова/
           # преносима инсталация или данни, оставени на старото място) — един
           # информативен ред; старата локална инсталация има бутон на таблото.
           "legacy_names": (legacy_migration.legacy_names_in_use(
               appconfig.CONFIG_PATH, db.DB_PATH) and not updater.can_complete_rename()),
           # Одит (07.10.2026): копията на програмата по компютри (app_instances)
           # и преименуването на споделената база на новото име.
           "exe_rename_hint": _exe_rename_hint()}
    ctx["shared_rename"] = db.shared_rename_state(con, cfg)
    ctx["instances"] = ctx["shared_rename"]["instances"]
    # Одит (13.10.2026, FORMS-UX): „Последно“ като дд.мм.гггг ЧЧ:ММ (както
    # другаде в програмата), не суровото „2026-10-13 15:07:20“ от базата.
    for inst in ctx["instances"]:
        inst["last_seen_display"] = _display_datetime(inst.get("last_seen"))
    if ctx["legacy_names"]:
        ctx["legacy_reason"] = _legacy_names_reason()
    # Одит (19.08.2026, находка №46): докато уникалният индекс (вид, година,
    # номер) липсва заради исторически дубликати, администраторът вижда
    # предупреждение; при всяко отваряне се прави нов опит за създаването му.
    if db.unique_number_index_missing(con) and not db.ensure_unique_number_index(con):
        ctx["number_index_dupes"] = db.duplicate_number_rows(con)
        ctx["doc_types"] = db.DOC_TYPES
    return ctx
