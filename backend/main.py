"""BIOTORF Business OS · backend v0.1 — сервис коммуникаций.

REST API для ленты «Коммуникации» (звонки + Telegram + WhatsApp) и входящие
вебхуки от интеграций. Хранилище — SQLite (backend/comms.db).

Запуск:
    cd backend
    pip install -r requirements.txt
    uvicorn main:app --reload --port 8787

Вебхуки (заполните секреты в .env / переменных окружения):
    POST /webhooks/telegram   — Telegram Bot API (getUpdates-воркер или webhook)
    POST /webhooks/whatsapp   — WhatsApp Business Cloud API
    POST /webhooks/telephony  — IP-телефония (любой конструктор CDR, см. normalize_cdr)

Проверка:
    GET  /health
    GET  /api/comms
    docs: http://localhost:8787/docs
"""

import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import AwareDatetime, BaseModel, Field, StrictBool

TESTER_MODE = os.environ.get("CRM_TESTER_MODE") == "1"
if TESTER_MODE:
    if os.environ.get("DB_BACKEND") != "sqlite" or os.environ.get("DATABASE_URL"):
        raise RuntimeError("Режим тестера требует отдельный экземпляр с SQLite без DATABASE_URL.")
    if not os.environ.get("CRM_PROGRAMMER_LOGIN", "").strip() or len(os.environ.get("AUTH_PASSWORD", "")) < 12:
        raise RuntimeError("Настройте CRM_PROGRAMMER_LOGIN и отдельный пароль тестера длиной от 12 символов.")
    tester_directory = tempfile.TemporaryDirectory(prefix="biotorf-tester-")
    os.environ["DB_PATH"] = str(Path(tester_directory.name) / "sandbox.sqlite")
    os.environ["MEDIA_DIR"] = str(Path(tester_directory.name) / "media")
    os.environ["FARMS_FILE"] = str(Path(tester_directory.name) / "farms.json")
    os.environ["AUTH_SECRET"] = secrets.token_urlsafe(48)
    os.environ["DEV_MODE"] = "0"

import auth
import farms_index
import db as store
import psycopg   # OperationalError — «БД недоступна» в middleware (503 вместо 500)
if store.IS_POSTGRES:
    from pg import check_connection as pg_check
import logistics
import inventory
import manufacturing_api
import stock_catalog
import stock_cost_migration
import stock_costing
import stock_migration
import department_tasks
import channels
import chat_inbox
import crm
import crm_automation
import record_photos
import users
import whatsapp_client
import whatsapp_templates
import tester_tools
import employee_messages

PROGRAMMER_LOGIN = users.norm_login(os.environ.get("CRM_PROGRAMMER_LOGIN", ""))

# Единая точка логирования вместо print(): уровень настраивается переменной
# LOG_LEVEL (по умолчанию INFO; в проде можно поставить WARNING).
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("biotorf")

# ── конфигурация ─────────────────────────────────────────────────────────────
def _env(name: str, default: str = "") -> str:
    # приоритет: переменные окружения (Docker compose задаёт их явно), затем файл .env
    val = os.environ.get(name)
    if val is not None and val != "":
        return val
    env_file = Path(__file__).resolve().parent / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    return default


FARMS_FILE = Path(_env("FARMS_FILE", str(Path(__file__).resolve().parent / "farms.json")))

TELEGRAM_SECRET = _env("TELEGRAM_WEBHOOK_SECRET")          # X-Bot-Secret для TG-воркера
WHATSAPP_APP_SECRET = _env("WHATSAPP_APP_SECRET")          # подпись POST-событий Meta
WHATSAPP_VERIFY_TOKEN = _env("WHATSAPP_VERIFY_TOKEN")       # GET-проверка callback при настройке
TELEPHONY_TOKEN = _env("TELEPHONY_TOKEN")                  # ?token= для телефонии

# ── WhatsApp Cloud API (исходящая отправка из ленты) ──
# Fallback-значения из .env; основной источник — аккаунты каналов, подключённые
# из UI («Настройки → Каналы»), см. channels.get_secret / wa_credentials.
WHATSAPP_SEND_TOKEN = (_env("WHATSAPP_TOKEN") or "").strip()               # постоянный Access Token Meta
WHATSAPP_PHONE_NUMBER_ID = (_env("WHATSAPP_PHONE_NUMBER_ID") or "").strip()  # id бизнес-номера


def tg_token() -> str:
    return _env("TELEGRAM_BOT_TOKEN").strip() or channels.get_secret("telegram", "token") or ""


def tg_webhook_secret() -> str:
    return TELEGRAM_SECRET.strip() or channels.get_secret("telegram", "secret") or ""


def wa_send_creds() -> tuple[str, str]:
    if WHATSAPP_SEND_TOKEN and WHATSAPP_PHONE_NUMBER_ID:
        return WHATSAPP_SEND_TOKEN, WHATSAPP_PHONE_NUMBER_ID
    token, number = channels.wa_credentials()
    return token or "", number or ""


def channel_outbox_enabled(kind: str) -> bool:
    return _env(f"CHANNEL_OUTBOX_ENABLED_{kind.upper()}").strip().lower() in {"1", "true", "yes", "on"}


def channel_outbound_url(kind: str) -> str:
    return _env(f"CHANNEL_OUTBOUND_WEBHOOK_{kind.upper()}").strip()


def channel_status(kind: str, enabled: bool) -> dict:
    if not enabled:
        return {"mode": "disabled", "inbound": False, "reason": "Канал отключён в настройках."}
    if kind == "call":
        return {"mode": "archive", "inbound": bool(TELEPHONY_TOKEN), "reason": "Здесь хранится журнал звонков."}
    if kind == "telegram":
        inbound = bool(tg_webhook_secret())
        if tg_token():
            return {"mode": "direct", "inbound": inbound, "verified": bool(TELEGRAM_BOT_INFO)}
    elif kind == "whatsapp":
        inbound = bool(WHATSAPP_APP_SECRET)
        if all(wa_send_creds()):
            return {"mode": "direct", "inbound": inbound, "verified": bool(WHATSAPP_INFO and WHATSAPP_INFO.get("ok"))}
        return {"mode": "archive", "inbound": inbound, "reason": "Для отправки нужен подключённый номер WhatsApp Business."}
    else:
        inbound = bool(channels.get_secret(kind, "secret"))
        if channel_outbound_url(kind):
            return {"mode": "direct", "inbound": inbound}
    if channel_outbox_enabled(kind):
        return {"mode": "queue", "inbound": inbound, "reason": "Сообщения отправляет внешний коннектор из очереди."}
    reason = "Канал принимает сообщения. Исходящая отправка пока не настроена." if inbound else "Исходящий коннектор пока не настроен."
    return {"mode": "archive", "inbound": inbound, "reason": reason}

CORS_ORIGINS = [o.strip() for o in _env(
    "CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,null").split(",") if o.strip()]

# ── авторизация (backend/auth.py): значения из окружения / .env ──
os.environ.setdefault("AUTH_SECRET", _env("AUTH_SECRET"))
os.environ.setdefault("AUTH_PASSWORD", _env("AUTH_PASSWORD"))
os.environ.setdefault("AUTH_TOKEN_TTL", _env("AUTH_TOKEN_TTL", str(auth.DEFAULT_AUTH_TOKEN_TTL)))
os.environ.setdefault("AUTH_DEFAULT_ROLE", _env("AUTH_DEFAULT_ROLE", "director"))
os.environ.setdefault("DEV_MODE", _env("DEV_MODE"))
auth.AUTH_SECRET = os.environ["AUTH_SECRET"].strip()
auth.AUTH_PASSWORD = os.environ["AUTH_PASSWORD"].strip()
try:
    auth.AUTH_TOKEN_TTL = int(os.environ["AUTH_TOKEN_TTL"] or 43200)
except ValueError:
    auth.AUTH_TOKEN_TTL = auth.DEFAULT_AUTH_TOKEN_TTL
auth.DEV_MODE = os.environ["DEV_MODE"].strip().lower() in ("1", "true", "yes", "on")

# Хранилище медиафайлов (голосовые Telegram): скачанные входящие и запись исходящих.
# Лежит рядом с БД — в Docker это тот же volume /data, файлы переживают пересборку.
MEDIA_DIR = Path(_env("MEDIA_DIR") or (store.DB_PATH.parent / "media"))  # legacy-путь; в Docker задаётся MEDIA_DIR=/data/media


def media_path(media_id: str) -> Path | None:
    """Безопасная резолвка mediaId → путь на диске (только наши файлы .oga/.ogg)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", media_id or ""):
        return None
    for ext in (".oga", ".ogg"):
        p = MEDIA_DIR / f"{media_id}{ext}"
        if p.exists():
            return p
    return None

app = FastAPI(title="BIOTORF Business OS · Comms API", version="0.2.0")
app.include_router(record_photos.router)
app.include_router(department_tasks.router)
app.include_router(employee_messages.router)
app.include_router(manufacturing_api.router)
if TESTER_MODE:
    app.include_router(tester_tools.router)


def _ensure_channels_schema():
    try:
        channels.ensure_schema()
    except Exception as e:
        log.warning("[channels] схема не готова: %s", e)


def _ensure_schema():
    """Инициализация схемы (SQLite или PostgreSQL).

    В PG-режиме вызывается из фонового потока с ретраями (_schema_worker),
    а не из startup-хука: если база ещё не поднялась (общий старт в docker
    compose, медленный первый initdb), блокирующий executescript() вешал
    startup, uvicorn не открывал порт, health-check платформы убивал
    контейнер — и весь стек падал через 20–30 секунд после деплоя.

    Атомарность по операторам: раньше один битый оператор в schema.sql
    откатывал всю транзакцию executescript() — база поднималась «наполовину»
    (например, comms есть, chat_drafts нет) и каждый PUT /api/chat/.../draft
    падал в 500, пока фоновый retry не повторял ту же ошибку. Теперь каждый
    оператор применяется отдельно; успех = все известные таблицы созданы,
    иначе — False и повтор. Успех логируется списком таблиц — по этой строке
    в логах видно, что схема полная."""
    try:
        store.init_db()
        with store.connect() as conn:
            logistics.init_tables(conn)
            crm.init_tables(conn)
            record_photos.init_tables(conn)
            users.init_tables(conn)
            employee_messages.init_tables(conn)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS employee_profiles ("
                "login TEXT PRIMARY KEY REFERENCES users(login) ON DELETE CASCADE, "
                "details TEXT NOT NULL DEFAULT '{}', photo BYTEA)"
            )
        with store.connect() as conn:
            crm.backfill_card_numbers(conn)
        _ensure_channels_schema()
        if store.IS_POSTGRES:
            missing = _missing_pg_tables()
            if missing:
                log.warning("[db] схема неполная — не созданы таблицы %s; повтор",
                            ", ".join(missing))
                return False
            log.info("[db] схема готова полностью: %s", ", ".join(_PG_SCHEMA_TABLES))
        return True
    except Exception as e:
        log.warning("[db] схема не готова (%s: %s) — повторим в фоновом режиме",
                    type(e).__name__, str(e)[:200])
        return False


# таблицы, которые ОБЯЗАНЫ существовать после успешной инициализации схемы
_PG_SCHEMA_TABLES = ("comms", "chat_drafts", "comms_work", "comms_client_links", "channels", "channel_accounts",
                     "crm_records", "crm_photos", "logistics_docs", "users", "whatsapp_receipts")


def _missing_pg_tables() -> list[str]:
    """Какие обязательные PG-таблицы ещё не созданы (пустой список = всё ок)."""
    try:
        with store.connect() as conn:
            rows = conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'").fetchall()
        have = {r["table_name"] for r in rows}
        return [t for t in _PG_SCHEMA_TABLES if t not in have]
    except Exception:
        # сама проверка упала (база недоступна) — считаем схему неполной,
        # ретрай повторит позже
        return list(_PG_SCHEMA_TABLES)


def _schema_worker():
    """Фоновая инициализация схемы PG с бесконечным (с ограничением по
    интервалу) retry: сервер поднимается мгновенно, /health отвечает сразу,
    а БД-зависимые эндпоинты начинают работать, как только база оживёт."""
    delay = 2.0
    while not _schema_ready[0]:
        if _ensure_schema():
            _schema_ready[0] = True
            log.info("[db] схема готова")
            _refresh_channel_status()
            return
        time.sleep(delay)
        delay = min(delay * 2, 30.0)


def _users_count_safe() -> int | None:
    """count() сотрудников с защитой от недоступной БД; кэш на 10 секунд —
    иначе каждый /health тратит два медленных таймаута пула при DOWN-базе."""
    now = time.time()
    cached = _USERS_CACHE[0]
    if cached is not None and now - _USERS_CACHE[1] < 10:
        return cached
    try:
        n = users.count()
        _USERS_CACHE[0], _USERS_CACHE[1] = n, now
        return n
    except Exception as e:
        log.warning("[health] users.count() недоступен: %s", str(e)[:120])
        return None


_USERS_CACHE: list = [None, 0.0]   # [значение, timestamp]


_schema_ready = [False]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


TELEGRAM_BOT_INFO: dict | None = None  # результат getMe при старте (для /health и диагностики)
WHATSAPP_INFO: dict | None = None      # результат проверки конфигурации Cloud API при старте


# ── аутентификация HTTP-запросов к /api/* ────────────────────────────────────
# /auth/me требует токен (остальные /auth/* — публичные: login/register)
PUBLIC_PATHS = ("/health", "/docs", "/openapi.json", "/redoc", "/webhooks/",
                "/auth/login", "/auth/register", "/api/internal/worker-token")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Единая проверка JWT для всех /api/*. Вебхуки (/webhooks/*), /health,
    /docs и /auth/login защищены своими механизмами (секреты/подписи) и
    проходят без токена.

    Режимы:
      • в системе есть зарегистрированные сотрудники (таблица users) —
        принимаются только токены, выпущенные этим сервером этим сотрудникам;
      • сотрудников ещё нет и задан AUTH_PASSWORD — прежний режим общего
        пароля (первый вошедший = временный админ до регистрации);
      • DEV_MODE=1            — локальная разработка без пароля: пустой
        Authorization трактуется как director;
      • ничего не настроено   — LOCKED: /api/* отклоняются с 503.
    """
    t0 = time.perf_counter()
    path = request.url.path
    if TESTER_MODE and request.method != "OPTIONS":
        if path.startswith(("/webhooks/", "/api/internal/")) or (
            request.method not in {"GET", "HEAD"} and (
                path.startswith(("/api/channels", "/api/channel-accounts"))
                or path.startswith(("/api/comms/", "/api/chat/")) and path.rsplit("/", 1)[-1] in {
                    "send", "send-to", "send-voice", "delivered"
                }
            )
        ):
            return JSONResponse(status_code=403, content={"detail": "Внешние интеграции отключены в режиме тестера."})
    if not _schema_ready[0]:
        # Ленивая инициализация схемы (запуск без lifespan-событий). В PG-режиме
        # она не должна вешать запрос: при недоступной базе _ensure_schema()
        # возвращает False, а фоновый _schema_worker повторит попытку сам.
        if _ensure_schema():
            _schema_ready[0] = True
    try:
        response = await _auth_middleware_inner(request, call_next, path)
    except HTTPException:
        # ожидаемые ошибки API (401/403/404/422) — не авария, не логируем стек
        raise
    except psycopg.OperationalError as e:
        # База недоступна (или пул исчерпан): это штатная деградация, а не
        # баг хендлера — отдаём 503 без трейсбека на каждый запрос фронта,
        # иначе лог тонет в «Unhandled ... PoolTimeout», а мониторинг
        # поднимает шум из-за 5xx.
        log.warning("[http] %s %s -> 503 (БД недоступна: %.120s)",
                    request.method, path, str(e))
        return JSONResponse(status_code=503, content={
            "detail": f"База данных временно недоступна: {type(e).__name__}: "
                      f"{str(e)[:200]} — повторите позже"})
    except Exception as e:
        # Раньше любое необработанное исключение внутри хендлера превращалось
        # FastAPI в «Internal Server Error» без единой строки в логе — по
        # одному лишь коду ответа было невозможно понять, что упало. Теперь
        # каждый 500 попадает в лог с полным трейсбеком (видно файл/строку),
        # а в ответе остаётся текст ошибки — его видно прямо в браузере
        # (DevTools → Network) и в curl.
        log.exception("[http] Unhandled %s %s", request.method, path)
        return JSONResponse(status_code=500, content={
            "detail": f"Внутренняя ошибка сервера: {type(e).__name__}: "
                      f"{str(e)[:200]} — подробности в логах бэкенда"})
    # структурированный access-log: метод, путь, код, длительность — по нему
    # видно, какие эндпоинты деградировали и когда начались 5xx
    ms = (time.perf_counter() - t0) * 1000
    if response.status_code >= 500:
        log.warning("[http] %s %s -> %d (%.0fms)",
                    request.method, path, response.status_code, ms)
    else:
        log.info("[http] %s %s -> %d (%.0fms)",
                 request.method, path, response.status_code, ms)
    return response


