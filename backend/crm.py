"""CRM ядро BIOTORF Business OS: сквозной процесс и операционные реестры.

Хранилище — PostgreSQL (таблица crm_records; legacy-режим SQLite). Каждая запись
лежит в JSON-колонке data, коллекция — в поле _coll. Такой «документный» подход
позволяет фронтенду (stores/db.js) синхронизировать любые сущности без миграций
схемы при изменении полей.

Коллекции (см. руководство v0.9):
  farms, leads, deals, journeys, pilots, quotes, orders, invoices,
  shipments, tasks, contacts, clientNotes, applications, payments, media, social

API (подключается в main.py префиксом /api/crm):
  GET    /api/crm/state                 — весь снимок данных
  PUT    /api/crm/state                 — атомарное сохранение изменённых записей
  GET    /api/crm/{coll}                — список записей коллекции
  POST   /api/crm/{coll}                — создать запись
  PUT    /api/crm/{coll}/{rid}          — заменить запись
  DELETE /api/crm/{coll}/{rid}          — удалить запись
  GET    /api/crm/journeys/{jid}/process— собранный сквозной процесс:
         journey + lead + farm + deal + pilot + quote + order + invoice +
         shipment + tasks (всё, что связано с маршрутом)
"""

import hashlib
import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

COLLECTIONS = (
    "farms", "leads", "deals", "journeys", "pilots", "quotes", "orders",
    "invoices", "shipments", "tasks", "contacts", "clientNotes",
    "applications", "payments", "media", "social", "knowledge", "skus",
    "warehouse", "production", "clientDocs", "purchaseOrders",
)

OPTION_LIST_TABLES = {
    "regions": ("farms", "leads"),
    "crops": ("farms", "pilots", "knowledge"),
    "sources": ("farms", "leads", "knowledge"),
    "owners": ("tasks",),
    "statuses": ("farms",),
    "types": ("farms",),
    "unitPack": ("skus", "orders", "warehouse", "production", "logistics"),
    "locations": ("warehouse", "production", "logistics"),
    "transport": ("shipments", "logistics"),
    "drivers": ("shipments", "logistics"),
    "carriers": ("shipments", "logistics"),
    "plates": ("shipments",),
    "shifts": ("production",),
    "operators": ("production",),
    "platforms": ("social",),
    "products": ("orders", "production"),
    "priorities": ("tasks",),
    "methods": ("payments",),
    "currencies": ("invoices",),
    "applicationMethods": ("applications",),
    "categories": ("skus", "knowledge"),
    "suppliers": ("logistics",),
    "lines": ("skus",),
    "documentTypes": ("clientDocs",),
}
OPTION_LISTS = frozenset(OPTION_LIST_TABLES)
OPTION_COLLECTION = "crmOptions"
OPTION_DEFAULTS = {
    "regions": (
        "Баткенская область", "Джалал-Абадская область", "Иссык-Кульская область",
        "Нарынская область", "Ошская область", "Таласская область", "Чуйская область",
        "Бишкек", "Ош",
    ),
    "lines": ("AGRO", "HOME"),
}


def get_options(conn) -> dict:
    options = {
        key: {value.casefold(): value for value in values}
        for key, values in OPTION_DEFAULTS.items()
    }
    for record in list_records(conn, OPTION_COLLECTION):
        value = record["value"]
        if record.get("hidden"):
            options.setdefault(record["listKey"], {}).pop(value.casefold(), None)
            continue
        options.setdefault(record["listKey"], {}).setdefault(value.casefold(), value)
    return {key: list(values.values()) for key, values in options.items()}


def hidden_options(conn):
    hidden = {}
    for record in list_records(conn, OPTION_COLLECTION):
        if record.get("hidden"):
            hidden.setdefault(record["listKey"], []).append(record["value"])
    return hidden


def hide_option(conn, key, raw):
    if key not in OPTION_LISTS or not isinstance(raw, str) or not (value := raw.strip()) or len(value) > 500:
        raise ValueError("Укажите справочник и значение.")
    identity = hashlib.sha256(f"{key}:{value.casefold()}".encode()).hexdigest()
    with write_transaction(conn) as tx:
        _write(tx, OPTION_COLLECTION, {"listKey": key, "value": value, "hidden": True}, identity)
        return hidden_options(tx)


