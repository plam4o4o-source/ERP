# -*- coding: utf-8 -*-
"""База данни (SQLite) на PH Logistics — схема, инициализация и номерация."""
import atexit
import functools
import json
import os
import re
import sqlite3
import secrets
import sys
import threading
import time
import unicodedata
import weakref
from datetime import date, datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

import applog
import config as appconfig
import legacy_migration

# В компилираната .exe версия базата данни стои до самия .exe файл,
# а не във временната папка на PyInstaller.
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Пътят може да бъде пренасочен към мрежов диск чрез ph_config.json
# (pacho_config.json при стара инсталация — виж config.py и „Системни
# настройки“ в програмата).
DB_PATH = appconfig.resolve_db_path(BASE_DIR)
# Одит (06.10.2026): подразбиращото се място — ph_logistics.db или (стара
# мрежова/преносима инсталация) pacho_logistic.db до .exe-то.
DEFAULT_DB_PATH = appconfig.default_db_path(BASE_DIR)
SECRET_PATH = os.path.join(BASE_DIR, ".secret_key")

_MOUNTS_PATH = "/proc/mounts"  # изнесено като константа, за да е подменяемо в тест

#: Одит (19.08.2026, находка №47, дребна — втора половина): типове файлови
#: системи, при които SQLite официално предупреждава да НЕ се ползва WAL
#: (разчита на споделена памет между процесите, която мрежовите протоколи
#: не поддържат надеждно).
_NETWORK_FS_TYPES = frozenset((
    "cifs", "smbfs", "smb2", "smb3", "nfs", "nfs4", "afs", "ncpfs",
    "9p", "glusterfs", "ceph", "fuse.sshfs", "fuse.davfs", "davfs",
))