async def _auth_middleware_inner(request: Request, call_next, path: str):
    if request.method == "OPTIONS" or not path.startswith("/api/"):
        return await call_next(request)
    if any(path.startswith(p) for p in PUBLIC_PATHS):
        return await call_next(request)
    has_users = users.count() > 0
    if not auth.AUTH_PASSWORD and not auth.DEV_MODE and not has_users:
        return JSONResponse(status_code=503, content={
            "detail": "API заблокирован: зарегистрируйте первого сотрудника "
                      "(он станет генеральным директором) через экран входа "
                      "или задайте AUTH_PASSWORD в .env"})
    hdr = request.headers.get("authorization") or ""
    token = hdr[7:].strip() if hdr.lower().startswith("bearer ") else ""
    if not token and auth.DEV_MODE and not auth.AUTH_PASSWORD and not has_users:
        payload = {"sub": "dev", "role": "director"}
    else:
        payload = auth.verify_token(token) if token else None
        if payload is None:
            return JSONResponse(status_code=401, content={
                "detail": "Требуется авторизация: передайте заголовок "
                          "Authorization: Bearer <token> (POST /auth/login)"})
    request.state.user = payload.get("sub") or "?"
    # если в системе есть зарегистрированные сотрудники — сверяем токен с
    # живым реестром: снятая директором роль или удалённый аккаунт отзывают
    # доступ немедленно, не дожидаясь истечения TTL токена
    if has_users:
        # Внутренний tg-воркер (sub == "worker") — служебный процесс docker-стека,
        # а не сотрудник: его токен (/api/internal/worker-token) живёт 10 минут и
        # не может «войти заново», поэтому сверка с реестром users к нему НЕ
        # применяется. Это лечит вечные 401 у воркера («Аккаунт отозван
        # администратором»), из-за которых чаты Telegram не работали. Роль у
        # токена — director, но доступ воркера ограничен эндпоинтами outbox /
        # delivered / media; наружу worker-token не выдаётся (только из
        # внутренней docker-сети).
        if request.state.user != "worker":
            live = users.get(request.state.user)
            if not live or not live.get("active"):
                return JSONResponse(status_code=401, content={
                    "detail": "Аккаунт отозван администратором — войдите заново"})
            # версия токена: смена роли/удаление аккаунта аннулируют старые токены
            if payload["role"] != live["role"] or int(payload.get("tv", 0)) != int(live.get("token_version", 0)):
                return JSONResponse(status_code=401, content={
                    "detail": "Ваша роль изменена администратором — войдите заново"})
            request.state.user_name = live.get("name")
    request.state.role = payload["role"]
    if TESTER_MODE:
        if request.state.user != PROGRAMMER_LOGIN or request.state.role != "director":
            return JSONResponse(status_code=403, content={"detail": "Режим тестера доступен программисту."})
        request.state.tester = True
    if request.state.user == "worker":
        worker_reads = {"/api/channels/telegram/accounts", "/api/channels/telegram/secrets", "/api/comms/outbox"}
        allowed = ((request.method == "GET" and (path in worker_reads or path.startswith("/api/media/"))) or
                   (request.method == "POST" and re.fullmatch(r"/api/comms/[^/]+/delivered", path)))
        if not allowed:
            return JSONResponse(status_code=403, content={"detail": "Доступ ограничен задачами воркера Telegram"})
    # Свой профиль доступен ожидающему сотруднику после сверки с реестром.
    if path.startswith("/api/me/"):
        return await call_next(request)
    if payload["role"] == "pending":
        return JSONResponse(status_code=403, content={
            "detail": "Учётная запись ожидает подтверждения роли "
                      "генеральным директором"})
    # реестр сотрудников: GET /api/users — директору и программисту (остальные
    # видят мини-профиль и не должны знать состав/логины коллег); выдача ролей и
    # удаление проверяются в самих эндпоинтах
    if path == "/api/users" and request.method == "GET" \
            and getattr(request.state, "role", "") not in auth.PRIVILEGED_ROLES:
        return JSONResponse(status_code=403, content={
            "detail": "Список сотрудников доступен только генеральному директору"})
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        role = request.state.role
        crm_path = path.removeprefix("/api/crm/").strip("/").split("/")
        if path.startswith("/api/crm/") and crm_path[0] in crm.COLLECTIONS:
            if not auth.can_write_crm_collection(role, crm_path[0]):
                return JSONResponse(status_code=403, content={"detail": f"Роль не может изменять таблицу «{crm_path[0]}»"})
        elif (path.rstrip("/"), request.method) in {
            ("/api/crm/state", "PUT"), ("/api/crm/options", "POST"), ("/api/crm/options/hide", "POST"),
        }:
            pass  # Права на отдельные таблицы и справочники проверяются по телу запроса.
        else:
            section = auth.section_for(path)
            if section and not auth.can_write(role, section):
                return JSONResponse(status_code=403, content={
                    "detail": f"Роль «{auth.ROLES.get(role, role)}» не имеет права изменять раздел «{section}»"})
    return await call_next(request)


def _who(request: Request) -> str:
    return f"[{getattr(request.state, 'user', '?')}/{getattr(request.state, 'role', '?')}]"


class LoginIn(BaseModel):
    user: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class RegisterIn(LoginIn):
    name: str | None = Field(None, max_length=64)


_login_failures: dict[str, tuple[int, int]] = {}  # ip -> (число ошибок, окно до)
_LOGIN_WINDOW = 60
_LOGIN_MAX_FAILS = 10


def _throttle(ip: str, ok: bool):
    """Не более _LOGIN_MAX_FAILS неудачных попыток в минуту на IP (login/register)."""
    now = int(time.time())
    fails, until = _login_failures.get(ip, (0, 0))
    if until and now < until:
        raise HTTPException(429, "Слишком много неудачных попыток — подождите минуту")
    if ok:
        _login_failures.pop(ip, None)
    else:
        fails = fails + 1 if now < until else 1
        _login_failures[ip] = (fails, now + _LOGIN_WINDOW if fails >= _LOGIN_MAX_FAILS else until)


@app.post("/auth/login")
def auth_login(body: LoginIn, request: Request):
    """Обмен учётных данных сотрудника на JWT (подпись HS256, TTL AUTH_TOKEN_TTL).

    Порядок проверки:
      1) таблица users — персональные аккаунты сотрудников (регистрация через
         фронтенд); первая регистрация автоматически получает роль director;
      2) если сотрудников ещё нет, но задан общий AUTH_PASSWORD — прежний
         режим общего пароля (первый вошедший = временный админ);
      3) защита от перебора: не более 10 неудачных попыток в минуту на IP.
    """
    ip = request.client.host if request.client else "?"
    if TESTER_MODE:
        login = users.norm_login(body.user)
        if login != PROGRAMMER_LOGIN or not auth.check_password(body.password):
            _throttle(ip, ok=False)
            raise HTTPException(401, "Неверный логин или пароль")
        if not users.get(login):
            users.register(login, "Программист", body.password)
        res = users.authenticate(login, body.password)
        if not res or res.get("role") != "director":
            raise HTTPException(403, "Тестовый аккаунт программиста недоступен.")
        _throttle(ip, ok=True)
        return {**res, "accountRole": "programmer", "workspaceMode": "tester",
                "workspaceUrl": os.environ.get("CRM_DIRECTOR_URL", "")}
    res = users.authenticate(body.user, body.password)
    if res is None and users.count() == 0 and auth.AUTH_PASSWORD:
        legacy = auth.login(body.user, body.password)
        if legacy:
            role = legacy["role"]
            res = {**legacy, "name": body.user.strip(), "tempAdmin": True}
    if not res:
        _throttle(ip, ok=False)
        log.warning("[auth] неудачный вход: user=%r ip=%s", body.user, ip)
        raise HTTPException(401, "Неверный логин или пароль")
    if res.get("pending"):
        # pending получает токен role=pending: middleware пускает его только
        # в /api/me/* (заполнить профиль, пока ждёт подтверждения), остальные
        # разделы — 403, пока директор не выдаст роль
        log.info("[auth] вход ожидающего подтверждения: %s", res["login"])
        return {"pending": True, "token": auth.make_token(res["login"], "pending", token_version=res["token_version"]),
                "user": res["login"], "name": res["name"],
                "role": "pending", "roleName": "Ожидает подтверждения",
                "expiresIn": auth.AUTH_TOKEN_TTL, "roles": auth.ROLES}
    _throttle(ip, ok=True)
    log.info("[auth] вход: %s role=%s", res["user"], res["role"])
    if not res.get("tempAdmin") and (
            res["role"] == "programmer" or
            res["role"] == "director" and res["user"] == PROGRAMMER_LOGIN):
        res.update(accountRole="programmer", workspaceMode="director",
                   workspaceUrl=os.environ.get("CRM_TESTER_URL", ""))
    return res


@app.post("/auth/register", status_code=201)
def auth_register(body: RegisterIn, request: Request):
    """Регистрация сотрудника с фронтенда.

    ПЕРВЫЙ созданный аккаунт автоматически становится генеральным директором
    (роль director). Все последующие — роль «pending»: они могут войти, но
    доступ к данным закрыт, пока директор не выдаст роль в разделе
    «Сотрудники» (PUT /api/users/{login}/role).
    """
    if TESTER_MODE:
        raise HTTPException(403, "Для тестера используйте настроенный логин программиста.")
    ip = request.client.host if request.client else "?"
    code, payload = users.register(body.user, body.name or "", body.password)
    if code != 201:
        if code == 409:          # дубликат логина — не атака, не троттлим
            raise HTTPException(code, payload["detail"])
        _throttle(ip, ok=False)
        raise HTTPException(code, payload["detail"])
    _throttle(ip, ok=True)
    log.info("[auth] регистрация: %s role=%s%s", payload["login"], payload["role"],
             " (ПЕРВЫЙ АККАУНТ = ГЕНЕРАЛЬНЫЙ ДИРЕКТОР)" if payload["firstAccount"] else "")
    if payload["firstAccount"]:
        # первый сотрудник входит сразу — токен выдаём на месте
        return {"token": auth.make_token(payload["login"], "director"),
                "user": payload["login"], "name": payload["name"],
                "role": "director", "roleName": auth.ROLES["director"],
                "roles": auth.ROLES, "firstAccount": True,
                "expiresIn": auth.AUTH_TOKEN_TTL}
    return {"ok": True, "firstAccount": False, "login": payload["login"],
            "name": payload["name"], "role": "pending",
            "roleName": "Ожидает подтверждения"}


@app.get("/auth/me")
def auth_me(request: Request):
    role = getattr(request.state, "role", "?")
    login_name = getattr(request.state, "user", "?")
    live = users.get(login_name) if users.count() > 0 else None
    return {"user": login_name,
            "name": (live or {}).get("name") or login_name,
            "role": role,
            "roleName": auth.ROLES.get(role, None)}


def _startup_checks():
    """Проверки внешних API (Telegram getMe, WhatsApp config) — в ФОНОВОМ
    потоке, а не в startup-хуке.

    Раньше они выполнялись синхронно при старте: если api.telegram.org или
    graph.facebook.com недоступны/зависают (заблокированная сеть на хостинге,
    нет DNS), uvicorn не завершал startup и НЕ открывал порт — health-check
    платформы не дожидался /health, убивал контейнер, и весь стек падал через
    20–30 секунд после деплоя («работало и упало»). Теперь сервер поднимается
    мгновенно, а диагностика интеграций пишется в лог по мере готовности."""
    global TELEGRAM_BOT_INFO, WHATSAPP_INFO
    tok = tg_token()
    if tok:
        try:
            res = tg_api("getMe", {})
            if res.get("ok"):
                TELEGRAM_BOT_INFO = res["result"]
                log.info("[telegram] токен принят: @%s (id=%s) — исходящая отправка активна",
                         TELEGRAM_BOT_INFO.get("username"), TELEGRAM_BOT_INFO.get("id"))
            else:
                TELEGRAM_BOT_INFO = None
                log.error("[telegram] Telegram отверг токен бота: %s — ответы в TG "
                          "отправляться НЕ будут", res.get("description"))
        except Exception as e:
            TELEGRAM_BOT_INFO = None
            log.error("[telegram] ОШИБКА проверки токена (%s) — проверьте сеть и токен канала", type(e).__name__)
    else:
        TELEGRAM_BOT_INFO = None
        log.info("[telegram] токен бота не задан — исходящие ответы в Telegram отключены. "
                 "Подключите аккаунт Telegram в «Настройки → Каналы» (или задайте "
                 "TELEGRAM_BOT_TOKEN в .env) и выполните docker compose up -d --force-recreate")
    wa_tok, wa_pid = wa_send_creds()
    try:
        WHATSAPP_INFO = whatsapp_client.check_config(wa_tok, wa_pid)
    except Exception as e:
        WHATSAPP_INFO = {"ok": False, "error": f"проверка не выполнена: {e}"}
    if WHATSAPP_INFO["ok"]:
        log.info("[whatsapp] конфигурация принята Meta: номер %s (id=%s) — исходящая отправка активна",
                 WHATSAPP_INFO.get("phone"), WHATSAPP_INFO.get("id"))
    else:
        log.info("[whatsapp] исходящая отправка НЕ настроена: %s. "
                 "Подключите аккаунт WhatsApp в «Настройки → Каналы» (токен + phone_number_id) "
                 "или заполните WHATSAPP_TOKEN/WHATSAPP_PHONE_NUMBER_ID в .env (см. README-WHATSAPP.md)",
                 WHATSAPP_INFO["error"])


def _internal_service_token() -> str:
    """Сервисный JWT для внутренних контейнеров (tg-worker): суб «worker».

    Middleware НЕ сверяет суб «worker» с реестром сотрудников (см.
    _auth_middleware_inner) — учётка в users не требуется, самовосстановление
    сервисного аккаунта удалено вместе с привязкой секретов к вкладке «Каналы»:
    токен бота и секрет вебхука воркер берёт из .env."""
    return auth.make_token("worker", "director", ttl=600)


def _ensure_worker_account() -> None:
    """УСТАРЕЛО: сервисная учётка «worker» в users больше не нужна.

    Оставлена как no-op — на неё были ссылки из middleware; теперь внутренний
    tg-воркер опознаётся по sub токена напрямую."""
    return None


def _refresh_channel_status():
    """Перепроверить Telegram/WhatsApp после подключения/изменения аккаунтов
    из UI — фоновый поток, чтобы сетевые вызовы не блокировали HTTP-запрос."""
    threading.Thread(target=_startup_checks, daemon=True).start()


@app.on_event("startup")
def startup():
    # Только локальные операции — без сети и без блокирующего ожидания БД.
    if store.IS_POSTGRES:
        # В PG-режиме инициализация схемы уходит в фоновый поток с ретраями:
        # если база ещё не поднялась, startup не должен висеть — иначе
        # health-check платформы не дождётся /health и убьёт контейнер.
        threading.Thread(target=_schema_worker, daemon=True).start()
    else:
        _ensure_schema()
        _schema_ready[0] = True
    if not auth.AUTH_PASSWORD and not auth.DEV_MODE:
        log.warning("[auth] ⚠ AUTH_PASSWORD не задан — API ЗАБЛОКИРОВАН (503 на все /api/*). "
                    "Задайте пароль в .env или включите DEV_MODE=1 для локальной разработки.")
    elif auth.AUTH_PASSWORD:
        if len(auth.AUTH_PASSWORD) < 12:
            log.warning("[auth] AUTH_PASSWORD короче 12 символов — используйте длинный случайный пароль")
        if not auth.AUTH_SECRET:
            log.warning("[auth] AUTH_SECRET не задан — подпись JWT выводится из пароля; "
                        "смените пароль = аннулируются все токены. Лучше задать отдельный AUTH_SECRET")
    else:
        log.info("[auth] DEV_MODE: авторизация API ослаблена (только локальная разработка!)")
    if not store.IS_POSTGRES and not TESTER_MODE:
        _refresh_channel_status()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return "C-" + str(int(time.time() * 1000))[-10:] + os.urandom(2).hex()