def add_options(conn, options: dict, *, restore=False) -> dict:
    rows = []
    for key, values in options.items():
        if key not in OPTION_LISTS or not isinstance(values, list):
            raise ValueError("Неизвестный справочник или неверный список значений")
        for raw in values:
            if not isinstance(raw, str) or not (value := raw.strip()) or len(value) > 500:
                raise ValueError("Значение справочника должно содержать от 1 до 500 символов")
            identity = hashlib.sha256(f"{key}:{value.casefold()}".encode()).hexdigest()
            data = json.dumps({"listKey": key, "value": value}, ensure_ascii=False)
            rows.append((identity, OPTION_COLLECTION, data, _now()))

    with write_transaction(conn) as tx:
        tx.executemany(
            "INSERT INTO crm_records (id, coll, data, updated) VALUES (?,?,?,?) " +
            ("ON CONFLICT(coll,id) DO UPDATE SET data=excluded.data, updated=excluded.updated"
             if restore else "ON CONFLICT(coll,id) DO NOTHING"),
            rows,
        )
        return get_options(tx)


SCHEMA_CRM = """
CREATE TABLE IF NOT EXISTS crm_records (
    id       TEXT NOT NULL,
    coll     TEXT NOT NULL,
    data     TEXT NOT NULL,
    updated  TEXT NOT NULL,
    PRIMARY KEY (coll, id)
);
CREATE INDEX IF NOT EXISTS idx_crm_coll ON crm_records (coll);
"""


def init_tables(conn) -> None:
    """В postgres-режиме схема создаётся schema.sql — здесь только SQLite."""
    import db as _store
    if _store.IS_POSTGRES:
        return
    conn.executescript(SCHEMA_CRM)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_rec(row) -> dict:
    d = json.loads(row[1])
    d["id"] = row[0]
    d["_updatedAt"] = row[2]
    return d


# ── CRUD ────────────────────────────────────────────────────────────

def list_records(conn, coll: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, data, updated FROM crm_records WHERE coll=? ORDER BY updated DESC",
        (coll,),
    ).fetchall()
    return [_row_to_rec(r) for r in rows]


def get_record(conn, coll: str, rid: str) -> dict | None:
    row = conn.execute(
        "SELECT id, data, updated FROM crm_records WHERE coll=? AND id=?", (coll, rid)
    ).fetchone()
    return _row_to_rec(row) if row else None


@contextmanager
def write_transaction(conn):
    """Serialize read–modify–write operations while allowing concurrent readers."""
    if isinstance(conn, sqlite3.Connection):
        conn.execute("BEGIN IMMEDIATE")
        with conn:
            yield conn
    else:
        with conn.transaction() as tx:
            tx.execute("LOCK TABLE crm_records IN SHARE ROW EXCLUSIVE MODE")
            yield tx


_NO_REVISION = object()
_DELETED_PREFIX = "crmDeleted:"


class ConflictError(Exception):
    def __init__(self, coll: str, rid: str):
        super().__init__(f"{coll}/{rid}")
        self.coll, self.rid = coll, rid


def _row_id(value, coll: str) -> str:
    if value in (None, ""):
        return _gen_id(coll)
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
        raise ValueError("ID записи должен быть непустой строкой")
    return str(value).strip()


def _record_data(rec: dict, rid: str) -> dict:
    return {**{k: v for k, v in rec.items() if k not in ("_updatedAt", "_expectedRev", "_delete")}, "id": rid}


NUMBERED_COLLECTIONS = ("farms", "skus")
NUMBER_SEQUENCES = "crmCardSequences"


def _next_card_number(tx, coll):
    sequence = get_record(tx, NUMBER_SEQUENCES, coll)
    number = (sequence or {}).get("last", 0) + 1
    _write(tx, NUMBER_SEQUENCES, {"last": number}, coll)
    return number