def _is_network_path(path):
    """Одит (19.08.2026, находка №47, дребна): истина ли е, че този път
    стои на МРЕЖОВА файлова система.

    Защо е нужно: `_USE_WAL` по-долу питаше само „базата на
    подразбиращото се място до .exe-то ли е“. Това мълчаливо приемаше, че
    подразбиращото се място е ЛОКАЛНО — а много често срещаната
    инсталация „сложи .exe-то в споделената папка на сървъра и всички го
    пускат оттам“ прави BASE_DIR (значи и подразбиращият се DB_PATH)
    директно върху SMB share. Тогава WAL се включваше точно върху
    мрежовата файлова система — рискът, който else-клонът в get_db()
    цели да избегне.

    Windows: UNC път (`\\\\SERVER\\share\\…`, вкл. разширения префикс
    `\\\\?\\UNC\\…`) или буква на диск, съпоставена към мрежов ресурс
    (`GetDriveTypeW` == DRIVE_REMOTE — точно за случая „.exe-то е на Z:“).
    POSIX: типът на файловата система на най-дългата точка на монтиране,
    покриваща пътя (/proc/mounts).

    Никога не хвърля: при най-малкото съмнение връща False, за да не
    изключим WAL за напълно локална инсталация заради дребна разлика в
    средата (загубата тогава е производителност, не коректност)."""
    try:
        # UNC се разпознава по СУРОВИЯ низ, ПРЕДИ os.path.abspath(): на
        # POSIX abspath би залепил текущата папка отпред и префиксът би
        # изчезнал (важно и за тестовете, които подават Windows път).
        if str(path).startswith("\\\\"):
            return True  # \\SERVER\share\… (включително \\?\UNC\server\share)
        path = os.path.abspath(path)
        if os.name == "nt":
            if path.startswith("//"):
                return True
            drive = os.path.splitdrive(path)[0]
            if not drive:
                return False
            import ctypes  # локален импорт — само на Windows и само тук
            # 4 == DRIVE_REMOTE (мрежов диск, съпоставен с „net use“)
            return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4
        best_len, best_type = -1, ""
        with open(_MOUNTS_PATH, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mount_point, fs_type = parts[1].replace("\\040", " "), parts[2]
                if (path == mount_point or path.startswith(mount_point.rstrip("/") + "/")) \
                        and len(mount_point) > best_len:
                    best_len, best_type = len(mount_point), fs_type
        return best_type.lower() in _NETWORK_FS_TYPES
    except Exception:  # nosec B110 -- диагностична евристика: при неуспех приемаме „локално“ (виж докстринга)
        return False


# WAL се включва само когато базата е на подразбиращото се локално място
# (виж _is_network_path по-горе и коментара в get_db() за причината) —
# изчислено веднъж тук, по същия начин, по който вече се изчислява самият
# DB_PATH (не се очаква да се променя по време на изпълнение без рестарт).
# Одит (06.10.2026): сравнява се с ИЗБРАНИЯ път по подразбиране (новото или
# старото име), не с твърдо име — иначе старите инсталации губеха WAL.
_USE_WAL = (DB_PATH == DEFAULT_DB_PATH and not _is_network_path(DB_PATH))
if not _USE_WAL and DB_PATH == DEFAULT_DB_PATH:
    applog.log_warning(
        "db", "базата е на подразбиращото се място, но то е МРЕЖОВО (%s) — "
        "WAL режимът остава изключен нарочно (SQLite не го препоръчва върху "
        "SMB/NFS). Виж одит 19.08.2026, находка №47." % DB_PATH)

# Одит (19.08.2026, находка №2): най-много толкова ЗАЕТИ поредни номера
# прескача next_number, преди да се откаже с ясна грешка — виж пълното
# обяснение там. 1000 е много над всяко реалистично струпване на ръчно
# въведени номера във формата на автоматичните и все пак приключва за
# части от секундата (проста индексирана справка на всеки номер).
_MAX_SEQ_SKIPS = 1000

#: Одит (01.10.2026, O5): най-много толкова секунди общо next_number чака
#: чужд писателски катинар, преди да покаже страницата „базата е заета“.
_NUMBER_BUSY_BUDGET_SECONDS = 20


def translate_message(msgid, params=None):
    """Одит (04.10.2026, I3): превежда msgid (маркиран с N_ при вдигането)
    на езика на текущата заявка и попълва параметрите. Извън заявка (фонови
    нишки, тестове, скриптове) или без Flask-Babel — българският оригинал.
    db.py нарочно не зависи от Flask при импорт — затова импортът е тук."""
    text = msgid
    try:
        from flask import has_request_context
        if has_request_context():
            from flask_babel import gettext
            text = gettext(msgid)
    except Exception:  # nosec B110 -- преводът е удобство; оригиналът винаги става
        text = msgid
    if params:
        values = {k: (v.translated() if isinstance(v, TranslatableError) else v)
                  for k, v in params.items()}
        try:
            return text % values
        except (KeyError, TypeError, ValueError):
            return msgid % values
    return text


class TranslatableError(Exception):
    """Одит (04.10.2026, I3): грешка, чието съобщение е ПРЕВОДИМО.

    Досега модулите (attachments, branding, backup, db) вдигаха ValueError/
    RuntimeError с готов български текст, а маршрутите го лепяха в
    преведено съобщение — на английски интерфейс излизаше „The file was not
    accepted: Файлът е празен.“. Сега грешката носи msgid (маркиран с N_,
    за да го вижда `pybabel extract`) и параметри; преводът става при
    показването.

    * `str(exc)` — преведеното съобщение (в заявка) — затова съществуващото
      `_("…: %s") % exc` в маршрутите показва превода без промяна там;
    * `exc.message_bg` — българският оригинал (за дневника и за кода, който
      разпознава съобщения по текст — виж `str_is_translated`);
    * `exc.msgid`, `exc.params` — за записване и превод по-късно (I9).

    Подкласове с `str_is_translated = False` пазят `str(exc)` БЪЛГАРСКИ:
    appcore._handle_unexpected_error разпознава някои грешки по български
    маркери в текста („мрежовият диск“, „заета“) — те не бива да изчезват
    при английски интерфейс. За тях маршрутите ползват `error_text(exc)`."""

    str_is_translated = True

    def __init__(self, msgid, **params):
        self.msgid = msgid
        self.params = params
        bg = {k: (v.message_bg if isinstance(v, TranslatableError) else v)
              for k, v in params.items()}
        self.message_bg = msgid % bg if bg else msgid
        super().__init__(self.message_bg)

    def translated(self):
        return translate_message(self.msgid, self.params)

    def __str__(self):
        if self.str_is_translated:
            return self.translated()
        return self.message_bg

    def to_record(self):
        """JSON-съвместим запис (msgid + параметри) — за пазене в базата/файл."""
        return {"msgid": self.msgid,
                "params": {k: (v.message_bg if isinstance(v, TranslatableError) else
                               v if isinstance(v, (int, float)) else str(v))
                           for k, v in self.params.items()}}


class TranslatableValueError(TranslatableError, ValueError):
    """Преводима грешка във входните данни (вместо ValueError)."""


class TranslatableRuntimeError(TranslatableError, RuntimeError):
    """Преводима грешка при изпълнение (вместо RuntimeError)."""


def error_text(exc):
    """Текстът на грешка за показване — преведен, ако грешката го позволява."""
    if isinstance(exc, TranslatableError):
        return exc.translated()
    return str(exc)


def record_text(value):
    """Одит (04.10.2026, I9): текстът на записана грешка за показване.
    Новият формат е JSON {"msgid", "params"} (TranslatableError.to_record) и
    се превежда на езика на заявката; стар запис — обикновен низ — се
    показва както е (обратна съвместимост с вече записаните)."""
    if not value:
        return value
    if isinstance(value, str) and value.startswith("{"):
        try:
            data = json.loads(value)
        except ValueError:
            return value
        if isinstance(data, dict) and isinstance(data.get("msgid"), str):
            params = data.get("params") if isinstance(data.get("params"), dict) else {}
            return translate_message(data["msgid"], params)
    return value


def error_record(exc, limit=500):
    """Одит (04.10.2026, I9): грешката като низ за запис — JSON с msgid за
    преводимите, суровият текст (орязан) за останалите."""
    if isinstance(exc, TranslatableError):
        return json.dumps(exc.to_record(), ensure_ascii=False)
    return str(exc)[:limit]


class NumberingExhaustedError(TranslatableRuntimeError):
    """Одит (22.08.2026, находка №4): изчерпан таван на прескачането в
    next_number.

    Отделен клас, за да може маршрутът да го разпознае и да покаже на
    оператора КОНКРЕТНОТО съобщение (то обяснява точно какво се е случило и
    какво да направи), вместо генеричното „Възникна неочаквана грешка“.
    Преди това RuntimeError не беше `sqlite3.*`, минаваше по общия клон на
    appcore._handle_unexpected_error и цялото полезно съдържание се губеше —
    тоест находка №2 премести прага от 1 зает номер на 1000, но крайното
    състояние остана същото: типът документ не може да се издава, а
    операторът не научава защо.

    Одит (04.10.2026, I3): съобщението е преводимо (TranslatableError) —
    маршрутите го показват с flash(str(exc))."""

class ClockBehindError(NumberingExhaustedError):
    """Одит (01.10.2026, O7): годината по часовника на този компютър е
    ПО-МАЛКА от най-новата година в броячите — номерът не се издава.
    Подклас, за да мине по същия път като NumberingExhaustedError (ясно
    съобщение + запазена форма)."""


class DatabaseBusyError(TranslatableRuntimeError):
    """Одит (04.10.2026, I3): next_number изчерпа опитите — базата е заета.
    `str(exc)` остава БЪЛГАРСКИ: appcore._handle_unexpected_error я
    разпознава по „заета“ в текста; за показване — error_text(exc)."""
    str_is_translated = False


class DbFolderUnavailableError(TranslatableRuntimeError):
    """Одит (04.10.2026, I3): папката на базата липсва/мрежовият диск е
    недостъпен. `str(exc)` остава БЪЛГАРСКИ (appcore._is_db_unavailable_error
    я разпознава по „мрежовият диск“); за показване — error_text(exc)."""
    str_is_translated = False


#: Одит (01.10.2026, O7): над толкова секунди изоставане на местния
#: часовник спрямо най-новия документ clock_skew_warning предупреждава.
CLOCK_SKEW_TOLERANCE_SECONDS = 120


def clock_skew_warning(con, now=None):
    """Одит (01.10.2026, O7): None, ако часовникът на този компютър е наред;
    иначе {"local": "ГГГГ-ММ-ДД ЧЧ:ММ:СС", "newest": <created_at на
    най-новия документ>, "behind_seconds": int} — местното време изостава
    с повече от CLOCK_SKEW_TOLERANCE_SECONDS от най-новия документ (записан
    от друг компютър по неговия часовник). За предупреждение на таблото."""
    now = now or datetime.now()
    try:
        row = con.execute("SELECT MAX(created_at) FROM documents").fetchone()
    except sqlite3.Error:
        return None
    newest = row[0] if row else None
    if not newest:
        return None
    try:
        newest_dt = datetime.strptime(str(newest)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    behind = (newest_dt - now).total_seconds()
    if behind <= CLOCK_SKEW_TOLERANCE_SECONDS:
        return None
    return {"local": now.strftime("%Y-%m-%d %H:%M:%S"), "newest": str(newest)[:19],
            "behind_seconds": int(behind)}


def N_(text):
    """gettext „noop“ маркер — връща низа НЕПРОМЕНЕН, само го прави видим
    за `pybabel extract` (N_ е сред подразбиращите се ключови думи на
    Babel). Нужен е, защото речниците по-долу се строят при ИМПОРТ на
    модула — далеч преди да има заявка и текущ locale, а db.py нарочно не
    зависи от Flask. Реалният превод става на мястото на показване, с
    _() в шаблона (виж documents.html/invoices.html/dashboard.html/
    my_settings.html). Одит (19.08.2026, находка №13)."""
    return text


# Типове документи: префикс за баркода и заглавие на български.
# Одит (19.08.2026, находка №13): заглавията са ИНТЕРФЕЙСЕН текст (колона
# „Вид“ и филтъра в списъците) — при EN/TR интерфейс те оставаха на
# кирилица. Маркирани са с N_() тук и се превеждат с _() в шаблоните.
# ВНИМАНИЕ: износът (име на PDF/Excel файла — routes_documents) нарочно
# продължава да ползва СУРОВОТО българско заглавие, за да не се менят
# имената на вече изнасяни файлове според избрания език на интерфейса.
DOC_TYPES = {
    "cmr": {"prefix": "CMR", "title": N_("ЧМР товарителница")},
    "packing": {"prefix": "OPL", "title": N_("Опаковъчен лист")},
    "pallet": {"prefix": "PAL", "title": N_("Палетна карта")},
    # Одит (13.10.2026, Г10): "short" — краткият етикет в колона „Тип“ на
    # списъците (пълното заглавие отива в title), за да не се пренася редът
    # на три реда при 1366px. Без "short" се показва самото заглавие.
    "waybill": {"prefix": "TOV", "title": N_("Товарителница (вътрешен превоз)"),
                "short": N_("Товарителница (вътр.)")},
    "dualuse": {"prefix": "DUD", "title": N_("Декларация за стоки с двойна употреба"),
                "short": N_("Декл. двойна употреба")},
    "export_it": {"prefix": "EXI", "title": N_("Декларация за износ (Италия)"),
                  "short": N_("Декл. износ Италия")},
    # Фактури — отделен тип за всяка държава, защото самите бланки се
    # различават по колони и заглавие (виж invoice_br_print.html /
    # invoice_no_print.html): Бразилия е „INVOICE“ с колона Net weight,
    # Норвегия е „COMMERCIAL INVOICE“ с колони Material Description и
    # Pallet Number. Отделните типове дават и отделна номерация на всяка
    # държава, което е и досегашната практика в приложените образци.
    "invoice_br": {"prefix": "INVBR", "title": N_("Фактура за Бразилия")},
    "invoice_no": {"prefix": "INVNO", "title": N_("Фактура за Норвегия")},
    # Дубай: „COMMERCIAL INVOICE“ като Норвегия, но колоните на стоките са
    # НАЙ-простите от трите — HS code, P.O NO, Pos, Material code,
    # Quantity, Unit Price, Total Price. НИТО нето тегло (както Бразилия),
    # НИТО описание/палет № (както Норвегия) — вижте приложения образец
    # 12971.pdf (BBS Bulgaria → ABB INDUSTRIES LLC, Дубай, ОАЕ).
    "invoice_dubai": {"prefix": "INVDU", "title": N_("Фактура за Дубай")},
    # Заявка (10.12.2026): фактура с ДДС към получател в България — на
    # български, по чл. 114 ЗДДС (виж invoice_bg.py).
    "invoice_bg": {"prefix": "INVBG", "title": N_("Фактура с ДДС (България)"),
                   "short": N_("Фактура с ДДС")},
}

#: Типовете, които са ФАКТУРИ. Заявка: „в раздела Фактури да има издадени
#: документи и само там да се появяват издадените фактури; фактури да не
#: отиват в [Всички документи]“ + „и от таблото/историята на клиента“.
#: Държи се на ЕДНО място, за да не се разминат петте места, които трябва
#: да ги изключват (списък с документи, статистика на таблото, най-активни
#: клиенти, последни документи, история на клиента) — всяко от тях чете
#: оттук, вместо да изброява типовете само́.
INVOICE_DOC_TYPES = ("invoice_br", "invoice_no", "invoice_dubai", "invoice_bg")


def non_invoice_doc_types():
    """Типовете за общите екрани (всичко без фактурите)."""
    return tuple(k for k in DOC_TYPES if k not in INVOICE_DOC_TYPES)


#: Изглед на анимираната сцена на входния екран (заявка: „подобри
#: анимациите и фонът, направи го реалистично, запази този и добави опция
#: да може да се сменя в настройките“). Пази се в settings (обща за
#: инсталацията — входният екран е ПРЕДИ вход, няма „текущ потребител“,
#: чиято лична настройка да важи), сменя се от Системни настройки.
LOGIN_SCENES = ("realistic", "classic")
DEFAULT_LOGIN_SCENE = "realistic"


def get_login_scene(con):
    """Избраният изглед на входния екран, винаги валидна стойност."""
    scene = get_settings(con).get("login_scene", "")
    return scene if scene in LOGIN_SCENES else DEFAULT_LOGIN_SCENE

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'employee',      -- 'admin' или 'employee'
    active INTEGER NOT NULL DEFAULT 1,
    -- Задължава смяна на паролата при следващия вход — задава се на
    -- първоначалния admin акаунт и при всяка парола, зададена от друг
    -- администратор (той я знае, значи не е лична тайна на служителя).
    must_change_password INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

-- Индивидуални настройки за всеки служител (тема и др.), не общи за фирмата.
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, key),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    alias TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    postcode TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    eik TEXT NOT NULL DEFAULT '',
    vat TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    contact TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Пунктове за разтоварване на клиент — неограничен брой на клиент (напр.
-- различни складове/обекти на една и съща фирма), за избор в ЧМР вместо
-- ръчно въвеждане на адреса всеки път.
CREATE TABLE IF NOT EXISTS client_unload_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    postcode TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_unload_points_client ON client_unload_points(client_id);

CREATE TABLE IF NOT EXISTS counters (
    doc_type TEXT NOT NULL,
    year INTEGER NOT NULL,
    last INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (doc_type, year)
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type TEXT NOT NULL,
    number TEXT NOT NULL,
    year INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    barcode TEXT NOT NULL UNIQUE,
    -- Случаен (128-битов), НЕ отгатваем токен за публичен преглед БЕЗ вход
    -- през QR код на бланката (заявка: „всеки, който сканира с телефон
    -- баркода..., без да има нужда от домейна, който е в програмата“) —
    -- за разлика от `barcode` (предвидим формат ТИП-ДДММГГГГ-####, годен
    -- само за ВЪТРЕШНО повторно въвеждане в самата програма, никога за
    -- публичен адрес), виж routes_documents.public_document_view и
    -- appcore.save_document. UNIQUE тук е само за чисто нови инсталации —
    -- при вече съществуваща база колоната идва през миграция m002 по-долу
    -- (ALTER TABLE не поддържа добавяне на UNIQUE, затова там е отделен
    -- CREATE UNIQUE INDEX вместо инлайн ограничение).
    public_token TEXT UNIQUE,
    data TEXT NOT NULL DEFAULT '{}',
    created_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    FOREIGN KEY (created_by) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_documents_type_year ON documents(doc_type, year, seq);

-- Прикачени снимки/сканирания към издаден документ (напр. снимка на
-- подписана бланка) — заявка: „направи всичко което предлагаш“. Самите
-- файлове стоят на диск до базата (виж attachments.py), тук само
-- метаданните. token е случаен низ, ползван за файловото име на диска
-- (виж attachments.py за причината да не е просто ID-то на реда).
CREATE TABLE IF NOT EXISTS document_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL,
    token TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    uploaded_by INTEGER,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
    FOREIGN KEY (uploaded_by) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_attachments_document ON document_attachments(document_id);

-- Справочник материали (ABB part ID → описание → нето тегло кг/бр) —
-- зарежда се ВЕДНЪЖ от Excel файл през раздел „Материали“ и остава в
-- базата (заявка: „да не се зарежда всеки път файла с материалите; като
-- се зареди веднъж, да си остава зареден в програмата“). Ползва се за
-- автоматично попълване на теглото/описанието във фактурите по въведения
-- код на материала — вижте routes_materials.py и routes_invoices.py.
--
-- code е PRIMARY KEY (не отделно AUTOINCREMENT id): кодът на материала е
-- естественият уникален ключ и всяко търсене минава през него, а при
-- повторно зареждане на файла редът просто се презаписва (INSERT ON
-- CONFLICT DO UPDATE) вместо да се дублира. В подадения файл има 44
-- повтарящи се кода — надделява ПОСЛЕДНИЯТ ред от файла.
--
-- Одит (19.08.2026, находка №28б): PRIMARY KEY сравнява ТОЧНО, тоест
-- „abc-77“ и „ABC-77“ бяха два реда с потенциално различно тегло, а
-- materials.lookup и materials.lookup_many връщаха РАЗЛИЧНИ от тях за
-- една и съща фактура. Уникалният индекс по UPPER(code) прави това
-- физически невъзможно, но живее в МИГРАЦИЯ (_m010_materials_code_case_
-- insensitive), а НЕ тук: този скрипт се изпълнява при всеки старт, преди
-- миграциите, така че `CREATE UNIQUE INDEX` върху база с ИСТОРИЧЕСКИ
-- дубликати по регистър би гръмнал още в init_db() — тоест програмата
-- изобщо не би стартирала (във frozen .exe: тиха смърт без прозорец).
-- Миграцията първо събира дубликатите и чак после създава индекса; при
-- чисто нова база тя така или иначе се изпълнява веднага след този скрипт.
CREATE TABLE IF NOT EXISTS materials (
    code TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    net_weight TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Одит (22.08.2026, находка №6, средна): миграцията _m010 по-долу СЛИВА
-- кодовете, различаващи се само по регистър, и ИЗТРИВА излишните редове —
-- необратимо и (доскоро) напълно невидимо за оператора: единствената следа
-- беше ред в `pacho_startup.log`, файл, който потребител на .exe никога не
-- отваря. Проверено с изпълнение: обновяване на реална v3.41 база с
-- „abc-1“/„ABC-1“/„Abc-1“ оставяше ЕДИН ред и нула следи в интерфейса.
-- Тук пазим ПЪЛНО копие на всички варианти от всяка слята група (и
-- запазения, и изтритите), за да може операторът да сравни точно кое НЕТО
-- ТЕГЛО е оцеляло — теглото отива на митническия опаковъчен лист, тоест
-- грешката му не е козметична. Таблицата е малка (само при исторически
-- дубликати) и остава в базата като доказателство, дори след като
-- предупреждението в раздел „Материали“ бъде скрито.
--
-- Отделна таблица (а не колона в `materials`), защото самите изтрити
-- редове вече ги няма в справочника — това е архив на СЛУЧИЛОТО СЕ, не
-- част от действащия справочник.
CREATE TABLE IF NOT EXISTS materials_merged_backup (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- UPPER(code) на групата — по него се групират вариантите при показване.
    code_upper TEXT NOT NULL,
    code TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    net_weight TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    -- 1 = този вариант е ОСТАНАЛ в справочника; 0 = изтрит от миграцията.
    kept INTEGER NOT NULL DEFAULT 0,
    -- 1 = вариантите в групата се различаваха по НЕТО ТЕГЛО (по-опасният
    -- случай: оцелялото тегло определя какво пише на бланката).
    weight_conflict INTEGER NOT NULL DEFAULT 0,
    merged_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE INDEX IF NOT EXISTS idx_materials_merged_backup_code
    ON materials_merged_backup(code_upper);

-- Адресна книга САМО за фактури — заявка: „в раздел Фактури добави адресна
-- книга; да съдържа данните за фактуриране на клиентите и също да има
-- адрес за доставка“. Нарочно ОТДЕЛНА от таблица clients (адресната книга
-- за ЧМР/палетни карти): фактурата има нужда от два различни адреса
-- едновременно (получател на стоката и получател на фактурата, които при
-- ABB редовно са различни юридически лица в различни държави), а полетата
-- ѝ (напр. адресът като един многоредов блок, както излиза на бланката)
-- не съвпадат с раздробените град/пощенски код полета на clients.
CREATE TABLE IF NOT EXISTS invoice_clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    delivery_name TEXT NOT NULL DEFAULT '',
    delivery_address TEXT NOT NULL DEFAULT '',
    delivery_phone TEXT NOT NULL DEFAULT '',
    billing_name TEXT NOT NULL DEFAULT '',
    billing_address TEXT NOT NULL DEFAULT '',
    billing_phone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


#: Одит (05.09.2026, находка №10): под тази дължина обръщането на регистъра е
#: по-евтино от регекса (измерено: адресната книга 51 → 63 ms с регекс).
#: Голямата колона `data` е далеч над прага, къси полета — далеч под него.
_CI_REGEX_MIN_HAYSTACK = 200


def search_fold(text):
    """Одит (04.10.2026, F12): сгъване за ТЪРСЕНЕ (не за равенство — виж
    _ci_lower): малки букви + турското „İ“/„ı“ като „i“.

    `"İ".lower()` в Python е ДВА знака — „i“ + съчетаващата точка U+0307,
    затова търсене на „istanbul“ не намираше „İstanbul“ (в адресната книга,
    фактурите, материалите — всичко с къси полета). Махаме точката след „i“
    (и след разложено „I“ + U+0307) и приравняваме безточковото „ı“ към
    „i“: оператор без турска клавиатура пише „i“ и за двете. NFC
    уеднаквява и текст, поставен в разложен вид (напр. „й“ като „и“ + U+0306)."""
    if text is None:
        return None
    folded = text.lower()
    if folded.isascii():
        return folded
    folded = unicodedata.normalize("NFC", folded)
    # Одит (21.10.2026, APPFIX-10): и без диакритика на ЛАТИНСКИТЕ букви
    # („müller“ → „muller“, „são“ → „sao“, „ß“ → „ss“) — кирилицата не се пипа.
    return folded.replace("i\u0307", "i").replace("\u0131", "i").translate(_ACCENT_TABLE)


#: Одит (21.10.2026, APPFIX-10): Latin-1 и Latin Extended-A (U+00C0–U+017F) +
#: румънските „Ș“/„ș“/„Ț“/„ț“ — европейските езици на клиентите; по-рядките букви
#: (Extended-B) не влизат, защото всяка двойка е още един replace() на тялото.
ACCENT_CODES = tuple(range(0x00C0, 0x0180)) + (0x0218, 0x0219, 0x021A, 0x021B)
#: GLOB клас с всичките им главни/малки (+ „ẞ“) — search_index._fold_views.
ACCENT_GLOB_CLASS = "\u00c0-\u017f\u0218-\u021b\u1e9e"


def _build_accent_map():
    """Одит (21.10.2026, APPFIX-10): малка латинска буква с диакритика → основна
    буква (NFKD без съчетаващите знаци) — само ACCENT_CODES, т.е. НИКОГА
    кирилица: „й“ (= „и“ + U+0306), „ё“, „ѝ“, „ї“
    остават различни букви. „ß“ → „ss“. Същият списък сгъва и тялото за
    търсене в SQL (search_index._FOLD_PAIRS) — двете страни съвпадат."""
    out = {}
    for code in ACCENT_CODES:
        lower = chr(code).lower()
        if len(lower) != 1 or lower in out:
            continue
        parts = unicodedata.normalize("NFKD", lower)
        if (len(parts) > 1 and parts[0].isascii() and parts[0].isalpha()
                and all(unicodedata.combining(ch) for ch in parts[1:])):
            out[lower] = parts[0]
    out["\u00df"] = "ss"
    return out


ACCENT_MAP = _build_accent_map()
_ACCENT_TABLE = str.maketrans(ACCENT_MAP)
#: Основна буква → клас от всичките ѝ варианти (за регекса в _ci_pattern).
_ACCENT_CLASSES = {}
for _accented, _base in ACCENT_MAP.items():
    if len(_base) == 1:
        _ACCENT_CLASSES.setdefault(_base, [_base]).append(_accented)
_ACCENT_CLASSES["s"].append("\u00df")
_ACCENT_CLASSES = {base: "[%s]" % "".join(chars) for base, chars in _ACCENT_CLASSES.items()}


@functools.lru_cache(maxsize=4096)
def _client_match_key(name):
    return search_fold(" ".join(name.split()))


def client_match_key(name):
    """Одит (21.10.2026, APPFIX-4/5/6): ключ за сравнение на клиенти — без
    излишни интервали, регистър и диакритика (search_fold): „  ЕНЕРГО-ПРО
    МРЕЖИ АД “ == „Енерго-Про Мрежи АД“, „MÜLLER & SÖHNE GMBH“ == „Müller &
    Söhne GmbH“. Общ за Справки, филтъра „Клиент“ в /docs и /invoices и
    „Групирай по клиент“. В SQL — ci_client_key()."""
    return _client_match_key(name if isinstance(name, str) else str(name or ""))


def client_names_for_key(con, key):
    """Всички изписвания на documents.client_name с този ключ — за филтър
    „d.client_name IN (…)“, който ползва индекса (без функция на всеки ред)."""
    rows = con.execute("SELECT DISTINCT client_name FROM documents WHERE client_name != ''")
    return [r[0] for r in rows if client_match_key(r[0]) == key]


def client_display_names(con, keys):
    """{ключ: най-често срещаното изписване} за дадените ключове (при равенство
    — първото по азбучен ред)."""
    keys = set(keys)
    counts = {}
    for name, count in con.execute("SELECT client_name, COUNT(*) FROM documents"
                                   " WHERE client_name != '' GROUP BY client_name"):
        key = client_match_key(name)
        if key in keys:
            counts.setdefault(key, {})[name] = count
    return {key: sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            for key, c in counts.items()}


@functools.lru_cache(maxsize=64)
def _ci_pattern(needle):
    """Компилиран, нечувствителен към регистъра израз за иглата (виж
    _ci_contains). Кешът е малък нарочно — иглите са търсенията на
    оператора, не произволен вход.

    Одит (04.10.2026, F12): иглата е вече сгъната (search_fold); всяко „i“
    в нея приема и „i“ + U+0307 в текста. С re.IGNORECASE Python и без това
    приравнява i/I/İ/ı — така дългият път съвпада с късия."""
    # Одит (21.10.2026, APPFIX-10): латинска буква приема и вариантите си с
    # диакритика (виж _ACCENT_CLASSES), „ss“ — и „ß“.
    parts, i = [], 0
    while i < len(needle):
        ch = needle[i]
        if ch == "s" and needle[i + 1:i + 2] == "s":
            parts.append("(?:\u00df|%s%s)" % (_ACCENT_CLASSES["s"], _ACCENT_CLASSES["s"]))
            i += 2
            continue
        parts.append(_ACCENT_CLASSES.get(ch) or re.escape(ch))
        if ch == "i":
            parts.append("\u0307?")
        i += 1
    return re.compile("".join(parts), re.IGNORECASE)


def _ci_contains(haystack, needle):
    """Одит (находка В7, висок риск): SQLite вградената LIKE/COLLATE
    NOCASE НЕ сгъва регистъра на кирилски букви (само ASCII A-Z/a-z) —
    търсене на „иван“ не намираше запазено „Иван“ навсякъде из
    приложението (документи, фактури, история на клиент, справочник
    материали). Python-ото `str.lower()` сгъва Unicode коректно (вкл.
    кирилица), затова регистрираме тази функция чрез
    sqlite3.Connection.create_function и я ползваме В SQL заявката вместо
    `LIKE '%...%'` — филтрирането пак се случва в SQLite (не пренасяме
    цялата таблица в Python), само сравнението на регистъра минава през
    правилната Unicode логика.

    `deterministic=True` при регистрацията е само подсказка за оптимизатора
    (позволява ползване в индекси/generated columns) — тук просто позволява
    на SQLite да третира резултата като чиста функция на входа, каквато е.

    Одит (05.09.2026, находка №10): `haystack.lower()` прави КОПИЕ на целия
    низ — а за колоната `data` това е цялото JSON тяло на документа (средно
    ~8 KB при 30 реда). За всеки ред, при всяко натискане на клавиш в
    търсачката. Профил на една заявка при 20 000 документа: 96 426
    извиквания на тази функция и 192 960 на `str.lower()` = **2 154 ms от
    2 807 ms**; заявката чете 170 MB от файла на базата (на мрежов диск —
    реален трафик).

    Регулярният израз с `re.IGNORECASE` търси НА МЯСТО, без да материализира
    обърнато копие, и спира при първото съвпадение. Unicode сгъването е
    същото (проверено: 14 734/14 734 еднакви резултата за „Прекъсвач“).
    Кешът пази компилирания израз между редовете — иглата е една и съща за
    цялата заявка.

    За КЪСИ низове (име/град на клиент) регексът е леко по-бавен от
    `in`, затова праг: под ~200 знака се ползва старият път."""
    if haystack is None or needle is None:
        return False
    needle = search_fold(needle)
    if len(haystack) < _CI_REGEX_MIN_HAYSTACK:
        return needle in search_fold(haystack)
    return _ci_pattern(needle).search(haystack) is not None


def _ci_lower(text):
    """Одит (16.08.2026, находка №15, регресия от 12.08 находка №5):
    SQLite вграденото `LOWER()` сгъва регистъра само за ASCII A-Z/a-z (виж
    _ci_contains по-горе за същото ограничение при LIKE) — потвърдено:
    `LOWER('Иван') == 'Иван'`, непроменено. „Групирай по клиент“
    (routes_documents.documents(), ORDER BY … LOWER(...) …) вече не
    сгъваше регистъра на кирилски имена на клиенти — документи на „Иван“
    и „иван“ спряха да излизат един до друг, макар преди SQL-базираната
    поправка на находка №5 (когато сортирането ставаше в Python с
    str.lower()) да излизаха. Регистрирана функция по същия модел като
    ci_contains — SQL заявката все още прави сортирането (не Python след
    LIMIT/OFFSET), само сравнението на регистъра минава по Unicode."""
    if text is None:
        return None
    return text.lower()


#: Одит (01.10.2026, O2): ключ в `settings` — базата е отваряна поне веднъж
#: през мрежов път, значи е СПОДЕЛЕНА и никой не бива да я връща в WAL.
SHARED_DB_KEY = "shared_db"

#: Пътищата, за които режимът на журнала вече е уреден в този процес.
_journal_settled = set()


def _setting_present(con, key):
    try:
        return con.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone() is not None
    except sqlite3.OperationalError:
        return False  # още няма схема (първо отваряне на нова база)


def _settle_journal_mode(con, file_was_new):
    """Одит (01.10.2026, O2): правилото — WAL само за база, отваряна
    единствено локално; веднъж отворена през мрежов път (флаг shared_db),
    всички ползват DELETE. Нова база става WAL само при създаването ѝ;
    режимът не се превключва при всяка връзка."""
    try:
        mode = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if not _USE_WAL:
            if not _setting_present(con, SHARED_DB_KEY):
                try:
                    con.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, '1')",
                                (SHARED_DB_KEY,))
                    con.commit()
                except sqlite3.OperationalError:
                    return  # схемата още я няма / базата е заета — пак при следваща връзка
            shared = True
        else:
            shared = _setting_present(con, SHARED_DB_KEY)
        if shared:
            if mode == "wal":
                mode = str(con.execute("PRAGMA journal_mode = DELETE").fetchone()[0]).lower()
                if mode == "wal":
                    # SQLite отказва смяната, докато има друга отворена връзка.
                    applog.log_warning(
                        "db.get_db", "споделената база още е в WAL (друга връзка е "
                        "отворена) — ще бъде опитано пак при следващо отваряне")
                    return
        elif mode != "wal" and file_was_new:
            con.execute("PRAGMA journal_mode = WAL")
        _journal_settled.add(DB_PATH)
    except sqlite3.OperationalError:
        pass  # файлова система без споделена памет, заета база и т.н.


#: Одит (07.10.2026): самовъзстановяване на пътя по време на работа — виж
#: _heal_db_path_if_moved.
_heal_lock = threading.Lock()
_HEAL_MARKER_CHECK_SECONDS = 30.0
_heal_state = {"checked_at": None}


def switch_db_path(new_path, reason=""):
    """Одит (07.10.2026): тази инсталация вече ползва `new_path` (същата
    база под другото име). Изричният db_path в конфигурацията на ТОЗИ
    компютър се обновява; база по подразбиране (без db_path) се намира сама
    при следващия старт (новото име е с предимство)."""
    global DB_PATH
    old = DB_PATH
    DB_PATH = new_path
    close_cached_connections()  # Одит (15.10.2026, PERF2-11): връзките към старото име
    _journal_settled.discard(old)
    if old in _audit_ready:  # същата база под новото име (одит 13.10.2026, S4)
        _audit_ready.add(new_path)
    index = sys.modules.get("search_index")
    if index is not None and getattr(index, "_ready_path", None) == old:
        index._ready_path = new_path  # същият файл, само името е друго
    try:
        custom = str(appconfig.load_config().get("db_path") or "").strip()
        if custom and legacy_migration.same_path(custom, old):
            appconfig.save_config({"db_path": new_path})
    except Exception:
        applog.log_exception("db.switch_db_path: db_path в конфигурацията не е обновен "
                             "(при следващия старт ще бъде намерен отново)")
    applog.log_warning("db.switch_db_path", "базата вече се отваря като %s (беше %s; %s)"
                       % (new_path, old, reason))


def _heal_db_path_if_moved():
    """Одит (07.10.2026): преди всяко отваряне — ако базата я няма под
    текущото име, а другото име в същата папка го има (администратор е
    преименувал споделената база от друг компютър), превключваме към него.
    Иначе sqlite3.connect би създал НОВА ПРАЗНА база под старото име.
    Евтино: един stat; бележката за преименуване (база, пресъздадена празна
    от стара версия) се проверява най-много веднъж на 30 сек."""
    path = DB_PATH
    if os.path.exists(path):
        if os.path.basename(path).lower() != legacy_migration.LEGACY_DB_NAME:
            return
        now = time.monotonic()
        last = _heal_state["checked_at"]
        if last is not None and now - last < _HEAL_MARKER_CHECK_SECONDS:
            return
        _heal_state["checked_at"] = now
        if not os.path.exists(os.path.join(os.path.dirname(path),
                                           legacy_migration.SHARED_RENAME_MARKER)):
            return
    with _heal_lock:
        if DB_PATH != path:
            return  # друга нишка вече превключи
        healed, reason = legacy_migration.heal_db_path(path)
        if healed:
            switch_db_path(healed, reason)


def get_db(pooled=False):
    """Нова връзка към базата (извикващият я затваря).

    Одит (15.10.2026, PERF2-11): pooled=True — връзката на ЗАЯВКА
    (appcore.get_db): същата SQLite връзка се преизползва между заявките,
    за да пази кеша си от страници (виж _RequestConnection)."""
    if pooled:
        return _checkout_request_connection()
    return _open_connection()


def _open_connection(check_same_thread=True):
    _heal_db_path_if_moved()
    db_dir = os.path.dirname(DB_PATH)
    if db_dir and not os.path.isdir(db_dir):
        raise DbFolderUnavailableError(
            N_("Папката за базата данни не съществува или мрежовият диск не е "
               "достъпен: %(folder)s — проверете пътя в „Системни настройки“."),
            folder=db_dir)
    settled = DB_PATH in _journal_settled
    file_was_new = not settled and (not os.path.exists(DB_PATH)
                                    or os.path.getsize(DB_PATH) == 0)
    # timeout=15 задава и SQLite busy_timeout-а (15000ms) на ниво Python
    # драйвер — заявка, заварила базата заключена от друга едновременна
    # връзка, изчаква вместо да гърми веднага с "database is locked".
    if check_same_thread:
        con = sqlite3.connect(DB_PATH, timeout=15)
    else:  # връзка за склада на заявките (PERF2-11)
        con = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA cache_size = -16384")
    con.create_function("ci_contains", 2, _ci_contains, deterministic=True)
    con.create_function("ci_lower", 1, _ci_lower, deterministic=True)
    con.create_function("ci_client_key", 1, client_match_key, deterministic=True)  # APPFIX-6
    if not settled:
        _settle_journal_mode(con, file_was_new)
    return con


# ---------------------------------------------------------------- кеш на връзките на заявките
# Одит (15.10.2026, PERF2-11): досега всяка заявка отваряше НОВА връзка —
# SQLite изграждаше наново схемата и кеша си от страници (/docs ~0.7 MB,
# /invoices ~1.7 MB четене на заявка; на мрежов диск — обмен по мрежата).
# Сега освободената връзка чака следващата заявка в малък общ склад (не по
# нишка: вграденият сървър пуска нова нишка за всяка заявка). Докато базата
# не е променяна, SQLite ползва кеша си; промяна от друга връзка/компютър
# той сам открива (WAL — wal-index, DELETE — броячът на промените в
# заглавката на файла) и изхвърля кеша.

#: Най-много толкова свободни връзки чакат (всяка с кеш до 16 MB).
POOL_MAX_IDLE = 3
#: Свободна връзка, неползвана толкова секунди, се затваря (под Windows
#: отворен файл не може да бъде преименуван/заменен от друг компютър).
POOL_IDLE_SECONDS = 30.0

_pool_lock = threading.Lock()
#: [(ключ, връзка, кога е освободена, в WAL ли е)] — последната е най-отгоре.
_pool = []
_pool_state = {"generation": 0, "reaper": None}

#: Основни SQLite кодове, след които връзката не се преизползва и (ако още
#: нищо не е минало) се отваря наново: IOERR, CORRUPT, CANTOPEN, PROTOCOL, NOTADB.
_BROKEN_SQLITE_CODES = frozenset((10, 11, 14, 15, 26))
_BROKEN_MESSAGES = ("disk i/o error", "malformed", "not a database", "unable to open",
                    "readonly database")


def _db_file_key(path):
    """Самоличност на файла на базата: пътят + устройство/inode (под Windows
    os.stat дава серийния номер на тома и индекса на файла). Възстановяване,
    преименуване или нов файл под същото име дават друг ключ → нова връзка.
    Част от ключа е и sqlite3.connect: подменен (тестовете така следят
    заявките) — старите връзки не се преизползват.
    None — файлът липсва/празен (тогава връзка не се преизползва)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not st.st_size:
        return None
    return (path, st.st_dev, st.st_ino, sqlite3.connect)


def _is_broken_connection_error(exc):
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None and (code & 0xFF) in _BROKEN_SQLITE_CODES:
        return True
    if code is not None and code == 1032:  # SQLITE_READONLY_DBMOVED
        return True
    text = str(exc).lower()
    return any(m in text for m in _BROKEN_MESSAGES)


def _close_quietly(con):
    try:
        con.close()
    except Exception:  # nosec B110 -- затваряне на ненужна връзка; грешката не е важна
        pass


def _new_pooled_raw():
    """(сурова връзка, ключ, в WAL ли е) — нова връзка, годна за ползване от
    друга нишка (никога от две едновременно: складът я дава на една заявка)."""
    con = _open_connection(check_same_thread=False)
    try:
        wal = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
    except sqlite3.Error:
        _close_quietly(con)
        raise
    return con, _db_file_key(DB_PATH), wal


def _checkout_request_connection():
    _heal_db_path_if_moved()
    path = DB_PATH
    key = _db_file_key(path)
    reused, stale = None, []
    now = time.monotonic()
    with _pool_lock:
        generation = _pool_state["generation"]
        keep = []
        for entry in _pool:
            if entry[0] != key or now - entry[2] >= POOL_IDLE_SECONDS:
                stale.append(entry[1])
            else:
                keep.append(entry)
        if keep:
            reused = keep.pop()
        _pool[:] = keep
    for con in stale:
        _close_quietly(con)
    if reused is not None:
        return _RequestConnection(reused[1], key, generation, reused=True, wal=reused[3])
    if key is None or path not in _journal_settled:
        # Нова/липсваща база или неуреден режим на журнала — както досега:
        # отделна връзка, затваря се в края на заявката.
        return _RequestConnection(_open_connection(), None, generation, reused=False)
    con, key, wal = _new_pooled_raw()
    return _RequestConnection(con, key, generation, reused=False, wal=wal)


def _release_to_pool(con, key, generation, wal):
    """Връща чиста (без транзакция) връзка в склада или я затваря (ключът се
    проверява при следващото вземане)."""
    with _pool_lock:
        if generation == _pool_state["generation"] and len(_pool) < POOL_MAX_IDLE:
            _pool.append((key, con, time.monotonic(), wal))
            _ensure_pool_reaper()
            return
    _close_quietly(con)


def _ensure_pool_reaper():
    """Извиква се под _pool_lock: фонов таймер затваря застоялите връзки."""
    timer = _pool_state["reaper"]
    if timer is not None and timer.is_alive():
        return
    timer = threading.Timer(POOL_IDLE_SECONDS / 2.0, _reap_idle_connections)
    timer.daemon = True
    _pool_state["reaper"] = timer
    timer.start()


def _reap_idle_connections():
    now = time.monotonic()
    with _pool_lock:
        _pool_state["reaper"] = None
        # „>=“: часовникът на Windows е на стъпки ~15.6 ms — при 0 s престой
        # разликата е точно 0 и „>“ никога не би затворил връзката.
        old = [e for e in _pool if now - e[2] >= POOL_IDLE_SECONDS]
        _pool[:] = [e for e in _pool if now - e[2] < POOL_IDLE_SECONDS]
        if _pool:
            _ensure_pool_reaper()
    for entry in old:
        _close_quietly(entry[1])


def close_cached_connections():
    """Одит (15.10.2026, PERF2-11): затваря всички свободни връзки от склада;
    заетите (заявки в момента) се затварят при освобождаването си. Да се вика
    ПРЕДИ преместване/замяна/изтриване на файла на базата (под Windows
    отворена връзка спира os.replace). Връща броя затворени."""
    with _pool_lock:
        _pool_state["generation"] += 1
        idle = [e[1] for e in _pool]
        _pool[:] = []
    for con in idle:
        _close_quietly(con)
    return len(idle)


atexit.register(close_cached_connections)


def _is_begin(sql):
    return isinstance(sql, str) and sql.lstrip()[:5].upper() == "BEGIN"


class _RequestConnection:
    """Одит (15.10.2026, PERF2-11): връзката на една заявка (appcore.get_db).
    Предава всичко на SQLite връзката; close() не я затваря, а я връща в
    склада — без отворена транзакция (rollback, както би направило
    затварянето), без недочетени заявки (държат споделен катинар) и с
    първоначалните настройки. След close() обектът е негоден, както
    затворена връзка (sqlite3.ProgrammingError).

    Връзка с грешка от счупена връзка (I/O, повреден файл, …) не се връща в
    склада; ако преизползвана връзка гръмне още на ПЪРВАТА заявка (напр.
    мрежовият диск е бил прекъснат), се отваря нова и заявката се повтаря."""

    __slots__ = ("_con", "_key", "_generation", "_reused", "_broken", "_cursors",
                 "_verified", "_replay", "_wal")

    def __init__(self, con, key, generation, reused, wal=False):
        object.__setattr__(self, "_con", con)
        object.__setattr__(self, "_wal", wal)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_generation", generation)
        object.__setattr__(self, "_reused", reused)
        object.__setattr__(self, "_broken", False)
        object.__setattr__(self, "_cursors", [])
        object.__setattr__(self, "_verified", False)
        object.__setattr__(self, "_replay", [])

    # -- вътрешни
    def _live(self):
        con = self._con
        if con is None:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return con

    def _run(self, method, sql, args):
        con = self._live()
        try:
            try:
                cur = getattr(con, method)(sql, *args)
            except sqlite3.DatabaseError as exc:
                if not (self._reused and not self._verified
                        and _is_broken_connection_error(exc)):
                    raise
                cur = getattr(self._reopen(), method)(sql, *args)
        except sqlite3.DatabaseError as exc:
            if not isinstance(exc, sqlite3.IntegrityError):
                object.__setattr__(self, "_broken", True)
            raise
        if not self._verified:
            if _is_begin(sql):
                self._replay.append(sql)
            else:
                object.__setattr__(self, "_verified", True)
        self._cursors.append(weakref.ref(cur))
        return cur

    def _reopen(self):
        applog.log_warning_throttled("db.pool_reopen", "db._RequestConnection",
                                     "преизползваната връзка към базата е негодна — "
                                     "отваря се нова")
        _close_quietly(self._con)
        object.__setattr__(self, "_con", None)
        con, key, wal = _new_pooled_raw()
        object.__setattr__(self, "_con", con)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_wal", wal)
        object.__setattr__(self, "_reused", False)
        for sql in self._replay:
            con.execute(sql)
        return con

    def _guard(self, method):
        try:
            return getattr(self._live(), method)()
        except sqlite3.DatabaseError:
            object.__setattr__(self, "_broken", True)
            raise

    # -- публичният интерфейс на sqlite3.Connection, ползван от програмата
    def execute(self, sql, parameters=()):
        return self._run("execute", sql, (parameters,))

    def executemany(self, sql, seq_of_parameters):
        return self._run("executemany", sql, (seq_of_parameters,))

    def executescript(self, sql_script):
        return self._run("executescript", sql_script, ())

    def cursor(self, *args, **kwargs):
        cur = self._live().cursor(*args, **kwargs)
        object.__setattr__(self, "_verified", True)  # заявките през курсора не се повтарят
        self._cursors.append(weakref.ref(cur))
        return cur

    def commit(self):
        return self._guard("commit")

    def rollback(self):
        return self._guard("rollback")

    @property
    def in_transaction(self):
        return self._live().in_transaction

    @property
    def row_factory(self):
        return self._live().row_factory

    @row_factory.setter
    def row_factory(self, value):
        self._live().row_factory = value

    def __getattr__(self, name):
        return getattr(self._live(), name)

    def __setattr__(self, name, value):
        setattr(self._live(), name, value)

    def __enter__(self):
        self._live().__enter__()
        return self

    def __exit__(self, *exc):
        return self._live().__exit__(*exc)

    def close(self):
        con = self._con
        if con is None:
            return
        object.__setattr__(self, "_con", None)
        ok = not self._broken and self._key is not None
        if ok:
            try:
                for ref in self._cursors:
                    cur = ref()
                    if cur is not None:
                        cur.close()
                if con.in_transaction:
                    con.rollback()
                con.row_factory = sqlite3.Row
                con.set_trace_callback(None)
                con.execute("PRAGMA busy_timeout = 15000")
                con.execute("PRAGMA foreign_keys = ON")
                if self._wal and _setting_present(con, SHARED_DB_KEY):
                    # Друг компютър вече отваря базата през мрежата и чака да я
                    # превключи в DELETE — SQLite го позволява само без други
                    # отворени връзки: от тук нататък връзка на заявка, както преди.
                    ok = False
                    close_cached_connections()
            except sqlite3.Error:
                ok = False
        self._cursors.clear()
        if ok:
            _release_to_pool(con, self._key, self._generation, self._wal)
        else:
            _close_quietly(con)


#: Одит (01.10.2026, O9): под толкова свободни байта на тома с базата I/O
#: грешката се приема за „пълен диск“ (в WAL пълният диск идва като
#: SQLITE_IOERR_SHMSIZE „disk I/O error“, не като SQLITE_FULL).
_DISK_NEARLY_FULL_BYTES = 1024 * 1024


def _free_bytes(path):
    try:
        import shutil
        return shutil.disk_usage(os.path.dirname(os.path.abspath(path)) or ".").free
    except OSError:
        return None


def is_disk_full_error(exc):
    """Одит (01.10.2026, O9): истина, ако грешката на SQLite е заради пълен
    диск на тома с базата — SQLITE_FULL, или I/O грешка при почти нулево
    свободно място. За страницата за грешка (текст „освободете място“
    вместо подвеждащото „проверете мрежата“)."""
    if not isinstance(exc, sqlite3.Error):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if (code is not None and code & 0xFF == 13) or "disk is full" in str(exc).lower():
        return True  # SQLITE_FULL
    if (code is not None and code & 0xFF == 10) or "disk i/o error" in str(exc).lower():
        free = _free_bytes(DB_PATH)
        return free is not None and free < _DISK_NEARLY_FULL_BYTES
    return False


def disk_space_warning():
    """Одит (01.10.2026, O9): None или {"free": байтове, "needed": байтове},
    когато свободното място на тома с базата е под 2× размера ѝ (с -wal) —
    за предупреждение в панела за архив, преди дискът да се напълни."""
    size = 0
    for suffix in ("", "-wal"):
        try:
            size += os.path.getsize(DB_PATH + suffix)
        except OSError:
            pass
    free = _free_bytes(DB_PATH)
    if not size or free is None or free >= 2 * size:
        return None
    return {"free": free, "needed": 2 * size}


def _harden_secret_key_permissions():
    """0600 (четене/запис само за собственика) върху .secret_key.

    Одит (12.08.2026, находка №1, критична): този файл преди тази поправка се
    „заздравяваше“ (`os.chmod`) САМО в клона, в който се създава за първи
    път — за вече съществуващ файл (всяка инсталация, обновена от
    по-стара версия, или файл, възстановен от архив) правата никога не се
    проверяваха/коригираха повторно. Потвърдено с PoC: файл с
    подразбиращи се права на ОС (обичайно четим и от други локални
    потребители) позволява на всеки друг локален акаунт да прочете ключа
    и да подпише произволна сесийна бисквитка (вкл. role=admin) без да
    знае никаква парола — пълно поемане на администраторски акаунт.

    Затова сега се извиква безусловно при ВСЯКО извикване на
    get_secret_key(), не само при създаване — „заздравява“ и вече
    съществуващи файлове от по-стари инсталации."""
    try:
        os.chmod(SECRET_PATH, 0o600)
    except OSError:
        pass  # напр. файлова система без POSIX права (FAT/exFAT на Windows)


#: Одит (26.09.2026, находка №4): под тази дължина ключът се счита за
#: повреден (генерираният е 64 hex символа — secrets.token_hex(32)).
_MIN_SECRET_KEY_LEN = 16


def _read_secret_key():
    """Съдържанието на .secret_key или "" при празен/негоден файл.

    Одит (01.10.2026, R6): грешка при ЧЕТЕНЕ (OSError — заключен файл под
    Windows, прекъсване на SMB) се хвърля нагоре, а не се смесва с „празен“."""
    try:
        with open(SECRET_PATH, "r", encoding="utf-8") as f:
            key = f.read().strip()
    except UnicodeDecodeError:
        return ""
    return key if len(key) >= _MIN_SECRET_KEY_LEN else ""


def _repair_secret_key():
    """Презаписва негоден .secret_key атомарно с нов ключ; връща ключа, който
    реално е във файла след това (или None при неуспех)."""
    import tempfile
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".secret_key_", suffix=".tmp",
                                   dir=os.path.dirname(SECRET_PATH) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, SECRET_PATH)
        tmp = None
    except OSError:
        applog.log_exception("db.get_secret_key: неуспешна поправка на %s" % SECRET_PATH)
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return None
    _harden_secret_key_permissions()
    applog.log_warning("db.get_secret_key",
                       "тайният ключ %s беше празен/повреден — записан е нов"
                       % SECRET_PATH)
    try:
        return _read_secret_key() or None
    except OSError:
        return None


def get_secret_key():
    """Постоянен таен ключ за сесиите, пази се във файл до базата.

    Одит (31.08.2026, находка №14): създаването е АТОМАРНО. Досега беше
    `os.path.exists` → `token_hex` → `open(..., "w")` — три отделни стъпки.
    При документирания сценарий „сложи .exe-то в споделената папка и всички
    го пускат оттам“ (виж коментара в началото на модула) `SECRET_PATH` е
    ОБЩ файл. Два компютъра при първи старт минаваха проверката
    едновременно, всеки записваше СВОЙ ключ и вторият презаписваше първия.
    Първият продължаваше да подписва бисквитки с ключ, който във файла вече
    го няма — след негов рестарт всички негови сесии се отхвърляха и
    потребителите изхвърчаха по средата на попълвана форма, без съобщение.

    `O_CREAT | O_EXCL` дава файла само на ЕДИН от кандидатите; останалите
    получават `FileExistsError` и просто прочитат вече записания ключ.
    """
    unreadable = False
    for attempt in range(8):
        if os.path.exists(SECRET_PATH):
            try:
                key = _read_secret_key()
            except OSError:
                # Одит (01.10.2026, R6): временно нечетим (заключен) файл НЕ е
                # повреден — изчакваме, вместо да го „поправим“ с нов ключ.
                unreadable = True
                time.sleep(0.05 * (attempt + 1))
                continue
            unreadable = False
            if key:
                _harden_secret_key_permissions()
                return key
        candidate = secrets.token_hex(32)
        try:
            fd = os.open(SECRET_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            # Друг процес спечели надпреварата (или файлът е бил празен и
            # още се пише) — завъртаме отново и го прочитаме.
            time.sleep(0.05)
            continue
        except OSError:
            unreadable = True
            time.sleep(0.05 * (attempt + 1))
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(candidate)
            f.flush()
            os.fsync(f.fileno())
        _harden_secret_key_permissions()
        return candidate
    # Одит (26.09.2026, находка №4): файлът съществува, но е празен/негоден
    # и след всички опити — поправяме го атомарно. Одит (01.10.2026, R6): само
    # ако реално СЕ ЧЕТЕ като празен; нечетим файл не се презаписва (иначе
    # всички в мрежата губят сесиите си).
    if not unreadable:
        key = _repair_secret_key()
        if key:
            return key
    # Крайно рядко: файлът не може нито да се прочете, нито да се поправи.
    # По-добре ключ само за този процес, отколкото програма, която не стартира.
    applog.log_warning(
        "db.get_secret_key",
        "тайният ключ %s не може да бъде прочетен или създаден — ползвам "
        "временен ключ само за този процес (сесиите ще паднат при рестарт)"
        % SECRET_PATH)
    return secrets.token_hex(32)


def _ensure_column(con, table, column, coldef):
    """Добавя колона към вече съществуваща таблица, ако липсва.

    `CREATE TABLE IF NOT EXISTS` (виж SCHEMA по-горе) създава новите колони
    само за чисто нови инсталации — при вече съществуваща таблица (стара
    база данни на терен) е no-op и колоната никога не се появява, което би
    счупило всяка заявка, която я очаква. Помощна функция за миграционни
    стъпки по-долу (виж MIGRATIONS/_apply_migrations).

    Имената на таблица/колона идват само от хардкоднати повиквания в кода
    по-долу (никога от потребителски вход), затова директното им вграждане
    в SQL низа тук е безопасно (както другаде в модула, напр. IN (...) в
    get_unload_points_map).
    """
    cols = [r["name"] for r in con.execute("PRAGMA table_info(%s)" % table)]
    if column not in cols:
        try:
            con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, coldef))
        except sqlite3.OperationalError as exc:
            # Одит (находка К7): check-then-act без обща транзакция — в
            # мрежов режим няколко компютъра могат да стартират програмата
            # почти едновременно, всички да прочетат "колоната липсва" ПРЕДИ
            # който и да е от тях да е изпълнил ALTER TABLE, и после всички
            # да опитат да я добавят. _apply_migrations по-долу вече обгражда
            # ЦЯЛАТА миграционна стъпка в BEGIN IMMEDIATE (сериализира
            # едновременните опити), но тази проверка остава като втора
            # линия защита за случая, в който колоната вече е добавена от
            # друга връзка между PRAGMA table_info и самия ALTER TABLE тук
            # (напр. чужда транзакция, извън тази функция).
            if "duplicate column name" not in str(exc).lower():
                raise


# ---------------------------------------------------------------------- миграции
# CREATE TABLE/INDEX IF NOT EXISTS (в SCHEMA по-горе) покрива само чисто
# нови инсталации — промяна по вече съществуваща таблица (нова колона,
# презапълване на данни и т.н.) за инсталации на терен изисква изрична,
# подредена, ИДЕМПОТЕНТНА стъпка тук. `PRAGMA user_version` пази в самия
# .db файл номера на последно приложената стъпка — при отваряне на база от
# по-стара версия на програмата, само НЕПРИЛОЖЕНИТЕ стъпки (по ред) се
# изпълняват; при чисто нова база SCHEMA вече създава всичко в найновия си
# вид, но стъпките пак минават безобидно (затова всяка трябва да е
# идемпотентна — обичайно чрез _ensure_column/"IF NOT EXISTS").
#: Одит (13.10.2026, S6): ЕДИНСТВЕНИЯТ списък с полетата за „името на
#: клиента“ по приоритет (получател → приемащ → клиент → получател на
#: декларацията за двойна употреба, F7 от 04.10.2026) — от него се строят и
#: SQL изразът по-долу (миграцията и тригерите на documents.client_name), и
#: client_export.resolve_client_name (папките/имената на файловете).
CLIENT_NAME_FIELDS = ("consignee_name", "receiver_name", "client_name", "dest_name")
#: Одит (05.09.2026, находка №11): изразът за „името на клиента“ — написан
#: веднъж тук, защото го ползват и миграцията, и двата тригера, които
#: поддържат колоната актуална. Празно/само интервали поле се прескача.
_CLIENT_NAME_EXPR_TMPL = (
    "COALESCE("
    + "".join("NULLIF(TRIM(CASE WHEN json_valid({0}data) THEN json_extract({0}data,'$.%s') END),'')," % f
              for f in CLIENT_NAME_FIELDS)
    + "'')"
)
_CLIENT_NAME_EXPR_SELF = _CLIENT_NAME_EXPR_TMPL.format("")
_CLIENT_NAME_EXPR_NEW = _CLIENT_NAME_EXPR_TMPL.format("NEW.")

MIGRATIONS = []


def _migration(func):
    """Декоратор: регистрира функция като поредната миграционна стъпка,
    по реда на дефиниране в кода (номерът ѝ = позицията ѝ в MIGRATIONS,
    започвайки от 1) — НЕ преименувайте/пренареждайте съществуващи стъпки,
    само добавяйте нови в края."""
    MIGRATIONS.append(func)
    return func


@_migration
def _m001_must_change_password(con):
    """Добавена в поправката по сигурността C1 (задължителна смяна на
    паролата за фабричния admin/admin123 и за пароли, зададени от друг
    администратор) — виж app.py login()/change_password()."""
    _ensure_column(con, "users", "must_change_password", "INTEGER NOT NULL DEFAULT 0")


@_migration
def _m002_public_token(con):
    """Заявка: „всеки, който сканира с телефон баркода на някой от
    документите, да му се зареди директно документа, без да има нужда от
    домейна, който е в програмата“ — публичен, БЕЗ вход преглед през QR
    код на бланката (routes_documents.public_document_view), с отделен
    непредвидим `public_token` (виж коментара в SCHEMA по-горе за защо не
    се ползва `barcode`).

    _ensure_column не може да добави UNIQUE ограничение през ALTER TABLE
    (SQLite ограничение) — затова тук изричен CREATE UNIQUE INDEX за вече
    съществуващи бази (чисто новите вече го имат инлайн от SCHEMA; вторият
    индекс е безобиден при съвпадение, IF NOT EXISTS го прави идемпотентен
    и на всяко следващо стартиране).

    Съществуващите документи (издадени преди тази версия) нямат токен —
    попълва се тук еднократно за всеки от тях, за да могат и старите
    записи да получат работещ публичен адрес при следващ преглед/печат
    (самата хартия с QR кода се появява едва при следващо разпечатване,
    но самите данни в базата вече са готови за него)."""
    _ensure_column(con, "documents", "public_token", "TEXT")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_public_token"
               " ON documents(public_token)")
    rows = con.execute(
        "SELECT id FROM documents WHERE public_token IS NULL"
    ).fetchall()
    for row in rows:
        con.execute("UPDATE documents SET public_token = ? WHERE id = ?",
                   (secrets.token_hex(16), row["id"]))


@_migration
def _m003_client_alias(con):
    """Заявка: „добави за всеки клиент псевдоним в адресната книга и да
    излиза при избор от падащите менюта псевдонима“ — псевдоним (на
    английски/латиница по избор на оператора) за клиента, ползван (а) в
    падащите менюта за избор на клиент във формите (cmr/packing/pallet/
    waybill/dualuse/export_it — вижте _macros.client_select_options), и
    (б) в името на изтегляния PDF/Excel файл при износ на документ (вижте
    client_export._filename_alias) — за клиент с кирилско/дълго/неудобно
    за файлова система име (напр. с интервали/спец. знаци), псевдонимът
    дава кратко, стабилно, латинско име за файла (напр. „ACME“ вместо
    „Ей Си Ем И Инженеринг ООД“). По избор — празен низ по подразбиране,
    навсякъде другаде пада обратно към пълното име, ако не е попълнен."""
    _ensure_column(con, "clients", "alias", "TEXT NOT NULL DEFAULT ''")


@_migration
def _m004_document_number_unique(con):
    """Одит (12.08.2026, находка №13, средна): преди тази поправка
    `documents.number` нямаше НИКАКВО уникално ограничение на ниво база —
    само предупреждение (`_warn_if_number_already_used` в
    routes_documents.py), което ЧЕТЕ базата ПРЕДИ `save_document` да вземе
    писателския катинар. Двама служители, подаващи почти едновременно
    документ/фактура със същия ръчен номер, минаваха проверката и двамата
    (класически TOCTOU race) — записът позволяваше дублиран `number` за
    един и същ `doc_type`.

    Тази миграция добавя `CREATE UNIQUE INDEX` на (doc_type, number),
    което прави дублирането физически невъзможно на ниво SQLite (втората
    INSERT/транзакция гърми с IntegrityError вместо тихо да мине) —
    затваря race прозореца изцяло, не само стеснява го.

    Безопасно за вече съществуващи бази с ИСТОРИЧЕСКИ дублирани номера
    (напр. от преди тази версия, или легитимно сторниране/преиздаване със
    същия номер, което предупреждението по-горе изрично allow-ваше): ако
    CREATE UNIQUE INDEX би гръмнала заради съществуващ дубликат, тук НЕ
    спираме стартирането на програмата (а би било реален риск —
    ALTER/CREATE INDEX в същата миграционна транзакция като всичко
    останало) — вместо това логваме предупреждение с точния брой засегнати
    двойки и продължаваме БЕЗ индекса; migration остава маркирана като
    приложена (идемпотентна), затова индексът не се опитва отново на
    всяко следващо стартиране. Администраторът вижда предупреждението в
    applog и може да почисти историческите дубликати ръчно, след което
    следващият ъпдейт на програмата (нова миграционна стъпка) би могъл да
    добави индекса — засега `_warn_if_number_already_used` си остава
    активна като допълнителна (по-слаба) защита за именно тези бази."""
    dupes = con.execute(
        "SELECT doc_type, number, COUNT(*) AS c FROM documents"
        " GROUP BY doc_type, number HAVING c > 1"
    ).fetchall()
    if dupes:
        applog.log_warning(
            "db._m004_document_number_unique",
            "пропуснато добавяне на UNIQUE(doc_type, number) — намерени %d "
            "съществуващи дублирани двойки в documents (напр. %s/%s). "
            "Прегледайте ги ръчно; предупреждението при ръчно въвеждане на "
            "номер си остава активна защита междувременно." % (
                len(dupes), dupes[0]["doc_type"], dupes[0]["number"]),
        )
        return
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_type_number"
               " ON documents(doc_type, number)")


@_migration
def _m005_document_number_unique_per_year(con):
    """Одит (16.08.2026, находка №16, средна — страничен ефект от находка
    №13/_m004 по-горе): UNIQUE(doc_type, number) БЕЗ компонент „година“
    блокираше два реални, легитимни сценария:

    1. Годишно рестартираща номерация — практиката „номерацията започва
       отначало всяка година“ (ръчен номер „125“ през 2026 и пак „125“
       през 2027 за същия doc_type) се отхвърляше с подвеждащото „номерът
       е зает от друг документ“, макар да са в РАЗЛИЧНИ години.
    2. Празен ръчен номер пада към автоматичния формат `%04d/%d` (номер +
       година) на брояча за същия doc_type — ако оператор ПО-РАНО е
       въвел ръчно номер, съвпадащ буквално с бъдещ автоматичен низ
       (напр. „0005/2026“), броячът, стигайки до seq=5 ПРЕЗ СЪЩАТА 2026
       година, се сблъскваше с него.

    `documents.year` е ВИНАГИ годината, в която документът РЕАЛНО е
    записан (db.next_number по-горе я връща и я пазим дори при ръчен
    номер — вижте appcore.save_document) — НЕ се извлича от самия низ на
    номера, затова е надежден, независим компонент за индекса. Заменя
    предишния (doc_type, number) индекс с (doc_type, year, number) —
    същата защита от състезание при записване, само с правилния обхват:
    уникално В РАМКИТЕ на годината, не завинаги.

    Безопасно за вече съществуващи бази по същия начин като _m004 по-горе
    (виж докстринга ѝ) — исторически дублирани (doc_type, year, number)
    двойки НЕ спират стартирането, а само пропускат създаването на
    индекса с предупреждение в лога."""
    con.execute("DROP INDEX IF EXISTS idx_documents_type_number")
    dupes = con.execute(
        "SELECT doc_type, year, number, COUNT(*) AS c FROM documents"
        " GROUP BY doc_type, year, number HAVING c > 1"
    ).fetchall()
    if dupes:
        applog.log_warning(
            "db._m005_document_number_unique_per_year",
            "пропуснато добавяне на UNIQUE(doc_type, year, number) — намерени "
            "%d съществуващи дублирани двойки в documents (напр. %s/%s/%s). "
            "Прегледайте ги ръчно; предупреждението при ръчно въвеждане на "
            "номер си остава активна защита междувременно." % (
                len(dupes), dupes[0]["doc_type"], dupes[0]["year"], dupes[0]["number"]),
        )
        return
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_type_year_number"
               " ON documents(doc_type, year, number)")


@_migration
def _m006_document_version(con):
    """Одит (16.08.2026, находка №39, средна): преди тази поправка две
    едновременни редакции на СЪЩИЯ документ (напр. двама оператори,
    отворили едновременно старата версия на формата) просто се
    презаписваха взаимно — последният записал „печели“ тихо, без никакво
    предупреждение, а промените на първия изчезваха безследно.

    Добавя оптимистично заключване: `version` се увеличава с 1 при всяка
    успешна редакция (виж routes_documents.edit_document); формата носи
    версията, заредена при отварянето ѝ (скрито поле `edit_doc_version`
    — вижте всеки *_form.html), и при запис се сверява със ТЕКУЩАТА
    версия в базата — при разминаване (друг вече е записал междувременно)
    операторът получава ясно предупреждение вместо тихо презаписване."""
    _ensure_column(con, "documents", "version", "INTEGER NOT NULL DEFAULT 1")


@_migration
def _m007_session_epoch(con):
    """Одит (16.08.2026, находка №5, висока): appcore._session_user_
    deactivated_or_missing (виж находка В3) вече прекратява сесията, ако
    потребителят е деактивиран/изтрит — но НЕ и при обикновена смяна на
    паролата. Ако сесийна бисквитка е открадната (напр. споделен/публичен
    компютър, XSS в трета страна, физически достъп до отключено устройство)
    и собственикът реагира по единствения начин, който познава — смяна на
    паролата, — крадецът с вече открадната бисквитка преди тази поправка
    оставаше логнат НЕОГРАНИЧЕНО, защото auth решенията гледат само
    session["user_id"]/["role"], презаредени от users, а не някаква версия
    на паролата.

    `session_epoch` се увеличава с 1 при ВСЯКА смяна на паролата (собствена
    — routes_auth.change_password, или от администратор — routes_admin.
    admin_user_password); при вход session["session_epoch"] се запазва
    ТОЧНО каквато е БИЛА при издаването на текущата бисквитка. При всяка
    следваща заявка _session_user_deactivated_or_missing сверява със
    ТЕКУЩАТА стойност в базата — разминаване означава, че паролата е
    сменена СЛЕД издаването на тази бисквитка, и прекратява сесията."""
    _ensure_column(con, "users", "session_epoch", "INTEGER NOT NULL DEFAULT 0")


@_migration
def _m008_documents_created_at_index(con):
    """Одит (16.08.2026, находка №22, дребна): списъкът с документи/
    фактури (routes_documents.documents, routes_invoices.invoices_list) и
    таблото (routes_dashboard._dashboard_stats) филтрират по d.created_at
    при всяко зареждане — без индекс всяка от тези заявки е пълно
    сканиране на цялата таблица `documents`. Заедно с тази миграция вижте
    и промяната в самите заявки (routes_dashboard.py/routes_documents.py/
    routes_invoices.py): преди бяха обвити в `date(created_at) >= date(?)`
    — функция върху САМАТА КОЛОНА прави израза НЕ-sargable дори С индекс
    (SQLite не може да ползва индекс, ако трябва да изчисли функция за
    ВСЕКИ ред, преди да сравни) — затова индексът тук е полезен само СЛЕД
    като заявките вече сравняват directno върху текста на колоната."""
    con.execute("CREATE INDEX IF NOT EXISTS idx_documents_created_at"
               " ON documents(created_at)")


@_migration
def _m009_public_token_expiry(con):
    """Одит (19.08.2026, находка №20, средна): срок на публичния QR адрес.

    До тази миграция `/p/<token>` беше ВЕЧЕН и неотменяем: човек, сканирал
    бланката веднъж (шофьор, спедитор, външен склад), продължаваше да вижда
    документа — при това ЖИВО, включително всички по-късни редакции —
    завинаги. Единственият начин за отнемане на достъпа беше изтриване на
    целия документ.

    `public_token_expires_at` е TEXT (ISO дата-час, като всички останали
    времена в схемата). NULL означава „безсрочен“ — точно поведението на
    вече издадените документи, за да не спрем изведнъж QR кодове върху
    бланки, които вече са в движение при клиенти. Новите документи получават
    срок (виж appcore.save_document / PUBLIC_TOKEN_TTL_DAYS).
    Одит (15.10.2026, QR): функцията е спряна, колоната остава неизползвана."""
    _ensure_column(con, "documents", "public_token_expires_at", "TEXT")


#: Одит (22.08.2026, находка №6): ключът в `settings`, с който миграцията
#: _m010 съобщава на интерфейса, че е слял (и изтрил) редове от справочника
#: материали. Стойността е моментът на сливането; отсъствието на ключа
#: означава „няма непрочетено предупреждение“ — виж merged_materials_notice
#: и routes_materials.materials_list.
MATERIALS_MERGE_NOTICE_KEY = "materials_merge_notice"


@_migration
def _m010_materials_code_case_insensitive(con):
    """Одит (19.08.2026, находка №28б, средна): `materials.code` е PRIMARY
    KEY, а сравнението в SQLite е ТОЧНО — тоест „abc-77“ и „ABC-77“ живеят
    като ДВА отделни реда с потенциално различно тегло. Двата пътя за
    четене на справочника обаче се разминават: `materials.lookup` търси
    първо ТОЧНО съвпадение (връща реда, въведен ръчно), а
    `materials.lookup_many` пита с `UPPER(code) IN (…)` и слива вариантите
    в един речник (`by_upper[...] = r` — печели ПОСЛЕДНИЯТ прочетен ред).
    Резултат: един и същ код, попълнен веднъж ръчно и веднъж през Excel
    импорта, дава РАЗЛИЧНИ килограми в ЕДНА И СЪЩА фактура — а теглото
    отива на официална бланка и в митническия опаковъчен лист.

    Тук се събират вече съществуващите варианти по горен регистър (пази се
    НАЙ-СКОРО обновеният ред — той отразява последния зареден ценоразпис) и
    се добавя УНИКАЛЕН индекс по `UPPER(code)`, така че разминаването да е
    физически невъзможно занапред. Заедно с тази миграция виж и
    `materials.replace_catalog`, която вече обновява СЪЩЕСТВУВАЩИЯ ред при
    разлика само в регистъра, вместо да вмъква втори.

    Безопасно за вече съществуващи бази по СЪЩИЯ модел като _m004/_m005
    по-горе: ако индексът по някаква причина не може да се създаде, не
    спираме стартирането на програмата — логваме и продължаваме."""
    # Одит (22.08.2026, находка №6, средна) — ДВЕ поправки в тялото на тази
    # (иначе непроменена) стъпка:
    #
    # (а) Критерият „най-скоро обновеният“ на практика НЕ работеше.
    #     `updated_at` е DEFAULT datetime('now','localtime') — СЕКУНДНА
    #     точност, а типичният справочник е зареден с ЕДИН Excel импорт,
    #     тоест ВСИЧКИ редове носят една и съща стойност. При равенство
    #     решаваше единствено `rowid DESC`, тоест „последно вмъкнатият“ —
    #     напълно произволен избор по отношение на КАЧЕСТВОТО на данните.
    #     Оцелялото НЕТО ТЕГЛО отива на митническия опаковъчен лист.
    #     Сега при равен `updated_at` предпочитаме реда, който реално НОСИ
    #     информация (непразно тегло, после непразно описание) — празният
    #     ред е строго по-лош избор от попълнения при какъвто и да е
    #     сценарий. Чак накрая, ако и това е равно, остава `rowid DESC`
    #     („последният ред от файла надделява“ — същото правило като в
    #     materials.replace_catalog, вече като СЪЗНАТЕЛЕН избор, а не като
    #     единствен фактически критерий).
    #
    # (б) Изтриването беше необратимо и невидимо (виж
    #     materials_merged_backup в SCHEMA по-горе). Пазим копие на ВСИЧКИ
    #     варианти от всяка група ПРЕДИ DELETE и вдигаме флаг в `settings`,
    #     който раздел „Материали“ показва като видимо предупреждение (виж
    #     merged_materials_notice/routes_materials.materials_list).
    dupes = con.execute(
        "SELECT UPPER(code) AS u, COUNT(*) AS c FROM materials"
        " GROUP BY UPPER(code) HAVING c > 1"
    ).fetchall()
    weight_conflicts = 0
    for row in dupes:
        variants = con.execute(
            "SELECT code, description, net_weight, updated_at FROM materials"
            " WHERE UPPER(code) = ?"
            # (а): истинска подредба по полезност, не по случаен ред на вмъкване.
            " ORDER BY updated_at DESC,"
            "         CASE WHEN TRIM(net_weight) <> '' THEN 0 ELSE 1 END,"
            "         CASE WHEN TRIM(description) <> '' THEN 0 ELSE 1 END,"
            "         rowid DESC",
            (row["u"],),
        ).fetchall()
        if not variants:
            continue
        keep_code = variants[0]["code"]
        # По-опасният случай: вариантите носят РАЗЛИЧНО непразно тегло —
        # тогава сливането реално сменя число на официална бланка, а не
        # просто маха дублиран запис.
        weights = {(v["net_weight"] or "").strip() for v in variants}
        weights.discard("")
        conflict = 1 if len(weights) > 1 else 0
        weight_conflicts += conflict
        for v in variants:
            con.execute(
                "INSERT INTO materials_merged_backup"
                " (code_upper, code, description, net_weight, updated_at, kept,"
                "  weight_conflict) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (row["u"], v["code"], v["description"], v["net_weight"],
                 v["updated_at"], 1 if v["code"] == keep_code else 0, conflict),
            )
        con.execute("DELETE FROM materials WHERE UPPER(code) = ? AND code <> ?",
                    (row["u"], keep_code))
    if dupes:
        # (б): флагът в `settings` е ЕДИНСТВЕНОТО, което стига до очите на
        # оператора — редът в лога остава само за поддръжката.
        con.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (MATERIALS_MERGE_NOTICE_KEY,
             datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        applog.log_warning(
            "db._m010_materials_code_case_insensitive",
            "справочникът материали съдържаше %d кода в няколко варианта по "
            "регистър (напр. „%s“), от които %d с РАЗЛИЧНО нето тегло — оставен е "
            "по един ред за всеки, копие на всички варианти е запазено в "
            "materials_merged_backup, а раздел „Материали“ ще покаже "
            "предупреждение." % (len(dupes), dupes[0]["u"], weight_conflicts),
        )
    try:
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_materials_code_upper"
                    " ON materials(UPPER(code))")
    except sqlite3.OperationalError:
        # Много стар SQLite без индекси по израз — справочникът си остава
        # защитен от replace_catalog (нормализацията при зареждане).
        applog.log_warning(
            "db._m010_materials_code_case_insensitive",
            "този SQLite не поддържа уникален индекс по израз (UPPER(code)) — "
            "нормализацията при зареждане на справочника остава единствената защита")


@_migration
def _m011_documents_client_name(con):
    """Одит (05.09.2026, находка №11): постоянна, ИНДЕКСИРАНА колона с името
    на клиента.

    Три различни екрана вадеха това име от JSON тялото при всяко зареждане:

    * „Групирай по клиент“ — `ORDER BY` съдържаше израза ТРИ пъти, всяко
      копие правеше `json_valid` + до три `json_extract` върху цялата
      колона, после temp B-tree сортиране на целия резултат, за да се вземат
      100 реда. Измерено при 20 000 документа: 441 ms и 170 MB прочетени.
    * Таблото — четеше `data` на ВСЕКИ документ от месеца и броеше имената
      в Python (730 извиквания на `json.loads`, 20.8 MB). 176 ms.
    * Картата на клиент — `WHERE d.data LIKE '%име%'` върху JSON тялото:
      121–362 ms при топъл кеш, 2 576 ms при студен, 170 MB.

    При база на мрежов диск тези мегабайти са реален трафик при всяко
    отваряне на екран. Колоната ги сваля под 2 MB.

    Колоната е ОБИКНОВЕНА (не GENERATED), защото трябва да работи и на
    по-стар SQLite, а `documents.data` се пише само през save_document и
    редакцията — двете места я поддържат. Тригерите по-долу я поддържат и
    при директен UPDATE (напр. от миграция или ръчна поправка), за да не
    може да се разсинхронизира.

    Безопасно за вече съществуващи бази по същия модел като _m004/_m005:
    при невъзможност не спираме стартирането, а логваме."""
    cols = [r["name"] for r in con.execute("PRAGMA table_info(documents)")]
    if "client_name" not in cols:
        con.execute("ALTER TABLE documents ADD COLUMN client_name TEXT NOT NULL DEFAULT ''")
    con.execute("UPDATE documents SET client_name = "  # nosec B608 -- изразът е ЛИТЕРАЛНА константа (_CLIENT_NAME_EXPR_SELF), няма нито един външен низ
                + _CLIENT_NAME_EXPR_SELF)
    con.execute("CREATE INDEX IF NOT EXISTS idx_documents_client_name"
                " ON documents (client_name)")
    _create_client_name_triggers(con)


def _create_client_name_triggers(con):
    """Тригерите, които поддържат documents.client_name (виж _m011/_m012)."""
    for event in ("INSERT", "UPDATE OF data"):
        name = "trg_documents_client_name_%s" % event.split()[0].lower()
        con.execute("DROP TRIGGER IF EXISTS %s" % name)
        con.execute(
            "CREATE TRIGGER %s AFTER %s ON documents"  # nosec B608 -- и трите запълнителя идват от литерали в ТОЗИ файл (име, изградено от `event`, самият `event` от кортежа по-горе, и константата _CLIENT_NAME_EXPR_NEW); DDL не приема bound параметри за имена на тригери
            " BEGIN UPDATE documents SET client_name = %s WHERE id = NEW.id; END"
            % (name, event, _CLIENT_NAME_EXPR_NEW))


@_migration
def _m012_documents_client_name_dest_name(con):
    """Одит (04.10.2026, F7): изразът за името на клиента вече включва и
    `dest_name` (получателят в декларацията за двойна употреба). Тригерите
    се пресъздават с новия израз, а вече издадените декларации получават
    името си в колоната (само редовете с празно име — останалите не се
    променят от новото, последно по приоритет поле)."""
    _create_client_name_triggers(con)
    con.execute("UPDATE documents SET client_name = "  # nosec B608 -- изразът е ЛИТЕРАЛНА константа (_CLIENT_NAME_EXPR_SELF)
                + _CLIENT_NAME_EXPR_SELF + " WHERE client_name = ''")


@_migration
def _m013_app_instances(con):
    """Одит (07.10.2026): кои компютри с коя версия ползват базата — всяко
    копие се отчита при старт и най-много веднъж на INSTANCE_HEARTBEAT_SECONDS
    (record_instance). По него администраторът преименува споделената база
    само когато всички са с версия, която я намира и под новото име."""
    con.execute("CREATE TABLE IF NOT EXISTS app_instances ("
                " machine TEXT PRIMARY KEY, version TEXT, exe_name TEXT,"
                " last_seen TEXT)")


@_migration
def _m014_audit_log(con):
    """Одит (13.10.2026, S4): одитният дневник и в БАЗАТА — досега само във
    файла на всеки компютър (applog.log_audit), а при споделена база нямаше
    обща следа „кой какво направи“. Пише се от applog (фонова нишка, виж
    record_audit), показва се в „Одитен дневник“ (routes_admin.admin_audit)."""
    con.execute("CREATE TABLE IF NOT EXISTS audit_log ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,"
                " user_id INTEGER, username TEXT, ip TEXT, machine TEXT,"
                " action TEXT NOT NULL, detail TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_audit_log_at ON audit_log(at)")


# Заявка (06.11.2026, „Направи всичко“ от анализа на логистични програми):
# стъпки 15–19 са запазени по една за всяка група промени. Празна стъпка е
# безобидна (само вдига user_version); групата попълва тялото на своята.
@_migration
def _m015_shipment_status(con):
    """Група SHIP: статус на пратката, POD, разход/марж, CO2.

    Заявка (06.11.2026, SHIP): „пратката“ няма собствен ред — котва е ЧМР-то
    (без ЧМР — опаковъчният лист); shipment_status пази етапите (дата + кой),
    разхода (в евроцентове), CO2e и кеша на прихода; shipment_members —
    кои документи са в пратката (за значката в /docs, без търсене на ред);
    document_attachments.kind = 'pod' — сканираният подписан ЧМР/POD.
    Само нови таблици/колона — по-старите версии на споделената база не ги
    виждат и не ги пипат (виж shipment_status.py)."""
    con.execute("CREATE TABLE IF NOT EXISTS shipment_status ("
                " document_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,"
                " status TEXT NOT NULL DEFAULT 'draft',"
                " loaded_at TEXT, loaded_by INTEGER,"
                " delivered_at TEXT, delivered_by INTEGER,"
                " pod_at TEXT, pod_by INTEGER,"
                " invoiced_at TEXT, invoiced_by INTEGER,"
                " invoiced_auto INTEGER NOT NULL DEFAULT 0,"
                " transport_cost_cents INTEGER, other_cost_cents INTEGER,"
                " cost_note TEXT NOT NULL DEFAULT '',"
                " co2e_kg REAL,"
                " revenue_cents INTEGER, invoice_ids TEXT NOT NULL DEFAULT '',"
                " updated_at TEXT, updated_by INTEGER)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_shipment_status_status ON shipment_status(status)")
    con.execute("CREATE TABLE IF NOT EXISTS shipment_members ("
                " member_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,"
                " anchor_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_shipment_members_anchor"
                " ON shipment_members(anchor_id)")
    _ensure_column(con, "document_attachments", "kind", "TEXT NOT NULL DEFAULT ''")


@_migration
def _m016_parties(con):
    """Група PARTIES: превозвачи, поръчка за превоз, VIES, палетни сметки.

    Заявка (06.11.2026, PARTIES): регистър на превозвачите (carriers +
    камиони/ремаркета carrier_vehicles + шофьори carrier_drivers), палетна
    сметка (pallet_ledger — движения по клиент/превозвач; редовете от ЧМР се
    презаписват при всеки запис на документа, ръчните корекции са source=
    'manual') и кешираният резултат от проверката във VIES (колоните vies_*
    на клиентите, клиентите за фактури и превозвачите). Само нови таблици и
    колони — по-старите версии на споделената база не ги виждат (виж
    carriers.py, pallet_ledger.py, vies.py)."""
    con.execute("CREATE TABLE IF NOT EXISTS carriers ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " name TEXT NOT NULL,"
                " vat TEXT NOT NULL DEFAULT '', eori TEXT NOT NULL DEFAULT '',"
                " address TEXT NOT NULL DEFAULT '', postcode TEXT NOT NULL DEFAULT '',"
                " city TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '',"
                " contact TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',"
                " email TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',"
                " version INTEGER NOT NULL DEFAULT 1,"
                " created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),"
                " updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
    con.execute("CREATE TABLE IF NOT EXISTS carrier_vehicles ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " carrier_id INTEGER NOT NULL REFERENCES carriers(id) ON DELETE CASCADE,"
                " kind TEXT NOT NULL DEFAULT 'truck',"
                " plate TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',"
                " position INTEGER NOT NULL DEFAULT 0)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_carrier_vehicles_carrier"
                " ON carrier_vehicles(carrier_id, position)")
    con.execute("CREATE TABLE IF NOT EXISTS carrier_drivers ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " carrier_id INTEGER NOT NULL REFERENCES carriers(id) ON DELETE CASCADE,"
                " name TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',"
                " id_doc TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',"
                " position INTEGER NOT NULL DEFAULT 0)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_carrier_drivers_carrier"
                " ON carrier_drivers(carrier_id, position)")
    con.execute("CREATE TABLE IF NOT EXISTS pallet_ledger ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " entry_date TEXT NOT NULL DEFAULT (date('now','localtime')),"
                " party_kind TEXT NOT NULL,"
                " party_key TEXT NOT NULL,"
                " party_name TEXT NOT NULL DEFAULT '',"
                " client_id INTEGER REFERENCES clients(id) ON DELETE SET NULL,"
                " carrier_id INTEGER REFERENCES carriers(id) ON DELETE SET NULL,"
                " pallet_type TEXT NOT NULL DEFAULT 'EUR',"
                " given INTEGER NOT NULL DEFAULT 0,"
                " returned INTEGER NOT NULL DEFAULT 0,"
                " exchanged INTEGER NOT NULL DEFAULT 0,"
                " doc_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,"
                " doc_number TEXT NOT NULL DEFAULT '',"
                " source TEXT NOT NULL DEFAULT 'manual',"
                " note TEXT NOT NULL DEFAULT '',"
                " created_by INTEGER,"
                " created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
    con.execute("CREATE INDEX IF NOT EXISTS idx_pallet_ledger_party"
                " ON pallet_ledger(party_kind, party_key, entry_date)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_pallet_ledger_doc ON pallet_ledger(doc_id)")
    for table in ("clients", "invoice_clients", "carriers"):
        _ensure_column(con, table, "vies_vat", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(con, table, "vies_valid", "INTEGER")
        _ensure_column(con, table, "vies_name", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(con, table, "vies_address", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(con, table, "vies_checked_at", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(con, table, "vies_request_id", "TEXT NOT NULL DEFAULT ''")


@_migration
def _m017_address_book(con):
    """Група BOOK: единен адресник и глобално търсене."""
    # Заявка (06.11.2026, BOOK): незадължителна връзка „запис за фактури →
    # клиент от общата адресна книга“. Без FOREIGN KEY: по-стари версии
    # върху същата база не я знаят; изтрит клиент = просто „несвързан“
    # (address_book.py проверява наличието). Данните не се сливат.
    _ensure_column(con, "invoice_clients", "client_id", "INTEGER")
    con.execute("CREATE INDEX IF NOT EXISTS idx_invoice_clients_client_id"
                " ON invoice_clients(client_id)")


@_migration
def _m018_customs_data(con):
    """Група CUSTOMS: Норвегия, CN/TARIC, двойна употреба, Intrastat, eFTI."""
    # Заявка (06.11.2026, CUSTOMS): CN/TARIC код на материала в справочника
    # (8 или 10 цифри, виж customs.normalize_cn). Само нова колона — по-стари
    # версии на програмата върху същата база просто не я ползват.
    _ensure_column(con, "materials", "cn_code", "TEXT NOT NULL DEFAULT ''")


@_migration
def _m019_finance_export(con):
    """Група FIN: износ към счетоводството, е-фактура, имейл."""


@_migration
def _m020_invoice_import_cache(con):
    """Заявка (16.11.2026): „като се зареди файл от Excel във фактури да остава
    зареден и само да се избира съответната поръчка“ — последният качен файл
    (вече прочетените редове, не самият .xlsx) по потребител, за да се издават
    фактурите по поръчки една след друга без ново качване. Само нова таблица —
    по-старите версии на програмата не я ползват."""
    con.execute(
        "CREATE TABLE IF NOT EXISTS invoice_import_cache ("
        " user_id INTEGER PRIMARY KEY,"
        " filename TEXT NOT NULL DEFAULT '',"
        " uploaded_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),"
        " rows_json TEXT NOT NULL DEFAULT '[]',"
        " warnings_json TEXT NOT NULL DEFAULT '[]')")


def _apply_migrations(con):
    """Прилага непроменените миграционни стъпки — вижте MIGRATIONS/
    _migration по-горе за общото обяснение.

    Одит (находки К7/С13), две отделни поправки тук:

    1. **Конкурентност (К7)**: цялата поредица от неприложени стъпки сега
       минава в ЕДНА транзакция с BEGIN IMMEDIATE — взима писателски
       катинар ВЕДНАГА (както next_number по-долу), вместо всяка стъпка да
       работи с автоматично комитнати отделни заявки. Втори процес
       (реалистично: няколко компютъра, стартиращи почти едновременно
       програмата в мрежов режим), опитващ същото, изчаква на катинара
       (до busy_timeout-а от get_db) вместо да чете междинно състояние и да
       се опита да добави същата колона паралелно (_ensure_column вече има
       и собствена защита за duplicate column, но сериализирането тук е
       по-силната гаранция — предотвратява проблема, вместо само да
       преживява симптома му).

    2. **Защита от връщане назад (С13)**: PRAGMA user_version вече се
       записва само ако новата стойност е СТРОГО по-голяма от текущата.
       Преди тази поправка редът беше безусловен — стара версия на
       програмата (по-малко познати стъпки), пусната върху база, вече
       обновена от по-нова версия, би върнала user_version НАЗАД, а при
       следващото стартиране на актуалната версия миграциите след тази
       точка биха се опитали да се приложат повторно. Днешните стъпки са
       идемпотентни (безобидно), но е капан за първата бъдеща стъпка,
       която не е (напр. преизчисление/backfill с натрупващ ефект)."""
    own_transaction = not con.in_transaction
    if own_transaction:
        con.execute("BEGIN IMMEDIATE")
    try:
        applied = con.execute("PRAGMA user_version").fetchone()[0]
        for step_number, step in enumerate(MIGRATIONS, start=1):
            if step_number > applied:
                step(con)
        if MIGRATIONS and len(MIGRATIONS) > applied:
            # SQLite не поддържа bound параметри в PRAGMA — числото идва
            # само от len() тук (не от потребителски вход), безопасно е за
            # форматиране.
            con.execute("PRAGMA user_version = %d" % len(MIGRATIONS))
    except Exception:
        if own_transaction:
            con.rollback()
        raise
    else:
        if own_transaction:
            con.commit()


def unique_number_index_missing(con):
    """Одит (19.08.2026, находка №46, втора половина): истина ли е, че
    уникалният индекс (doc_type, year, number) все още липсва. Изнесено
    като самостоятелна функция, защото освен при старт въпросът се задава
    и от „Настройки“ (виж routes_settings.my_settings) — администраторът
    трябва да ВИДИ, че инсталацията работи без тази защита, а не само да
    има ред в лог файл, който потребител на .exe никога не отваря."""
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index'"
        " AND name='idx_documents_type_year_number'").fetchone() is None


def duplicate_number_rows(con, limit=20):
    """Дублираните (вид, година, номер) — причината индексът да липсва.
    Показват се на администратора, за да знае КОЕ точно да почисти
    (одит 19.08.2026, находка №46)."""
    return con.execute(
        "SELECT doc_type, year, number, COUNT(*) AS c FROM documents"
        " GROUP BY doc_type, year, number HAVING c > 1"
        " ORDER BY c DESC, year DESC, number LIMIT ?", (limit,)).fetchall()


def ensure_unique_number_index(con):
    """Одит (19.08.2026, находка №46): опитва да създаде липсващия уникален
    индекс (doc_type, year, number) при ВСЯКО стартиране, не само веднъж.

    Миграцията `_m005` съзнателно ПРОПУСКА индекса, ако в базата вече има
    исторически дубликати (за да не блокира стартирането) — но тя се
    изпълнява само веднъж и `user_version` остава 8 завинаги. Тоест след
    като администраторът почисти дубликатите, индексът НИКОГА не се
    опитваше отново: инсталацията оставаше трайно без защитата от
    състезание при записване, при това напълно тихо.

    Евтино е: `CREATE UNIQUE INDEX IF NOT EXISTS` при вече съществуващ
    индекс е no-op, а справката за дубликати минава по същия индекс.
    Връща True, ако индексът съществува след извикването."""
    if not unique_number_index_missing(con):
        return True
    dupes = duplicate_number_rows(con, limit=1000)
    if dupes:
        applog.log_warning(
            "db.ensure_unique_number_index",
            "уникалният индекс (doc_type, year, number) все още липсва — в "
            "базата има %d дублирани двойки (напр. %s/%s/%s). Индексът ще бъде "
            "създаден автоматично при следващото стартиране, след като бъдат "
            "почистени." % (len(dupes), dupes[0]["doc_type"], dupes[0]["year"],
                            dupes[0]["number"]))
        return False
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_type_year_number"
               " ON documents(doc_type, year, number)")
    con.commit()
    applog.log_warning(
        "db.ensure_unique_number_index",
        "уникалният индекс (doc_type, year, number) беше създаден допълнително "
        "— дублиранията, попречили при миграцията, вече са отстранени.")
    return True


def init_db():
    # Одит (01.09.2026, девети одит, находка №11): цялото тяло е в
    # try/finally, за да се затвори връзката (и с нея — да се пусне
    # писателският катинар) при ВСЯКА грешка, не само при успех.
    #
    # Без него: `con.commit()` накрая може да гръмне със SQLITE_BUSY, когато
    # друг компютър държи катинар върху мрежовата база — точно сценарият, за
    # който `_create_app_or_explain` съществува. Тогава транзакцията остава
    # активна с ВЗЕТ RESERVED катинар (INSERT OR IGNORE/save_settings вече са
    # писали), а изключението се пази в closure-а на `_db_unavailable`
    # (app.py) до края на процеса — значи и traceback-ът, и кадърът на
    # init_db, и обектът `con` остават живи, ref-count никога не стига до
    # нула и катинарът НЕ се пуска. Резултат: собственият процес блокира и
    # трите си повторни опита, И всеки друг компютър в мрежата, до ръчно
    # спиране — а потребителят на --windowed .exe вижда само страницата
    # „базата е недостъпна“, без представа че сам я държи.
    #
    # Същият клас е признат и покрит в next_number (находка №5 от 22.08:
    # „фоновите нишки викат db.get_db() изобщо без teardown“); init_db беше
    # останалата непокрита половина.
    #
    # Одит (01.10.2026, O1): насрочено възстановяване от архив се прави ПРЕДИ
    # първото отваряне на базата (app.py го вика и по-рано; това е защита).
    import backup
    backup.apply_pending_restore()
    con = get_db()
    try:
        _init_db_locked(con)
    finally:
        try:
            con.close()   # rollback на всяка недовършена транзакция
        except Exception:  # nosec B110 -- затварянето не бива да маскира
            pass           # истинската грешка, която ни е довела дотук


def _init_db_locked(con):
    """Тялото на init_db() — отделено, за да е гарантирано затварянето на
    връзката (виж try/finally там)."""
    con.executescript(SCHEMA)
    _apply_migrations(con)
    _audit_ready.add(DB_PATH)  # одит 13.10.2026, S4 — виж audit_ready
    ensure_unique_number_index(con)  # находка №46 — виж по-горе
    # Първоначален администраторски акаунт — паролата е публично позната
    # (документирана в README/release бележките), затова задължаваме смяна
    # ѝ веднага при първия вход (виж must_change_password по-горе).
    row = con.execute("SELECT COUNT(*) AS c FROM users").fetchone()
    if row["c"] == 0:
        # Одит (19.08.2026, находка №22): `INSERT OR IGNORE`, не гол INSERT.
        # Тази проверка-и-вмъкване е ИЗВЪН транзакцията на _apply_migrations,
        # тоест при първи старт на няколко компютъра едновременно срещу обща
        # (мрежова) чисто нова база всички виждат count=0 и всички опитват
        # да вмъкнат 'admin'. Проверено с изпълнение: от 5 синхронно
        # стартирани процеса 1 успяваше, а 4 умираха с
        # „UNIQUE constraint failed: users.username“ — тоест програмата
        # изобщо не стартираше на 4 от 5 машини, при това в компилирания
        # .exe без прозорец и без съобщение (само traceback в
        # ph_startup*.log, до v3.79 — pacho_startup.log). Загубилият състезанието просто не прави нищо —
        # редът вече съществува, което е точно желаният краен резултат.
        con.execute(
            "INSERT OR IGNORE INTO users"
            " (username, password_hash, full_name, role, active, must_change_password)"
            " VALUES (?, ?, ?, 'admin', 1, 1)",
            ("admin", generate_password_hash("admin123"), "Администратор"),
        )
    else:
        # Съществуваща база (обновяване от по-стара версия): ако акаунтът
        # 'admin' все още ползва точно фабричната парола 'admin123', я
        # задължаваме за смяна и тук — не само при чисто нова инсталация.
        # Не пипаме останалите потребители: те може вече да са я сменили и
        # нямаме как да различим "все още admin123" от "нарочно избрана
        # проста парола" без да проверим точно тази известна стойност.
        admin_row = con.execute(
            "SELECT id, password_hash FROM users WHERE username = 'admin'"
        ).fetchone()
        if admin_row and check_password_hash(admin_row["password_hash"], "admin123"):
            con.execute(
                "UPDATE users SET must_change_password = 1 WHERE id = ?",
                (admin_row["id"],),
            )
    # Данни на фирмата изпращач по подразбиране (само при чисто нова база —
    # редактируеми по-късно от „Фирма изпращач“). Взети от реални документи
    # на фирмата (ЧМР и декларация за двойна употреба).
    settings_row = con.execute("SELECT COUNT(*) AS c FROM settings").fetchone()
    if settings_row["c"] == 0:
        save_settings(con, {
            "sender_name": "ББС - България ООД / BBS Bulgaria Ltd",
            "sender_address": "ул. Георги Димитров 47",
            "sender_city": "Яворец",
            "sender_postcode": "5334",
            "sender_country": "България",
            "sender_eik": "205284599",
            "sender_vat": "",
            "sender_phone": "",
            "sender_email": "",
            "sender_person": "",
            # Английска версия на данните на фирмата (по избор — редактируема
            # от „Фирма изпращач“) — за БГ/EN превключвателя при попълване на
            # „Изпращач“ в нов документ (виж routes_documents._apply_sender_lang).
            # Взето директно от вече съществуващото двуезично sender_name по-горе.
            "sender_name_en": "BBS Bulgaria Ltd",
            "sender_address_en": "47 Georgi Dimitrov Str.",
            "sender_city_en": "Yavorets",
            "sender_country_en": "Bulgaria",
        })
    con.commit()
    # Затварянето вече е в `finally` на init_db (находка №11) — тук не се
    # прави, за да не се затваря два пъти по успешния път.


def next_number(con, doc_type, max_retries=8):
    """Следващ пореден номер за типа документ в текущата година.

    Годината се взима автоматично от системната дата, така че всяка нова
    година номерацията започва отначало от 0001.
    Връща (number, year, seq, barcode), напр. ('0001/2026', 2026, 1,
    'CMR-07082026-0001') — заявка: „в баркодовете... да се съдържа и
    датата“ — баркодът вече носи ПЪЛНАТА дата на издаване (ДДММГГГГ,
    системната дата към момента на извикването), не само годината, както
    преди. `number`/годишният брояч в `counters` остават непроменени
    (само по година, не по ден) — влияе единствено на съдържанието на
    самия баркод.

    АТОМАРНОСТ (поправка на находка H6): предишната версия правеше
    SELECT last, после UPDATE last+1 без изрична заключваща транзакция —
    две едновременни заявки (реалистично в мрежов режим с няколко
    служители) можеха и двете да прочетат същия "last" ПРЕДИ което и да е
    от двете да commit-не своя UPDATE, да изчислят еднакъв следващ номер,
    и втората да загуби документа си при INSERT (UNIQUE(barcode) гърми).

    Тук изрично започваме транзакцията с BEGIN IMMEDIATE (ако тази връзка
    вече не е в транзакция — виж own_transaction по-долу), което взима
    писателски (RESERVED) катинар ВЕДНАГА, преди SELECT-а. Втора успоредна
    връзka, опитваща се да направи същото, изчаква (до timeout-а на
    връзката — виж get_db) вместо да чете остарялата стойност едновременно.
    При "database is locked"/"busy" грешка пробваме отново с кратка пауза,
    вместо да губим документа на потребителя.

    Транзакцията, започната тук, НЕ се commit-ва в тази функция — тя
    продължава в извикващия код (напр. save_document прави INSERT INTO
    documents на СЪЩАТА връзка и commit-ва накрая), за да остане "запази
    номер + запази документ" една неделима операция, както досега."""
    if doc_type not in DOC_TYPES:
        raise ValueError("Непознат тип документ: %r" % doc_type)
    # Одит (01.10.2026, O5): ОБЩОТО чакане е ограничено (преди 8 опита × 15 с
    # busy_timeout = 2 мин. пред замръзнал екран), после — страницата „заета“.
    deadline = time.monotonic() + _NUMBER_BUSY_BUDGET_SECONDS
    try:
        original_timeout = con.execute("PRAGMA busy_timeout").fetchone()[0]
    except sqlite3.Error:
        original_timeout = None
    try:
        return _next_number_attempts(con, doc_type, max_retries, deadline)
    finally:
        if original_timeout is not None:
            try:
                con.execute("PRAGMA busy_timeout = %d" % int(original_timeout))
            except sqlite3.Error:
                pass


def _next_number_attempts(con, doc_type, max_retries, deadline):
    last_exc = None
    for attempt in range(max_retries):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        con.execute("PRAGMA busy_timeout = %d" % max(1, int(remaining * 1000)))
        # Одит (16.08.2026, находка №35, дребна): преди тази поправка
        # `today = date.today()` се изчисляваше ЕДИНСТВЕН ПЪТ, ПРЕДИ целия
        # цикъл за повторни опити — при "database is locked/busy" и
        # няколко последователни опита (sleep(0.05*(attempt+1)) между тях,
        # до ~1.8с общо за max_retries=8) датата оставаше ЗАМРАЗЕНА от
        # самото начало, докато INSERT INTO documents (в извикващия код,
        # appcore.save_document, СЛЕД връщането оттук) използва
        # `created_at TEXT DEFAULT (datetime('now','localtime'))` —
        # изчислено от SQLite В МОМЕНТА на самия INSERT, не тук. В
        # практически невъзможния, но не нулев случай на превключване на
        # годината (Нова година в 23:59:59 + точно тогава заключена база)
        # `documents.year` (връщан оттук, използван за УНИКАЛНИЯ индекс
        # (doc_type, year, number) — виж _m005 по-горе) би излязъл от
        # СТАРАТА година, докато `created_at` вече е от НОВАТА — противоречи
        # на установеното правило „year е ВИНАГИ годината, в която записът
        # РЕАЛНО е създаден“. Преизчисляваме `today`/`year` при ВСЕКИ опит,
        # възможно най-близо до самия INSERT.
        today = date.today()
        year = today.year
        own_transaction = not con.in_transaction
        try:
            if own_transaction:
                con.execute("BEGIN IMMEDIATE")
            # Одит (01.10.2026, O7): при споделена база годината идва от
            # часовника на ТОЗИ компютър — изостанал/нулиран часовник би
            # издал номер от минала година след вече започнатата нова.
            newest = con.execute("SELECT MAX(year) FROM counters").fetchone()[0]
            if newest is not None and year < newest:
                raise ClockBehindError(
                    N_("Часовникът на този компютър показва %(today)s, а в базата вече "
                       "има номера от %(year)d година. Документ с номер от минала година "
                       "няма да бъде издаден — поправете датата и часа на компютъра "
                       "(Настройки на Windows → Дата и час) и опитайте пак."),
                    today=today.strftime("%d.%m.%Y"), year=newest)
            row = con.execute(
                "SELECT last FROM counters WHERE doc_type = ? AND year = ?",
                (doc_type, year),
            ).fetchone()
            # Записът в `counters` става веднъж, СЛЕД прескачането на заети
            # номера по-долу (upsert) — иначе при прескачане броячът щеше да
            # остане на старата стойност и следващият документ пак щеше да
            # мине през същия цикъл.
            seq = 1 if row is None else row["last"] + 1
            # Одит (19.08.2026, находка №2, КРИТИЧНА): прескачане на вече
            # ЗАЕТИ номера, преди да фиксираме брояча.
            #
            # Защо е нужно: appcore.save_document ВИНАГИ вика тази функция
            # (броячът и баркодът се генерират и за фактури), а чак после
            # подменя `number` с ръчно въведения. Тоест ръчен номер във
            # формата на автоматичните („0005/2026“) заема място, за което
            # броячът по-късно ще стигне сам. Тогава INSERT-ът гърми с
            # UNIQUE constraint failed по индекса (doc_type, year, number)
            # от _m005, извикващият прави rollback() — който връща назад И
            # инкремента на брояча, направен ТУК (една и съща транзакция) —
            # и следващият опит генерира ТОЧНО СЪЩИЯ зает номер. Безкрайно.
            # Резултат преди тази поправка: този тип документ не може да
            # бъде издаван автоматично до края на календарната година, при
            # това със съобщение („издаден точно междувременно от друг
            # потребител“), което вини оператора за нещо, което не е правил.
            #
            # Проверката е вътре в BEGIN IMMEDIATE (писателският катинар е
            # наш), значи между проверката и UPDATE-а никой не може да
            # вмъкне същия номер. Таванът от _MAX_SEQ_SKIPS предпазва от
            # безкраен цикъл при патологични данни (напр. база, в която
            # някой е внесъл хиляди ръчни номера във формата на
            # автоматичните) — по-добре ясна грешка, отколкото увиснало
            # приложение.
            skipped = 0
            while con.execute(
                    "SELECT 1 FROM documents WHERE doc_type = ? AND year = ? AND number = ?",
                    (doc_type, year, "%04d/%d" % (seq, year))).fetchone() is not None:
                seq += 1
                skipped += 1
                if skipped > _MAX_SEQ_SKIPS:
                    raise NumberingExhaustedError(
                        N_("Не може да бъде отреден свободен номер за %(doc_type)s: "
                           "първите %(count)d поредни номера след текущия брояч вече са "
                           "заети (вероятно от ръчно въведени номера във формата на "
                           "автоматичните). Проверете номерацията на този тип документ."),
                        doc_type=doc_type, count=_MAX_SEQ_SKIPS)
            con.execute(
                "INSERT INTO counters (doc_type, year, last) VALUES (?, ?, ?)"
                " ON CONFLICT(doc_type, year) DO UPDATE SET last = excluded.last",
                (doc_type, year, seq),
            )
            number = "%04d/%d" % (seq, year)
            barcode = "%s-%02d%02d%d-%04d" % (
                DOC_TYPES[doc_type]["prefix"], today.day, today.month, today.year, seq,
            )
            return number, year, seq, barcode
        except sqlite3.OperationalError as exc:
            last_exc = exc
            if own_transaction:
                try:
                    con.rollback()
                except sqlite3.OperationalError:
                    pass
            msg = str(exc).lower()
            if "locked" in msg or "busy" in msg:
                time.sleep(min(0.05 * (attempt + 1), max(0.0, deadline - time.monotonic())))
                continue
            raise
        except BaseException:
            # Одит (22.08.2026, находка №5): rollback при ВСЯКО друго
            # изключение. Прескачането на заети номера (находка №2 от 19.08)
            # може да вдигне NumberingExhaustedError, а той излизаше оттук,
            # ДОКАТО собствената ни `BEGIN IMMEDIATE` транзакция е активна и
            # писателският катинар е взет. В обикновена заявка Flask teardown
            # затваря връзката и го пуска, но `pallet_bulk_issue` ползва ЕДНА
            # връзка за цяла партида, а фоновите нишки (backup) викат
            # db.get_db() изобщо без teardown — там катинарът би останал
            # държан и би блокирал ВСИЧКИ писатели до рестарт.
            if own_transaction:
                try:
                    con.rollback()
                except Exception:  # nosec B110 -- важното е изключението по-долу
                    pass
            raise
    raise DatabaseBusyError(
        N_("Не успяхме да генерираме следващия номер — базата данни е заета от "
           "друг едновременен запис (опитайте отново): %(reason)s"),
        reason=str(last_exc))


# Одит (15.10.2026, QR): проверките на публичния токен (get_public_token_status,
# public_token_is_expired, PUBLIC_TOKEN_*) са махнати — публичният достъп е
# спрян; колоните public_token/public_token_expires_at остават неизползвани.


def get_settings(con):
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM settings")}


#: Заявка (13.10.2026): описание на реда от палетна карта в опаковъчния лист и
#: тара на палета (нето = бруто − тара). Сменят се от Настройки; празно поле
#: там връща досегашното поведение („Палет N — …“, нето от справочника).
PACKING_PALLET_DESCRIPTION_DEFAULT = "HV Switchgear cabinets material (Disassemble)"
PACKING_PALLET_TARE_DEFAULT = "20"
PACKING_PALLET_SETTING_KEYS = ("packing_pallet_description", "packing_pallet_tare")


#: Одит (21.10.2026, APPFIX-2): горна граница на тарата (кг) — „1000“ е грешка.
PACKING_PALLET_TARE_MAX = 500
_TARE_UNIT_RE = re.compile(r"\s*(?:кг|kg)\.?\s*\Z", re.IGNORECASE)
_TARE_NUMBER_RE = re.compile(r"\d{1,4}(?:[.,]\d{1,3})?\Z")


def normalize_pallet_tare(text):
    """Одит (21.10.2026, APPFIX-2): тарата от Настройки като число-текст —
    „20 кг“ → „20“, „25,5 kg“ → „25,5“; "" за празно; None за невалидно
    (не е число ≥ 0 или е над PACKING_PALLET_TARE_MAX кг)."""
    raw = (text or "").strip()
    if not raw:
        return ""
    value = re.sub(r"[\s\u00a0\u202f]+", "", _TARE_UNIT_RE.sub("", raw))
    if not _TARE_NUMBER_RE.match(value):
        return None
    if float(value.replace(",", ".")) > PACKING_PALLET_TARE_MAX:
        return None
    return value


def packing_pallet_settings(settings):
    """(описание, тара като текст) от Настройки; липсващ ключ = подразбиране.
    Одит (21.10.2026, APPFIX-2): тарата е нормализирана („20 кг“ → „20“);
    невалидна стара стойност се връща непроменена (не се разчита никъде)."""
    desc = settings.get("packing_pallet_description")
    tare = settings.get("packing_pallet_tare")
    tare = PACKING_PALLET_TARE_DEFAULT if tare is None else tare.strip()
    normalized = normalize_pallet_tare(tare)
    return (PACKING_PALLET_DESCRIPTION_DEFAULT if desc is None else desc.strip(),
            tare if normalized is None else normalized)


def save_settings(con, values):
    for key, value in values.items():
        con.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def merged_materials_notice(con):
    """Одит (22.08.2026, находка №6): групите слети (и изтрити) кодове от
    справочника материали, ако предупреждението още не е потвърдено от
    оператора — иначе празен списък.

    Всяка група е речник:
      ``{"code_upper", "kept", "removed", "weight_conflict", "merged_at"}``,
    където ``kept`` е оцелелият ред, а ``removed`` — изтритите варианти
    (всички като sqlite3.Row с code/description/net_weight/updated_at).

    Причината да живее ТУК, а не в routes_materials: миграцията, която
    създава записите, също е в този модул — двете страни на едно и също
    решение стоят на едно място. Отделно така тестовете могат да проверят
    поведението без Flask контекст."""
    if MATERIALS_MERGE_NOTICE_KEY not in get_settings(con):
        return []
    rows = con.execute(
        "SELECT code_upper, code, description, net_weight, updated_at, kept,"
        " weight_conflict, merged_at FROM materials_merged_backup"
        " ORDER BY weight_conflict DESC, code_upper, kept DESC, code"
    ).fetchall()
    groups = {}
    order = []
    for r in rows:
        key = r["code_upper"]
        if key not in groups:
            groups[key] = {"code_upper": key, "kept": None, "removed": [],
                           "weight_conflict": bool(r["weight_conflict"]),
                           "merged_at": r["merged_at"]}
            order.append(key)
        if r["kept"]:
            groups[key]["kept"] = r
        else:
            groups[key]["removed"].append(r)
    return [groups[k] for k in order]


def dismiss_merged_materials_notice(con):
    """Скрива предупреждението от находка №6, след като операторът изрично
    е потвърдил, че го е видял. Изтрива САМО флага — самите копия в
    `materials_merged_backup` остават в базата завинаги (те са
    доказателството кое тегло е било изтрито; вижте коментара при
    таблицата в SCHEMA)."""
    con.execute("DELETE FROM settings WHERE key = ?", (MATERIALS_MERGE_NOTICE_KEY,))


def get_unload_points(con, client_id):
    return con.execute(
        "SELECT * FROM client_unload_points WHERE client_id = ? ORDER BY id",
        (client_id,),
    ).fetchall()


def get_unload_points_map(con, client_ids=None):
    """Всички пунктове за разтоварване, групирани по client_id — за
    еднократно вграждане в JSON списъка с клиенти (за автоматично
    попълване във формите), вместо отделна заявка за всеки клиент."""
    sql = "SELECT * FROM client_unload_points"
    params = ()
    if client_ids is not None:
        client_ids = list(client_ids)
        if not client_ids:
            return {}
        sql += " WHERE client_id IN (%s)" % ",".join("?" * len(client_ids))
        params = tuple(client_ids)
    sql += " ORDER BY id"
    result = {}
    for r in con.execute(sql, params):
        result.setdefault(r["client_id"], []).append(dict(r))
    return result


def _unload_point_text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def save_unload_points(con, client_id, points):
    """Заменя всички пунктове за разтоварване на клиента с подадения
    списък (изтрива старите, вмъква новите) — прост и надежден начин да
    се поддържа неограничен брой редове, подадени от формата като JSON."""
    con.execute("DELETE FROM client_unload_points WHERE client_id = ?", (client_id,))
    for p in points or []:
        if not isinstance(p, dict):
            continue
        # Одит (26.09.2026, находка №10): число в JSON (напр. {"postcode": 1000})
        # гърмеше с AttributeError на .strip() и клиентът се губеше. Числата
        # стават текст; списъци/речници/булеви се пренебрегват.
        row = {k: _unload_point_text(p.get(k)) for k in
               ("label", "address", "city", "postcode", "country")}
        if not any(row.values()):
            continue
        con.execute(
            "INSERT INTO client_unload_points"
            " (client_id, label, address, city, postcode, country)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (client_id, row["label"], row["address"], row["city"],
             row["postcode"], row["country"]),
        )


# Одит (19.08.2026, находка №13): имената на темите са интерфейсен текст
# (виж my_settings.html) — маркирани с N_(), превеждат се с _() в шаблона.
#
# Заявка (10.12.2026, „PH Logistics Modern“): три нови теми с новото
# оформление (горна лента, свиваемо меню, ново табло — static/modern.css,
# ui_modern.py). Hybrid Adaptive е подразбиращата се за потребители, които
# никога не са избирали тема; изрично избраната (включително класическите по-долу)
# се пази както досега. Класическият дизайн (Classic) остава непроменен.
MODERN_THEMES = {
    "modern-hybrid": N_("Hybrid Adaptive (препоръчана)"),
    "modern-light": N_("Modern Light"),
    "modern-dark": N_("Dark Premium"),
}
CLASSIC_THEMES = {
    "light": N_("Светла"),
    "dark": N_("Тъмна"),
    "blue": N_("Синя / корпоративна"),
    "green": N_("Зелена"),
    "contrast": N_("Висок контраст"),
    "sepia": N_("Кафява / топла"),
}
THEMES = dict(MODERN_THEMES, **CLASSIC_THEMES)
DEFAULT_THEME = "modern-hybrid"


def is_modern_theme(theme):
    """Дали темата е от новото оформление (PH Logistics Modern)."""
    return theme in MODERN_THEMES

# Езици на интерфейса — виж appcore._select_locale() за реда, по който се
# избира: личен избор на потребителя (тук, в user_settings) → избор от
# логин панела ПРЕДИ вход (session, виж routes_auth.login) → BG по
# подразбиране. Печатните документи (ЧМР/опаковъчен лист/...) НЕ се
# засягат от това — те си остават двуезични БГ/EN по закон, независимо от
# избрания език на интерфейса (изрично решение, виж ПЛАН_ЗА_РАЗРАБОТКА.md).
LANGUAGES = {
    "bg": "Български",
    "en": "English",
    "tr": "Türkçe",
}
DEFAULT_LANGUAGE = "bg"


def get_user_theme(con, user_id):
    row = con.execute(
        "SELECT value FROM user_settings WHERE user_id = ? AND key = 'theme'",
        (user_id,),
    ).fetchone()
    theme = row["value"] if row else DEFAULT_THEME
    return theme if theme in THEMES else DEFAULT_THEME


def get_user_language(con, user_id):
    """Личният избор на език на потребителя, или '' ако никога не е
    задаван изрично (за разлика от get_user_theme, тук НЕ връщаме
    подразбиращата се стойност — appcore._select_locale() трябва да може
    да различи „потребителят изрично избра BG“ от „потребителят изобщо
    не е избирал“, за да не презапише избора от логин панела при всеки
    вход с празен избор)."""
    row = con.execute(
        "SELECT value FROM user_settings WHERE user_id = ? AND key = 'language'",
        (user_id,),
    ).fetchone()
    lang = row["value"] if row else ""
    return lang if lang in LANGUAGES else ""


def save_user_settings(con, user_id, values):
    for key, value in values.items():
        con.execute(
            "INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?)"
            " ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
            (user_id, key, value),
        )


# ---------------------------------------------------------------------- копия на програмата
# Одит (07.10.2026): коя версия работи на кой компютър (таблица app_instances,
# миграция _m013). Нужно е, за да се знае кога споделената база може да бъде
# преименувана на новото име (всички копия я намират и така) и кога старите
# копия на изтеглянето (PachoLogistic*.exe) в релийзите вече не трябват.

#: Най-често веднъж на толкова секунди копието обновява реда си (и при старт).
INSTANCE_HEARTBEAT_SECONDS = 600
#: Одит (13.10.2026, S5): колко секунди отчетът от заявка чака заетата база.
INSTANCE_REQUEST_TIMEOUT = 0.3
#: Отчет, по-стар от толкова дни, не се брои (компютърът вече не ползва базата).
INSTANCE_RECENT_DAYS = 30
#: Първата версия, която намира споделената база и под новото име
#: (legacy_migration.heal_db_path). Релийзът с тази промяна трябва да е поне
#: тази версия — иначе бутонът за преименуване остава заключен.
SHARED_RENAME_MIN_VERSION = "3.80.0"
#: Версията, от която нататък се ползват новите имена (за справката кои
#: компютри още търсят старите имена в релийзите).
LEGACY_ALIAS_MIN_VERSION = "3.79.0"

#: Колко секунди преименуването чака чужд катинар върху базата.
_RENAME_LOCK_TIMEOUT = 5

_heartbeat_lock = threading.Lock()
_heartbeat_state = {"at": None, "path": None}


def version_tuple(value):
    """„3.80.0“ → (3, 80, 0); негодна стойност → (0,)."""
    try:
        return tuple(int(x) for x in str(value).strip().lstrip("vV").split("."))
    except (ValueError, AttributeError):
        return (0,)


def current_exe_name():
    if getattr(sys, "frozen", False):
        return os.path.basename(sys.executable)
    return "source"


def record_instance(version=None, force=False, now=None, timeout=2):
    """Одит (07.10.2026): отчита това копие в app_instances (компютър, версия,
    име на .exe, кога). Най-много веднъж на INSTANCE_HEARTBEAT_SECONDS (освен
    при force) и със собствена кратка връзка (2 сек.) — заявка никога не пада
    и не чака заради отчета. Никога не създава файла на базата. True при запис.
    Одит (13.10.2026, S5): от заявка — timeout=INSTANCE_REQUEST_TIMEOUT."""
    clock = time.monotonic()
    with _heartbeat_lock:
        last = _heartbeat_state["at"]
        if (not force and last is not None and _heartbeat_state["path"] == DB_PATH
                and clock - last < INSTANCE_HEARTBEAT_SECONDS):
            return False
        _heartbeat_state.update(at=clock, path=DB_PATH)
    if version is None:
        from version import __version__ as version
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    path = DB_PATH
    try:
        if not os.path.exists(path):
            return False
        con = sqlite3.connect(path, timeout=timeout)
        try:
            con.execute(
                "INSERT INTO app_instances (machine, version, exe_name, last_seen)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(machine) DO UPDATE SET"
                " version = excluded.version, exe_name = excluded.exe_name,"
                " last_seen = excluded.last_seen",
                (legacy_migration.machine_name(), str(version), current_exe_name(), stamp))
            con.commit()
        finally:
            con.close()
        return True
    except (sqlite3.Error, OSError) as exc:
        applog.log_warning_throttled("db.record_instance", "db.record_instance",
                                     "отчетът на копието не е записан: %s" % exc)
        return False


def list_instances(con, now=None):
    """Отчетите от app_instances (най-новите първи) с готови флагове:
    recent (в последните INSTANCE_RECENT_DAYS дни), below_alias (< 3.79 —
    още търси PachoLogistic*.exe в релийзите), below_rename (< 3.80 — не
    намира споделената база под новото име)."""
    limit = ((now or datetime.now()) - timedelta(days=INSTANCE_RECENT_DAYS)
             ).strftime("%Y-%m-%d %H:%M:%S")
    try:
        rows = con.execute("SELECT machine, version, exe_name, last_seen FROM app_instances"
                           " ORDER BY last_seen DESC, machine").fetchall()
    except sqlite3.Error:
        return []
    result = []
    for row in rows:
        version = version_tuple(row[1])
        result.append({
            "machine": row[0], "version": row[1] or "", "exe_name": row[2] or "",
            "last_seen": row[3] or "", "recent": str(row[3] or "") >= limit,
            "below_alias": version < version_tuple(LEGACY_ALIAS_MIN_VERSION),
            "below_rename": version < version_tuple(SHARED_RENAME_MIN_VERSION),
        })
    return result


def shared_rename_state(con, cfg=None, now=None):
    """Одит (07.10.2026): може ли администраторът да преименува споделената
    база (pacho_logistic.db → ph_logistics.db в същата папка).

    applicable — db_path е зададен изрично и сочи към старото име (иначе
    действието не се показва); blockers — компютри, отчели се в последните
    INSTANCE_RECENT_DAYS дни с версия под SHARED_RENAME_MIN_VERSION;
    target_exists — в папката вече има файл с новото име; allowed — всичко е
    наред. Версиите преди 3.80 не се отчитат изобщо — затова действието иска
    и изрично потвърждение (виж routes_admin.system_shared_rename)."""
    cfg = cfg if cfg is not None else appconfig.load_config()
    custom = str(cfg.get("db_path") or "").strip()
    applicable = (bool(custom) and legacy_migration.same_path(custom, DB_PATH)
                  and os.path.basename(DB_PATH).lower() == legacy_migration.LEGACY_DB_NAME)
    instances = list_instances(con, now)
    recent = [i for i in instances if i["recent"]]
    blockers = [i for i in recent if i["below_rename"]]
    target = legacy_migration.sibling_db_path(DB_PATH) if applicable else None
    target_exists = bool(target) and any(
        os.path.lexists(target + s) for s in ("",) + legacy_migration.DB_SIDECARS)
    return {"applicable": applicable, "target": target, "target_exists": target_exists,
            "instances": instances, "blockers": blockers,
            "allowed": applicable and not blockers and not target_exists and bool(recent)}


def _undo_moves(moves):
    """Връща направените (от, към) премествания в обратен ред, без да
    презаписва; връща списъка с невърнатите (виж rename_shared_database)."""
    failed = []
    for src, dst in reversed(moves):
        try:
            if os.path.lexists(dst) and not os.path.lexists(src):
                os.replace(dst, src)
        except OSError:
            failed.append((src, dst))
    return failed


def rename_shared_database():
    """Одит (07.10.2026): преименува споделената база на новото име в същата
    папка. Вика се БЕЗ отворени връзки от тази заявка (routes_admin затваря
    своята). Ред: BEGIN EXCLUSIVE (никой не чете/пише в момента) → затваряне
    → отказ при незавършен журнал → os.replace на базата и наличните
    -journal/-wal/-shm (всичко се връща при грешка; под Windows отворена на
    друг компютър база не може да бъде преименувана) → бележка
    SHARED_RENAME_MARKER до базата → db_path в конфигурацията на този
    компютър → DB_PATH. Другите компютри (≥ 3.80) я намират сами
    (legacy_migration.heal_db_path). Архивите не се преименуват. Връща новия
    път; при отказ — TranslatableRuntimeError, нищо не е променено."""
    state_con = get_db()
    try:
        state = shared_rename_state(state_con)
    finally:
        state_con.close()
    if not state["applicable"] or not state["allowed"]:
        raise TranslatableRuntimeError(N_(
            "Преименуването не е разрешено в момента — проверете списъка с "
            "компютрите по-долу."))
    old, new = DB_PATH, state["target"]
    # Одит (15.10.2026, PERF2-11): свободните връзки от склада — също затворени
    # (под Windows отворен файл не може да бъде преименуван).
    close_cached_connections()
    try:
        con = sqlite3.connect(old, timeout=_RENAME_LOCK_TIMEOUT)
        try:
            con.execute("BEGIN EXCLUSIVE")
            con.rollback()
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise TranslatableRuntimeError(N_(
            "Базата е заета в момента (%(error)s) — нищо не е променено. Опитайте "
            "пак, когато никой не записва."), error=str(exc))
    for suffix in ("-journal", "-wal"):
        side = old + suffix
        if os.path.exists(side) and os.path.getsize(side) > 0:
            raise TranslatableRuntimeError(N_(
                "До базата има незавършен журнал (%(name)s) — друг компютър още я "
                "ползва. Нищо не е променено."), name=os.path.basename(side))
    moves = legacy_migration.family_moves(old, new)
    ok, error = legacy_migration.replace_all(moves)
    if not ok:
        applog.log_warning("db.rename_shared_database", "неуспешно: %s" % error)
        raise TranslatableRuntimeError(N_(
            "Преименуването не успя (%(error)s) — нищо не е променено. Най-честата "
            "причина е, че базата е отворена на друг компютър."), error=str(error))
    # Одит (13.10.2026, S8): катинарът е пуснат преди os.replace (под Windows
    # собствената ни връзка би спряла преименуването) — затова проверяваме и
    # СЛЕД местенето: журнал под СТАРОТО име значи, че друг компютър е
    # започнал запис в прозореца → връщаме всичко и отказваме.
    late = [old + s for s in ("-journal", "-wal") if os.path.lexists(old + s)]
    not_restored = _undo_moves(moves) if late else []
    if late:
        applog.log_warning("db.rename_shared_database",
                           "запис по време на преименуването (%s) — връщане%s"
                           % (", ".join(late), (", НЕ се върнаха: %s" % not_restored)
                                               if not_restored else ""))
    # Базата не може да се върне (под старото име вече има нов файл) — данните
    # са под новото име: продължаваме към него (heal_db_path поема празния файл).
    if late and (old, new) not in not_restored:
        raise TranslatableRuntimeError(N_(
            "Друг компютър започна запис по време на преименуването — нищо не е "
            "променено. Опитайте пак, когато никой не записва."))
    from version import __version__
    try:
        legacy_migration.write_json_atomic(
            os.path.join(os.path.dirname(new), legacy_migration.SHARED_RENAME_MARKER),
            {"from": os.path.basename(old), "to": os.path.basename(new),
             "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "by": legacy_migration.machine_name(), "version": __version__})
    except OSError as exc:
        applog.log_warning("db.rename_shared_database",
                           "бележката за преименуването не е записана: %s" % exc)
    switch_db_path(new, "shared_rename")
    return new


# ---------------------------------------------------------------------- одитен дневник
# Одит (13.10.2026, S4): общият одитен дневник в базата (таблица audit_log,
# миграция _m014). Записите идват от applog.log_audit през фонова нишка —
# потребителското действие никога не чака и не пада заради дневника.

#: Колко време се пазят записите (дни) и най-много колко реда.
AUDIT_RETENTION_DAYS = 2 * 365
#: Базите, инициализирани (init_db, миграциите минали) в ТОЗИ процес — само в
#: тях applog пише одитни записи (никога в база, която процесът не е отворил,
#: напр. реалната база до изходния код при тест без временна база).
_audit_ready = set()


def audit_ready(path):
    return path in _audit_ready
AUDIT_MAX_ROWS = 200000
#: Изчакване на чужд катинар при запис (секунди) — от фоновата нишка; от
#: заявката applog ползва AUDIT_SYNC_TIMEOUT.
AUDIT_WRITE_TIMEOUT = 5


def write_audit_rows(path, rows, now=None, prune=False, timeout=AUDIT_WRITE_TIMEOUT):
    """Записва редовете (речници с ключове at/user_id/username/ip/machine/
    action/detail) в audit_log на базата `path` — със собствена връзка, без да
    създава файл. При prune маха и записите извън срока/тавана.
    Хвърля sqlite3.Error/OSError — извикващият (applog) решава дали да опита пак."""
    # Като record_instance: без URI (UNC пътищата на споделената база не стават
    # за file: URI) — проверка за файла, после обикновена връзка.
    if not path or not os.path.exists(path):
        raise OSError("няма база: %s" % path)
    con = sqlite3.connect(path, timeout=timeout)
    try:
        if rows:
            con.executemany(
                "INSERT INTO audit_log (at, user_id, username, ip, machine, action, detail)"
                " VALUES (:at, :user_id, :username, :ip, :machine, :action, :detail)", rows)
        if prune:
            cutoff = ((now or datetime.now()) - timedelta(days=AUDIT_RETENTION_DAYS)
                      ).strftime("%Y-%m-%d %H:%M:%S")
            con.execute("DELETE FROM audit_log WHERE at < ?", (cutoff,))
            # AUTOINCREMENT id расте монотонно — таванът е по MAX(id), без обхождане.
            con.execute("DELETE FROM audit_log WHERE id <= (SELECT MAX(id) FROM audit_log) - ?",
                        (AUDIT_MAX_ROWS,))
        con.commit()
    finally:
        con.close()


def list_audit(con, username="", action="", page=1, per_page=50):
    """(редове, общ брой) от audit_log, най-новите първи; филтър по
    потребител (точно) и действие (част от текста, без значение от регистъра)."""
    where, args = [], []
    if username:
        where.append("username = ?")
        args.append(username)
    if action:
        where.append("ci_contains(action, ?)")
        args.append(action)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    try:
        total = con.execute("SELECT COUNT(*) FROM audit_log" + clause, args).fetchone()[0]  # nosec B608 -- clause е от литерали с „?“
        rows = con.execute(
            "SELECT at, user_id, username, ip, machine, action, detail FROM audit_log"  # nosec B608 -- clause е от литерали с „?“
            + clause + " ORDER BY id DESC LIMIT ? OFFSET ?",
            args + [per_page, max(0, (page - 1) * per_page)]).fetchall()
    except sqlite3.OperationalError:
        return [], 0  # база отпреди миграция _m014 (напр. само за четене)
    return rows, total


def audit_usernames(con):
    """Имената, срещани в дневника (за падащото меню на филтъра)."""
    try:
        return [r[0] for r in con.execute(
            "SELECT DISTINCT username FROM audit_log WHERE username IS NOT NULL"
            " AND username != '' ORDER BY username LIMIT 500")]
    except sqlite3.OperationalError:
        return []