def digits(s: str | None) -> str:
    """Нормализация телефона: только цифры, для поиска клиента."""
    return re.sub(r"\D", "", s or "")


def auto_link(phone: str | None) -> str | None:
    """Автопривязка по номеру телефона к реестру хозяйств (backend/farms.json).

    Реестр клиентов живёт во фронтенде; бэкенд подтягивает snapshot farms из
    файла backend/farms.json (экспортируется фронтендом / админом). Если файла
    нет — автопривязка просто не срабатывает, запись остаётся непривязанной.
    Чтение файла кэшируется по mtime (farms_index), см. также index по @username.
    """
    return farms_index.link_by_phone(FARMS_FILE, phone)


def crm_contact_match(handle: str | None, phone: str | None) -> str | None:
    with closing(store.connect()) as conn:
        return crm.auto_link_tg(conn, handle, phone)


def record_comm_history(item: dict) -> None:
    if not item.get("farmId"):
        return
    try:
        with closing(store.connect()) as conn:
            crm.register_comm(conn, item)
    except Exception as exc:
        log.warning("[crm] register_comm skip: %s", exc)


# ── модели ───────────────────────────────────────────────────────────────────
class CommIn(BaseModel):
    kind: str
    dir: str = Field("in", pattern="^(in|out)$")
    payload: dict | None = None
    farmId: str | None = None
    contact: str | None = None
    phone: str | None = None
    handle: str | None = None
    ts: str | None = None
    duration: int = 0
    status: str | None = None
    text: str | None = None
    note: str | None = None
    read: bool = True


class SendIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class VoiceOutboxIn(BaseModel):
    mediaId: str
    duration: int = 0


class CommPatch(BaseModel):
    farmId: str | None = None
    contact: str | None = None
    phone: str | None = None
    handle: str | None = None
    note: str | None = None
    status: str | None = None
    text: str | None = None
    read: bool | None = None


# ── REST: лента коммуникаций ─────────────────────────────────────────────────
@app.get("/api/comms")
def list_comms(
    kind: str | None = Query(None),
    farmId: str | None = None,
    unreadOnly: bool = False,
    limit: int = Query(200, le=1000),
    offset: int = 0,
):
    if kind and kind not in channels.all_kinds():
        return {"items": [], "total": 0}
    items, total = store.list_comms(kind, farmId, unreadOnly, limit, offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@app.get("/api/internal/worker-token")
def internal_worker_token(request: Request):
    """Сервисный JWT для внутреннего tg-воркера (суб «worker», TTL 10 мин).

    Выдаётся ТОЛЬКО запросам из внутренней docker-сети (127.0.0.0/8,
    10/8, 172.16/12, 192.168/16) — браузер пользователя сюда не пройдёт,
    поэтому воркеру не нужен внешний CRM_API_KEY в .env."""
    ip = request.client.host if request.client else ""
    internal = (
        ip.startswith("127.") or ip == "::1"
        or ip.startswith("10.") or ip.startswith("192.168.")
        or (ip.startswith("172.") and 16 <= int(ip.split(".")[1] or 0) <= 31)
    )
    if not internal:
        raise HTTPException(403, "Только для внутренних контейнеров")
    return {"token": _internal_service_token()}


@app.get("/api/comms/outbox")
def outbox(request: Request, kind: str = Query("telegram"), limit: int = Query(20, ge=1, le=100)):
    """Очередь неотправленных исходящих ответов (забирает telegram_worker)."""
    if request.state.user == "worker" and kind != "telegram":
        raise HTTPException(403, "Воркер обслуживает только Telegram")
    items = store.pending_outbox(kind, limit)
    return {"items": items, "count": len(items)}


# ── лента событий: входящие с момента последней позиции (long-poll) ────
@app.get("/api/comms/events")
def comms_events(since: int = Query(0, ge=0), limit: int = Query(100, le=500)):
    """Возвращает сообщения с seq > since. Позиция — целая последовательная
    ссылка БД (PostgreSQL identity / SQLite rowid), не зависит от часов клиента.
    Используется фронтендом для надёжного получения входящих Telegram/WhatsApp
    без рассинхрона по ts."""
    seq_col = "seq" if store.IS_POSTGRES else "rowid"
    with store.connect() as conn:
        rows = conn.execute(
            f"SELECT {seq_col} AS event_seq, * FROM comms WHERE {seq_col} > ? ORDER BY {seq_col} ASC LIMIT ?",
            (since, limit),
        ).fetchall()
    items = []
    for r in rows:
        d = store.to_dict(r)
        d["seq"] = r["event_seq"]
        items.append(d)
    return {"items": items, "maxSeq": rows[-1]["event_seq"] if rows else since}


# ── мессенджер: чаты (диалоги с клиентами) ───────────────────────────────────
@app.get("/api/chat-list")
def chats_list(request: Request, limit: int = Query(200, ge=1, le=500),
               queue: str = Query("all", pattern="^(all|active|closed|mine|overdue)$"),
               compact: bool = False):
    """Список чатов как в Telegram: по одному диалогу на собеседника,
    последнее сообщение, счётчик непрочитанных, статус доставки ответа."""
    return {"items": store.chats(limit, queue=queue, login=request.state.user, compact=compact)}


@app.get("/api/chat/{peer_key}")
def chat_detail(peer_key: str):
    chats = store.chats(limit=1, peer_key=peer_key)
    if chats:
        chat = chats[0]
        if "whatsapp" in chat["kinds"]:
            target = store.chat_target(peer_key, "whatsapp")
            phone = target.get("phone") if target else None
            _, number_id = wa_send_creds()
            chat["whatsappPhone"] = phone
            chat["whatsappTextUntil"] = whatsapp_text_until(phone, number_id)
        return chat
    raise HTTPException(404, "Чат не найден")


@app.get("/api/chat-assignees")
def chat_assignees(request: Request):
    role, login = request.state.role, request.state.user
    if not auth.can_write(role, "comms"):
        return {"items": [], "login": login, "canAssignOthers": False}
    return {
        "items": chat_inbox.assignees(login, role), "login": login,
        "canAssignOthers": role in chat_inbox.MANAGERS,
    }


class ChatWorkRevision(BaseModel):
    revision: str | None = Field(max_length=100)


class ChatWorkIn(ChatWorkRevision):
    assignee: str | None = Field(max_length=320)
    state: str = Field(pattern="^(new|working|waiting|closed)$")
    responseDue: AwareDatetime | None
    leadId: str | None = Field(max_length=320)


class ChatClientIn(ChatWorkRevision):
    clientId: str | None = Field(default=None, max_length=320)
    name: str = Field(default="", max_length=200)
    type: str = Field(default="", max_length=500)
    region: str = Field(default="", max_length=500)
    contactName: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=60)
    assignee: str | None = Field(default=None, max_length=320)


@app.get("/api/chat/{peer_key}/client")
def chat_client_context(peer_key: str, request: Request):
    try:
        return chat_inbox.client_context(peer_key, request.state.user, request.state.role)
    except chat_inbox.InboxError as exc:
        raise HTTPException(exc.status, exc.detail) from exc


@app.post("/api/chat/{peer_key}/client")
def chat_client_save(peer_key: str, body: ChatClientIn, request: Request):
    try:
        return chat_inbox.save_client(peer_key, body.model_dump(), request.state.user, request.state.role)
    except chat_inbox.InboxError as exc:
        raise HTTPException(exc.status, exc.detail) from exc


@app.put("/api/chat/{peer_key}/work")
def chat_work_update(peer_key: str, body: ChatWorkIn, request: Request):
    try:
        return chat_inbox.update(peer_key, body.model_dump(), request.state.user, request.state.role)
    except chat_inbox.InboxError as exc:
        raise HTTPException(exc.status, exc.detail) from exc


@app.post("/api/chat/{peer_key}/lead")
def chat_lead_create(peer_key: str, body: ChatWorkRevision, request: Request):
    try:
        return chat_inbox.create_lead(peer_key, body.revision, request.state.user, request.state.role)
    except chat_inbox.InboxError as exc:
        raise HTTPException(exc.status, exc.detail) from exc


@app.post("/api/chat/{peer_key}/read")
def chat_read(peer_key: str, through: int | None = Query(None, ge=1)):
    return {"updated": store.mark_peer_read(peer_key, through)}


class DraftIn(BaseModel):
    draft: str = Field(default="", max_length=4000)


@app.put("/api/chat/{peer_key}/draft")
def chat_draft(peer_key: str, body: DraftIn):
    """Сохранить черновик ответа — как «неотправленное сообщение» в мессенджере."""
    store.save_draft(peer_key, body.draft, now_iso())
    return {"ok": True}


def chat_send_core(peer_key: str, text: str, media_file: str | None = None, kind: str | None = None):
    target = store.chat_target(peer_key, "telegram" if media_file else kind)
    if target is None:
        raise HTTPException(422, "В выбранном канале нет адресата для отправки")
    return save_outgoing(target, text, reply_to=target["id"], media_file=media_file)


class SendChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    kind: str | None = None


@app.post("/api/chat/{peer_key}/send")
def chat_send(peer_key: str, body: "SendChatIn"):
    """Отправить сообщение в чат напрямую (из окна диалога мессенджера).
    body.kind — выбранная оператором сеть ответа (необязательно)."""
    return chat_send_core(peer_key, body.text, kind=body.kind)


# ── голосовые сообщения (Telegram) ───────────────────────────────────────────
VOICE_MAX_BYTES = 10 * 1024 * 1024  # 10 МБ — больше любой разумной войсолевой


@app.post("/api/chat/{peer_key}/send-voice")
async def chat_send_voice(
    peer_key: str,
    file: UploadFile = File(...),
    duration: int = Form(0),
    caption: str = Form(""),
):
    """Записать и отправить голосовое сообщение клиенту в Telegram.

    Фронтенд пишет микрофон MediaRecorder в webm/opus; бэкенд перекодирует в
    Ogg Opus (.oga) через ffmpeg — только этот формат Telegram показывает как
    «голосовое» с волной. Без ffmpeg файл уйдёт как обычное аудио-вложение."""
    raw = await file.read(VOICE_MAX_BYTES + 1)
    if len(raw) > VOICE_MAX_BYTES:
        raise HTTPException(413, "Запись больше 10 МБ")
    if not raw:
        raise HTTPException(422, "Пустой аудиофайл")
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    media_id = os.urandom(8).hex()
    src = MEDIA_DIR / f"{media_id}.src"
    dst = MEDIA_DIR / f"{media_id}.oga"
    src.write_bytes(raw)
    try:
        conv = _ffmpeg_to_oga(src, dst)
        if not conv:
            # ffmpeg недоступен — отдаём как есть (TG покажет аудио файлом)
            shutil.copyfile(src, dst)
        as_voice = conv
        res = chat_send_core(peer_key, (caption or "").strip() or "🎤 Голосовое сообщение",
                             media_file=str(dst) if as_voice else None)
        item = res.get("item") or {}
        if item.get("id"):
            payload = dict(item.get("payload") or {})
            payload["media"] = {"mediaId": media_id, "mimeType": "audio/ogg",
                                "size": dst.stat().st_size, "duration": max(0, min(int(duration or 0), 3600)),
                                "asVoice": as_voice}
            store.update(item["id"], {"payload": payload})
            res["media"] = payload["media"]
        return res
    finally:
        try:
            src.unlink(missing_ok=True)
        except OSError:
            pass


def _ffmpeg_to_oga(src: Path, dst: Path) -> bool:
    """Перекодировать запись микрофона в Ogg Opus — формат голосовых Telegram."""
    import subprocess
    if not shutil.which("ffmpeg"):
        return False
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-ac", "1", "-ar", "48000",
             "-c:a", "libopus", "-b:a", "32k", "-application", "voip", str(dst)],
            capture_output=True, timeout=60,
        )
        return r.returncode == 0 and dst.exists() and dst.stat().st_size > 0
    except Exception as e:
        log.warning("[voice] ffmpeg failed: %s", e)
        return False


@app.post("/api/comms/{comm_id}/attach-voice")
def attach_voice(comm_id: str, body: VoiceOutboxIn):
    """Привязать записанный медиафайл к исходящему сообщению (для повтора воркером)."""
    p = media_path(body.mediaId)
    if not p:
        raise HTTPException(404, "Медиафайл не найден")
    item = store.get(comm_id)
    if not item or item["dir"] != "out":
        raise HTTPException(404, "Исходящее сообщение не найдено")
    payload = dict(item.get("payload") or {})
    payload["media"] = {"mediaId": body.mediaId, "mimeType": "audio/ogg",
                        "duration": max(0, min(int(body.duration or 0), 3600))}
    updated = store.update(comm_id, {"payload": payload})
    return updated or item


@app.get("/api/media/{media_id}")
def get_media(media_id: str):
    """Отдать голосовое сообщение на прослушивание (input-stream для <audio>)."""
    p = media_path(media_id)
    if not p:
        raise HTTPException(404, "Медиафайл не найден")
    guess = mimetypes.guess_type(str(p))[0] or "audio/ogg"
    return FileResponse(p, media_type=guess,
                        headers={"Content-Disposition": f'inline; filename="{p.name}"'})



@app.get("/api/comms/{comm_id}")
def get_comm(comm_id: str):
    item = store.get(comm_id)
    if not item:
        raise HTTPException(404, "Коммуникация не найдена")
    return item


@app.post("/api/comms", status_code=201)
def create_comm(body: CommIn):
    item = body.model_dump(exclude_none=True)
    if not channels.valid_kind(item["kind"]):
        raise HTTPException(422, f"Неизвестный или отключённый канал «{item['kind']}». "
                                 "Подключите его в Настройках (Каналы CRM).")
    item["id"] = new_id()
    item.setdefault("ts", now_iso())
    item["source"] = "manual"
    if item["kind"] == "call" and not item.get("status"):
        item["status"] = "Разговор"
    if not item.get("farmId"):
        handle = item.get("handle") if item["kind"] == "telegram" else None
        item["farmId"] = auto_link(item.get("phone")) or crm_contact_match(handle, item.get("phone"))
    saved = store.insert(item)
    record_comm_history(saved)
    return saved


@app.patch("/api/comms/{comm_id}")
def patch_comm(comm_id: str, body: CommPatch):
    if not store.get(comm_id):
        raise HTTPException(404, "Коммуникация не найдена")
    return store.update(comm_id, body.model_dump(exclude_unset=True))


@app.delete("/api/comms/{comm_id}", status_code=204)
def delete_comm(comm_id: str):
    if not store.delete(comm_id):
        raise HTTPException(404, "Коммуникация не найдена")


# ── Реестр каналов и подключённые аккаунты (CRM-настройки) ───────────────────
@app.get("/api/channels")
def api_channels(enabled_only: bool = Query(False)):
    """Список каналов с подключёнными аккаунтами (секреты наружу не отдаются)."""
    return {"items": channels.list_channels(include_disabled=not enabled_only),
            "presets": channels.CHANNEL_PRESETS}


@app.post("/api/channels", status_code=201)
def api_channels_add(kind: str = Query(...), body: dict = ...):
    try:
        return channels.add_channel(kind, body)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except KeyError:
        raise HTTPException(409, "Канал уже существует")


@app.patch("/api/channels/{kind}")
def api_channels_patch(kind: str, body: dict):
    try:
        return channels.patch_channel(kind, body)
    except KeyError:
        raise HTTPException(404, "Канал не найден")