def next_record_id(tx, coll, reserved=()):
    """Allocate numeric product and client IDs under the CRM write lock."""
    key = "id:" + coll
    sequence = get_record(tx, NUMBER_SEQUENCES, key)
    number = (sequence or {}).get("last", 0)
    while True:
        number += 1
        rid = str(number)
        if rid not in reserved and not get_record(tx, coll, rid) and not get_record(tx, _DELETED_PREFIX + coll, rid):
            _write(tx, NUMBER_SEQUENCES, {"last": number}, key)
            return rid


def backfill_card_numbers(conn):
    with write_transaction(conn) as tx:
        for coll in NUMBERED_COLLECTIONS:
            rows = tx.execute(
                "SELECT id, data, updated FROM crm_records WHERE coll=? ORDER BY updated,id",
                (coll,),
            ).fetchall()
            missing = [row for row in map(_row_to_rec, rows) if not row.get("cardNumber")]
            if not missing:
                continue
            sequence = get_record(tx, NUMBER_SEQUENCES, coll)
            number = (sequence or {}).get("last", 0)
            updates = []
            stamp = _now()
            for row in missing:
                number += 1
                row["cardNumber"] = number
                updates.append((json.dumps(_record_data(row, row["id"]), ensure_ascii=False), stamp, coll, row["id"]))
            tx.executemany("UPDATE crm_records SET data=?, updated=? WHERE coll=? AND id=?", updates)
            _write(tx, NUMBER_SEQUENCES, {"last": number}, coll)


def _write(tx, coll: str, rec: dict, rid: str) -> dict:
    if coll in NUMBERED_COLLECTIONS:
        current = get_record(tx, coll, rid) or {}
        rec = {**rec, "cardNumber": current.get("cardNumber") or _next_card_number(tx, coll)}
    norm_field = "pasteKgPerL" if rec.get("pasteKgPerL") not in (None, "") else "powderKgPerL"
    if coll == "skus" and any(rec.get(field) not in (None, "") for field in (norm_field, "lossPct")):
        try:
            norm = float(str(rec.get(norm_field)).replace(",", "."))
            losses = float(str(rec.get("lossPct")).replace(",", "."))
        except (TypeError, ValueError) as exc:
            raise ValueError("Укажите норму расхода сырья и процент потерь") from exc
        if not str(rec.get("recipeVersion") or "").strip() or not math.isfinite(norm) or norm <= 0 or not 0 <= losses < 100:
            raise ValueError("Укажите действующую версию рецептуры, норму расхода больше нуля и потери от 0 до 100% (исключительно)")
        rec = {**rec, norm_field: norm, "lossPct": losses}
    stamp = _now()
    tx.execute(
        "INSERT INTO crm_records (id, coll, data, updated) VALUES (?,?,?,?) "
        "ON CONFLICT(coll,id) DO UPDATE SET data=excluded.data, updated=excluded.updated",
        (rid, coll, json.dumps(rec, ensure_ascii=False, allow_nan=False), stamp),
    )
    return {**rec, "_updatedAt": stamp}


def _invoice_automation(tx, coll, rid, current, saved, *, actor, allow_new=True):
    if coll == "invoices":
        import crm_automation
        crm_automation.invoice_changed(tx, rid, current, saved, actor=actor, allow_new=allow_new)


