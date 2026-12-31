"""
Бот Деда Мороза: голосовое новогоднее поздравление (с наступающим).
Управление кнопками + ввод возраста числом + выбор пола + время суток + Telegram Stars + приоритет + бан + уведомления + админ-панель (SQLite).

Запуск:
    BOT_TOKEN=... SPEKO_API_KEY=... ADMIN_ID=123456789 python santa_sqlite.py
    # если Telegram недоступен напрямую:
    # TELEGRAM_PROXY=http://127.0.0.1:7890 python santa_sqlite.py

Зависимости:
    pip install python-telegram-bot==21.* requests python-dotenv
"""

import asyncio
import base64
import io
import logging
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime, timezone

import requests
from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Kb
from telegram import LabeledPrice, Update
from telegram.error import BadRequest, Forbidden
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    PreCheckoutQueryHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    level=logging.INFO,
    datefmt="%H:%M:%S",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("santa")

BOT_TOKEN = os.getenv("BOT_TOKEN")
SPEKO_API_KEY = os.getenv("SPEKO_API_KEY")
TELEGRAM_PROXY = os.getenv("TELEGRAM_PROXY")
FFMPEG_BIN = os.getenv("FFMPEG_BIN", "").strip()
ADMIN_ID_RAW = os.getenv("ADMIN_ID", "").strip()

if not BOT_TOKEN or not SPEKO_API_KEY:
    sys.exit("Задайте переменные окружения BOT_TOKEN и SPEKO_API_KEY")

ADMIN_ID: int | None = int(ADMIN_ID_RAW) if ADMIN_ID_RAW.isdigit() else None
DB_FILE = os.getenv("DB_FILE", "santa.db")
STAR_PRICE = 3
PRIORITY_PRICE = 5

PACK_PRICES = {
    1: 3,
    3: 7,
    5: 11,
    10: 20,
    15: 30,
}

SPEKO_URL = "https://api.speko.dev/v1/synthesize"
VOICE = "Charon"
MODEL = "google-tts:gemini-3.8-flash-lite-tts"

DEFAULT_JOB_SECONDS = 8.0
JOB_DURATIONS: list[float] = []

SCHEMA_VERSION = 2

WELCOME_TEXT = (
    "🎅 Здравствуй! Я Дед Мороз ❄️\n\n"
    "Рад видеть тебя в своей новогодней мастерской 🏠✨\n"
    "Здесь можно получить личное голосовое поздравление с наступающим 2027 годом 🎁\n"
    "Новым гостям доступна 1 бесплатная запись, а дальше — магазин с оптовыми скидками и приоритет."
)

INFO_TEXT = (
    "🎁 Что здесь можно получить:\n\n"
    "🎤 Голосовое поздравление от Деда Мороза\n"
    "🕰️ Учёт твоего текущего времени суток\n"
    "🧑 Обращение лично к тебе по имени, реальному возрасту и с правильными окончаниями\n"
    "🎈 Тёплый разговор про твоё любимое занятие и подарок\n"
    f"⭐ 1 бесплатная запись новым гостям, далее оптовые пакеты (от {STAR_PRICE} ⭐ за запись)\n"
    f"⚡ Приоритет в очереди = {PRIORITY_PRICE} ⭐"
)

NAME_TEXT = "✍️ Как тебя зовут?\nНапиши имя сообщением (например: Миша, Анна или Сергей)"
AGE_TEXT = "🎂 Сколько тебе лет?\nНапиши свой реальный возраст числом (например: 10, 16 или 32) 👇"
GENDER_TEXT = "⚧️ Кто ты по полу?\nВыбери вариант кнопкой — это обязательно, чтобы поздравление звучало правильно 👇"
TIMEOFDAY_TEXT = "🕰️ Какое сейчас время суток у тебя?\nВыбери вариант кнопкой 👇"
BEHAVED_TEXT = "⭐ Ты вёл себя хорошо в этом году?\nВыбери вариант кнопкой 👇"
HOBBY_TEXT = "🎈 Что ты любишь делать в свободное время?\nВыбери вариант под свой возраст или напиши свой ответ 👇"
GIFT_TEXT = "🎁 Какой подарок ты хочешь получить?\nВыбери вариант кнопкой или напиши свой ответ 👇"

GENDER_KB = Kb([
    [Btn("👦 Мужской (парень / мужчина)", callback_data="gender:male")],
    [Btn("👧 Женский (девушка / женщина)", callback_data="gender:female")],
    [Btn("⬅️ Назад", callback_data="back:age")],
])

TIMEOFDAY_KB = Kb([
    [Btn("🌅 Утро", callback_data="tod:morning"), Btn("☀️ День", callback_data="tod:day")],
    [Btn("🌇 Вечер", callback_data="tod:evening"), Btn("🌙 Ночь", callback_data="tod:night")],
    [Btn("⬅️ Назад", callback_data="back:gender")],
])

TIME_GREETINGS = {
    "morning": "Доброе утро",
    "day": "Добрый день",
    "evening": "Добрый вечер",
    "night": "Доброй ночи",
}

AGE_HOBBIES = {
    "child": [
        ("🎮 Игры", "games", "игры"),
        ("🎨 Рисование", "art", "рисование"),
        ("🧸 Конструктор и сказки", "lego", "конструктор и сказки"),
        ("⚽ Подвижные игры", "sport", "подвижные игры"),
    ],
    "teen": [
        ("🎮 Видеоигры", "games", "видеоигры"),
        ("🎵 Музыку", "music", "музыку"),
        ("⚽ Спорт", "sport", "спорт"),
        ("📚 Книги и комиксы", "books", "книги и комиксы"),
    ],
    "adult": [
        ("📚 Книги", "books", "книги"),
        ("🎵 Музыку", "music", "музыку"),
        ("🍪 Готовку", "cooking", "готовка"),
        ("🛋️ Отдых на диване", "sofa", "отдых на диване"),
        ("⚽ Спорт", "sport", "спорт"),
    ],
}

AGE_GIFTS = {
    "child": [
        ("🚗 Машинку", "car", "машинка"),
        ("🧸 Игрушку", "toy", "игрушка"),
        ("📚 Книгу", "book", "книга"),
    ],
    "teen": [
        ("📱 Телефон", "phone", "телефон"),
        ("🎧 Наушники", "headphones", "хорошие наушники"),
        ("📚 Книгу", "book", "книга"),
    ],
    "adult": [
        ("📚 Книгу", "book", "книга"),
        ("📱 Телефон", "phone", "телефон"),
        ("☕ Уютный плед и кофе", "cozy", "уютный плед и ароматный кофе"),
    ],
}

ORDINARY_GREETINGS = [
    "Ho-ho-ho!",
    "Привет, привет, {appeal}!",
    "Здравствуй, {appeal}!",
    "Привет, привет!",
    "Приветствую, {appeal}!",
    "Эй, {appeal}, привет!",
    "Здорово, {appeal}!",
    "Снежный привет, {appeal}!",
    "Рад слышать, {appeal}!",
    "Ho-ho-ho! Здравствуй!",
]

SPEAKER_LINES = [
    "Это Дед Мороз, поздравляю с наступающим!",
    "На связи Дед Мороз — от всей души с наступающим!",
    "С тобой говорит Дед Мороз, с наступающим праздником!",
    "С Северного полюса говорит Дед Мороз — с наступающим!",
    "У микрофона Дед Мороз, спешу с наступающим!",
    "Заглянул к тебе Дед Мороз — с наступающим тебя!",
    "К тебе обращается Дед Мороз, с наступающим торжеством!",
]

WISHES = [
    "чтобы все твои мечты сбылись 🌟",
    "чтобы в доме всегда были тепло и уют 🏠",
    "чтобы рядом были только добрые и верные друзья 🤝",
    "чтобы удача сопровождала тебя на каждом шагу 🍀",
    "чтобы здоровье было крепким, а настроение весёлым 😄",
    "чтобы впереди случилось что-то по-настоящему чудесное ✨",
    "чтобы каждый день приносил радость и маленькие открытия 🎉",
    "чтобы в делах была лёгкость, а в сердце — спокойствие ❄️",
    "чтобы смелых идей хватало на целый год вперёд 🚀",
    "чтобы любые трудности решались быстро и красиво 🎄",
]

OUTROS = [
    "Береги себя и своих близких. С наступающим! Дед Мороз прощается.",
    "Пусть впереди будет больше поводов улыбаться. С наступающим, до встречи под ёлкой, твой Дед Мороз!",
    "Не теряй веры в чудо — с наступающим! Грядущий сезон обязательно порадует, твой Дед Мороз.",
    "Укутывайся потеплее и загадывай смелее. С наступающим, твой Дед Мороз!",
    "С наступающим праздником! Пусть новогодняя искра не гаснет весь год.",
    "Счастья твоему дому и добрых вестей. С наступающим от Деда Мороза!",
]