@app.get("/api/channels/{kind}/accounts")
def api_channel_accounts(kind: str, request: Request, with_token: bool = Query(False)):
    """Аккаунты канала. Полные токены (with_token=1) отдаются только внутреннему
    tg-воркеру (суб «worker», сервисный токен) — браузеру всегда приходит маска."""
    if not channels.valid_kind(kind):
        raise HTTPException(404, "Канал не найден")
    items = channels.list_accounts(kind)
    if with_token and getattr(request.state, "user", "") == "worker":
        # только активные аккаунты: отключённый (status != active) не должен
        # случайно стать источником токена для воркера
        items = [a for a in channels.list_accounts(kind, reveal=True)
                 if a.get("status", "active") == "active"]
    return {"items": items}


@app.get("/api/channels/{kind}/secrets")
def api_channel_secrets(kind: str, request: Request):
    """Секрет вебхука подключённого аккаунта канала — только внутреннему
    tg-воркеру (суб «worker»). Браузеру всегда 403."""
    if not channels.valid_kind(kind):
        raise HTTPException(404, "Канал не найден")
    if getattr(request.state, "user", "") != "worker":
        raise HTTPException(403, "Доступно только сервисному воркеру")
    return {"secret": tg_webhook_secret() if kind == "telegram" else channels.get_secret(kind, field="secret") or ""}


@app.post("/api/channels/{kind}/accounts", status_code=201)
def api_channel_connect(kind: str, body: dict, request: Request):
    if getattr(request.state, "role", "") not in auth.PRIVILEGED_ROLES:
        raise HTTPException(403, "Подключать аккаунты каналов может только генеральный директор или программист")
    try:
        acc = channels.connect_account(kind, body, who=_who(request))
    except FileExistsError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except KeyError:
        raise HTTPException(404, "Канал не найден. Добавьте его в списке каналов.")
    if kind in {"telegram", "whatsapp"}:
        _refresh_channel_status()
    return acc


@app.patch("/api/channel-accounts/{account_id}")
def api_channel_account_update(account_id: str, body: dict):
    try:
        acc = channels.update_account(account_id, body)
    except KeyError:
        raise HTTPException(404, "Аккаунт не найден")
    _refresh_channel_status()
    return acc


@app.delete("/api/channel-accounts/{account_id}", status_code=204)
def api_channel_account_delete(account_id: str):
    try:
        channels.delete_account(account_id)
    except KeyError:
        raise HTTPException(404, "Аккаунт не найден")
    _refresh_channel_status()


# generic входящий вебхук для любого канала (instagram/vk/avito/… через n8n/Zapier/скрипт)
@app.post("/webhooks/channel/{kind}")
async def webhook_channel(kind: str, request: Request,
                          x_webhook_secret: str = Header(None),
                          secret: str = Query(None)):
    """Приём сообщений из любого канала. Тело: {kind?, dir?, contact?, handle?,
    phone?, text, ts?, externalId?, payload?}. Секрет — заголовок X-Webhook-Secret."""
    if not channels.valid_kind(kind):
        raise HTTPException(404, "Канал не найден или отключён. Подключите его в Настройках.")
    if kind in {"telegram", "whatsapp", "call"}:
        raise HTTPException(404, "У канала есть собственный адрес для входящих сообщений.")
    expected = channels.get_secret(kind, field="secret") or ""
    got = x_webhook_secret or secret or ""
    if expected or not auth.DEV_MODE:
        check_secret(got, expected, "для канала")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(422, "Ожидается JSON-объект") from exc
    if not isinstance(body, dict):
        raise HTTPException(422, "Ожидается JSON-объект")
    direction = body.get("dir", "in")
    if direction not in ("in", "out"):
        raise HTTPException(422, "Направление сообщения должно быть in или out")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(422, "Поле text обязательно")
    if any(body.get(field) is not None and not isinstance(body[field], str)
           for field in ("contact", "phone", "handle", "ts", "externalId")):
        raise HTTPException(422, "Контакт, адрес, дата и идентификатор должны быть строками")
    if body.get("payload") is not None and not isinstance(body["payload"], dict):
        raise HTTPException(422, "Поле payload должно быть JSON-объектом")
    item = {
        "kind": kind,
        "dir": direction,
        "contact": body.get("contact"), "handle": body.get("handle"),
        "phone": body.get("phone"), "text": text.strip(),
        "ts": body.get("ts") or now_iso(),
        "externalId": body.get("externalId"),
        "source": f"webhook:{kind}",
        "payload": body.get("payload"),
    }
    item["id"] = new_id()
    if kind == "email":
        address = crm.email_identity(item.get("handle"))
        if address:
            item["handle"] = address
        with closing(store.connect()) as conn:
            matches = crm.email_client_ids(conn, address)
        item["farmId"] = next(iter(matches)) if len(matches) == 1 else None
    else:
        item["farmId"] = auto_link(item.get("phone")) or crm_contact_match(None, item.get("phone"))
    saved = store.insert(item)
    record_comm_history(saved)
    return {"ok": True, "id": saved["id"]}


@app.post("/api/comms/read-all")
def read_all():
    return {"updated": store.mark_all_read()}


@app.post("/api/comms/{comm_id}/read")
def mark_read(comm_id: str):
    item = store.update(comm_id, {"read": True})
    if not item:
        raise HTTPException(404, "Коммуникация не найдена")
    return item