def _write_crm_record(tx, coll, document, rid, current, *, actor, allow_new_automation=True):
    if coll == "purchaseOrders":
        import purchases
        document = purchases.normalize_order(tx, document, current)
    if coll == "orders":
        import inventory
        previous = current or {}
        for field in ("cancelledAt", "stockConfirmedAt"):
            document.pop(field, None)
            if previous.get(field):
                document[field] = previous[field]
        if previous.get("cancelledAt") and document.get("status") not in inventory.CANCELLED:
            raise ValueError("Отменённый заказ нельзя вернуть в работу.")
        if (previous and previous.get("status") not in inventory.CANCELLED
                and document.get("status") in inventory.CANCELLED):
            raise ValueError("Используйте кнопку «Отменить заказ», чтобы снять резерв и закрыть документы.")
    if coll == "shipments":
        import inventory
        previous = current or {}
        document.pop("stockEventId", None)
        if previous.get("stockEventId"):
            document["stockEventId"] = previous["stockEventId"]
        received = document.get("received") or document.get("status") == "Получено клиентом"
        previously_received = previous.get("received") or previous.get("status") == "Получено клиентом"
        if document.get("journeyId") and received and not previously_received and not inventory.active_dispatch(tx, "shipments", rid):
            raise ValueError("Сначала проведите отгрузку со склада.")
        if any(document.get(key) != previous.get(key) for key in ("items", "farmId", "orderId", "date")):
            if inventory.active_dispatch(tx, "shipments", rid):
                raise ValueError("Для изменения проведённой отгрузки сначала сделайте сторно.")
            if document.get("items"):
                inventory.validate_dispatch_items(tx, document)
    if coll in {"skus", "production"}:
        import manufacturing
        if coll == "skus":
            document = manufacturing.normalize_catalog(tx, document, current)
        else:
            document = manufacturing.finish(tx, current, document, actor)
            if document.get("stockEventId") and document.get("stockEventId") != (current or {}).get("stockEventId"):
                return get_record(tx, coll, rid)
    saved = _write(tx, coll, document, rid)
    if coll == "skus":
        import stock_migration
        stock_migration.sync_item(tx, saved)
    _invoice_automation(tx, coll, rid, current, saved, actor=actor, allow_new=allow_new_automation)
    if coll == "payments":
        import crm_automation
        crm_automation.reconcile_payments(tx, actor, current, saved)
    return saved


def upsert(conn, coll: str, rec: dict, rid: str | None = None, *, merge=False, require_existing=False,
           actor: str = "CRM", allow_new_automation: bool = True) -> dict | None:
    supplied_id = rid if rid is not None else rec.get("id")
    expected = rec.get("_expectedRev", _NO_REVISION)
    with write_transaction(conn) as tx:
        rid = (next_record_id(tx, coll) if supplied_id in (None, "") and coll in NUMBERED_COLLECTIONS
               else _row_id(supplied_id, coll))
        current = get_record(tx, coll, rid)
        if require_existing and current is None:
            if expected is not _NO_REVISION:
                raise ConflictError(coll, rid)
            return None
        if expected is not _NO_REVISION and expected != (current or {}).get("_updatedAt"):
            raise ConflictError(coll, rid)
        document = _record_data({**current, **rec} if merge and current else rec, rid)
        if current and document == _record_data(current, rid):
            return current
        return _write_crm_record(tx, coll, document, rid, current, actor=actor,
                                 allow_new_automation=allow_new_automation)


def _remember_deletions(tx, coll: str, rid: str | None = None):
    where = "coll=?" + (" AND id=?" if rid is not None else "")
    args = (coll, rid) if rid is not None else (coll,)
    tx.execute(
        "INSERT INTO crm_records (id, coll, data, updated) "
        "SELECT id, ?, '{}', ? FROM crm_records WHERE " + where + " "
        "ON CONFLICT(coll,id) DO NOTHING",
        (_DELETED_PREFIX + coll, _now(), *args),
    )