BACK_KB = Kb([[Btn("⬅️ Назад", callback_data="menu")]])
BEHAVED_KB = Kb([
    [Btn("✅ Да, слушался и помогал", callback_data="behaved:yes")],
    [Btn("🙈 Нет, бывало всякое", callback_data="behaved:no")],
    [Btn("⬅️ Назад", callback_data="back:tod")],
])
AGAIN_KB = Kb([
    [Btn("🎄 Ещё поздравление", callback_data="greet")],
    [Btn("👤 Профиль", callback_data="profile"), Btn("🏠 Меню", callback_data="menu")],
])
SHOP_KB = Kb([
    [Btn(f"1 шт — {PACK_PRICES[1]} ⭐", callback_data="buy:1"), Btn(f"3 шт — {PACK_PRICES[3]} ⭐", callback_data="buy:3")],
    [Btn(f"5 шт — {PACK_PRICES[5]} ⭐", callback_data="buy:5"), Btn(f"10 шт — {PACK_PRICES[10]} ⭐", callback_data="buy:10")],
    [Btn(f"15 шт — {PACK_PRICES[15]} ⭐", callback_data="buy:15"), Btn("✍️ Своё кол-во", callback_data="buy:custom")],
    [Btn(f"⚡ Приоритет — {PRIORITY_PRICE} ⭐", callback_data="buy_prio:1")],
    [Btn("⬅️ Назад", callback_data="menu")],
])

ACTIVE_USERS: set[int] = set()
QUEUED_JOBS: list[dict] = []
CURRENT_JOB: dict | None = None
JOB_EVENT: asyncio.Event | None = None

STORAGE_LOCK = asyncio.Lock()
QUEUE_LOCK = asyncio.Lock()
USER_LOCKS: dict[int, asyncio.Lock] = {}


def get_user_lock(user_id: int) -> asyncio.Lock:
    lock = USER_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        USER_LOCKS[user_id] = lock
    return lock


def now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def is_admin(user_id: int) -> bool:
    return ADMIN_ID is not None and user_id == ADMIN_ID


def _connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl_tail: str) -> None:
    cols = _table_columns(conn, table)
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_tail}")
        log.info("Миграция БД: добавлена колонка %s.%s", table, column)