@app.post("/api/comms/{comm_id}/link")
def link_comm(comm_id: str, farmId: str = Query(...)):
    with store.connect() as conn, crm.write_transaction(conn) as tx:
        if not crm.get_record(tx, "farms", farmId):
            raise HTTPException(404, "Клиент не найден")
        row = tx.execute("SELECT * FROM comms WHERE id=?", (comm_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Коммуникация не найдена")
        item = store.to_dict(row)
        if item["peerKey"]:
            store.lock_client_peer(tx, item["peerKey"])
            linked = store.linked_client(tx, item["peerKey"])
            if linked and linked != farmId:
                raise HTTPException(409, "Весь диалог уже связан с другим клиентом")
        tx.execute("UPDATE comms SET farm_id=? WHERE id=?", (farmId, comm_id))
        item["farmId"] = farmId
    record_comm_history(item)
    return item


# ── REST: логистика — поставки и выгрузки (отгрузки) товара ─────────────────
class LogisticsItem(BaseModel):
    skuId: str | None = None
    material: str | None = Field(None, pattern="^(powder|paste)?$")
    lot: str | None = Field(None, max_length=200)
    qcStatus: str | None = Field(None, pattern="^(Ожидается|Пройден|Отклонён)?$")
    name: str | None = None
    qty: float = 0
    unit: str | None = None
    price: float | None = None
    note: str | None = None


class Requisites(BaseModel):
    legalName: str = Field("", max_length=250)
    shortName: str = Field("", max_length=250)
    country: str = Field("", max_length=250)
    legalForm: str = Field("", max_length=250)
    taxId: str = Field("", max_length=250)
    taxRegistrationCode: str = Field("", max_length=250)
    registrationNumber: str = Field("", max_length=250)
    statisticsCode: str = Field("", max_length=250)
    legalAddress: str = Field("", max_length=500)
    address: str = Field("", max_length=500)
    postalAddress: str = Field("", max_length=500)
    bankName: str = Field("", max_length=250)
    bankCode: str = Field("", max_length=250)
    bankAccount: str = Field("", max_length=250)
    correspondentAccount: str = Field("", max_length=250)
    swift: str = Field("", max_length=250)
    signatory: str = Field("", max_length=250)
    signatoryTitle: str = Field("", max_length=250)
    signatoryBasis: str = Field("", max_length=250)
    taxRegime: str = Field("", max_length=250)
    phone: str = Field("", max_length=250)
    email: str = Field("", max_length=250)


class OrganizationSettings(Requisites):
    revision: str | None = None


ORGANIZATION_COLLECTION = "_organization"
ORGANIZATION_ID = "primary"


@app.get("/api/organization")
def read_organization():
    with closing(store.connect()) as conn:
        profile = crm.get_record(conn, ORGANIZATION_COLLECTION, ORGANIZATION_ID) or {}
    return {**Requisites.model_validate(profile).model_dump(), "revision": profile.get("_updatedAt")}


@app.put("/api/organization")
def save_organization(body: OrganizationSettings, request: Request):
    if not auth.can_write(request.state.role, "admin"):
        raise HTTPException(403, "Изменять реквизиты могут директор и операционный руководитель")
    values = {key: value.strip() for key, value in body.model_dump(exclude={"revision"}).items()}
    try:
        with closing(store.connect()) as conn:
            saved = crm.upsert(conn, ORGANIZATION_COLLECTION, {**values, "_expectedRev": body.revision}, ORGANIZATION_ID)
    except crm.ConflictError as exc:
        raise HTTPException(409, "Реквизиты изменились. Загрузите актуальные данные и повторите изменения.") from exc
    return {**values, "revision": saved["_updatedAt"]}


class LogisticsAct(BaseModel):
    type: str = "Акт приёма-передачи"
    number: str | None = None
    date: str | None = None
    organization: Requisites | None = None
    counterparty: Requisites | None = None


class LogisticsIn(BaseModel):
    purchaseOrderId: str | None = Field(None, max_length=100)
    shipmentId: str | None = Field(None, max_length=100)
    clientId: str | None = Field(None, pattern="^LOC-[A-Za-z0-9-]{1,64}$")
    kind: str = Field(pattern="^(supply|dispatch)$")
    number: str | None = None
    date: str | None = None
    status: str | None = None
    party: str | None = None
    farmId: str | None = None
    orderId: str | None = None
    warehouse: str | None = None
    vehicle: str | None = None
    driver: str | None = None
    base: str | None = None
    note: str | None = None
    act: LogisticsAct | None = None
    issueAct: bool = False
    items: list[LogisticsItem] = Field(default_factory=list)


def prepare_logistics_document(conn, body: LogisticsIn, existing: dict | None = None) -> dict:
    document = body.model_dump(exclude={"issueAct"})
    if existing and body.shipmentId != existing.get("shipmentId"):
        if body.shipmentId:
            raise ValueError("Связь документа с отгрузкой менять нельзя.")
        document["shipmentId"] = existing.get("shipmentId")
    if shipment_id := document.get("shipmentId"):
        shipment = crm.get_record(conn, "shipments", shipment_id)
        if body.kind != "dispatch" or not shipment:
            raise ValueError("Выберите существующую отгрузку CRM.")
        order = crm.get_record(conn, "orders", shipment["orderId"]) if shipment.get("orderId") else None
        document["orderId"] = shipment.get("orderId")
        document["farmId"] = shipment.get("farmId") or (order or {}).get("farmId")
    if existing and existing.get("purchaseOrderId"):
        if body.purchaseOrderId and body.purchaseOrderId != existing["purchaseOrderId"]:
            raise ValueError("Связь поступления с закупкой менять нельзя.")
        document["purchaseOrderId"] = existing["purchaseOrderId"]
    if purchase_id := document.get("purchaseOrderId"):
        purchase = crm.get_record(conn, "purchaseOrders", purchase_id)
        if body.kind != "supply" or not purchase or purchase.get("status") != "Заказан":
            raise ValueError("Выберите оформленную закупку сырья.")
        if document.get("farmId") and document["farmId"] != purchase["farmId"]:
            raise ValueError("Поставщик поступления должен совпадать с закупкой.")
        document["farmId"] = purchase["farmId"]
    supplier = None
    if body.kind == "supply" and document.get("farmId"):
        supplier = crm.get_record(conn, "farms", document["farmId"])
        if not supplier or str(supplier.get("type") or "").strip().casefold() != "поставщик":
            raise ValueError("Выберите поставщика из справочника контрагентов.")
        if not existing or existing.get("farmId") != supplier["id"]:
            document["party"] = supplier.get("shortName") or supplier.get("name") or supplier.get("legalName")
        else:
            document["party"] = existing.get("party")
    if not body.issueAct:
        if existing:
            document["act"] = existing.get("act")
        return document

    profile = crm.get_record(conn, ORGANIZATION_COLLECTION, ORGANIZATION_ID) or {}
    organization = Requisites.model_validate(profile)
    required = {"legalName": "полное наименование", "shortName": "сокращённое наименование",
                "country": "страна регистрации",
                "taxId": "ИНН", "legalAddress": "юридический адрес"}
    missing = [label for key, label in required.items() if not getattr(organization, key)]
    if missing:
        raise ValueError("Заполните в настройках организации: " + ", ".join(missing) + ".")

    if body.kind == "dispatch":
        client_id = document.get("farmId")
        client = crm.get_record(conn, "farms", client_id) if client_id else None
        if not client:
            raise ValueError("Выберите клиента из справочника и заполните его реквизиты в карточке.")
        counterparty = Requisites.model_validate({
            key: str(client.get(key) or "").strip() for key in Requisites.model_fields
        })
        person_types = {"частный покупатель", "физическое лицо", "физлицо", "частное лицо"}
        is_person = str(client.get("type") or "").strip().lower() in person_types
        client_required = {"legalName": "ФИО"} if is_person else required
        missing = [label for key, label in client_required.items() if not getattr(counterparty, key)]
        if missing:
            raise ValueError("Заполните во вкладке «Реквизиты» клиента: " + ", ".join(missing) + ".")
    else:
        supplier_name = (document.get("party") or "").strip()
        if not supplier_name:
            raise ValueError("Укажите поставщика.")
        counterparty = Requisites(legalName=supplier_name)
        if supplier:
            counterparty = Requisites.model_validate({
                key: str(supplier.get(key) or "").strip() for key in Requisites.model_fields
            })
            if not counterparty.legalName:
                counterparty.legalName = supplier_name
            previous_act = (existing or {}).get("act") or {}
            if existing and existing.get("farmId") == supplier["id"] and previous_act.get("counterparty"):
                counterparty = Requisites.model_validate(previous_act["counterparty"])

    number, date = (body.number or "").strip(), body.date
    if not number or not date:
        raise ValueError("Укажите номер и дату документа.")
    old_act = (existing or {}).get("act") or {}
    document["act"] = LogisticsAct(
        number=old_act.get("number") or ("А-" + number),
        date=old_act.get("date") or date,
        organization=organization,
        counterparty=counterparty,
    ).model_dump()
    return document


def new_log_id(kind: str) -> str:
    prefix = "SUP" if kind == "supply" else "DSP"
    return prefix + "-" + str(int(time.time() * 1000))[-9:] + os.urandom(2).hex().upper()


def logistics_stock_status(conn, doc):
    if doc["kind"] == "dispatch":
        linked = doc.get("shipmentId")
        event = inventory.active_dispatch(conn, "shipments" if linked else "logistics", linked or doc["id"])
        return {**doc, "stockEventId": event["id"] if event else None}
    receipts = inventory.supply_receipts(conn, doc["id"])
    expected = {kind for kind, material in inventory.RECEIPT_TYPES.items()
                if any(item.get("material", "") == material for item in doc["items"])}
    active = {kind for kind, entry in receipts.items() if not entry.get("reversedBy")}
    depleted = []
    for kind in active:
        event = receipts[kind]
        empty_lots = set()
        for line in event["lines"]:
            balance = crm.get_record(conn, inventory.BALANCES, inventory._hash(inventory._key(line)))
            if balance is not None and Decimal(balance["onHand"]) == 0:
                empty_lots.add((line["sku"], line["lot"]))
        material = inventory.RECEIPT_TYPES[kind]
        depleted.extend(index for index, item in enumerate(doc["items"])
                        if (item.get("material") or "") == material
                        and (material.upper() if material else item.get("skuId"), item.get("lot")) in empty_lots)
    return {**doc, "depletedReceiptItems": sorted(depleted), "receiptStatus": (
        "posted" if expected and expected <= active else
        "reversed" if not active and receipts else "pending"
    )}


def save_logistics_document(tx, body, doc_id, actor, existing=None):
    document = prepare_logistics_document(tx, body, existing)
    if body.kind == "supply":
        receipts = inventory.supply_receipts(tx, doc_id)
        active = {kind: event for kind, event in receipts.items() if not event.get("reversedBy")}
        if not active or (existing or {}).get("receiptModel"):
            inventory.prepare_raw_receipt(tx, document)
        normalized = logistics.normalize_doc(document, doc_id)
        if purchase_id := normalized.get("purchaseOrderId"):
            import purchases
            purchases.validate_receipt(tx, crm.get_record(tx, "purchaseOrders", purchase_id), normalized)
        if active:
            if (existing or {}).get("farmId") and normalized["farmId"] != existing["farmId"]:
                raise inventory.InventoryConflict("Для изменения поставщика проведённой приёмки сначала сделайте сторно.")
            if normalized["status"] != "Принят":
                raise inventory.InventoryConflict("Сначала сторнируйте приёмку в журнале склада.")
            for kind, posted in active.items():
                planned = inventory.receipt_lines(
                    tx, normalized, kind, fallback_warehouse=posted["lines"][0]["warehouse"],
                    preserve_history=not normalized.get("receiptModel"))
                if inventory.receipt_quantities(planned) != inventory.receipt_quantities(posted["lines"]):
                    raise inventory.InventoryConflict(
                        "Поступление уже проведено. Для новых строк создайте дополнительное поступление. Для изменения проведённых строк сначала сделайте сторно.")
                if stock_costing.enabled(tx) and stock_costing.receipt_values(
                    normalized, inventory.RECEIPT_TYPES[kind], warehouse=posted["lines"][0]["warehouse"]
                ) != stock_costing.receipt_values(
                    existing, inventory.RECEIPT_TYPES[kind], warehouse=posted["lines"][0]["warehouse"]
                ):
                    raise inventory.InventoryConflict("Цена проведённого поступления меняется после сторно.")
        batches = {}
        if normalized["status"] == "Принят":
            for kind in inventory.RECEIPT_TYPES:
                if kind in active or (kind in receipts and (existing or {}).get("status") == "Принят"):
                    continue
                lines = inventory.receipt_lines(tx, normalized, kind)
                if lines:
                    batches[kind] = lines
        saved = logistics.upsert_doc(tx, document, doc_id, commit=False)
        for kind, lines in batches.items():
            inventory.post_supply_receipt(tx, saved, kind, lines, actor=actor)
        return logistics_stock_status(tx, saved)
    normalized = logistics.normalize_doc(document, doc_id)
    posted = inventory.active_dispatch(tx, "logistics", doc_id)
    if normalized.get("shipmentId"):
        linked = crm.get_record(tx, "shipments", normalized["shipmentId"])
        posted = inventory.active_dispatch(tx, "shipments", normalized["shipmentId"])
        if inventory._document_quantities(linked) != inventory._document_quantities(normalized):
            raise ValueError("Позиции документа должны совпадать со связанной отгрузкой.")
    previous = logistics.normalize_doc(existing, doc_id) if posted and existing else None
    if previous and any(normalized.get(key) != previous.get(key) for key in (
        "items", "date", "party", "farmId", "orderId", "warehouse",
    )):
        raise inventory.InventoryConflict("Для изменения проведённой отгрузки сначала сделайте сторно.")
    if not existing or not posted:
        inventory.validate_dispatch_items(tx, normalized)
        if normalized.get("warehouse") and stock_catalog.warehouse_type(normalized["warehouse"]) != stock_catalog.FINISHED:
            raise ValueError("Выберите склад готовой продукции для отгрузки.")
    saved = logistics.upsert_doc(tx, document, doc_id, commit=False)
    return logistics_stock_status(tx, saved)


@app.get("/api/logistics")
def list_logistics(kind: str | None = Query(None, pattern="^(supply|dispatch)$")):
    with closing(store.connect()) as conn:
        return {"items": [logistics_stock_status(conn, doc) for doc in logistics.list_docs(conn, kind)]}


@app.post("/api/logistics", status_code=201)
def create_logistics(body: LogisticsIn, request: Request):
    doc_id = new_log_id(body.kind)
    if body.shipmentId and body.kind == "dispatch":
        doc_id = "DSP-SHIP-" + body.shipmentId
    elif body.clientId:
        prefix = "SUP" if body.kind == "supply" else "DSP"
        doc_id = prefix + "-" + body.clientId.removeprefix("LOC-")
    try:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            existing = logistics.get_doc(tx, doc_id)
            if existing:
                return logistics_stock_status(tx, existing)
            return save_logistics_document(tx, body, doc_id, request.state.user)
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.put("/api/logistics/{doc_id}")
def update_logistics(doc_id: str, body: LogisticsIn, request: Request):
    try:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            existing = logistics.get_doc(tx, doc_id)
            if not existing:
                raise HTTPException(404, "Документ не найден")
            if body.kind != existing["kind"]:
                raise HTTPException(422, "Тип существующего документа менять нельзя")
            return save_logistics_document(tx, body, doc_id, request.state.user, existing)
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/api/logistics/{doc_id}", status_code=204)
def delete_logistics(doc_id: str):
    with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
        if inventory.active_dispatch(tx, "logistics", doc_id):
            raise HTTPException(409, "Сначала сторнируйте отгрузку в журнале склада.")
        if any(not entry.get("reversedBy") for entry in inventory.supply_receipts(tx, doc_id).values()):
            raise HTTPException(409, "Сначала сторнируйте приёмку в журнале склада.")
        if not logistics.delete_doc(tx, doc_id, commit=False):
            raise HTTPException(404, "Документ не найден")


@app.post("/api/inventory/reserve/orders/{order_id}")
def reserve_order_stock(order_id: str, request: Request):
    if not inventory.may_post(request.state.role, "reserve"):
        raise HTTPException(403, "Недостаточно прав для резервирования товара.")
    try:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            return inventory.reserve_order(tx, order_id, actor=request.state.user)
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/inventory/dispatch/{collection}/{doc_id}")
def conduct_dispatch(collection: str, doc_id: str, request: Request):
    if not inventory.may_post(request.state.role, "dispatch"):
        raise HTTPException(403, "Недостаточно прав для проведения отгрузки.")
    try:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            return inventory._clean(inventory.dispatch_event(tx, collection, doc_id, actor=request.state.user))
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/catalog/items")
def catalog_items(type: str = Query(pattern="^(RAW|FINISHED)$")):
    with closing(store.connect()) as conn:
        rows = crm.list_records(conn, "skus")
    return {"items": [{**row, "type": type, "unit": stock_catalog.item_unit(row)}
                      for row in rows if stock_catalog.item_type(row) == type and not row.get("archived")]}


@app.get("/api/inventory")
def inventory_state(warehouse_type: str | None = Query(None, pattern="^(RAW|FINISHED)$"),
                    catalog_item_id: str | None = None):
    with closing(store.connect()) as conn, stock_migration.read_snapshot(conn) as tx:
        return inventory.get_state(tx, warehouse_type=warehouse_type, catalog_item_id=catalog_item_id)


@app.post("/api/inventory/valuation")
def initialize_inventory_valuation(body: dict, request: Request):
    if request.state.role not in auth.PRIVILEGED_ROLES:
        raise HTTPException(403, "Включить оценку запасов может генеральный директор или программист.")
    try:
        prices, quantities = body.get("prices"), body.get("quantities")
        if not isinstance(prices, dict) or not isinstance(quantities, dict):
            raise ValueError("Укажите подтверждённые цены и остатки.")
        with closing(store.connect()) as conn:
            report = stock_cost_migration.migrate(conn, prices, apply=True, expected_quantities=quantities)
            if not report["ready"]:
                issue = report["issues"][0]
                raise ValueError(issue if isinstance(issue, str) else issue["issue"])
            with stock_migration.read_snapshot(conn) as tx:
                return inventory.get_state(tx)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/inventory/movements")
def inventory_movements(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=150)):
    with closing(store.connect()) as conn:
        return inventory.movement_page(conn, offset, limit)


@app.post("/api/inventory", status_code=201)
def inventory_post(body: dict, request: Request):
    try:
        with closing(store.connect()) as conn:
            return inventory.post_event(conn, body, actor=request.state.user, role=request.state.role)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# ── CRM ядро: сквозной процесс и операционные реестры (руководство v0.9) ─────
# Хранилище — SQLite (crm_records), синхронизируется между сотрудниками.

def _check_coll(coll: str) -> str:
    if coll not in crm.COLLECTIONS:
        raise HTTPException(404, f"Неизвестная коллекция: {coll}")
    return coll


def _sales_scope(request, state):
    if request.state.role != "sales":
        return None
    from crm_access import SalesScope
    profile = users.get(request.state.user) or {}
    return SalesScope(state, request.state.user, profile.get("name"))


def _task_visible(request, task):
    if request.state.role in auth.PRIVILEGED_ROLES or task is None:
        return True
    profile = users.get(request.state.user) or {}
    owners = {value for value in (request.state.user, profile.get("name")) if value}
    return task.get("owner") in owners


def _scoped_crm_state(request, state):
    scope = _sales_scope(request, state)
    result = scope.filter(state) if scope else state
    if request.state.role not in auth.PRIVILEGED_ROLES:
        profile = users.get(request.state.user) or {}
        owners = {value for value in (request.state.user, profile.get("name")) if value}
        result["tasks"] = [row for row in result["tasks"] if row.get("owner") in owners]
    return result


def _check_sales_record(conn, request, coll, rid):
    if coll == "tasks" and not _task_visible(request, crm.get_record(conn, coll, rid)):
        raise HTTPException(404, "Задача не найдена.")
    if request.state.role != "sales":
        return
    scope = _sales_scope(request, crm.get_state(conn))
    if not scope.permits(coll, crm.get_record(conn, coll, rid)):
        raise HTTPException(404, "Запись не найдена.")


@app.get("/api/crm/state")
def crm_state(request: Request):
    """Полный снимок CRM-данных для первичной загрузки фронтенда."""
    with closing(store.connect()) as conn:
        return _scoped_crm_state(request, crm.get_state(conn))


def _editable_crm_options(role: str) -> set[str]:
    return {
        key for key, tables in crm.OPTION_LIST_TABLES.items()
        if any(
            auth.can_write(role, "shipments") if table == "logistics"
            else auth.can_write_crm_collection(role, table)
            for table in tables
        )
    }


@app.get("/api/crm/options")
def crm_options(request: Request, includePermissions: bool = False):
    with closing(store.connect()) as conn:
        values = crm.get_options(conn)
        hidden = crm.hidden_options(conn) if includePermissions else {}
    if includePermissions:
        return {"values": values, "hidden": hidden, "editable": sorted(_editable_crm_options(request.state.role))}
    return values


@app.post("/api/crm/options")
def crm_add_options(body: dict, request: Request, restore: bool = False):
    forbidden = crm.OPTION_LISTS.intersection(body) - _editable_crm_options(request.state.role)
    if forbidden:
        raise HTTPException(403, "Роль не позволяет пополнять этот справочник.")
    try:
        with closing(store.connect()) as conn:
            return crm.add_options(conn, body, restore=restore)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/crm/options/hide")
def crm_hide_option(body: dict, request: Request):
    key = body.get("listKey")
    if not isinstance(key, str) or key not in _editable_crm_options(request.state.role):
        raise HTTPException(403, "Роль не позволяет изменять этот справочник.")
    try:
        with closing(store.connect()) as conn:
            return crm.hide_option(conn, key, body.get("value"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/crm/seed")
def crm_seed(body: dict, request: Request):
    """Первичное наполнение сервера демо-данными (однократно, пустые коллекции)."""
    _require_crm_admin(request)
    with closing(store.connect()) as conn:
        loaded = 0
        for coll in crm.COLLECTIONS:
            items = (body or {}).get(coll)
            if not isinstance(items, list):
                continue
            if crm.list_records(conn, coll):   # не затираем существующие данные
                continue
            for rec in items:
                if rec.get("id"):
                    crm.upsert(conn, coll, rec, rec["id"], actor=request.state.user, allow_new_automation=False)
                    loaded += 1
    return {"loaded": loaded}


@app.put("/api/crm/state")
def crm_put_state(body: dict, request: Request):
    role = request.state.role
    for coll in crm.COLLECTIONS:
        if body.get(coll) and not auth.can_write_crm_collection(role, coll):
            raise HTTPException(403, f"Роль не может изменять таблицу «{coll}»")
    try:
        with closing(store.connect()) as conn:
            for row in body.get("tasks") or []:
                if isinstance(row, dict):
                    _check_sales_record(conn, request, "tasks", str(row.get("id") or ""))
                    if not row.get("_delete") and not _task_visible(request, row):
                        raise HTTPException(403, "Задачу можно назначить только себе.")
            scope = _sales_scope(request, crm.get_state(conn)) if role == "sales" else None
            if scope:
                for coll in crm.COLLECTIONS:
                    for row in body.get(coll, []):
                        if isinstance(row, dict):
                            existing = scope.rows.get(coll, {}).get(str(row.get("id") or ""))
                            if not scope.permits(coll, existing) or (coll != "farms" and not row.get("_delete") and not scope.permits(coll, row)):
                                raise HTTPException(403, "Запись относится к недоступному клиенту.")
            state = crm.put_state(conn, body, actor=request.state.user)
            return _scoped_crm_state(request, state)
    except crm.ConflictError as e:
        raise _crm_conflict(e)
    except ValueError as e:
        raise HTTPException(422, str(e))


def _crm_conflict(error: crm.ConflictError) -> HTTPException:
    return HTTPException(409, {
        "message": f"Запись «{error.rid}» уже изменена другим сотрудником",
        "collection": error.coll,
        "id": error.rid,
    })


def _require_crm_admin(request: Request) -> None:
    if not auth.can_write(request.state.role, "admin"):
        raise HTTPException(403, "Заменить или очистить таблицу может руководитель")


class AutomationRuleUpdate(BaseModel):
    enabled: StrictBool


@app.get("/api/automation/rules")
def automation_rules(request: Request):
    with closing(store.connect()) as conn:
        return crm_automation.state(conn, auth.can_write(request.state.role, "admin"))


@app.put("/api/automation/rules/{rule_id}")
def automation_rule_update(rule_id: str, body: AutomationRuleUpdate, request: Request):
    if not auth.can_write(request.state.role, "admin"):
        raise HTTPException(403, "Изменять правила автоматизации может руководитель")
    with closing(store.connect()) as conn:
        if not crm_automation.configure(conn, rule_id, body.enabled, request.state.user):
            raise HTTPException(404, "Правило автоматизации не найдено")
        return crm_automation.state(conn, True)


@app.get("/api/purchases/requirements")
def purchase_requirements(request: Request):
    import purchases
    if not auth.can_write(request.state.role, "shipments") and not auth.can_write_crm_collection(request.state.role, "production"):
        raise HTTPException(403, "Недостаточно прав для расчёта потребности в сырье.")
    with closing(store.connect()) as conn, stock_migration.read_snapshot(conn) as tx:
        return purchases.material_requirements(tx)


@app.get("/api/purchases/{purchase_id}/received")
def purchase_received(purchase_id: str):
    import purchases
    with closing(store.connect()) as conn, stock_migration.read_snapshot(conn) as tx:
        if not crm.get_record(tx, "purchaseOrders", purchase_id):
            raise HTTPException(404, "Закупка не найдена.")
        return {sku: inventory._decimal(qty) for sku, qty in purchases.received_quantities(tx, purchase_id).items()}


@app.post("/api/sales/{source}/{source_id}/confirm")
def confirm_sales_order(source: str, source_id: str, request: Request):
    import sales

    if source not in {"journeys", "orders"}:
        raise HTTPException(404, "Источник заказа не найден.")
    if not auth.can_write_crm_collection(request.state.role, source):
        raise HTTPException(403, "Недостаточно прав для подтверждения заказа.")
    try:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            _check_sales_record(tx, request, source, source_id)
            return sales.confirm_order(tx, source, source_id, actor=request.state.user)
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/sales/orders/{order_id}/cancel")
def cancel_sales_order(order_id: str, request: Request):
    import sales

    if not auth.can_write_crm_collection(request.state.role, "orders"):
        raise HTTPException(403, "Недостаточно прав для отмены заказа.")
    try:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            _check_sales_record(tx, request, "orders", order_id)
            return sales.cancel_order(tx, order_id, actor=request.state.user)
    except inventory.InventoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/crm/journeys/{journey_id}/process")
def crm_journey_process(journey_id: str, request: Request):
    """Собранный сквозной процесс: маршрут + все связанные объекты."""
    with closing(store.connect()) as conn:
        _check_sales_record(conn, request, "journeys", journey_id)
        proc = crm.build_process(conn, journey_id)
    if not proc:
        raise HTTPException(404, "Маршрут не найден")
    proc["tasks"] = [task for task in proc.get("tasks", []) if _task_visible(request, task)]
    return proc


@app.get("/api/crm/{coll}")
def crm_list(coll: str, request: Request):
    _check_coll(coll)
    with closing(store.connect()) as conn:
        if request.state.role == "sales" or (coll == "tasks" and request.state.role not in auth.PRIVILEGED_ROLES):
            return {"items": _scoped_crm_state(request, crm.get_state(conn))[coll]}
        return {"items": crm.list_records(conn, coll)}


@app.post("/api/crm/{coll}/import", status_code=200)
def crm_import(coll: str, body: dict, request: Request):
    """Массовая загрузка таблицы (CSV-импорт из UI).

    Тело: {"records": [...], "mode": "merge"|"replace"} (mode по умолчанию merge).
    merge  — апсерт по id без удаления существующих;
    replace — таблица очищается, затем загружается присланный набор.
    """
    _check_coll(coll)
    records = (body or {}).get("records")
    if not isinstance(records, list):
        raise HTTPException(422, "Ожидается {\"records\": [...]}")
    mode = (body or {}).get("mode") or "merge"
    if mode not in ("merge", "replace"):
        raise HTTPException(422, "mode должен быть merge или replace")
    if mode == "replace":
        _require_crm_admin(request)
    try:
        with closing(store.connect()) as conn:
            if coll == "tasks" and request.state.role not in auth.PRIVILEGED_ROLES:
                for row in records:
                    if not isinstance(row, dict):
                        continue
                    rid = str(row.get("id") or "")
                    current = crm.get_record(conn, "tasks", rid)
                    _check_sales_record(conn, request, "tasks", rid)
                    if not _task_visible(request, {**(current or {}), **row}):
                        raise HTTPException(403, "Задачу можно назначить только себе.")
            if request.state.role == "sales":
                scope = _sales_scope(request, crm.get_state(conn))
                for row in records:
                    if isinstance(row, dict):
                        current = scope.rows.get(coll, {}).get(str(row.get("id") or ""))
                        if not scope.permits(coll, current) or (coll != "farms" and not scope.permits(coll, row)):
                            raise HTTPException(403, "Запись относится к недоступному клиенту.")
            return crm.import_collection(conn, coll, records, mode, actor=request.state.user, manual=body.get("manual") is True)
    except crm.ConflictError as e:
        raise _crm_conflict(e)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.delete("/api/crm/{coll}")
def crm_wipe(coll: str, request: Request):
    """Полностью очистить одну таблицу CRM (для ручного наполнения с нуля)."""
    _check_coll(coll)
    _require_crm_admin(request)
    try:
        with closing(store.connect()) as conn:
            removed = crm.wipe_collection(conn, coll, actor=request.state.user)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"coll": coll, "removed": removed}


@app.post("/api/crm/{coll}", status_code=201)
def crm_create(coll: str, body: dict, request: Request):
    _check_coll(coll)
    if coll == "tasks" and not _task_visible(request, body):
        raise HTTPException(403, "Задачу можно назначить только себе.")
    try:
        with closing(store.connect()) as conn:
            if request.state.role == "sales" and coll != "farms":
                if not _sales_scope(request, crm.get_state(conn)).permits(coll, body):
                    raise HTTPException(403, "Запись относится к недоступному клиенту.")
            return crm.upsert(conn, coll, {**body, "_expectedRev": None}, actor=request.state.user)
    except crm.ConflictError as e:
        raise _crm_conflict(e)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.put("/api/crm/{coll}/{rid}")
def crm_update(coll: str, rid: str, body: dict, request: Request):
    _check_coll(coll)
    try:
        with closing(store.connect()) as conn:
            _check_sales_record(conn, request, coll, rid)
            if coll == "tasks" and "owner" in body and not _task_visible(request, body):
                raise HTTPException(403, "Задачу можно назначить только себе.")
            result = crm.upsert(conn, coll, body, rid, merge=True, require_existing=True, actor=request.state.user)
    except crm.ConflictError as e:
        raise _crm_conflict(e)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if result is None:
        raise HTTPException(404, "Запись не найдена")
    return result


@app.delete("/api/crm/{coll}/{rid}", status_code=204)
def crm_delete(coll: str, rid: str, request: Request, revision: str | None = None):
    _check_coll(coll)
    try:
        with closing(store.connect()) as conn:
            _check_sales_record(conn, request, coll, rid)
            if not crm.delete(conn, coll, rid, revision, actor=request.state.user):
                raise HTTPException(404, "Запись не найдена")
    except crm.ConflictError as e:
        raise _crm_conflict(e)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


# ── исходящая отправка: ответ клиенту прямо из ленты ─────────────────────────
# Жёсткий сетевой дедлайн для исходящих HTTP-вызовов. Обычный timeout у
# urlopen покрывает только чтение/запись сокета, но НЕ сам TCP-connect к мёртвому
# хосту (blackhole-маршрутизация на хостинге): connect зависает на системных
# ~2 мин, игнорируя timeout. Все эндпоинты синхронные и выполняются в threadpool
# uvicorn (~40 потоков): несколько зависших вызовов к api.telegram.org во время
# сетевых проблем занимали пул, и даже /health переставал отвечать — nginx/OneReza
# фиксировали 502 и убивали контейнер («работает 20–30 секунд и падает»).
# settimeout после соединения покрывает И connect, и чтение одним интервалом.
NET_TIMEOUT = float(os.environ.get("NET_TIMEOUT", "6"))


def _open(req, timeout: float):
    """urlopen с гарантированным дедлайном (включая стадию TCP-connect)."""
    if isinstance(req, str):
        req = urllib.request.Request(req)
    conn = urllib.request.urlopen(req, timeout=timeout)
    try:
        conn.fp._sock.settimeout(timeout)      # http.client.HTTPResponse
    except Exception:
        pass
    return conn


def tg_api(method: str, payload: dict, token_override: str | None = None) -> dict:
    """Вызов Telegram Bot API (urllib, без внешних зависимостей).

    token_override — явный токен; иначе активный аккаунт Telegram из UI,
    иначе env-фолбэк TELEGRAM_BOT_TOKEN (обратная совместимость)."""
    token = token_override or tg_token()
    url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Короткий жёсткий таймаут (см. NET_TIMEOUT): зависшие вызовы Telegram при
    # проблемах сети не должны занимать потоки threadpool — иначе даже /health
    # не получал ответа и nginx отдавал 502 «Бэкенд недоступен».
    with _open(req, NET_TIMEOUT) as resp:
        return json.loads(resp.read() or b"{}")


def send_telegram(item: dict, text: str, media_file: str | None = None) -> dict:
    """Отправка сообщения клиенту в Telegram через sendMessage.

    Если передан media_file (локальный путь к .oga) — отправляем голосовое
    сообщение через sendVoice (Telegram отобразит его как плеер с волной).
    Адресат берётся из payload.chatId исходной входящей записи; если чата ещё
    нет — пробуем username / userIndex (бот напишет первым, как только клиент
    начнёт диалог, сообщение доставится)."""
    global TELEGRAM_BOT_INFO
    tok = tg_token()
    if not tok:
        raise HTTPException(503, "Токен Telegram не настроен — подключите аккаунт канала в «Настройки → Каналы» (или задайте TELEGRAM_BOT_TOKEN в .env)")
    if TELEGRAM_BOT_INFO is None:
        # токен есть, но Telegram его не принял (getMe) — перепроверим на этот запрос
        try:
            res = tg_api("getMe", {}, token_override=tok)
        except Exception as e:
            raise HTTPException(503, f"Сбой проверки токена Telegram: {e}")
        if res.get("ok"):
            TELEGRAM_BOT_INFO = res["result"]
        else:
            raise HTTPException(503, "Telegram отверг токен бота (getMe вернул ошибку) — проверьте токен у @BotFather; подробности в docker logs biotorf-backend")
    payload = item.get("payload") or {}
    chat_id = payload.get("chatId")
    attempts = []
    if chat_id:
        attempts.append({"chat_id": chat_id})
    elif payload.get("username"):
        attempts.append({"chat_id": "@" + payload["username"]})
    elif payload.get("userIndex"):
        attempts.append({"chat_id": payload["userIndex"]})
    else:
        raise HTTPException(422, "Неизвестен адресат Telegram (нет chatId/username)")
    last_err = None
    for a in attempts:
        try:
            if media_file:
                res = tg_send_voice(a, media_file)
            else:
                res = tg_api("sendMessage", {**a, "text": text, "disable_web_page_preview": True})
            if res.get("ok"):
                return {"sent": True, "via": "telegram", "messageId": res["result"]["message_id"]}
            last_err = res.get("description", "unknown")
        except urllib.error.HTTPError as e:
            last_err = e.read().decode(errors="ignore")[:300]
        except Exception as e:  # network и прочее
            last_err = str(e)
    raise HTTPException(502, f"Telegram не принял сообщение: {last_err}")


def tg_send_voice(attempt: dict, media_file: str) -> dict:
    """multipart-вызов Bot API sendVoice (JSON-методы getFile/upload не принимают)."""
    url = f"https://api.telegram.org/bot{tg_token()}/sendVoice"
    boundary = "----biotorf" + os.urandom(8).hex()
    fname = Path(media_file).name
    data = Path(media_file).read_bytes()
    parts = []
    for k, v in attempt.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"voice\"; filename=\"{fname}\"\r\n"
        f"Content-Type: audio/ogg\r\n\r\n".encode()
    )
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(parts)
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    # sendVoice —multipart-загрузка голоса: чуть длиннее дедлайн, но всё равно
    # жёсткий (см. NET_TIMEOUT), чтобы не вешать потоки threadpool навсегда.
    with _open(req, max(NET_TIMEOUT, 20)) as resp:
        return json.loads(resp.read() or b"{}")


def send_whatsapp(item: dict, text: str) -> dict:
    """Отправка сообщения клиенту в WhatsApp через Cloud API (Graph).

    Адресат — телефон входящего сообщения (item.phone). Meta отвечает ошибкой,
    если у получателя нет WhatsApp или прошёл >24ч без его сообщения —
    ошибку видно в логах и в payload записи-ответа (sendError).
    """
    wa_tok, wa_pid = wa_send_creds()
    if not wa_tok or not wa_pid:
        raise HTTPException(503, "WhatsApp не настроен: подключите аккаунт канала в «Настройки → Каналы» "
                                 "(токен + phone_number_id) или заполните WHATSAPP_TOKEN/WHATSAPP_PHONE_NUMBER_ID в .env")
    to = item.get("phone")
    if not to:
        raise HTTPException(422, "Неизвестен адресат WhatsApp (у входящей записи нет номера телефона)")
    try:
        res = whatsapp_client.send_message(wa_tok, wa_pid, to, text)
    except whatsapp_client.WhatsAppError as e:
        raise HTTPException(502, f"WhatsApp/Meta не принял сообщение: {e}")
    msg_id = ((res.get("messages") or [{}])[0]).get("id")
    if not isinstance(msg_id, str) or not msg_id:
        raise HTTPException(502, "Meta не вернула ID сообщения")
    return {"sent": True, "via": "whatsapp", "messageId": msg_id}


def whatsapp_text_until(phone: str | None, number_id: str) -> str | None:
    number = digits(phone or "")
    if not number:
        return None
    with closing(store.connect()) as conn:
        records = conn.execute(
            "SELECT ts, payload FROM comms WHERE kind='whatsapp' AND dir='in' "
            "AND source='webhook:whatsapp' AND phone IN (?,?) ORDER BY ts DESC LIMIT 20",
            (number, "+" + number),
        ).fetchall()
    for record in records:
        try:
            payload = json.loads(record["payload"] or "{}")
            if payload.get("phoneNumberId") and payload["phoneNumberId"] != number_id:
                continue
            stamp = datetime.fromisoformat(record["ts"].replace("Z", "+00:00"))
            if stamp.tzinfo:
                return (stamp + timedelta(hours=24)).isoformat()
        except (AttributeError, TypeError, ValueError):
            continue
    return None


def send_generic_outbox(kind: str, text: str, item: dict) -> tuple[bool | None, str | None]:
    """Отправка в каналы без «живого» коннектора на сервере (instagram, facebook,
    vk, ok, avito, youdo, email …).

    Сообщение кладётся в outbox со статусом «В очереди»; внешний коннектор
    (n8n / Zapier / свой скрипт-воркер) забирает его из GET /api/comms/outbox?kind=…
    и отправляет в свою сеть. Если для канала настроен исходящий webhook
    CHANNEL_OUTBOUND_WEBHOOK_<KIND>, бэкенд сам делает POST {text, contact,
    phone, handle, payload} на этот URL — коннектор не нужен.

    Возвращает признак отправки, None при постановке в очередь и текст ошибки."""
    url = channel_outbound_url(kind)
    if not url:
        return None, None  # заберёт внешний воркер
    payload = {
        "kind": kind,
        "text": text,
        "contact": item.get("contact"),
        "phone": item.get("phone"),
        "handle": item.get("handle"),
        "payload": item.get("payload") or {},
    }
    secret = channels.get_secret(kind, "secret") or ""
    try:
        import urllib.request
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json",
                                              **({"X-Webhook-Secret": secret} if secret else {})})
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status >= 400:
                return False, f"HTTP {resp.status}"
        return True, None
    except Exception as e:
        return False, str(e)[:200]