def _protect_stock_history(tx, coll, ids):
    if coll == "journeys" and ids:
        import inventory
        wanted = set(ids)
        linked_orders = {row["orderId"] for row in list_records(tx, "journeys")
                         if row["id"] in wanted and row.get("orderId")}
        if any((row.get("journeyId") in wanted or row["id"] in linked_orders)
               and row.get("status") not in inventory.CANCELLED for row in list_records(tx, "orders")):
            raise ValueError("У процесса есть действующий заказ. Для удаления карточки сначала отмените заказ.")
    if coll == "purchaseOrders":
        import purchases
        if ids and purchases.linked_receipts(tx, set(ids)):
            raise ValueError("Закупку со связанными поступлениями удалить нельзя.")
    if coll == "orders":
        import inventory
        wanted = set(ids)
        if any(row.get("orderId") in wanted and (row.get("reserved") not in (None, "0") or
               row.get("shipped") not in (None, "0")) for row in list_records(tx, inventory.ORDER_STOCK)):
            raise ValueError("Заказ с резервом или отгрузкой удалить нельзя. Используйте отмену заказа.")
    if coll == "shipments":
        import inventory
        if any(inventory.active_dispatch(tx, "shipments", rid) for rid in ids):
            raise ValueError("Перед удалением отгрузки сторнируйте её в журнале склада.")
    if coll == "production":
        import manufacturing
        for rid in ids:
            posting = manufacturing.active_posting(tx, rid)
            if posting and posting["type"] == "production_recipe":
                raise ValueError("Перед удалением партии сторнируйте её выпуск в журнале склада.")
    if coll == "skus":
        import inventory
        wanted = set(ids)
        if not wanted:
            return
        if wanted & inventory.RAW_SKUS:
            raise ValueError("Системные позиции сырья сохраняются для складского учёта.")
        if any(row["sku"] in wanted for row in list_records(tx, inventory.BALANCES)):
            raise ValueError("Товары со складской историей удалить нельзя.")
        if any(item["sku"] in wanted for sku in list_records(tx, "skus") if sku["id"] not in wanted
               for item in (sku.get("components") or []) if isinstance(item, dict) and "sku" in item):
            raise ValueError("Сначала исключите товар из рецептур.")


def _remove_stock_items(tx, coll, ids):
    if coll == "skus":
        import stock_migration
        for rid in ids:
            stock_migration.remove_item(tx, rid)


def delete(conn, coll: str, rid: str, expected_revision=None, *, actor: str = "CRM") -> bool:
    with write_transaction(conn) as tx:
        current = get_record(tx, coll, rid)
        if current is None:
            return False
        if expected_revision is not None and expected_revision != current["_updatedAt"]:
            raise ConflictError(coll, rid)
        _protect_stock_history(tx, coll, [rid])
        _remove_stock_items(tx, coll, [rid])
        _remember_deletions(tx, coll, rid)
        tx.execute("DELETE FROM crm_records WHERE coll=? AND id=?", (coll, rid))
        _invoice_automation(tx, coll, rid, current, None, actor=actor)
        if coll == "payments":
            import crm_automation
            crm_automation.reconcile_payments(tx, actor, current)
        return True


def _gen_id(coll: str) -> str:
    prefix = {
        "farms": "F", "leads": "L", "deals": "D", "journeys": "J", "pilots": "P",
        "quotes": "Q", "orders": "O", "invoices": "INV", "shipments": "SH",
        "tasks": "T", "contacts": "CT", "clientNotes": "N", "payments": "PAY",
        "applications": "AP", "clientDocs": "DOC",
    }.get(coll, "R")
    from uuid import uuid4
    return f"{prefix}-{uuid4().hex}"


# ── Полная синхронизация состояния ──────────────────────────────────

def get_state(conn) -> dict:
    state = {"version": 3, "serverTime": _now(), "_delta": True, **{coll: [] for coll in COLLECTIONS}}
    placeholders = ",".join("?" for _ in COLLECTIONS)
    rows = conn.execute(
        f"SELECT id, data, updated, coll FROM crm_records WHERE coll IN ({placeholders}) "
        "ORDER BY updated DESC",
        COLLECTIONS,
    ).fetchall()
    for row in rows:
        state[row[3]].append(_row_to_rec(row))
    return state