def migrate_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT NOT NULL DEFAULT '',
            full_name TEXT NOT NULL DEFAULT '',
            credits INTEGER NOT NULL DEFAULT 1,
            priority INTEGER NOT NULL DEFAULT 0,
            free_claimed INTEGER NOT NULL DEFAULT 0,
            greetings_count INTEGER NOT NULL DEFAULT 0,
            stars_spent INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bans (
            username TEXT PRIMARY KEY,
            user_id INTEGER,
            reason TEXT NOT NULL,
            banned_by INTEGER,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT NOT NULL,
            type TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT ''
        );
        """
    )

    _ensure_column(conn, "users", "username", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "users", "full_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "users", "credits", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column(conn, "users", "priority", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "users", "free_claimed", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "users", "greetings_count", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "users", "stars_spent", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "users", "created_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "users", "gender", "TEXT NOT NULL DEFAULT ''")

    _ensure_column(conn, "bans", "user_id", "INTEGER")
    _ensure_column(conn, "bans", "reason", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "bans", "banned_by", "INTEGER")
    _ensure_column(conn, "bans", "created_at", "TEXT NOT NULL DEFAULT ''")

    _ensure_column(conn, "history", "time", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "history", "type", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "history", "user_id", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "history", "username", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "history", "details", "TEXT NOT NULL DEFAULT ''")

    defaults = {
        "stars_total": "0",
        "greetings_total": "0",
        "admin_test_stars": "0",
        "admin_unlimited": "1",
        "admin_priority": "1",
    }
    for k, v in defaults.items():
        conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (k, v))

    cur_ver_row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    try:
        cur_ver = int(cur_ver_row["value"]) if cur_ver_row else 1
    except ValueError:
        cur_ver = 1

    if cur_ver < 2:
        conn.execute("UPDATE users SET gender = '' WHERE gender IS NULL")

    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('schema_version', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(SCHEMA_VERSION),),
    )


def init_db() -> None:
    with _connect_db() as conn:
        migrate_db(conn)


init_db()


def get_meta_bool(key: str, default: bool = False) -> bool:
    with _connect_db() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    return row["value"] == "1"


def set_meta_bool(key: str, val: bool) -> None:
    with _connect_db() as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, "1" if val else "0"),
        )


def get_meta_int(key: str, default: int = 0) -> int:
    with _connect_db() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return int(row["value"])
    except ValueError:
        return default


def inc_meta_int(key: str, delta: int) -> None:
    with _connect_db() as conn:
        cur = get_meta_int(key, 0) + delta
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(cur)),
        )


def admin_has_unlimited(user_id: int) -> bool:
    return is_admin(user_id) and get_meta_bool("admin_unlimited", True)


def admin_has_priority(user_id: int) -> bool:
    return is_admin(user_id) and get_meta_bool("admin_priority", True)


def is_admin_test_stars(user_id: int) -> bool:
    return is_admin(user_id) and get_meta_bool("admin_test_stars", False)


async def notify_user(bot, user_id: int | None, text: str) -> bool:
    if not user_id:
        return False
    try:
        await bot.send_message(chat_id=user_id, text=text)
        return True
    except (BadRequest, Forbidden) as err:
        log.info("Не удалось уведомить пользователя %s: %s", user_id, err)
        return False
    except Exception:
        log.exception("Ошибка отправки уведомления пользователю %s", user_id)
        return False


def get_ban_info(user_id: int, username: str | None) -> dict | None:
    uname = (username or "").lstrip("@").lower()
    with _connect_db() as conn:
        if uname:
            row = conn.execute("SELECT * FROM bans WHERE username = ?", (uname,)).fetchone()
            if row:
                return dict(row)
        row = conn.execute("SELECT * FROM bans WHERE user_id = ?", (user_id,)).fetchone()
        if row:
            return dict(row)
    return None


async def check_ban_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    if not user or is_admin(user.id):
        return False
    ban = get_ban_info(user.id, user.username)
    if not ban:
        return False
    text = f"🚫 Вы забанены в этом боте.\nПричина: {ban['reason']}"
    if update.callback_query:
        try:
            await update.callback_query.answer("Вы забанены", show_alert=True)
        except BadRequest:
            pass
        try:
            await update.callback_query.message.reply_text(text)
        except BadRequest:
            pass
    elif update.pre_checkout_query:
        await update.pre_checkout_query.answer(ok=False, error_message=text[:200])
    elif update.message:
        await update.message.reply_text(text)
    return True


def ban_user(username: str, reason: str, banned_by: int) -> tuple[bool, str, int | None]:
    uname = username.lstrip("@").lower()
    if not uname:
        return False, "Укажите корректный @username.", None
    reason = reason.strip() or "причина не указана"
    with _connect_db() as conn:
        u = conn.execute("SELECT user_id FROM users WHERE username = ?", (uname,)).fetchone()
        uid = u["user_id"] if u else None
        if uid is not None and is_admin(uid):
            return False, "Нельзя забанить администратора.", None
        conn.execute(
            """
            INSERT INTO bans (username, user_id, reason, banned_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                user_id = COALESCE(excluded.user_id, bans.user_id),
                reason = excluded.reason,
                banned_by = excluded.banned_by,
                created_at = excluded.created_at
            """,
            (uname, uid, reason, banned_by, now_str()),
        )
    add_history("ban", uid or 0, uname, f"причина: {reason}")
    return True, f"🚫 Пользователь @{uname} забанен. Причина: {reason}", uid


def unban_user(username: str) -> tuple[bool, str, int | None]:
    uname = username.lstrip("@").lower()
    with _connect_db() as conn:
        row = conn.execute("SELECT user_id FROM bans WHERE username = ?", (uname,)).fetchone()
        if not row:
            return False, f"@{uname} не найден в списке банов.", None
        uid = row["user_id"]
        if uid is None:
            u = conn.execute("SELECT user_id FROM users WHERE username = ?", (uname,)).fetchone()
            uid = u["user_id"] if u else None
        conn.execute("DELETE FROM bans WHERE username = ?", (uname,))
    add_history("unban", uid or 0, uname, "разбанен")
    return True, f"✅ Пользователь @{uname} разбанен.", uid


def calc_bulk_stars(count: int, user_id: int) -> int:
    if is_admin_test_stars(user_id):
        return 1
    if count in PACK_PRICES:
        return PACK_PRICES[count]
    discount = min(0.35, max(0.0, (count - 1) * 0.025))
    return max(1, int(round(count * STAR_PRICE * (1.0 - discount))))


def calc_priority_stars(count: int, user_id: int) -> int:
    if is_admin_test_stars(user_id):
        return 1
    return max(1, count * PRIORITY_PRICE)


def ensure_user(user) -> dict:
    uid = user.id
    username = (user.username or "").lstrip("@").lower()
    full_name = user.full_name or ""
    with _connect_db() as conn:
        migrate_db(conn)
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        if not row:
            conn.execute(
                """
                INSERT INTO users (user_id, username, full_name, credits, priority, free_claimed, greetings_count, stars_spent, created_at, gender)
                VALUES (?, ?, ?, 1, 0, 0, 0, 0, ?, '')
                """,
                (uid, username, full_name, now_str()),
            )
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        else:
            new_uname = username or row["username"]
            new_name = full_name or row["full_name"]
            if new_uname != row["username"] or new_name != row["full_name"]:
                conn.execute(
                    "UPDATE users SET username = ?, full_name = ? WHERE user_id = ?",
                    (new_uname, new_name, uid),
                )
                row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        return dict(row)


def get_user(user_id: int) -> dict | None:
    with _connect_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def find_user_by_username(username: str) -> dict | None:
    target = username.lstrip("@").lower()
    with _connect_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (target,)).fetchone()
    return dict(row) if row else None


def update_user_fields(user_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [user_id]
    with _connect_db() as conn:
        conn.execute(f"UPDATE users SET {cols} WHERE user_id = ?", vals)


def add_history(event_type: str, user_id: int, username: str, details: str) -> None:
    uname = (username or "").lstrip("@").lower()
    with _connect_db() as conn:
        conn.execute(
            "INSERT INTO history (time, type, user_id, username, details) VALUES (?, ?, ?, ?, ?)",
            (now_str(), event_type, user_id, uname, details),
        )
        conn.execute(
            """
            DELETE FROM history WHERE id NOT IN (
                SELECT id FROM history ORDER BY id DESC LIMIT 200
            )
            """
        )


def admin_kb(user_id: int) -> Kb:
    test_btn = (
        Btn("🧪 Тест 1 ⭐: ВКЛ", callback_data="admin:toggle_test")
        if is_admin_test_stars(user_id)
        else Btn("💎 Тест 1 ⭐: ВЫКЛ", callback_data="admin:toggle_test")
    )
    unlim_btn = (
        Btn("♾️ Безлимит: ВКЛ", callback_data="admin:toggle_unlim")
        if admin_has_unlimited(user_id)
        else Btn("🔢 Безлимит: ВЫКЛ", callback_data="admin:toggle_unlim")
    )
    prio_btn = (
        Btn("⚡ Приоритет админа: ВКЛ", callback_data="admin:toggle_prio")
        if admin_has_priority(user_id)
        else Btn("⏳ Приоритет админа: ВЫКЛ", callback_data="admin:toggle_prio")
    )
    return Kb([
        [test_btn],
        [unlim_btn, prio_btn],
        [Btn("📊 Статистика", callback_data="admin:stats"), Btn("👥 Пользователи", callback_data="admin:users")],
        [Btn("📜 История", callback_data="admin:history"), Btn("🔨 Баны", callback_data="admin:bans")],
        [Btn("➕ Выдать", callback_data="admin:give"), Btn("➖ Забрать", callback_data="admin:take")],
        [Btn("⚡+ Выдать приор.", callback_data="admin:give_prio"), Btn("⚡− Забрать приор.", callback_data="admin:take_prio")],
        [Btn("🚫 Забанить", callback_data="admin:ban"), Btn("✅ Разбанить", callback_data="admin:unban")],
        [Btn("⬅️ Назад", callback_data="menu")],
    ])


def main_menu_kb(user_id: int) -> Kb:
    rows = [
        [Btn("🎄 Получить поздравление", callback_data="greet")],
        [Btn("👤 Профиль", callback_data="profile"), Btn("⭐ Магазин", callback_data="shop")],
        [Btn("ℹ️ О боте", callback_data="info")],
    ]
    if is_admin(user_id):
        rows.append([Btn("🛠️ Админ-панель", callback_data="admin:panel")])
    return Kb(rows)


def age_group(age: int) -> str:
    if age <= 7:
        return "child"
    if age <= 17:
        return "teen"
    return "adult"


def years_word(age: int) -> str:
    n = age % 100
    if 11 <= n <= 14:
        return "лет"
    last = age % 10
    if last == 1:
        return "год"
    if 2 <= last <= 4:
        return "года"
    return "лет"


def normalize_gender(gender: str | None) -> str:
    return "female" if gender == "female" else "male"


def vocative_name(name: str, gender: str = "male") -> str:
    clean = re.sub(r"[^А-Яа-яЁёA-Za-z\- ]", "", name).strip() or "друг"
    low = clean.lower()
    g = normalize_gender(gender)
    if g == "female":
        if low.endswith("ия") and len(clean) > 3:
            return clean[:-1] + "е"
        if low.endswith("ья") and len(clean) > 3:
            return clean[:-1] + "е"
        if low.endswith(("а", "я")) and len(clean) > 2:
            return clean
        return clean
    if low.endswith(("а", "я")) and len(clean) > 2:
        return clean[:-1] + "е"
    return clean


PLURALIA_TANTUM = {
    "деньги",
    "наушники",
    "хорошие наушники",
    "часы",
    "очки",
    "лыжи",
    "коньки",
    "санки",
    "духи",
    "джинсы",
}


def is_plural_phrase(phrase: str) -> bool:
    p = phrase.strip().lower()
    if p in PLURALIA_TANTUM:
        return True
    if " и " in p or "," in p:
        return True
    plural_exact = {
        "игры", "видеоигры", "наушники", "хорошие наушники",
        "книги", "книги и комиксы", "коньки", "лыжи", "часы", "очки", "деньги",
    }
    if p in plural_exact:
        return True
    last_word = p.split()[-1] if p.split() else p
    return last_word.endswith(("ы", "и")) and not last_word.endswith(("ый", "ий", "ой"))


def hobby_accusative(hobby: str) -> str:
    h = hobby.strip().lower()
    mapping = {
        "игры": "игры",
        "видеоигры": "видеоигры",
        "рисование": "рисование",
        "конструктор и сказки": "конструктор и сказки",
        "подвижные игры": "подвижные игры",
        "музыка": "музыку",
        "спорт": "спорт",
        "книги и комиксы": "книги и комиксы",
        "книги": "книги",
        "готовка": "готовку",
        "отдых на диване": "отдых на диване",
    }
    if h in mapping:
        return mapping[h]
    if h.endswith("а"):
        return h[:-1] + "у"
    if h.endswith("я"):
        return h[:-1] + "ю"
    return h


def hobby_activity_phrase(hobby: str) -> str:
    h = hobby.strip().lower()
    mapping = {
        "игры": "игры",
        "видеоигры": "видеоигры",
        "рисование": "рисование",
        "конструктор и сказки": "сборку конструктора и сказки",
        "подвижные игры": "подвижные игры",
        "музыка": "музыку",
        "спорт": "тренировки",
        "книги и комиксы": "чтение книг и комиксов",
        "книги": "чтение",
        "готовка": "кулинарию",
        "отдых на диване": "спокойный отдых",
    }
    if h in mapping:
        return mapping[h]
    if re.search(r"\b(сидеть|лежать|спать|играть|смотреть|гулять|рисовать|готовить)\b", h):
        return f"то, чтобы {h}"
    return hobby_accusative(hobby)


def gift_accusative(gift: str) -> str:
    g = gift.strip().lower()
    mapping = {
        "машинка": "машинку",
        "игрушка": "игрушку",
        "книга": "книгу",
        "телефон": "телефон",
        "хорошие наушники": "хорошие наушники",
        "уютный плед и ароматный кофе": "уютный плед и ароматный кофе",
        "деньги": "деньги",
    }
    if g in mapping:
        return mapping[g]
    if g in PLURALIA_TANTUM:
        return g
    if g.endswith("ка"):
        return g[:-2] + "ку"
    if g.endswith("га"):
        return g[:-2] + "гу"
    if g.endswith("а"):
        return g[:-1] + "у"
    if g.endswith("я"):
        return g[:-1] + "ю"
    return g


def gift_under_tree_phrase(gift: str) -> tuple[str, str]:
    g = gift.strip().lower()
    if g in PLURALIA_TANTUM or is_plural_phrase(g):
        return gift_accusative(gift), "ждут"
    acc = gift_accusative(gift)
    return acc, "ждёт"


def hobby_kb_for_age(age: int) -> Kb:
    group = age_group(age)
    rows = []
    items = AGE_HOBBIES[group]
    for i in range(0, len(items), 2):
        pair = items[i : i + 2]
        rows.append([Btn(label, callback_data=f"hobby:{key}") for label, key, _ in pair])
    rows.append([Btn("✍️ Свой ответ", callback_data="hobby:custom")])
    rows.append([Btn("⬅️ Назад", callback_data="back:behaved")])
    return Kb(rows)


def gift_kb_for_age(age: int) -> Kb:
    group = age_group(age)
    rows = []
    items = AGE_GIFTS[group]
    for i in range(0, len(items), 2):
        pair = items[i : i + 2]
        rows.append([Btn(label, callback_data=f"gift:{key}") for label, key, _ in pair])
    rows.append([Btn("✍️ Свой ответ", callback_data="gift:custom")])
    rows.append([Btn("⬅️ Назад", callback_data="back:hobby")])
    return Kb(rows)


def resolve_hobby(hobby_key: str, custom_text: str | None) -> str:
    if hobby_key == "custom" and custom_text:
        return custom_text
    for group_items in AGE_HOBBIES.values():
        for _, key, spoken in group_items:
            if key == hobby_key:
                return spoken
    return custom_text or "интересные дела"


def resolve_gift(gift_key: str, custom_text: str | None) -> str:
    if gift_key == "custom" and custom_text:
        return custom_text
    for group_items in AGE_GIFTS.values():
        for _, key, spoken in group_items:
            if key == gift_key:
                return spoken
    return custom_text or "особенный подарок"


def estimate_wait_seconds(ahead_count: int, include_current: bool = True) -> int:
    avg = sum(JOB_DURATIONS[-10:]) / len(JOB_DURATIONS[-10:]) if JOB_DURATIONS else DEFAULT_JOB_SECONDS
    jobs_count = ahead_count + (1 if include_current else 0)
    return max(3, int(round(avg * jobs_count)))


def format_wait_time(seconds: int) -> str:
    if seconds < 60:
        return f"~{seconds} сек."
    minutes = seconds // 60
    rem = seconds % 60
    if rem == 0:
        return f"~{minutes} мин."
    return f"~{minutes} мин. {rem} сек."


def synthesize(text: str) -> tuple[bytes, str]:
    body = {
        "text": text,
        "voice": VOICE,
        "intent": {
            "language": "ru",
            "optimizeFor": "quality",
            "style": "warm, deep, slow, grandfatherly Russian Santa Claus voice",
        },
        "constraints": {"allowedProviders": {"tts": [MODEL]}},
    }
    started = time.monotonic()
    log.info("Speko: отправляю запрос, символов: %d", len(text))
    response = requests.post(
        SPEKO_URL,
        json=body,
        headers={"Authorization": f"Bearer {SPEKO_API_KEY}"},
        timeout=120,
    )
    log.info("Speko: HTTP %d за %.1f с", response.status_code, time.monotonic() - started)
    if response.status_code >= 400:
        log.error("Speko: ошибка, ответ: %s", response.text[:500])
    response.raise_for_status()

    content_type = response.headers.get("Content-Type", "")
    if content_type.startswith("audio/"):
        return response.content, content_type

    data = response.json()
    if data.get("audio_base64"):
        return base64.b64decode(data["audio_base64"]), data.get("content_type", "audio/wav")
    audio = requests.get(data["download_url"], timeout=120)
    audio.raise_for_status()
    return audio.content, audio.headers.get("Content-Type", "audio/wav")


def _resolve_ffmpeg() -> str | None:
    if FFMPEG_BIN and os.path.exists(FFMPEG_BIN):
        return FFMPEG_BIN
    return shutil.which("ffmpeg")


def prepare_audio(audio: bytes, content_type: str) -> tuple[bytes, str, bool]:
    if audio[:4] == b"OggS":
        return audio, "ogg", True

    if audio[:3] == b"ID3" or (len(audio) > 1 and audio[0] == 0xFF and (audio[1] & 0xE0) == 0xE0):
        input_ext = "mp3"
        payload = audio
    elif audio[:4] == b"RIFF":
        input_ext = "wav"
        payload = audio
    else:
        rate = 24000
        if "rate=" in content_type:
            try:
                rate = int(content_type.split("rate=")[1].split(";")[0])
            except ValueError:
                pass
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(audio)
        payload = buf.getvalue()
        input_ext = "wav"

    ffmpeg_path = _resolve_ffmpeg()
    if not ffmpeg_path:
        return payload, input_ext, input_ext == "mp3"

    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = os.path.join(tmpdir, f"input.{input_ext}")
        out_ogg = os.path.join(tmpdir, "voice.ogg")
        with open(in_path, "wb") as f:
            f.write(payload)

        proc = subprocess.run(
            [ffmpeg_path, "-y", "-i", in_path, "-c:a", "libopus", "-b:a", "48k", out_ogg],
            capture_output=True,
            timeout=60,
        )
        if proc.returncode == 0 and os.path.exists(out_ogg):
            with open(out_ogg, "rb") as f:
                return f.read(), "ogg", True

        proc_v = subprocess.run(
            [ffmpeg_path, "-y", "-i", in_path, "-c:a", "libvorbis", "-q:a", "4", out_ogg],
            capture_output=True,
            timeout=60,
        )
        if proc_v.returncode == 0 and os.path.exists(out_ogg):
            with open(out_ogg, "rb") as f:
                return f.read(), "ogg", True

        return payload, input_ext, input_ext == "mp3"


def build_text(
    name: str,
    age: int,
    time_of_day: str,
    behaved: bool,
    hobby: str,
    gift: str,
    wish: str,
    gender: str = "male",
) -> str:
    group = age_group(age)
    g = normalize_gender(gender)
    voc = vocative_name(name, g)
    y_word = years_word(age)
    hobby_acc = hobby_accusative(hobby)
    hobby_time = hobby_activity_phrase(hobby)
    gift_acc = gift_accusative(gift)
    gift_tree, wait_verb = gift_under_tree_phrase(gift)
    time_greeting = TIME_GREETINGS.get(time_of_day, "Добрый день")

    plural_gift = is_plural_phrase(gift)
    become_word = "станут" if plural_gift else "станет"
    delight_word = "порадуют" if plural_gift else "порадует"

    if group == "child":
        if g == "female":
            appeal = f"маленькая подруга {voc}"
            praises = (
                [
                    f"В твои {age} {y_word} ты старалась быть молодцом, и я очень горжусь тобой!",
                    f"К твоим {age} {y_word} накопилось немало добрых дел — я всё заметил.",
                    f"В {age} {y_word} ты уже умеешь радовать близких — так держать!",
                ]
                if behaved
                else [
                    f"В твои {age} {y_word} бывало всякое, но я точно знаю, что дальше ты будешь внимательнее!",
                    f"Небольшие шалости в {age} {y_word} — не беда, главное — помогать дома.",
                    f"Даже если в {age} {y_word} случались оплошности, я всё равно верю в тебя.",
                ]
            )
        else:
            appeal = f"маленький друг {voc}"
            praises = (
                [
                    f"В твои {age} {y_word} ты старался быть молодцом, и я очень горжусь тобой!",
                    f"К твоим {age} {y_word} накопилось немало добрых дел — я всё заметил.",
                    f"В {age} {y_word} ты уже умеешь радовать близких — так держать!",
                ]
                if behaved
                else [
                    f"В твои {age} {y_word} бывало всякое, но я точно знаю, что дальше ты будешь внимательнее!",
                    f"Небольшие шалости в {age} {y_word} — не беда, главное — помогать дома.",
                    f"Даже если в {age} {y_word} случались оплошности, я всё равно верю в тебя.",
                ]
            )
    elif group == "teen":
        appeal = voc
        if g == "female":
            praises = (
                [
                    f"К твоим {age} {y_word} ты уже многого добилась и не подводила близких!",
                    f"В {age} {y_word} твой характер заметен даже с Северного полюса.",
                    f"В {age} {y_word} у тебя уже есть стержень — это вызывает уважение.",
                ]
                if behaved
                else [
                    f"В {age} {y_word} отрезок был непростым, но у тебя всё впереди — верю в тебя!",
                    f"Бывали промахи, зато к {age} {y_word} опыт уже есть. В 2027-м вытянешь.",
                    f"Пусть в {age} {y_word} не всё шло гладко, главный урок уже усвоен.",
                ]
            )
        else:
            praises = (
                [
                    f"К твоим {age} {y_word} ты уже многого добился и не подводил близких!",
                    f"В {age} {y_word} твой характер заметен даже с Северного полюса.",
                    f"В {age} {y_word} у тебя уже есть стержень — это вызывает уважение.",
                ]
                if behaved
                else [
                    f"В {age} {y_word} отрезок был непростым, но у тебя всё впереди — верю в тебя!",
                    f"Бывали промахи, зато к {age} {y_word} опыт уже есть. В 2027-м вытянешь.",
                    f"Пусть в {age} {y_word} не всё шло гладко, главный урок уже усвоен.",
                ]
            )
    else:
        if g == "female":
            appeal = f"дорогая {voc}"
            praises = (
                [
                    f"К твоим {age} {y_word} ты сохранила надёжность и тепло — это дорогого стоит.",
                    f"В {age} {y_word} ты умеешь держать слово и быть опорой для близких.",
                    f"В {age} {y_word} твоя выдержка и доброта делают мир лучше.",
                ]
                if behaved
                else [
                    f"В {age} {y_word} пусть не всё шло по плану, дальше обязательно станет светлее.",
                    f"Иногда нужно выдохнуть — пусть грядущий этап даст тебе спокойную перезагрузку.",
                    f"Даже в сложные {age} {y_word} ты справилась — это уже победа.",
                ]
            )
        else:
            appeal = f"дорогой {voc}"
            praises = (
                [
                    f"К твоим {age} {y_word} ты сохранил надёжность и тепло — это дорогого стоит.",
                    f"В {age} {y_word} ты умеешь держать слово и быть опорой для близких.",
                    f"В {age} {y_word} твоя выдержка и доброта делают мир лучше.",
                ]
                if behaved
                else [
                    f"В {age} {y_word} пусть не всё шло по плану, дальше обязательно станет светлее.",
                    f"Иногда нужно выдохнуть — пусть грядущий этап даст тебе спокойную перезагрузку.",
                    f"Даже в сложные {age} {y_word} ты справился — это уже победа.",
                ]
            )

    bridges = [
        f"Я знаю, что ты любишь {hobby_acc}, и от всего сердца желаю получить {gift_acc}.",
        f"Когда выдаётся минутка на {hobby_time}, пусть {gift_acc} {become_word} отличным подарком.",
        f"Слышал, тебе по душе {hobby_acc} — пусть {gift_acc} точно {delight_word}.",
        f"Раз тебе нравится {hobby_acc}, пусть под ёлкой тебя {wait_verb} {gift_tree}.",
        f"За любовь к {hobby_acc} я особенно рад — пусть {gift_acc} {delight_word} тебя с первых дней.",
    ]

    speaker = random.choice(SPEAKER_LINES)
    if random.random() < 0.35:
        intro = f"{time_greeting}, {appeal}! {speaker}"
    else:
        greeting = random.choice(ORDINARY_GREETINGS).format(appeal=appeal)
        intro = f"{greeting} {speaker}"

    praise = random.choice(praises)
    bridge = random.choice(bridges)
    outro = random.choice(OUTROS)

    combined = f"{intro} {praise} {bridge} Пусть 2027-й принесёт {wish} {outro}"
    if "с наступающим" not in combined.lower():
        combined = f"{combined} С наступающим!"
    if combined.count("2027") > 1:
        parts = combined.split("2027")
        combined = parts[0] + "2027" + " следующего".join(parts[1:])
    return combined


async def safe_edit(query, text: str, reply_markup=None, parse_mode: str | None = None):
    try:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    except BadRequest as error:
        log.info("Редактирование пропущено: %s", error)


async def _countdown_status(bot, chat_id: int, status_id: int, started_mono: float, eta_seconds: int, stop_event: asyncio.Event):
    while not stop_event.is_set():
        elapsed = time.monotonic() - started_mono
        remaining = max(2, int(round(eta_seconds - elapsed)))
        try:
            await bot.edit_message_text(
                f"🎙️ Записываю твоё голосовое поздравление... Осталось {format_wait_time(remaining)}",
                chat_id=chat_id,
                message_id=status_id,
            )
        except BadRequest:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=2.5)
        except asyncio.TimeoutError:
            pass


async def process_job(app, job: dict):
    bot = app.bot
    chat_id = job["chat_id"]
    user_id = job["user_id"]
    status_id = job["status_msg_id"]
    started = time.monotonic()

    wish = random.choice(WISHES)
    hobby_text = resolve_hobby(job["hobby"], job.get("hobby_custom"))
    gift_text = resolve_gift(job["gift"], job.get("gift_custom"))
    gender = normalize_gender(job.get("gender"))
    text = build_text(
        name=job["name"],
        age=job["age"],
        time_of_day=job.get("time_of_day", "day"),
        behaved=job["behaved"],
        hobby=hobby_text,
        gift=gift_text,
        wish=wish,
        gender=gender,
    )

    eta_sec = estimate_wait_seconds(0, include_current=True)
    stop_event = asyncio.Event()
    updater_task = asyncio.create_task(_countdown_status(bot, chat_id, status_id, started, eta_sec, stop_event))

    try:
        audio, content_type = await asyncio.to_thread(synthesize, text)
        audio_bytes, ext, is_voice = await asyncio.to_thread(prepare_audio, audio, content_type)
        if is_voice:
            await bot.send_voice(chat_id, voice=io.BytesIO(audio_bytes), filename=f"greeting_2027.{ext}")
        else:
            await bot.send_audio(
                chat_id,
                audio=io.BytesIO(audio_bytes),
                filename=f"greeting_2027.{ext}",
                title="Поздравление от Деда Мороза",
            )
        JOB_DURATIONS.append(time.monotonic() - started)

        async with STORAGE_LOCK:
            inc_meta_int("greetings_total", 1)
            u = get_user(user_id)
            if u:
                update_user_fields(user_id, greetings_count=u.get("greetings_count", 0) + 1)
            tag = " [приоритет]" if job.get("priority") else ""
            tod = job.get("time_of_day", "day")
            add_history("greeting", user_id, (u or {}).get("username", ""), f"имя={job['name']}, возраст={job['age']}, пол={gender}, время={tod}{tag}")

        await bot.send_message(
            chat_id,
            "🎄 Готово! Вот твоё поздравление от Деда Мороза.",
            reply_markup=AGAIN_KB,
        )
    except Exception:
        log.exception("Пользователь %s: ошибка синтеза или отправки", user_id)
        async with STORAGE_LOCK:
            u = get_user(user_id)
            if u and not job.get("unlimited"):
                patch = {}
                if job.get("charged"):
                    patch["credits"] = u.get("credits", 0) + 1
                if job.get("priority_charged"):
                    patch["priority"] = u.get("priority", 0) + 1
                update_user_fields(user_id, **patch)
        await bot.send_message(
            chat_id,
            "😢 Не получилось записать поздравление. Запись возвращена на баланс, попробуй позже.",
            reply_markup=AGAIN_KB,
        )
    finally:
        stop_event.set()
        await updater_task
        try:
            await bot.delete_message(chat_id, status_id)
        except BadRequest:
            pass


async def queue_worker(app):
    global CURRENT_JOB
    log.info("Очередь запущена")
    while True:
        async with QUEUE_LOCK:
            if not QUEUED_JOBS:
                JOB_EVENT.clear()
                job = None
            else:
                prio_idx = next((i for i, j in enumerate(QUEUED_JOBS) if j.get("priority")), 0)
                job = QUEUED_JOBS.pop(prio_idx)
                CURRENT_JOB = job

        if job is None:
            await JOB_EVENT.wait()
            continue

        try:
            await process_job(app, job)
        except Exception:
            log.exception("Ошибка в обработке задачи")
        finally:
            async with QUEUE_LOCK:
                CURRENT_JOB = None
                ACTIVE_USERS.discard(job["user_id"])


async def post_init(app):
    global JOB_EVENT
    JOB_EVENT = asyncio.Event()
    app.bot_data["invoices"] = {}
    app.bot_data["queue_task"] = asyncio.create_task(queue_worker(app))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_reply(update, context):
        return
    user = update.effective_user
    context.user_data.clear()
    async with get_user_lock(user.id):
        async with STORAGE_LOCK:
            ensure_user(user)
    await update.message.reply_text(WELCOME_TEXT, reply_markup=main_menu_kb(user.id))


def profile_text(user_id: int) -> str:
    u = get_user(user_id) or {}
    unlim = admin_has_unlimited(user_id)
    prio_inf = admin_has_priority(user_id)
    status = "♾️ Безлимит (админ)" if unlim else f"{u.get('credits', 0)} шт."
    prio = "♾️ Всегда (админ)" if prio_inf else f"{u.get('priority', 0)} шт."
    uname = f"@{u['username']}" if u.get("username") else "не указан"
    gender_raw = u.get("gender", "")
    gender_label = "👦 Мужской" if gender_raw == "male" else ("👧 Женский" if gender_raw == "female" else "выбирается при записи")
    return (
        "👤 <b>Профиль</b>\n\n"
        f"ID: <code>{user_id}</code>\n"
        f"Username: {uname}\n"
        f"Пол: <b>{gender_label}</b>\n"
        f"Записей: <b>{status}</b>\n"
        f"Приоритетов: <b>{prio}</b>\n"
        f"Поздравлений: <b>{u.get('greetings_count', 0)}</b>\n"
        f"Потрачено звёзд: <b>{u.get('stars_spent', 0)} ⭐</b>"
    )


async def send_stars_invoice(chat_id: int, user_id: int, context: ContextTypes.DEFAULT_TYPE, kind: str, count: int):
    if kind == "priority":
        stars = calc_priority_stars(count, user_id)
        title = f"Приоритет в очереди ({count} шт.)"
        description = f"Проход в начало очереди при записи поздравления ({stars} ⭐)."
        payload = f"priority:{count}"
        label = f"Приоритет ({count} шт.)"
    else:
        stars = calc_bulk_stars(count, user_id)
        title = f"Поздравление от Деда Мороза ({count} шт.)"
        description = f"Покупка {count} голосовых поздравлений с наступающим ({stars} ⭐, опт)."
        payload = f"credits:{count}"
        label = f"{count} запись(и)"

    msg = await context.bot.send_invoice(
        chat_id=chat_id,
        title=title,
        description=description,
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=label, amount=stars)],
    )
    context.application.bot_data.setdefault("invoices", {})[(user_id, payload)] = (chat_id, msg.message_id)


async def enqueue_greeting_with_choice(
    query_or_msg,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    is_callback: bool,
    use_priority: bool,
):
    gender = context.user_data.get("gender")
    if gender not in ("male", "female"):
        context.user_data["step"] = "gender"
        if is_callback:
            await safe_edit(query_or_msg, GENDER_TEXT, reply_markup=GENDER_KB)
        else:
            await query_or_msg.reply_text(GENDER_TEXT, reply_markup=GENDER_KB)
        return

    unlimited = admin_has_unlimited(user_id)
    charged = False
    priority_charged = False

    async with QUEUE_LOCK:
        if user_id in ACTIVE_USERS:
            msg = "Твоё поздравление уже в очереди, подожди 🎁"
            if is_callback:
                await query_or_msg.answer(msg, show_alert=True)
            else:
                await query_or_msg.reply_text(msg)
            return

    async with STORAGE_LOCK:
        u = get_user(user_id)
        if not u:
            return
        if not unlimited:
            if u.get("credits", 0) <= 0:
                text = f"⭐ Бесплатная запись уже использована. Открой «Магазин» (от {STAR_PRICE} ⭐)."
                if is_callback:
                    await safe_edit(query_or_msg, text, reply_markup=SHOP_KB)
                else:
                    await query_or_msg.reply_text(text, reply_markup=SHOP_KB)
                return
            new_credits = u.get("credits", 0) - 1
            new_prio = u.get("priority", 0)
            if use_priority and new_prio > 0:
                new_prio -= 1
                priority_charged = True
            else:
                use_priority = False
            update_user_fields(user_id, credits=new_credits, priority=new_prio, free_claimed=1)
            charged = True
        else:
            use_priority = bool(use_priority) and admin_has_priority(user_id)

    snapshot = {
        "name": context.user_data.get("name", "Друг"),
        "age": context.user_data.get("age", 12),
        "gender": gender,
        "time_of_day": context.user_data.get("time_of_day", "day"),
        "behaved": context.user_data.get("behaved", True),
        "hobby": context.user_data.get("hobby", "games"),
        "hobby_custom": context.user_data.get("hobby_custom"),
        "gift": context.user_data.get("gift", "book"),
        "gift_custom": context.user_data.get("gift_custom"),
    }
    context.user_data["step"] = "queued"
    target_msg = query_or_msg.message if is_callback else query_or_msg

    async with QUEUE_LOCK:
        ACTIVE_USERS.add(user_id)
        ahead = sum(1 for j in QUEUED_JOBS if j.get("priority")) if use_priority else len(QUEUED_JOBS)
        has_current = CURRENT_JOB is not None
        eta = format_wait_time(estimate_wait_seconds(ahead, include_current=has_current))
        prio_note = " ⚡ (приоритет)" if use_priority else ""
        status = await target_msg.reply_text(f"⏳ В очереди{prio_note}. Впереди: {ahead} чел. ({eta}) 🎅")
        job = {
            "chat_id": target_msg.chat_id,
            "user_id": user_id,
            "unlimited": unlimited,
            "charged": charged,
            "priority": use_priority,
            "priority_charged": priority_charged,
            "status_msg_id": status.message_id,
            **snapshot,
        }
        QUEUED_JOBS.append(job)
        if JOB_EVENT:
            JOB_EVENT.set()

    if is_callback:
        await safe_edit(query_or_msg, "✅ Ответы получены, Дед Мороз готовит поздравление 🎄")


async def ask_or_enqueue(query_or_msg, context: ContextTypes.DEFAULT_TYPE, user_id: int, is_callback: bool):
    if context.user_data.get("gender") not in ("male", "female"):
        context.user_data["step"] = "gender"
        if is_callback:
            await safe_edit(query_or_msg, GENDER_TEXT, reply_markup=GENDER_KB)
        else:
            await query_or_msg.reply_text(GENDER_TEXT, reply_markup=GENDER_KB)
        return
    u = get_user(user_id) or {}
    has_prio = admin_has_priority(user_id) or u.get("priority", 0) > 0
    if has_prio:
        context.user_data["step"] = "choose_prio"
        kb = Kb([
            [Btn("⚡ Использовать приоритет", callback_data="prio_choice:yes")],
            [Btn("⏳ Обычная очередь", callback_data="prio_choice:no")],
        ])
        text = "⚡ У тебя есть приоритет в очереди. Использовать его сейчас или пойти по обычной очереди?"
        if is_callback:
            await safe_edit(query_or_msg, text, reply_markup=kb)
        else:
            await query_or_msg.reply_text(text, reply_markup=kb)
        return
    await enqueue_greeting_with_choice(query_or_msg, context, user_id, is_callback, use_priority=False)


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_reply(update, context):
        return
    query = update.callback_query
    try:
        await query.answer()
    except BadRequest:
        pass

    data = query.data
    user = query.from_user
    user_id = user.id
    step = context.user_data.get("step")

    async with get_user_lock(user_id):
        async with STORAGE_LOCK:
            u = ensure_user(user)

        if data == "menu":
            context.user_data.clear()
            await safe_edit(query, WELCOME_TEXT, reply_markup=main_menu_kb(user_id))
        elif data == "info":
            await safe_edit(query, INFO_TEXT, reply_markup=BACK_KB)
        elif data == "profile":
            await safe_edit(query, profile_text(user_id), parse_mode="HTML", reply_markup=BACK_KB)
        elif data == "shop":
            credits = "♾️" if admin_has_unlimited(user_id) else str(u.get("credits", 0))
            prio = "♾️" if admin_has_priority(user_id) else str(u.get("priority", 0))
            test_note = "\n🧪 <b>Включён тест админа: любая оплата = 1 ⭐</b>" if is_admin_test_stars(user_id) else ""
            lines = [
                f"⭐ <b>Магазин</b>{test_note}",
                f"Записей: <b>{credits}</b> | Приоритетов: <b>{prio}</b>\n",
                "Оптовые пакеты:",
                f"• 1 шт — {calc_bulk_stars(1, user_id)} ⭐",
                f"• 3 шт — {calc_bulk_stars(3, user_id)} ⭐ (скидка)",
                f"• 5 шт — {calc_bulk_stars(5, user_id)} ⭐ (скидка)",
                f"• 10 шт — {calc_bulk_stars(10, user_id)} ⭐ (опт)",
                f"• 15 шт — {calc_bulk_stars(15, user_id)} ⭐ (макс. опт)",
                f"• ⚡ Приоритет — {calc_priority_stars(1, user_id)} ⭐",
            ]
            await safe_edit(query, "\n".join(lines), parse_mode="HTML", reply_markup=SHOP_KB)
        elif data == "buy:custom":
            context.user_data["step"] = "buy_custom"
            await safe_edit(query, "✍️ Введи количество записей числом (например: 7 или 25). Чем больше — тем ниже цена за штуку.", reply_markup=BACK_KB)
        elif data.startswith("buy:"):
            await send_stars_invoice(query.message.chat_id, user_id, context, "credits", int(data.split(":", 1)[1]))
        elif data.startswith("buy_prio:"):
            await send_stars_invoice(query.message.chat_id, user_id, context, "priority", int(data.split(":", 1)[1]))
        elif data == "back:age":
            context.user_data["step"] = "age"
            await safe_edit(query, AGE_TEXT, reply_markup=BACK_KB)
        elif data == "back:gender":
            context.user_data["step"] = "gender"
            await safe_edit(query, GENDER_TEXT, reply_markup=GENDER_KB)
        elif data == "back:tod":
            context.user_data["step"] = "tod"
            await safe_edit(query, TIMEOFDAY_TEXT, reply_markup=TIMEOFDAY_KB)
        elif data == "back:behaved":
            context.user_data["step"] = "behaved"
            await safe_edit(query, BEHAVED_TEXT, reply_markup=BEHAVED_KB)
        elif data == "back:hobby":
            context.user_data["step"] = "hobby"
            await safe_edit(query, HOBBY_TEXT, reply_markup=hobby_kb_for_age(context.user_data["age"]))
        elif data == "greet":
            async with QUEUE_LOCK:
                already_active = user_id in ACTIVE_USERS
            if already_active:
                await query.answer("Твоё поздравление уже в очереди, подожди 🎁", show_alert=True)
                return
            if not admin_has_unlimited(user_id) and u.get("credits", 0) <= 0:
                await safe_edit(query, f"⭐ Записи закончились. Зайди в «Магазин» (от {STAR_PRICE} ⭐).", reply_markup=SHOP_KB)
                return
            context.user_data.clear()
            context.user_data["step"] = "name"
            await safe_edit(query, NAME_TEXT, reply_markup=BACK_KB)
        elif data.startswith("gender:") and step == "gender":
            gender_val = data.split(":", 1)[1]
            if gender_val not in ("male", "female"):
                await query.answer("Выбери мужской или женский пол", show_alert=True)
                return
            context.user_data["gender"] = gender_val
            update_user_fields(user_id, gender=gender_val)
            context.user_data["step"] = "tod"
            await safe_edit(query, TIMEOFDAY_TEXT, reply_markup=TIMEOFDAY_KB)
        elif data.startswith("tod:") and step == "tod":
            if context.user_data.get("gender") not in ("male", "female"):
                context.user_data["step"] = "gender"
                await safe_edit(query, GENDER_TEXT, reply_markup=GENDER_KB)
                return
            context.user_data["time_of_day"] = data.split(":", 1)[1]
            context.user_data["step"] = "behaved"
            await safe_edit(query, BEHAVED_TEXT, reply_markup=BEHAVED_KB)
        elif data.startswith("behaved:") and step == "behaved":
            context.user_data["behaved"] = data == "behaved:yes"
            context.user_data["step"] = "hobby"
            await safe_edit(query, HOBBY_TEXT, reply_markup=hobby_kb_for_age(context.user_data["age"]))
        elif data.startswith("hobby:") and step == "hobby":
            val = data.split(":", 1)[1]
            if val == "custom":
                context.user_data["step"] = "hobby_custom"
                await safe_edit(query, "✍️ Напиши своё любимое занятие текстом.", reply_markup=BACK_KB)
                return
            context.user_data["hobby"] = val
            context.user_data["step"] = "gift"
            await safe_edit(query, GIFT_TEXT, reply_markup=gift_kb_for_age(context.user_data["age"]))
        elif data.startswith("gift:") and step == "gift":
            val = data.split(":", 1)[1]
            if val == "custom":
                context.user_data["step"] = "gift_custom"
                await safe_edit(query, "✍️ Напиши, какой подарок хочешь получить.", reply_markup=BACK_KB)
                return
            context.user_data["gift"] = val
            await ask_or_enqueue(query, context, user_id, is_callback=True)
        elif data.startswith("prio_choice:") and step == "choose_prio":
            use_prio = data.split(":", 1)[1] == "yes"
            await enqueue_greeting_with_choice(query, context, user_id, is_callback=True, use_priority=use_prio)
        elif data.startswith("admin:"):
            if not is_admin(user_id):
                await query.answer("Нет доступа", show_alert=True)
                return
            action = data.split(":", 1)[1]
            if action == "panel":
                context.user_data.pop("admin_mode", None)
                await safe_edit(query, "🛠️ <b>Админ-панель</b>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "toggle_test":
                set_meta_bool("admin_test_stars", not is_admin_test_stars(user_id))
                await safe_edit(query, "🛠️ <b>Админ-панель</b>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "toggle_unlim":
                set_meta_bool("admin_unlimited", not admin_has_unlimited(user_id))
                await safe_edit(query, "🛠️ <b>Админ-панель</b>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "toggle_prio":
                set_meta_bool("admin_priority", not admin_has_priority(user_id))
                await safe_edit(query, "🛠️ <b>Админ-панель</b>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "stats":
                async with QUEUE_LOCK:
                    ahead = len(QUEUED_JOBS)
                    prio_count = sum(1 for j in QUEUED_JOBS if j.get("priority"))
                    has_current = CURRENT_JOB is not None
                eta = format_wait_time(estimate_wait_seconds(ahead, include_current=has_current))
                with _connect_db() as conn:
                    users_cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
                    bans_cnt = conn.execute("SELECT COUNT(*) AS c FROM bans").fetchone()["c"]
                await safe_edit(
                    query,
                    f"📊 <b>Статистика</b>\n\nПользователей: <b>{users_cnt}</b> | Банов: <b>{bans_cnt}</b>\n"
                    f"Поздравлений: <b>{get_meta_int('greetings_total')}</b>\nЗвёзд: <b>{get_meta_int('stars_total')} ⭐</b>\n"
                    f"Очередь: <b>{ahead}</b> (приор: {prio_count}, актив: {1 if has_current else 0}, {eta})",
                    parse_mode="HTML",
                    reply_markup=admin_kb(user_id),
                )
            elif action == "users":
                with _connect_db() as conn:
                    rows = conn.execute("SELECT * FROM users ORDER BY user_id DESC LIMIT 20").fetchall()
                lines = ["👥 <b>Пользователи (20):</b>"]
                for entry in rows:
                    uname = f"@{entry['username']}" if entry["username"] else str(entry["user_id"])
                    lines.append(f"• {uname} — зап: {entry['credits']}, приор: {entry['priority']}, игр: {entry['greetings_count']}")
                await safe_edit(query, "\n".join(lines), parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "bans":
                with _connect_db() as conn:
                    rows = conn.execute("SELECT * FROM bans ORDER BY created_at DESC LIMIT 20").fetchall()
                lines = ["🔨 <b>Баны (20):</b>"]
                if not rows:
                    lines.append("Список пуст.")
                for r in rows:
                    lines.append(f"• @{r['username']} — {r['reason']} ({r['created_at']})")
                await safe_edit(query, "\n".join(lines), parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "history":
                with _connect_db() as conn:
                    rows = conn.execute("SELECT * FROM history ORDER BY id DESC LIMIT 15").fetchall()
                lines = ["📜 <b>История (15):</b>"]
                for h in rows:
                    uname = f"@{h['username']}" if h["username"] else str(h["user_id"])
                    lines.append(f"• [{h['time']}] {h['type']} — {uname}: {h['details']}")
                await safe_edit(query, "\n".join(lines), parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "give":
                context.user_data["admin_mode"] = "give"
                await safe_edit(query, "➕ Выдача записей. Введи: <code>@username кол-во</code>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "take":
                context.user_data["admin_mode"] = "take"
                await safe_edit(query, "➖ Списание записей. Введи: <code>@username кол-во</code>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "give_prio":
                context.user_data["admin_mode"] = "give_prio"
                await safe_edit(query, "⚡ Выдача приоритетов. Введи: <code>@username кол-во</code>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "take_prio":
                context.user_data["admin_mode"] = "take_prio"
                await safe_edit(query, "⚡− Списание приоритетов. Введи: <code>@username кол-во</code>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "ban":
                context.user_data["admin_mode"] = "ban"
                await safe_edit(query, "🚫 Введи: <code>@username причина</code>", parse_mode="HTML", reply_markup=admin_kb(user_id))
            elif action == "unban":
                context.user_data["admin_mode"] = "unban"
                await safe_edit(query, "✅ Введи: <code>@username</code>", parse_mode="HTML", reply_markup=admin_kb(user_id))
        else:
            await query.message.reply_text("👇 Нажми /start", reply_markup=main_menu_kb(user_id))


async def precheckout_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_reply(update, context):
        return
    await update.pre_checkout_query.answer(ok=True)


async def successful_payment_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_reply(update, context):
        return
    payment = update.message.successful_payment
    user = update.effective_user
    payload = payment.invoice_payload or ""

    inv_info = context.application.bot_data.get("invoices", {}).pop((user.id, payload), None)
    if inv_info:
        try:
            await context.bot.delete_message(inv_info[0], inv_info[1])
        except BadRequest:
            pass

    async with get_user_lock(user.id):
        async with STORAGE_LOCK:
            u = ensure_user(user)
            inc_meta_int("stars_total", payment.total_amount)
            new_spent = u.get("stars_spent", 0) + payment.total_amount
            if payload.startswith("priority:"):
                count = int(payload.split(":", 1)[1])
                new_prio = u.get("priority", 0) + count
                update_user_fields(user.id, stars_spent=new_spent, priority=new_prio)
                add_history("stars_prio", user.id, user.username or "", f"+{count} приоритет за {payment.total_amount} ⭐")
                text = f"⚡ Оплата прошла! Приоритетов: {new_prio}."
            else:
                count = int(payload.split(":", 1)[1]) if payload.startswith("credits:") else 1
                new_credits = u.get("credits", 0) + count
                update_user_fields(user.id, stars_spent=new_spent, credits=new_credits)
                add_history("stars_buy", user.id, user.username or "", f"+{count} записей за {payment.total_amount} ⭐")
                text = f"⭐ Оплата прошла! Записей на балансе: {new_credits}."
    await update.message.reply_text(text, reply_markup=main_menu_kb(user.id))


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_reply(update, context):
        return
    user = update.effective_user
    user_id = user.id
    text = update.message.text.strip()

    async with get_user_lock(user_id):
        async with STORAGE_LOCK:
            ensure_user(user)

        admin_mode = context.user_data.get("admin_mode")
        if admin_mode in ("give", "take", "give_prio", "take_prio", "ban", "unban") and is_admin(user_id):
            if admin_mode == "ban":
                parts = text.split(maxsplit=1)
                if len(parts) < 2 or not parts[0].lstrip("@"):
                    await update.message.reply_text("Формат: @username причина", reply_markup=admin_kb(user_id))
                    return
                ok, msg, target_uid = ban_user(parts[0], parts[1], user_id)
                if ok:
                    context.user_data.pop("admin_mode", None)
                    notified = await notify_user(
                        context.bot,
                        target_uid,
                        f"🚫 Вы были забанены в боте.\nПричина: {parts[1].strip()}",
                    )
                    if target_uid:
                        msg += "\n📩 Уведомление отправлено." if notified else "\n⚠️ Не удалось доставить уведомление."
                await update.message.reply_text(msg, reply_markup=admin_kb(user_id))
                return

            if admin_mode == "unban":
                target_name = text.split()[0].lstrip("@") if text.split() else ""
                if not target_name:
                    await update.message.reply_text("Формат: @username", reply_markup=admin_kb(user_id))
                    return
                ok, msg, target_uid = unban_user(target_name)
                if ok:
                    context.user_data.pop("admin_mode", None)
                    notified = await notify_user(
                        context.bot,
                        target_uid,
                        "✅ Вы были разбанены в боте! Теперь снова можете пользоваться поздравлениями.",
                    )
                    if target_uid:
                        msg += "\n📩 Уведомление отправлено." if notified else "\n⚠️ Не удалось доставить уведомление."
                await update.message.reply_text(msg, reply_markup=admin_kb(user_id))
                return

            parts = text.split()
            if len(parts) != 2 or not parts[1].isdigit():
                await update.message.reply_text("Формат: @username количество", reply_markup=admin_kb(user_id))
                return
            target_name, amount = parts[0].lstrip("@"), int(parts[1])
            async with STORAGE_LOCK:
                target = find_user_by_username(target_name)
                if not target:
                    await update.message.reply_text(f"@{target_name} не найден.", reply_markup=admin_kb(user_id))
                    return
                target_uid = target["user_id"]
                if admin_mode == "give":
                    new_bal = target.get("credits", 0) + amount
                    update_user_fields(target_uid, credits=new_bal)
                    add_history("admin_give", target_uid, target.get("username", ""), f"+{amount} записей")
                    msg = f"✅ Выдано {amount} записей @{target_name}. Баланс: {new_bal}"
                    notify_text = f"🎁 Администратор выдал вам +{amount} записей!\nТекущий баланс: {new_bal} шт."
                elif admin_mode == "take":
                    new_bal = max(0, target.get("credits", 0) - amount)
                    update_user_fields(target_uid, credits=new_bal)
                    add_history("admin_take", target_uid, target.get("username", ""), f"-{amount} записей")
                    msg = f"✅ Забрано {amount} записей у @{target_name}. Баланс: {new_bal}"
                    notify_text = f"ℹ️ Администратор списал у вас {amount} записей.\nТекущий баланс: {new_bal} шт."
                elif admin_mode == "give_prio":
                    new_prio = target.get("priority", 0) + amount
                    update_user_fields(target_uid, priority=new_prio)
                    add_history("admin_give_prio", target_uid, target.get("username", ""), f"+{amount} приор.")
                    msg = f"⚡ Выдано {amount} приоритетов @{target_name}. Приоритетов: {new_prio}"
                    notify_text = f"⚡ Администратор выдал вам +{amount} приоритетов в очереди!\nТекущий баланс: {new_prio} шт."
                else:
                    new_prio = max(0, target.get("priority", 0) - amount)
                    update_user_fields(target_uid, priority=new_prio)
                    add_history("admin_take_prio", target_uid, target.get("username", ""), f"-{amount} приор.")
                    msg = f"⚡− Забрано {amount} приоритетов у @{target_name}. Приоритетов: {new_prio}"
                    notify_text = f"ℹ️ Администратор списал у вас {amount} приоритетов.\nТекущий баланс: {new_prio} шт."
            notified = await notify_user(context.bot, target_uid, notify_text)
            msg += "\n📩 Уведомление отправлено." if notified else "\n⚠️ Не удалось доставить уведомление."
            context.user_data.pop("admin_mode", None)
            await update.message.reply_text(msg, reply_markup=admin_kb(user_id))
            return

        step = context.user_data.get("step")
        if step == "buy_custom":
            if not text.isdigit() or not (1 <= int(text) <= 500):
                await update.message.reply_text("✍️ Введи число записей от 1 до 500.")
                return
            count = int(text)
            context.user_data.pop("step", None)
            await send_stars_invoice(update.message.chat_id, user_id, context, "credits", count)
        elif step == "name":
            if not text[:50]:
                await update.message.reply_text("✍️ Напиши имя текстом.")
                return
            context.user_data["name"] = text[:50]
            context.user_data["step"] = "age"
            await update.message.reply_text(AGE_TEXT, reply_markup=BACK_KB)
        elif step == "age":
            if not text.isdigit() or not (1 <= int(text) <= 120):
                await update.message.reply_text("✍️ Напиши свой реальный возраст числом от 1 до 120.")
                return
            context.user_data["age"] = int(text)
            context.user_data["step"] = "gender"
            await update.message.reply_text(GENDER_TEXT, reply_markup=GENDER_KB)
        elif step == "gender":
            await update.message.reply_text(GENDER_TEXT, reply_markup=GENDER_KB)
        elif step == "hobby_custom":
            if not text[:80]:
                await update.message.reply_text("✍️ Напиши занятие текстом.")
                return
            context.user_data["hobby"] = "custom"
            context.user_data["hobby_custom"] = text[:80]
            context.user_data["step"] = "gift"
            await update.message.reply_text(GIFT_TEXT, reply_markup=gift_kb_for_age(context.user_data["age"]))
        elif step == "gift_custom":
            if not text[:80]:
                await update.message.reply_text("✍️ Напиши подарок текстом.")
                return
            context.user_data["gift"] = "custom"
            context.user_data["gift_custom"] = text[:80]
            await ask_or_enqueue(update.message, context, user_id, is_callback=False)
        elif step == "queued":
            await update.message.reply_text("⏳ Поздравление уже в очереди, подожди немного 🎁")
        else:
            await update.message.reply_text("👇 Нажми кнопку ниже или /start", reply_markup=main_menu_kb(user_id))


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error("Необработанная ошибка: %s", context.error, exc_info=context.error)


def main():
    init_db()
    builder = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(30)
        .post_init(post_init)
    )
    if TELEGRAM_PROXY:
        builder = builder.proxy(TELEGRAM_PROXY).get_updates_proxy(TELEGRAM_PROXY)

    application = builder.build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(on_button))
    application.add_handler(PreCheckoutQueryHandler(precheckout_callback))
    application.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(on_error)

    log.info("Бот запускается...")
    application.run_polling(allowed_updates=Update.ALL_TYPES, bootstrap_retries=-1)


if __name__ == "__main__":
    main()