def send_reply(comm_id: str, body: SendIn, media_file: str | None = None):
    """Ответить клиенту из ленты: реально отправить в канал и создать
    исходящую запись «ответ» со ссылкой на исходное сообщение (replyTo)."""
    item = store.get(comm_id)
    if not item:
        raise HTTPException(404, "Коммуникация не найдена")
    if item["kind"] == "call":
        raise HTTPException(422, "На звонок нельзя ответить сообщением — зафиксируйте звонок или позвоните")
    if item["dir"] != "in":
        raise HTTPException(422, "Отвечать можно только на входящее сообщение")
    return save_outgoing(item, body.text, reply_to=comm_id, media_file=media_file)


def save_outgoing(item: dict, text: str, reply_to: str | None = None, media_file: str | None = None):
    text = text.strip()
    if not text or len(text) > 4000:
        raise HTTPException(422, "Введите сообщение от 1 до 4000 символов")
    kind = item["kind"]
    status = channel_status(kind, enabled=channels.valid_kind(kind))
    if status["mode"] in {"archive", "disabled"}:
        raise HTTPException(409, status["reason"])
    if kind == "whatsapp":
        _, number_id = wa_send_creds()
        until = whatsapp_text_until(item.get("phone"), number_id)
        if not until or datetime.fromisoformat(until) <= datetime.now(timezone.utc):
            raise HTTPException(422, "24 часа с последнего входящего сообщения WhatsApp истекли. Выберите одобренный шаблон.")
    payload = dict(item.get("payload") or {})
    payload.pop("sendError", None)
    payload.pop("tgMessageId", None)
    payload.pop("waMessageId", None)
    payload.pop("waReceipt", None)
    payload.pop("waTemplate", None)
    payload.pop("media", None)
    payload.pop("replyTo", None)
    sent = None
    send_error = None
    try:
        if kind == "telegram":
            if not (payload.get("chatId") or payload.get("userIndex")):
                raise HTTPException(422, "Клиент должен начать диалог с ботом Telegram")
            if status["mode"] == "direct":
                sent = send_telegram(item, text, media_file=media_file)
        elif kind == "whatsapp":
            sent = send_whatsapp(item, text)
        else:
            accepted, send_error = send_generic_outbox(kind, text, item)
            if accepted:
                sent = {"via": kind}
    except HTTPException as e:
        send_error = str(e.detail)[:200]

    if reply_to:
        payload["replyTo"] = reply_to
    if sent and sent.get("messageId"):
        key = "waMessageId" if kind == "whatsapp" else "tgMessageId"
        payload[key] = sent["messageId"]
    if send_error:
        payload["sendError"] = send_error

    saved = store.insert({
        "id": new_id(),
        "kind": kind,
        "dir": "out",
        "farmId": item.get("farmId"),
        "contact": item.get("contact"),
        "phone": item.get("phone"),
        "handle": item.get("handle"),
        "peerKey": item.get("peerKey"),
        "ts": now_iso(),
        "text": text,
        "read": True,
        "source": "reply" if reply_to else "chat",
        "status": "Ошибка доставки" if send_error else ("Отправлено" if sent else "В очереди"),
        "externalId": payload.get("waMessageId"),
        "payload": payload,
    })
    if provider_id := payload.get("waMessageId"):
        whatsapp_templates.apply_status(provider_id)
        saved = store.get(saved["id"])
    return {"item": saved, "sent": bool(sent), "error": send_error}