def put_state(conn, payload: dict, *, actor: str = "CRM") -> dict:
    """Save changed rows only and detect conflicts using server revisions.

    Old clients may still send complete snapshots. Only apply their rows when a
    known revision matches, or when the ID is genuinely new.
    """
    delta = payload.get("_delta") is True
    incoming = []
    for coll in COLLECTIONS:
        items = payload.get(coll, [])
        if not isinstance(items, list):
            raise ValueError(f"Таблица «{coll}»: ожидается список записей")
        seen = set()
        for rec in items:
            if not isinstance(rec, dict) or not rec.get("id"):
                raise ValueError(f"Таблица «{coll}»: у каждой записи должен быть ID")
            rid = _row_id(rec["id"], coll)
            if rid in seen:
                raise ValueError(f"Таблица «{coll}»: ID «{rid}» повторяется")
            seen.add(rid)
            if delta and "_expectedRev" not in rec:
                raise ValueError(f"Запись «{rid}»: отсутствует версия для синхронизации")
            incoming.append((coll, rid, rec))

    conflicts = 0
    invoice_changes = []
    payment_changes = []
    with write_transaction(conn) as tx:
        for coll, rid, rec in incoming:
            current = get_record(tx, coll, rid)
            if delta and rec.get("_delete") is True:
                if current is None:
                    continue
                if rec["_expectedRev"] != current["_updatedAt"]:
                    raise ConflictError(coll, rid)
                _protect_stock_history(tx, coll, [rid])
                _remove_stock_items(tx, coll, [rid])
                _remember_deletions(tx, coll, rid)
                tx.execute("DELETE FROM crm_records WHERE coll=? AND id=?", (coll, rid))
                if coll == "invoices":
                    invoice_changes.append((rid, current, None))
                if coll == "payments":
                    payment_changes.append(current)
                continue
            document = _record_data(rec, rid)
            if current and document == _record_data(current, rid):
                continue  # repeated request after losing a successful response
            rev = (current or {}).get("_updatedAt")
            expected = rec.get("_expectedRev" if delta else "_updatedAt")
            deleted = current is None and get_record(tx, _DELETED_PREFIX + coll, rid)
            if expected != rev or deleted:
                if delta:
                    raise ConflictError(coll, rid)
                conflicts += 1
                continue
            saved = (_write_crm_record(tx, coll, document, rid, current, actor=actor)
                     if coll in {"skus", "production", "shipments", "orders", "purchaseOrders"} else _write(tx, coll, document, rid))
            if coll == "invoices":
                invoice_changes.append((rid, current, saved))
            if coll == "payments":
                payment_changes.extend((current, saved))
        for rid, before, after in invoice_changes:
            _invoice_automation(tx, "invoices", rid, before, after, actor=actor)
        if payment_changes:
            import crm_automation
            crm_automation.reconcile_payments(tx, actor, *payment_changes)
        return {**get_state(tx), "conflicts": conflicts, "_delta": delta}


# ── Массовые операции над таблицами (импорт CSV / сброс данных) ─────

def import_collection(conn, coll: str, records: list, mode: str = "merge", *,
                      actor: str = "CRM", manual: bool = False) -> dict:
    """Apply the whole file or roll back the entire import."""
    if coll not in COLLECTIONS or mode not in ("merge", "replace"):
        raise ValueError("Неизвестная таблица или режим импорта")
    if not records:
        raise ValueError("Пустой файл: импортировать нечего")
    if manual and (mode != "merge" or len(records) != 1):
        raise ValueError("Ручное сохранение поддерживает только одну запись")

    validated = []
    seen = set()
    for index, rec in enumerate(records, 1):
        if not isinstance(rec, dict):
            raise ValueError(f"Строка {index}: ожидается объект")
        if coll in NUMBERED_COLLECTIONS and rec.get("id") in (None, ""):
            validated.append((None, rec))
            continue
        rid = _row_id(rec.get("id"), coll)
        if rid in seen:
            raise ValueError(f"Строка {index}: ID «{rid}» повторяется")
        seen.add(rid)
        validated.append((rid, rec))

    with write_transaction(conn) as tx:
        removed = 0
        replaced_invoices = {}
        replaced_payments = list_records(tx, "payments") if coll == "payments" and mode == "replace" else []
        if mode == "replace":
            if coll == "invoices":
                replaced_invoices = {row["id"]: row for row in list_records(tx, coll)}
            previous_ids = [row[0] for row in tx.execute("SELECT id FROM crm_records WHERE coll=?", (coll,)).fetchall()]
            removed_ids = [rid for rid in previous_ids if rid not in seen]
            _protect_stock_history(tx, coll, removed_ids)
            _remove_stock_items(tx, coll, removed_ids)
            _remember_deletions(tx, coll)
            # Сохраняем вложения карточки, если её ID остаётся в новой таблице.
            tx.executemany("DELETE FROM crm_records WHERE coll=? AND id=?",
                           [(coll, rid) for rid in previous_ids if rid not in seen])
            removed = len(previous_ids)
        created = updated = 0
        affected = []
        for rid, rec in validated:
            if rid is None:
                rid = next_record_id(tx, coll, seen)
            current = get_record(tx, coll, rid) if mode == "merge" or coll in {"production", "skus", "shipments", "orders", "purchaseOrders"} else None
            expected = rec.get("_expectedRev", _NO_REVISION)
            if expected is not _NO_REVISION and expected != (current or {}).get("_updatedAt"):
                raise ConflictError(coll, rid)
            document = _record_data({**(current or {}), **rec}, rid)
            if current:
                updated += 1
            else:
                created += 1
            affected.append(current if current and document == _record_data(current, rid)
                            else _write_crm_record(tx, coll, document, rid, current or replaced_invoices.get(rid),
                                                   actor=actor, allow_new_automation=manual))
        for rid, previous in replaced_invoices.items():
            if rid not in seen:
                _invoice_automation(tx, coll, rid, previous, None, actor=actor)
        if replaced_payments:
            import crm_automation
            crm_automation.reconcile_payments(tx, actor, *replaced_payments)
        total = tx.execute("SELECT count(*) FROM crm_records WHERE coll=?", (coll,)).fetchone()[0]
        return {"created": created, "updated": updated, "removed": removed,
                "total": total, "records": affected}


def wipe_collection(conn, coll: str, *, actor: str = "CRM") -> int:
    if coll not in COLLECTIONS:
        raise ValueError(f"Неизвестная коллекция: {coll}")
    with write_transaction(conn) as tx:
        if coll == "invoices":
            for row in list_records(tx, coll):
                _invoice_automation(tx, coll, row["id"], row, None, actor=actor)
        if coll in {"production", "skus", "shipments", "orders", "purchaseOrders", "journeys"}:
            ids = [row["id"] for row in list_records(tx, coll)]
            _protect_stock_history(tx, coll, ids)
            _remove_stock_items(tx, coll, ids)
        _remember_deletions(tx, coll)
        payments = list_records(tx, coll) if coll == "payments" else []
        removed = tx.execute("DELETE FROM crm_records WHERE coll=?", (coll,)).rowcount
        if payments:
            import crm_automation
            crm_automation.reconcile_payments(tx, actor, *payments)
        return removed


# ── Сборка сквозного процесса (руководство §3) ──────────────────────

def build_process(conn, journey_id: str) -> dict | None:
    j = get_record(conn, "journeys", journey_id)
    if not j:
        return None

    def strip(r):
        return {k: v for k, v in r.items() if k != "_updatedAt"} if r else None

    out = {"journey": strip(j)}
    for key, coll, fid in (
        ("lead", "leads", "leadId"), ("farm", "farms", "farmId"),
        ("deal", "deals", "dealId"), ("pilot", "pilots", "pilotId"),
        ("quote", "quotes", "quoteId"), ("order", "orders", "orderId"),
    ):
        rid = j.get(fid)
        out[key] = strip(get_record(conn, coll, rid)) if rid else None
    inv_id = j.get("invoiceId")
    out["invoice"] = strip(get_record(conn, "invoices", inv_id)) if inv_id else None
    sh_id = j.get("shipmentId")
    out["shipment"] = strip(get_record(conn, "shipments", sh_id)) if sh_id else None
    # Задачи могут ссылаться на маршрут или отдельный документ.
    task_refs = {j.get("id"), j.get("leadId"), j.get("farmId"), j.get("dealId"), j.get("pilotId"),
                 j.get("quoteId"), j.get("orderId"), inv_id, sh_id} - {None}
    tasks = [t for t in list_records(conn, "tasks") if t.get("refId") in task_refs]
    out["tasks"] = [strip(t) for t in tasks]
    # коммуникации по хозяйству — из ленты comms (схема: колонки, не JSON)
    if j.get("farmId"):
        import db as _store
        rows = conn.execute(
            "SELECT * FROM comms WHERE farm_id=? ORDER BY ts DESC LIMIT 50", (j["farmId"],)
        ).fetchall()
        out["comms"] = [_store.to_dict(r) for r in rows]
    else:
        out["comms"] = []
    return out