@app.post("/api/comms/{comm_id}/send")
def send_reply_http(comm_id: str, body: SendIn):
    """HTTP-эндпоинт ответа из ленты (текст)."""
    return send_reply(comm_id, body)


class DeliveredIn(BaseModel):
    ok: bool = True
    messageId: int | None = None
    error: str | None = None


@app.post("/api/comms/{comm_id}/delivered")
def mark_delivered(comm_id: str, body: DeliveredIn, request: Request):
    """Получить результат отправки сообщения из очереди коннектора."""
    item = store.get(comm_id)
    if not item:
        raise HTTPException(404, "Коммуникация не найдена")
    if request.state.user == "worker" and item["kind"] != "telegram":
        raise HTTPException(403, "Воркер обслуживает только Telegram")
    if item["dir"] != "out" or item["kind"] == "call":
        raise HTTPException(422, "Статус доставки относится к исходящему сообщению")
    if item["status"] != "В очереди":
        return item
    success = "Отправлено" if item["kind"] == "telegram" else "Доставлено"
    fields = {"status": success if body.ok else "Ошибка доставки"}
    if body.messageId or body.error:
        payload = dict(item.get("payload") or {})
        if body.messageId:
            key = "tgMessageId" if item["kind"] == "telegram" else "providerMessageId"
            payload[key] = body.messageId
        if body.error:
            payload["sendError"] = body.error[:200]
        fields["payload"] = payload
    item = store.update(comm_id, fields)
    if not item:
        raise HTTPException(404, "Коммуникация не найдена")
    return item


@app.post("/api/comms/send-to")
def send_to(body: dict):
    """Начать диалог из мессенджера с клиентом, у которого ещё нет переписки:
    { kind: telegram|whatsapp, chatId?|username?|userIndex?|phone?, contact?, farmId?, text }"""
    kind = body.get("kind")
    text = body.get("text")
    if not isinstance(kind, str) or kind == "call" or not channels.valid_kind(kind) or not isinstance(text, str):
        raise HTTPException(422, "Укажите kind (telegram/whatsapp/instagram/facebook/vk/ok/avito/youdo/email…) и текст сообщения")
    phone = str(body.get("phone") or "").strip() or None
    handle = str(body.get("username") or body.get("handle") or "").strip() or None
    target = None
    pl = {}
    if kind == "telegram":
        if body.get("chatId"):
            pl["chatId"] = body["chatId"]
        elif body.get("userIndex"):
            pl["userIndex"] = body["userIndex"]
        elif handle:
            target = store.telegram_target(handle)
            if not target:
                raise HTTPException(422, "Попросите клиента написать боту Telegram. По этому нику подтверждённый чат пока не найден")
        else:
            raise HTTPException(422, "Неизвестен адресат Telegram (нужен chatId или @username)")
    elif kind == "whatsapp":
        if not phone:
            raise HTTPException(422, "Для WhatsApp нужен номер телефона получателя")
    elif not (phone or handle):
        raise HTTPException(422, "Укажите номер или идентификатор контакта")
    if target:
        return save_outgoing(target, text)
    return save_outgoing({
        "kind": kind,
        "farmId": body.get("farmId") or auto_link(phone)
                  or crm_contact_match(handle if kind == "telegram" else None, phone),
        "contact": body.get("contact"),
        "phone": phone,
        "handle": handle,
        "payload": pl,
    }, text)


def _wa_approved_templates() -> list[dict]:
    try:
        return whatsapp_templates.approved_templates(_env("WHATSAPP_TEMPLATES_JSON"))
    except ValueError:
        log.warning("[whatsapp] проверьте формат WHATSAPP_TEMPLATES_JSON")
        return []


@app.get("/api/comms/whatsapp/templates")
def wa_approved_templates():
    token, phone_number_id = wa_send_creds()
    return {"items": _wa_approved_templates() if token and phone_number_id and channels.valid_kind("whatsapp") else []}


class WhatsAppTemplateIn(BaseModel):
    phone: str = Field(min_length=8, max_length=32)
    name: str = Field(min_length=1, max_length=512)
    language: str = Field(min_length=2, max_length=7)
    parameters: list[str] = Field(default_factory=list, max_length=30)
    contact: str | None = Field(None, max_length=120)


@app.post("/api/comms/whatsapp/templates/send")
def wa_send_template(body: WhatsAppTemplateIn):
    """Отправка по одному получателю из списка шаблонов, одобренных в Meta."""
    if not channels.valid_kind("whatsapp"):
        raise HTTPException(409, "Канал WhatsApp отключён в настройках")
    template = next((entry for entry in _wa_approved_templates()
                     if (entry["name"], entry["language"]) == (body.name, body.language)), None)
    if not template:
        raise HTTPException(422, "Шаблон отсутствует в списке разрешённых")
    phone = body.phone.strip()
    if not re.fullmatch(r"[+0-9 ()-]+", phone) or not re.fullmatch(r"[1-9][0-9]{7,14}", digits(phone)):
        raise HTTPException(422, "Укажите номер WhatsApp с кодом страны")
    phone = "+" + digits(phone)
    values = [value.strip() for value in body.parameters]
    if len(values) != len(template["parameters"]) or any(
            not value or len(value) > 1024 or re.search(r"[\t\r\n]| {5,}", value) for value in values):
        raise HTTPException(422, "Заполните параметры шаблона, каждый одной строкой")
    token, phone_number_id = wa_send_creds()
    if not token or not phone_number_id:
        raise HTTPException(503, "Отправка WhatsApp не настроена")

    farm_id = auto_link(phone)
    if not farm_id:
        with closing(store.connect()) as conn:
            farm_id = crm.auto_link_tg(conn, None, phone)
    payload = {"waTemplate": {"name": body.name, "language": body.language}}
    send_error = None
    provider_id = None
    try:
        result = whatsapp_client.send_template(token, phone_number_id, phone,
                                               body.name, body.language, values)
        provider_id = ((result.get("messages") or [{}])[0]).get("id")
        if not isinstance(provider_id, str) or not provider_id:
            provider_id = None
            send_error = "Meta не вернула ID сообщения"
    except whatsapp_client.WhatsAppError as exc:
        send_error = str(exc)[:200]
    if provider_id:
        payload["waMessageId"] = provider_id
    if send_error:
        payload["sendError"] = send_error
    text = "\n".join([f"Шаблон WhatsApp · {template['label']}", *[
        f"{label}: {value}" for label, value in zip(template["parameters"], values)
    ]])
    saved = store.insert({
        "id": new_id(), "kind": "whatsapp", "dir": "out", "phone": phone, "contact": body.contact,
        "farmId": farm_id, "ts": now_iso(), "text": text, "read": True,
        "source": "chat", "status": "Ошибка доставки" if send_error else "Отправлено",
        "externalId": provider_id, "payload": payload,
    })
    if provider_id:
        whatsapp_templates.apply_status(provider_id)
        saved = store.get(saved["id"])
    return {"item": saved, "sent": bool(provider_id), "error": send_error}


@app.get("/api/capabilities")
def capabilities(request: Request):
    """Что умеет текущая конфигурация бэкенда (фронт показывает/скрывает кнопки)."""
    statuses = {entry["id"]: channel_status(entry["id"], entry["enabled"])
                for entry in channels.list_channels()}
    telegram = statuses.get("telegram", {})
    whatsapp = statuses.get("whatsapp", {})
    return {
        "canSend": auth.can_write(request.state.role, "comms"),
        "channelStatuses": statuses,
        "telegramSend": telegram.get("mode") in {"direct", "queue"},
        "telegramBot": (TELEGRAM_BOT_INFO or {}).get("username"),
        "whatsappSend": whatsapp.get("mode") == "direct",
        "whatsappTemplates": whatsapp.get("mode") == "direct" and bool(_wa_approved_templates()),
        "whatsappPhone": (WHATSAPP_INFO or {}).get("phone"),
        "whatsappError": whatsapp.get("reason"),
    }


# ── REST: сотрудники и роли (выдача ролей — только генеральному директору) ───
class RoleIn(BaseModel):
    role: str = Field(min_length=2, max_length=32)


@app.get("/api/users")
def users_list(request: Request):
    """Список сотрудников (без хешей паролей). Может смотреть любой
    авторизованный, включая ожидающих подтверждения."""
    items = users.list_all()
    for item in items:
        if item["login"] == PROGRAMMER_LOGIN and item["role"] == "director":
            item["accountRole"] = "programmer"
    return {"items": items,
            "roles": auth.ROLES,
            "canManage": getattr(request.state, "role", "") in auth.PRIVILEGED_ROLES}


@app.put("/api/users/{login}/role")
def users_set_role(login: str, body: RoleIn, request: Request):
    """Выдать сотруднику роль может директор или программист."""
    if getattr(request.state, "role", "") not in auth.PRIVILEGED_ROLES:
        raise HTTPException(403, "Роли сотрудников выдаёт только генеральный директор")
    role = body.role.strip()
    if role != "pending" and role not in auth.ROLES:
        raise HTTPException(400, f"Неизвестная роль «{role}»")
    target = users.get(login)
    if not target:
        raise HTTPException(404, "Сотрудник не найден")
    self_promotion = (login == request.state.user and target["role"] == "director"
                      and role == "programmer")
    if login == request.state.user and role != target["role"] and not self_promotion:
        raise HTTPException(400, "Свою роль можно повысить с директора до программиста; остальные изменения выдаёт другой администратор.")
    updated = users.set_role(login, role)
    users.bump_token_version(login)   # старые токены недействительны сразу
    log.info("%s выдал роль %s=%s", _who(request), login, role)
    return updated


@app.delete("/api/users/{login}", status_code=204)
def users_delete(login: str, request: Request):
    """Удалить аккаунт сотрудника может директор или программист; себя удалить нельзя."""
    if getattr(request.state, "role", "") not in auth.PRIVILEGED_ROLES:
        raise HTTPException(403, "Удалять аккаунты может только генеральный директор или программист")
    if login == request.state.user:
        raise HTTPException(400, "Нельзя удалить собственный аккаунт")
    if not users.delete(login):
        raise HTTPException(404, "Сотрудник не найден")
    log.info("%s удалил аккаунт %s", _who(request), login)


# ── REST: профиль своего аккаунта (доступен и pending-сотрудникам) ───────────
PROFILE_DETAIL_FIELDS = ("department", "location", "telegram", "extension", "workHours")


class ProfileIn(BaseModel):
    department: str | None = Field(None, max_length=100)
    location: str | None = Field(None, max_length=100)
    telegram: str | None = Field(None, max_length=80)
    extension: str | None = Field(None, max_length=24)
    workHours: str | None = Field(None, max_length=100)
    name: str | None = Field(None, max_length=64)
    position: str | None = Field(None, max_length=64)
    phone: str | None = Field(None, max_length=32)
    email: str | None = Field(None, max_length=64)
    note: str | None = Field(None, max_length=500)


@app.get("/api/me/profile")
def me_profile(request: Request):
    """Карточка своего сотрудника: имя, должность, телефон, e-mail, заметка."""
    u = users.get(request.state.user)
    if not u:
        raise HTTPException(404, "Аккаунт не найден")
    u.pop("pw_hash", None)
    with closing(store.connect()) as conn:
        profile = conn.execute("SELECT details,photo FROM employee_profiles WHERE login=?", (u["login"],)).fetchone()
    if profile:
        details = json.loads(profile[0])
        u.update({key: details.get(key, "") for key in PROFILE_DETAIL_FIELDS})
        if profile[1]:
            u["photo"] = "data:image/webp;base64," + base64.b64encode(profile[1]).decode("ascii")
    u["roleName"] = auth.ROLES.get(u["role"], "Ожидает подтверждения")
    return u


@app.patch("/api/me/profile")
def me_profile_patch(body: ProfileIn, request: Request):
    """Сотрудник сам заполняет данные своего профиля (PATCH-семантика)."""
    fields = body.model_dump(exclude_unset=True)
    details = {key: (fields.pop(key) or "").strip() for key in PROFILE_DETAIL_FIELDS if key in fields}
    code, payload = users.update_profile(request.state.user, fields) if fields or not details else (200, {})
    if code != 200:
        raise HTTPException(code, payload.get("detail", "Ошибка"))
    if details:
        with closing(store.connect()) as conn, crm.write_transaction(conn) as tx:
            current = tx.execute("SELECT details FROM employee_profiles WHERE login=?", (request.state.user,)).fetchone()
            merged = {**(json.loads(current[0]) if current else {}), **details}
            tx.execute(
                "INSERT INTO employee_profiles(login,details) VALUES (?,?) "
                "ON CONFLICT(login) DO UPDATE SET details=excluded.details",
                (request.state.user, json.dumps(merged, ensure_ascii=False)),
            )
    log.info("%s обновил профиль", _who(request))
    return payload


@app.post("/api/me/profile/photo")
def me_photo_upload(request: Request, file: UploadFile = File(...)):
    if not users.get(request.state.user):
        raise HTTPException(404, "Аккаунт не найден")
    try:
        raw = file.file.read(record_photos.MAX_BYTES + 1)
        if len(raw) > record_photos.MAX_BYTES:
            raise HTTPException(413, "Фото должно весить до 8 МБ.")
        _, thumbnail, _, _ = record_photos._prepare_image(raw)
    finally:
        file.file.close()
    with closing(store.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO employee_profiles(login,photo) VALUES (?,?) ON CONFLICT(login) DO UPDATE SET photo=excluded.photo",
            (request.state.user, thumbnail),
        )
    return {"photo": "data:image/webp;base64," + base64.b64encode(thumbnail).decode("ascii")}


@app.delete("/api/me/profile/photo", status_code=204)
def me_photo_delete(request: Request):
    with closing(store.connect()) as conn, conn:
        conn.execute("UPDATE employee_profiles SET photo=NULL WHERE login=?", (request.state.user,))


class PasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


@app.post("/api/me/password")
def me_password(body: PasswordIn, request: Request):
    """Смена собственного пароля (требует старый; все сессии при этом отзываються)."""
    code, payload = users.change_password(request.state.user,
                                          body.old_password, body.new_password)
    if code != 200:
        raise HTTPException(code, payload.get("detail", "Ошибка"))
    log.info("%s сменил пароль (все токены отозваны)", _who(request))
    return payload


@app.get("/api/stats")
def stats():
    return store.stats()


@app.get("/health")
def health():
    # Проверка доступности БД не должна вешать запрос: pg.check_connection
    # использует пул с коротким connect_timeout и сразу возвращает ошибку.
    try:
        db_ok, db_msg = pg_check() if store.IS_POSTGRES else (True, "sqlite")
    except Exception as e:  # на всякий случай: health обязан отвечать всегда
        db_ok, db_msg = False, f"{type(e).__name__}: {str(e)[:120]}"
    # authRequired/hasUsers требуют обращения к БД — при недоступной базе
    # эти запросы бросают исключение. Раньше оно выходило наружу и curl
    # получал «500 Internal Server Error». Теперь health всегда отвечает:
    # 200 с деталями, если сервис жив; 503, если база недоступна.
    n_users = _users_count_safe()   # кэш + try/except: не виснет на таймаутах пула
    auth_required = bool(auth.AUTH_PASSWORD) or (n_users or 0) > 0 or not auth.DEV_MODE
    status = 200 if db_ok else 503
    return JSONResponse(status_code=status, content={
        "ok": db_ok, "service": "biotorf-comms", "version": app.version,
        "revision": os.environ.get("RENDER_GIT_COMMIT") or None,
        "features": {"inventory": True, "chatClientCapture": True, "automationRules": True, "recordPhotos": True},
        "db": ("postgres: " + ("up" if db_ok else "DOWN — " + db_msg))
              if store.IS_POSTGRES else "sqlite",
        "ts": now_iso(),
        # authRequired: фронт показывает экран входа; hasUsers — что на нём
        # предложить «зарегистрировать первого сотрудника (гендиректора)»
        "authRequired": auth_required,
        "hasUsers": TESTER_MODE or (n_users or 0) > 0,
        "testerMode": TESTER_MODE,
        "devMode": bool(auth.DEV_MODE)})


# ── защита вебхуков ──────────────────────────────────────────────────────────
def check_secret(provided: str | None, expected: str, name: str):
    if not expected:
        raise HTTPException(503, f"Секрет {name} не настроен на сервере")
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(401, "Неверный секрет вебхука")


def verify_whatsapp_signature(body: bytes, signature: str | None):
    if not WHATSAPP_APP_SECRET:
        raise HTTPException(503, "WHATSAPP_APP_SECRET не настроен")
    if not signature or not signature.startswith("sha256="):
        raise HTTPException(401, "Отсутствует подпись X-Hub-Signature-256")
    digest = hmac.new(WHATSAPP_APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest("sha256=" + digest, signature):
        raise HTTPException(401, "Неверная подпись WhatsApp")


def _tg_media_label(msg: dict) -> str:
    """Подпись для нетекстовых сообщений (голос, фото, видео, документ...),
    чтобы входящее не терялось в ленте как пустая строка."""
    if msg.get("voice"):
        return "🎤 Голосовое сообщение"
    if msg.get("audio"):
        return "🎵 Аудио"
    if msg.get("photo"):
        return "🖼 Фото"
    if msg.get("video_note"):
        return "⭕ Видео-кружок"
    if msg.get("video"):
        return "📹 Видео"
    if msg.get("document"):
        return "📎 Документ"
    if msg.get("sticker"):
        return "[стикер]"
    if msg.get("contact"):
        return "[анкета: контакт]"
    if msg.get("location"):
        return "[геолокация]"
    return ""


TG_MEDIA_MAX_BYTES = 20 * 1024 * 1024  # 20 МБ на файл — защита от дисковых атак


def download_tg_voice(file_info: dict) -> dict | None:
    """Скачать голосовой/аудио файл из Telegram Bot API в локальное хранилище.

    file_path выдаётся getFile и действительна ~1 час; качаем сразу при приёме,
    чтобы клиент мог слушать запись в любой момент (Bot API отдаёт файлы только
    по https, special:// paths не читаются напрямую)."""
    fid = file_info.get("file_id")
    tok = tg_token()
    if not fid or not tok:
        return None
    try:
        res = tg_api("getFile", {"file_id": fid})
        fp = (res.get("result") or {}).get("file_path")
        if not fp:
            log.warning("[tg-media] getFile не вернул file_path для %s…", fid[:24])
            return None
        url = f"https://api.telegram.org/file/bot{tok}/{fp}"
        with _open(url, max(NET_TIMEOUT, 30)) as resp:
            data = resp.read(TG_MEDIA_MAX_BYTES + 1)
        if len(data) > TG_MEDIA_MAX_BYTES:
            log.warning("[tg-media] файл больше 20 МБ — пропущен")
            return None
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        ext = Path(fp).suffix or ".oga"
        media_id = hashlib.sha1(fid.encode()).hexdigest()[:16]
        dest = MEDIA_DIR / f"{media_id}{ext}"
        dest.write_bytes(data)
        return {
            "mediaId": media_id,
            "mimeType": file_info.get("mime_type") or "audio/ogg",
            "size": len(data),
            "duration": file_info.get("duration"),
        }
    except Exception as e:
        log.warning("[tg-media] скачивание не удалось: %s", e)
        return None


# ── вебхук: Telegram ─────────────────────────────────────────────────────────
# Присылается вашим getUpdates-воркером (или самим Telegram при direct-webhook):
# { "update_id": 123, "message": { "from": {...}, "chat": {...}, "text": "..." } }
@app.post("/webhooks/telegram")
async def telegram_webhook(
    request: Request,
    x_bot_secret: str | None = Header(None),
    x_webhook_secret: str | None = Header(None, alias="X-Webhook-Secret"),
    secret: str = Query(""),   # LEGACY: секрет в query — поддержка старых
                               # версий воркера; секреты попадают в access-логи,
                               # новый telegram_worker передаёт X-Bot-Secret в заголовке
):
    # секрет приходит либо от нашего воркера (заголовок X-Bot-Secret),
    # либо напрямую от Telegram (заголовок X-Telegram-Bot-Api-Secret-Token,
    # заданный через setWebhook) — принимаем любой из них.
    if not channels.valid_kind("telegram"):
        raise HTTPException(404, "Канал Telegram отключён")
    provided = x_bot_secret or request.headers.get("x-telegram-bot-api-secret-token") or x_webhook_secret or secret
    check_secret(provided, tg_webhook_secret(), "TELEGRAM_WEBHOOK_SECRET")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Неверный JSON вебхука") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "Ожидается JSON-объект")
    msg = payload.get("message") or payload.get("channel_post")
    if not isinstance(msg, dict):
        return {"ignored": True, "reason": "не message-событие"}

    chat = msg.get("chat") or {}
    frm = msg.get("from") or {}
    update_id = payload.get("update_id")
    external_id = str(update_id) if update_id is not None else (
        f"{chat['id']}:{msg['message_id']}" if chat.get("id") and msg.get("message_id") else None
    )

    # голосовые/аудио: скачиваем файл сразу при приёме, чтобы его можно было
    # прослушать в чате CRM (Bot API отдаёт file_path только на время)
    media = None
    for mkey in ("voice", "audio"):
        if msg.get(mkey):
            media = download_tg_voice(msg[mkey])
            if media:
                break

    item = {
        "id": new_id(),
        "kind": "telegram",
        "dir": "in",
        "contact": " ".join(filter(None, [frm.get("first_name"), frm.get("last_name")])) or None,
        "handle": ("@" + frm["username"]) if frm.get("username") else None,
        "phone": frm.get("phone_number") or None,
        "ts": datetime.fromtimestamp(msg.get("date", time.time()), timezone.utc).isoformat(timespec="seconds"),
        "text": msg.get("text") or msg.get("caption") or _tg_media_label(msg),
        "read": False,
        "source": "webhook:telegram",
        "externalId": external_id,
        # chatId обязателен для исходящей отправки (sendMessage) из ленты;
        # userIndex — запасной вариант, если чат ещё не был создан ботом
        "payload": {
            "chatId": chat.get("id"),
            "username": frm.get("username"),
            "userIndex": frm.get("id"),
            **({"media": media} if media else {}),
        },
    }
    item["farmId"] = (auto_link(item["phone"]) or auto_link_handle(item["handle"])
                      or crm_contact_match(item["handle"], item["phone"]))
    saved = store.insert(item)
    # сквозная интеграция: входящее сообщение попадает в карточку клиента и
    # в историю связанного сквозного процесса (руководство §6 «История»)
    record_comm_history(saved)
    return saved


def auto_link_handle(handle: str | None) -> str | None:
    """Привязка входящего Telegram-сообщения к клиенту по @username.

    Если у клиента в реестре (farms.json) заполнено поле telegram — сообщение
    сразу попадает в карточку клиента, даже без номера телефона. Кэш/индекс —
    farms_index (перечитывает файл только при изменении mtime)."""
    return farms_index.link_by_handle(FARMS_FILE, handle)


# ── вебхук: WhatsApp Business Cloud API ──────────────────────────────────────
def whatsapp_message_text(message: dict) -> str:
    message_type = message.get("type")
    content = message.get(message_type) if message_type else message.get("text")
    details = content if isinstance(content, dict) else {}
    if message_type == "interactive":
        return next((reply["title"] for key in ("button_reply", "list_reply")
                     if isinstance(reply := details.get(key), dict) and reply.get("title")), "Интерактивный ответ")
    labels = {"image": "Фото", "audio": "Аудио", "video": "Видео", "document": "Документ",
              "location": "Геолокация", "contacts": "Контакт", "sticker": "Стикер",
              "reaction": "Реакция", "order": "Заказ"}
    return details.get("body") or details.get("text") or details.get("caption") or labels.get(message_type, "Сообщение WhatsApp")


@app.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request, x_hub_signature_256: str | None = Header(None)):
    raw = await request.body()
    verify_whatsapp_signature(raw, x_hub_signature_256)
    if not channels.valid_kind("whatsapp"):
        raise HTTPException(404, "Канал WhatsApp отключён")
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400, "Неверный JSON вебхука") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "Ожидается JSON-объект")

    _, expected_phone_id = wa_send_creds()
    created, statuses = 0, 0
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            metadata = value.get("metadata") or {}
            business_phone = metadata.get("display_phone_number", "")
            phone_id = str(metadata.get("phone_number_id") or "")
            if expected_phone_id and phone_id != expected_phone_id:
                continue
            for event in value.get("statuses") or []:
                if isinstance(event, dict) and whatsapp_templates.record_status(event):
                    statuses += 1
            contacts = {str(contact.get("wa_id")): contact for contact in value.get("contacts") or [] if isinstance(contact, dict)}
            for msg in value.get("messages") or []:
                if not isinstance(msg, dict) or not msg.get("id"):
                    continue
                number = digits(str(msg.get("from") or ""))
                if not re.fullmatch(r"[1-9][0-9]{7,14}", number):
                    continue
                contact = contacts.get(number, {})
                item = {
                    "id": new_id(),
                    "kind": "whatsapp",
                    "dir": "in",
                    "phone": "+" + number,
                    "contact": (contact.get("profile") or {}).get("name"),
                    "ts": datetime.fromtimestamp(int(msg.get("timestamp", time.time())), timezone.utc).isoformat(timespec="seconds"),
                    "text": whatsapp_message_text(msg),
                    "read": False,
                    "source": "webhook:whatsapp",
                    "externalId": msg.get("id"),
                    "payload": {"to": business_phone, "phoneNumberId": phone_id},
                }
                item["farmId"] = auto_link(item["phone"]) or crm_contact_match(None, item["phone"])
                saved = store.insert(item)
                if saved["id"] == item["id"]:
                    created += 1
                record_comm_history(saved)
    return {"created": created, "statuses": statuses}


# GET-верификация вебхука при настройке в Meta Developers
@app.get("/webhooks/whatsapp")
def whatsapp_verify(hub_mode: str = Query("", alias="hub.mode"),
                    hub_token: str = Query("", alias="hub.verify_token"),
                    hub_challenge: str = Query("", alias="hub.challenge")):
    if hub_mode == "subscribe" and WHATSAPP_VERIFY_TOKEN and hmac.compare_digest(hub_token, WHATSAPP_VERIFY_TOKEN):
        return PlainTextResponse(hub_challenge)
    raise HTTPException(403, "Verification failed")


# ── вебхук: IP-телефония (CDR) ───────────────────────────────────────────────
# Универсальный формат: пришлите JSON-массив записей или одну запись:
# { "call_id": "...", "from": "+996...", "to": "+996...", "direction": "inbound",
#   "timestamp": "ISO", "duration": 120, "status": "answered|missed", "recording_url": "..." }
def normalize_cdr(c: dict) -> dict:
    direction = str(c.get("direction", "in")).lower()
    dir_ = "in" if direction.startswith("in") else "out"
    caller = c.get("from") if dir_ == "in" else c.get("to")
    status_raw = str(c.get("status", "")).lower()
    missed = status_raw in ("missed", "no-answer", "busy", "failed", "ring-no-answer") or \
        (int(c.get("duration") or 0) == 0 and dir_ == "in")
    ts = c.get("timestamp") or c.get("date_start") or now_iso()
    return {
        "id": new_id(),
        "kind": "call",
        "dir": dir_,
        "phone": caller,
        "ts": ts,
        "duration": int(c.get("duration") or 0),
        "status": "Пропущенный" if missed else "Разговор",
        "note": c.get("note", ""),
        "read": False,
        "source": "webhook:telephony",
        "externalId": str(c.get("call_id") or c.get("id") or ""),
        "payload": {"recordingUrl": c.get("recording_url")},
    }


@app.post("/webhooks/telephony")
async def telephony_webhook(
    request: Request,
    token: str = Query(""),   # LEGACY: токен в query (некоторые ATS умеют только URL);
                              # предпочтительно передавать тот же секрет в заголовке
                              # X-Webhook-Secret — query попадает в access-логи
    x_webhook_secret: str | None = Header(None, alias="X-Webhook-Secret"),
):
    check_secret(x_webhook_secret or token, TELEPHONY_TOKEN, "TELEPHONY_TOKEN")
    payload = await request.json()
    calls = payload if isinstance(payload, list) else payload.get("calls", [payload])
    created = []
    for c in calls:
        item = normalize_cdr(c)
        item["farmId"] = auto_link(item["phone"]) or crm_contact_match(None, item["phone"])
        saved = store.insert(item)
        record_comm_history(saved)
        created.append(saved)
    return {"created": len(created)}


# ── демо-сид: заполнение ленты тестовыми данными ────────────────────────────
# Тестовые записи для ручной проверки ленты (POST /api/dev/seed).
# farmId оставляем null — привязка к клиентам произойдёт через auto_link()
# по номерам из реестра FARMS_FILE (backend/farms.json), как в реальном потоке.
TEST_SEED = [
    {"kind": "call", "dir": "in", "contact": None,
     "phone": "+996 700 112 233", "duration": 260, "status": "Разговор",
     "note": "Вопрос по обработке картофеля на следующей неделе", "read": False},
    {"kind": "telegram", "dir": "in", "contact": None,
     "handle": "@asker_farmer",
     "text": "Добрый день! Когда можно привезти BIOTORF на пробу? Участок 40 га, картофель.",
     "read": False},
    {"kind": "whatsapp", "dir": "out", "contact": None,
     "phone": "+996 555 443 322",
     "text": "Отправляем прайс по фасовке 1 л и 5 л. Условия для розницы — в приложении.",
     "read": True},
    {"kind": "call", "dir": "out", "farmId": None,
     "phone": "+996 312 55 66 77", "duration": 0, "status": "Пропущенный",
     "note": "Перезвонили на неизвестный номер — не дозвонились", "read": True},
    {"kind": "call", "dir": "in", "contact": None,
     "phone": "+996 770 887 665", "duration": 145, "status": "Разговор",
     "note": "Обсудили сроки отгрузки, просит счёт до пятницы", "read": True},
]


@app.post("/api/dev/seed")
def seed():
    """Заполнить ленту тестовыми записями (для ручной проверки UI и вебхуков)."""
    n = 0
    for d in TEST_SEED:
        item = dict(d)
        item["id"] = new_id()
        item["ts"] = now_iso()
        item["source"] = "test-seed"
        if not item.get("farmId"):
            item["farmId"] = auto_link(item.get("phone"))
        store.insert(item)
        n += 1
    return {"seeded": n}


@app.post("/api/dev/reset")
def reset():
    """Полная очистка ленты (dev-инструмент)."""
    store.init_db()
    with store.connect() as conn:
        conn.execute("DELETE FROM comms")
        conn.execute("DELETE FROM comms_client_links")
    return {"ok": True}


WIPE_CONFIRM = "WIPE_ALL_DATA"


@app.post("/api/dev/wipe")
def dev_wipe(body: dict = {}):
    """Очистить таблицы от тестовых/демо-данных.

    Тело: { "collections": "all" | ["farms", ...], "confirm": "WIPE_ALL_DATA" }
    collections=all — также стирается лента коммуникаций.
    Учётные записи сотрудников (users) НЕ удаляются.
    """
    if (body or {}).get("confirm") != WIPE_CONFIRM:
        raise HTTPException(403, f"Требуется подтверждение: \"confirm\": \"{WIPE_CONFIRM}\"")
    removed = {}
    colls = (body or {}).get("collections", "all")
    if colls == "all":
        for coll in crm.COLLECTIONS:
            removed[coll] = crm.wipe_collection(store.connect(), coll)
        with store.connect() as conn:
            cur = conn.execute("DELETE FROM comms")
            deleted_comms = cur.rowcount
            conn.execute("DELETE FROM comms_client_links")
        removed["comms"] = deleted_comms
    elif isinstance(colls, list):
        for coll in colls:
            if coll == "comms":
                with store.connect() as conn:
                    cur = conn.execute("DELETE FROM comms")
                removed["comms"] = cur.rowcount
            else:
                removed[coll] = crm.wipe_collection(store.connect(), coll)
    else:
        raise HTTPException(422, "collections должен быть 'all' или списком имён")
    return {"ok": True, "removed": removed}