# ── Интеграция входящих коммуникаций с CRM (руководство §6 «История») ───────

def _digits(s):
    import re as _re
    return _re.sub(r"\D", "", s or "")


def email_identity(value) -> str:
    from email.utils import parseaddr

    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
        return ""
    address = parseaddr(value.strip())[1].casefold()
    local, separator, domain = address.partition("@")
    if not separator or not local or "." not in domain or any(ch.isspace() for ch in address):
        return ""
    return address


def email_client_ids(conn, address) -> set[str]:
    email = email_identity(address)
    if not email:
        return set()
    farms = list_records(conn, "farms")
    ids = {row["id"] for row in farms}
    direct = {row["id"] for row in farms if email_identity(row.get("email")) == email}
    return direct | {row["farmId"] for row in list_records(conn, "contacts")
                     if row.get("farmId") in ids and email_identity(row.get("email")) == email}


def auto_link_tg(conn, handle: str | None, phone: str | None) -> str | None:
    """Привязка входящего Telegram/WhatsApp-сообщения к хозяйству по данным
    реестра CRM (farms + contacts), а не только по snapshot farms.json.

    Совпадение по @username или номеру телефона любого контактного лица либо
    самого хозяйства. Возвращает id хозяйства или None."""
    h = (handle or "").lstrip("@").lower()
    d = _digits(phone)
    if not h and len(d) < 6:
        return None
    for farm in list_records(conn, "farms"):
        f = farm.get("data") if "data" in farm else farm
        if isinstance(f, str):
            continue
        if h and _tg_norm(f.get("telegram")) == h:
            return f.get("id")
        if len(d) >= 6 and _digits(f.get("phone")) == d:
            return f.get("id")
    for c in list_records(conn, "contacts"):
        ct = c.get("data") if "data" in c else c
        if isinstance(ct, str):
            continue
        if h and _tg_norm(ct.get("telegram")) == h:
            return ct.get("farmId")
        if len(d) >= 6 and _digits(ct.get("phone")) == d:
            return ct.get("farmId")
    return None


def _tg_norm(v) -> str:
    return str(v or "").lstrip("@").strip().lower()


def register_comm(conn, item: dict) -> None:
    """Зафиксировать входящую коммуникацию в CRM: создать событие календаря
    и запись истории для связанного хозяйства, при наличии farmId.

    Идемпотентность — по id коммуникации (eventId = comm:<id>)."""
    farm_id = item.get("farmId")
    if not farm_id:
        return
    cid = item.get("id") or ""
    kind_label = {"telegram": "Telegram", "whatsapp": "WhatsApp", "call": "Звонок"}.get(
        item.get("kind"), "Сообщение")
    text = (item.get("text") or item.get("note") or "").strip()
    who = item.get("contact") or item.get("handle") or item.get("phone") or "Неизвестный контакт"
    # событие календаря (§7: события периода открывают связанный объект)
    ev_id = f"comm:{cid}"
    if not get_record(conn, "applications", ev_id):
        upsert(conn, "applications", {
            "id": ev_id,
            "title": f"{kind_label}: {who}",
            "date": (item.get("ts") or "")[:10],
            "time": (item.get("ts") or "")[11:16] or None,
            "kind": "communication",
            "farmId": farm_id,
            "refKind": "farm",
            "refId": farm_id,
            "openObject": {"kind": "comm", "id": cid},
            "summary": text[:280],
            "createdBy": "system:comms",
        }, ev_id)
    # запись в историю клиента (§6)
    note_id = f"hist:{cid}"
    if not get_record(conn, "clientNotes", note_id):
        upsert(conn, "clientNotes", {
            "id": note_id,
            "farmId": farm_id,
            "type": "communication",
            "text": f"Входящее {kind_label} от «{who}»: {text[:280]}",
            "ts": item.get("ts"),
            "commId": cid,
            "createdBy": "system:comms",
        }, note_id)
