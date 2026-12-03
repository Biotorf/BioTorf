"""Manually apply the typed stock projection without rewriting the stock ledger.

Run from the repository root with the existing database environment:
  python backend/stock_migration.py --dry-run [--mapping mapping.json]
  python backend/stock_migration.py --apply [--mapping mapping.json]

A mapping file may contain "catalog" overrides keyed by SKU and "lots"
overrides keyed by the legacy balance ID printed in the report. The CRM lot
identity, event history, order stock and document links stay authoritative.
"""

import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path

import crm
import db
import stock_catalog


VERSION = "typed-stock-v1"
LITRES_VERSION = "stock-litres-v3"
MARKERS = "_stock_migrations"
BALANCES = "inventoryBalances"
EVENTS = "inventoryEvents"
SOURCE_POSTINGS = "inventorySourcePostings"
ORDER_STOCK = "inventoryOrderStock"
SCALE = 10_000
MAX_MINOR = 999_999_999_999_999

# Store quantities in ten-thousandths to preserve decimal(15,4) exactly in
# both SQLite and PostgreSQL. Public quantities use decimal strings.
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS stock_catalog_items (
        catalog_item_id TEXT PRIMARY KEY,
        item_type TEXT NOT NULL CHECK (item_type IN ('RAW', 'FINISHED')),
        stock_unit TEXT NOT NULL CHECK (stock_unit IN ('kg', 'pcs', 'l')),
        CONSTRAINT stock_finished_pieces CHECK (item_type <> 'FINISHED' OR stock_unit = 'pcs'),
        UNIQUE (catalog_item_id, item_type, stock_unit)
    )""",
    """CREATE TABLE IF NOT EXISTS stock_lot_mappings (
        legacy_balance_id TEXT PRIMARY KEY,
        catalog_item_id TEXT NOT NULL,
        warehouse_type TEXT NOT NULL,
        stock_unit TEXT NOT NULL,
        original_warehouse TEXT NOT NULL,
        lot TEXT NOT NULL,
        on_hand_minor BIGINT NOT NULL CHECK (on_hand_minor BETWEEN 0 AND 999999999999999),
        reserved_minor BIGINT NOT NULL CHECK (reserved_minor BETWEEN 0 AND on_hand_minor),
        CHECK (stock_unit <> 'pcs' OR (on_hand_minor / 10000 * 10000 = on_hand_minor
                                     AND reserved_minor / 10000 * 10000 = reserved_minor)),
        FOREIGN KEY (catalog_item_id, warehouse_type, stock_unit)
            REFERENCES stock_catalog_items (catalog_item_id, item_type, stock_unit)
    )""",
    """CREATE TABLE IF NOT EXISTS stock_balance_totals (
        catalog_item_id TEXT NOT NULL,
        warehouse_type TEXT NOT NULL,
        stock_unit TEXT NOT NULL,
        on_hand_minor BIGINT NOT NULL CHECK (on_hand_minor BETWEEN 0 AND 999999999999999),
        reserved_minor BIGINT NOT NULL CHECK (reserved_minor BETWEEN 0 AND on_hand_minor),
        CHECK (stock_unit <> 'pcs' OR (on_hand_minor / 10000 * 10000 = on_hand_minor
                                     AND reserved_minor / 10000 * 10000 = reserved_minor)),
        PRIMARY KEY (catalog_item_id, warehouse_type),
        FOREIGN KEY (catalog_item_id, warehouse_type, stock_unit)
            REFERENCES stock_catalog_items (catalog_item_id, item_type, stock_unit)
    )""",
    """CREATE INDEX IF NOT EXISTS idx_stock_lot_mapping_item
        ON stock_lot_mappings (catalog_item_id, warehouse_type)""",
)


def _marker(conn):
    return crm.get_record(conn, MARKERS, VERSION)


def _minor(value, unit):
    try:
        number = Decimal(str(value))
        scaled = number * SCALE
        if (not number.is_finite() or scaled != scaled.to_integral_value()
                or not 0 <= scaled <= MAX_MINOR
                or (unit == "pcs" and number != number.to_integral_value())):
            raise ValueError("Недопустимое количество для складской единицы")
        return int(scaled)
    except InvalidOperation as error:
        raise ValueError("Некорректное количество") from error


def _decimal(minor):
    number = Decimal(minor) / SCALE
    return format(number.normalize(), "f") if number else "0"


def _ledger_unit(value):
    if not isinstance(value, str):
        return None
    return stock_catalog.UNIT_ALIASES.get(value)


def _stock_unit(item):
    return _ledger_unit(stock_catalog.item_unit(item)) if item else None


def _warehouse_name(kind):
    return stock_catalog.RAW_WAREHOUSE if kind == "RAW" else stock_catalog.FINISHED_WAREHOUSE


def _classified(kind, unit):
    return kind in ("RAW", "FINISHED") and unit in ("kg", "pcs", "l") and (kind != "FINISHED" or unit == "pcs")


def _quantities(balance, unit):
    on_hand = _minor(balance["onHand"], unit)
    reserved = _minor(balance["reserved"], unit)
    available = _minor(balance["available"], unit)
    allocations = balance.get("reservations", {})
    if (reserved + available != on_hand
            or not isinstance(allocations, dict)
            or sum(_minor(qty, unit) for qty in allocations.values()) != reserved):
        raise ValueError("Наличие, доступное количество и резервы не сходятся")
    return on_hand, reserved


def _totals_entry(item_id, kind, unit, quantities):
    on_hand, reserved = quantities
    return {"catalogItemId": item_id, "warehouseType": kind, "stockUnit": unit,
            "onHand": _decimal(on_hand), "reserved": _decimal(reserved),
            "available": _decimal(on_hand - reserved)}


def _mapping_sections(mapping):
    if not isinstance(mapping, dict) or set(mapping) - {"catalog", "lots"}:
        raise ValueError("Файл сопоставления должен содержать только catalog и lots.")
    catalog = mapping.get("catalog", {})
    lots = mapping.get("lots", {})
    if not isinstance(catalog, dict) or not isinstance(lots, dict):
        raise ValueError("Разделы catalog и lots должны быть объектами JSON.")
    return catalog, lots


def _plan(conn, mapping):
    catalog_overrides, lot_overrides = _mapping_sections(mapping)
    balances = crm.list_records(conn, BALANCES)
    products = {item["id"]: item for item in crm.list_records(conn, "skus")}
    products.setdefault("PASTE", dict(stock_catalog.PASTE))
    events = crm.list_records(conn, EVENTS)
    if ("POWDER" in products or any(row.get("sku") == "POWDER" for row in balances)
            or any(line.get("sku") == "POWDER" for event in events for line in (event.get("lines") or []))):
        products.setdefault("POWDER", dict(stock_catalog.POWDER))
    issues = []
    catalog = {}
    for key, item in sorted(products.items()):
        override = catalog_overrides.get(key)
        if key in {"PASTE", "POWDER"}:
            kind, unit = "RAW", "kg"
            if override is not None:
                issues.append({"sku": key, "exception": "Тип системного артикула нельзя менять."})
        elif override is not None:
            if isinstance(override, dict) and set(override) == {"type", "unit"}:
                kind, unit = override["type"], override["unit"]
            else:
                kind, unit = None, None
        elif item.get("type") or item.get("stockType"):
            kind, unit = stock_catalog.item_type(item), _stock_unit(item)
        elif (str(item.get("line") or "").strip().casefold() in {"agro", "home"}
              or str(item.get("name") or "").strip().casefold().startswith(("biotorf agro", "biotorf home"))):
            kind, unit = "FINISHED", "pcs"
        else:
            kind, unit = None, None
        if not _classified(kind, unit):
            issues.append({"sku": key, "name": item.get("name"), "exception": "Укажите тип и единицу в catalog."})
            continue
        legacy_type = "finished" if kind == "FINISHED" else "packaging" if unit == "pcs" else "raw"
        catalog[key] = {**item, "type": kind, "unit": unit, "stockType": legacy_type}
        if key == "POWDER":
            catalog[key]["archived"] = True
    for key in sorted(set(catalog_overrides) - set(products)):
        issues.append({"sku": key, "exception": "Артикул из файла сопоставления отсутствует."})

    original = defaultdict(lambda: [0, 0])
    planned = defaultdict(lambda: [0, 0])
    lots = []
    lot_details = []
    source_ids = {row["id"] for row in events}
    source_postings = crm.list_records(conn, SOURCE_POSTINGS)
    for event in events:
        for link in ("reverseOf", "reversedBy"):
            if event.get(link) and event[link] not in source_ids:
                issues.append({"eventId": event["id"], "link": link, "exception": "Указанное движение не найдено."})
    for posting in source_postings:
        if posting.get("eventId") not in source_ids:
            issues.append({"sourcePostingId": posting["id"], "exception": "Проведённый документ ссылается на отсутствующее движение."})

    for balance in sorted(balances, key=lambda row: row["id"]):
        rid = balance["id"]
        sku = balance.get("sku")
        unit = _ledger_unit(balance.get("unit"))
        where = balance.get("warehouse")
        item = catalog.get(sku)
        details = {"balanceId": rid, "sku": sku, "warehouse": where, "lot": balance.get("lot")}
        try:
            if (not unit or not isinstance(where, str) or not where.strip()
                    or not isinstance(balance.get("lot"), str) or not balance["lot"].strip()):
                raise ValueError("У партии отсутствуют склад, номер партии или единица.")
            on_hand, reserved = _quantities(balance, unit)
            total = original[(sku, where, unit)]
            total[0] += on_hand
            total[1] += reserved
            if not item:
                raise ValueError("Сначала сопоставьте артикул в справочнике.")
            if item["unit"] != unit:
                raise ValueError("Единица партии расходится с карточкой. Сверьте первичные документы.")
            kind = stock_catalog.warehouse_type(where)
            override = lot_overrides.get(rid)
            if override is not None and override != item["type"]:
                raise ValueError("Тип склада в lots должен совпадать с типом артикула.")
            if kind != item["type"] and override is None:
                if kind:
                    raise ValueError("Партия числится на складе другого типа. Подтвердите её склад в lots.")
                raise ValueError("Имя старого склада не сопоставлено. Подтвердите тип склада в lots.")
            kind = item["type"]
            lots.append((rid, sku, kind, unit, where, balance["lot"], on_hand, reserved))
            lot_details.append({**details, "warehouseType": kind, "mappedWarehouse": _warehouse_name(kind),
                                "onHand": _decimal(on_hand), "reserved": _decimal(reserved)})
            total = planned[(sku, kind, unit)]
            total[0] += on_hand
            total[1] += reserved
        except (ValueError, KeyError) as error:
            issues.append({**details, "exception": str(error)})
    for rid in sorted(set(lot_overrides) - {row["id"] for row in balances}):
        issues.append({"balanceId": rid, "exception": "Партия из файла сопоставления отсутствует."})

    original_totals = defaultdict(lambda: [0, 0])
    planned_totals = defaultdict(lambda: [0, 0])
    for (sku, _, unit), qty in original.items():
        total = original_totals[(sku, unit)]
        total[0] += qty[0]
        total[1] += qty[1]
    for (sku, _, unit), qty in planned.items():
        if qty[0] > MAX_MINOR:
            issues.append({"sku": sku, "unit": unit, "exception": "Общий остаток превышает decimal(15,4)."})
        total = planned_totals[(sku, unit)]
        total[0] += qty[0]
        total[1] += qty[1]
    reconciled = original_totals == planned_totals and len(lots) == len(balances)
    return catalog, lots, planned, {
        "version": VERSION,
        "ready": not issues and reconciled,
        "reconciled": reconciled,
        "catalog": [{"id": key, "name": item.get("name"), "type": item["type"], "unit": item["unit"]}
                    for key, item in catalog.items()],
        "lots": lot_details,
        "before": [{"catalogItemId": sku, "warehouse": wh, "stockUnit": unit,
                    "onHand": _decimal(qty[0]), "reserved": _decimal(qty[1])}
                   for (sku, wh, unit), qty in original.items()],
        "after": [_totals_entry(sku, kind, unit, qty) for (sku, kind, unit), qty in planned.items()],
        "history": {"events": len(events), "postings": len(source_postings),
                    "orderStock": len(crm.list_records(conn, ORDER_STOCK)),
                    "separateLegacyWarehouseRows": len(crm.list_records(conn, "warehouse"))},
        "issues": issues,
    }


def _upsert_item(conn, sku, kind, unit):
    conn.execute(
        "INSERT INTO stock_catalog_items (catalog_item_id, item_type, stock_unit) VALUES (?, ?, ?) "
        "ON CONFLICT(catalog_item_id) DO UPDATE SET item_type=excluded.item_type, stock_unit=excluded.stock_unit",
        (sku, kind, unit),
    )


def sync_item(tx, item):
    """Refresh typed metadata from a normal CRM catalog write after cutover."""
    if not _marker(tx):
        return
    kind, unit = stock_catalog.item_type(item), _stock_unit(item)
    if unit == "l" and not crm.get_record(tx, MARKERS, LITRES_VERSION):
        raise ValueError("Для учёта в литрах требуется обновление схемы склада.")
    if not _classified(kind, unit):
        raise ValueError("Укажите тип и складскую единицу товара.")
    previous = tx.execute(
        "SELECT item_type,stock_unit FROM stock_catalog_items WHERE catalog_item_id=?", (item["id"],)
    ).fetchone()
    if previous and (previous[0], previous[1]) != (kind, unit) and tx.execute(
        "SELECT 1 FROM stock_lot_mappings WHERE catalog_item_id=? LIMIT 1", (item["id"],)
    ).fetchone():
        raise ValueError("Складской тип и единицу товара с историей менять нельзя.")
    _upsert_item(tx, item["id"], kind, unit)


def remove_item(tx, item_id):
    """Remove typed metadata only with the already-validated catalog deletion."""
    if _marker(tx):
        tx.execute("DELETE FROM stock_catalog_items WHERE catalog_item_id=?", (item_id,))


def lot_types(conn):
    """Load the legacy lot ID to typed warehouse map once for a collection."""
    if not _marker(conn):
        return {}
    return {row[0]: row[1] for row in conn.execute(
        "SELECT legacy_balance_id,warehouse_type FROM stock_lot_mappings"
    ).fetchall()}


def lot_type(conn, row, *, mapped=None):
    """Read the typed warehouse without changing the historical lot identity."""
    if mapped is None and _marker(conn) and row.get("id"):
        stored = conn.execute(
            "SELECT warehouse_type FROM stock_lot_mappings WHERE legacy_balance_id=?", (row["id"],)
        ).fetchone()
        if stored:
            return stored[0]
    elif mapped is not None and row.get("id") in mapped:
        return mapped[row["id"]]
    return stock_catalog.warehouse_type(row.get("warehouse"))


def balance_totals(conn):
    if not _marker(conn):
        return None
    rows = conn.execute(
        "SELECT catalog_item_id,warehouse_type,stock_unit,on_hand_minor,reserved_minor "
        "FROM stock_balance_totals ORDER BY warehouse_type,catalog_item_id"
    ).fetchall()
    return [_totals_entry(row[0], row[1], row[2], (row[3], row[4])) for row in rows]


def sync_lot(tx, balance):
    """Update the derived lot and total in the same transaction as the ledger."""
    if not _marker(tx):
        return
    previous = tx.execute(
        "SELECT warehouse_type,on_hand_minor,reserved_minor FROM stock_lot_mappings WHERE legacy_balance_id=?",
        (balance["id"],),
    ).fetchone()
    kind = previous[0] if previous else stock_catalog.warehouse_type(balance["warehouse"])
    unit = _ledger_unit(balance["unit"])
    sku = balance["sku"]
    item = tx.execute(
        "SELECT item_type,stock_unit FROM stock_catalog_items WHERE catalog_item_id=?", (sku,)
    ).fetchone()
    if not item or (kind, unit) != (item[0], item[1]):
        raise ValueError("Склад или единица операции не совпадает с карточкой товара.")
    on_hand, reserved = _quantities(balance, unit)
    total = tx.execute(
        "SELECT on_hand_minor,reserved_minor FROM stock_balance_totals "
        "WHERE catalog_item_id=? AND warehouse_type=?", (sku, kind)
    ).fetchone()
    total_on_hand = (total[0] if total else 0) + on_hand - (previous[1] if previous else 0)
    total_reserved = (total[1] if total else 0) + reserved - (previous[2] if previous else 0)
    if not 0 <= total_reserved <= total_on_hand <= MAX_MINOR:
        raise ValueError("Общий остаток товара превышает допустимый диапазон.")
    tx.execute(
        "INSERT INTO stock_lot_mappings VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(legacy_balance_id) DO UPDATE SET "
        "on_hand_minor=excluded.on_hand_minor,reserved_minor=excluded.reserved_minor",
        (balance["id"], sku, kind, unit, balance["warehouse"], balance["lot"], on_hand, reserved),
    )
    tx.execute(
        "INSERT INTO stock_balance_totals VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(catalog_item_id, warehouse_type) DO UPDATE SET "
        "on_hand_minor=excluded.on_hand_minor,reserved_minor=excluded.reserved_minor",
        (sku, kind, unit, total_on_hand, total_reserved),
    )


def _verify(conn, marker):
    projected = {row[0]: tuple(row[index] for index in range(1, 8)) for row in conn.execute(
        "SELECT legacy_balance_id,catalog_item_id,warehouse_type,stock_unit,original_warehouse,lot,"
        "on_hand_minor,reserved_minor FROM stock_lot_mappings"
    ).fetchall()}
    balances = crm.list_records(conn, BALANCES)
    items = {row[0]: (row[1], row[2]) for row in conn.execute(
        "SELECT catalog_item_id,item_type,stock_unit FROM stock_catalog_items"
    ).fetchall()}
    expected_items = {
        item["id"]: (stock_catalog.item_type(item), _stock_unit(item))
        for item in crm.list_records(conn, "skus")
    }
    issues = [{"sku": sku, "exception": "Тип или единица в проекции расходится со справочником."}
              for sku in sorted(set(items) | set(expected_items)) if items.get(sku) != expected_items.get(sku)]
    totals = defaultdict(lambda: [0, 0])
    for balance in balances:
        rid = balance["id"]
        stored = projected.pop(rid, None)
        sku = balance.get("sku")
        unit = _ledger_unit(balance.get("unit"))
        try:
            on_hand, reserved = _quantities(balance, unit)
            kind = items.get(sku, (None, None))[0]
            if stored != (sku, kind, unit, balance.get("warehouse"), balance.get("lot"), on_hand, reserved):
                raise ValueError("Проекция партии расходится со складским журналом.")
            total = totals[(sku, kind, unit)]
            total[0] += on_hand
            total[1] += reserved
        except (ValueError, KeyError) as error:
            issues.append({"balanceId": rid, "sku": sku, "exception": str(error)})
    for rid in projected:
        issues.append({"balanceId": rid, "exception": "В журнале отсутствует партия из проекции."})
    actual = {(row[0], row[1], row[2]): [row[3], row[4]] for row in conn.execute(
        "SELECT catalog_item_id,warehouse_type,stock_unit,on_hand_minor,reserved_minor "
        "FROM stock_balance_totals"
    ).fetchall()}
    for key in sorted(set(actual) | set(totals)):
        if actual.get(key) != totals.get(key):
            issues.append({"sku": key[0], "warehouseType": key[1], "exception": "Общий остаток расходится с партиями."})
    return {"version": VERSION, "ready": not issues, "alreadyApplied": True, "appliedAt": marker["appliedAt"],
            "verifiedCatalogItems": len(items), "verifiedLots": len(balances), "issues": issues,
            "after": [_totals_entry(*key, quantities) for key, quantities in actual.items()]}


def migrate(conn, mapping, *, apply=False):
    """Validate a snapshot and, on explicit apply, write metadata and projections."""
    with (read_snapshot(conn) if not apply else crm.write_transaction(conn)) as tx:
        marker = _marker(tx)
        if marker:
            return _verify(tx, marker)
        catalog, lots, totals, report = _plan(tx, mapping)
        if not apply or not report["ready"]:
            return report
        for statement in SCHEMA:
            tx.execute(statement)
        for key, item in catalog.items():
            previous = crm.get_record(tx, "skus", key)
            data = crm._record_data(item, key)
            if not previous or data != crm._record_data(previous, key):
                crm._write(tx, "skus", data, key)
            _upsert_item(tx, key, item["type"], item["unit"])
        tx.executemany("INSERT INTO stock_lot_mappings VALUES (?, ?, ?, ?, ?, ?, ?, ?)", lots)
        tx.executemany("INSERT INTO stock_balance_totals VALUES (?, ?, ?, ?, ?)",
                       [(*key, *qty) for key, qty in totals.items()])
        marker = crm._write(tx, MARKERS, {"id": VERSION, "appliedAt": crm._now()}, VERSION)
        crm._write(tx, MARKERS, {"id": LITRES_VERSION, "appliedAt": crm._now()}, LITRES_VERSION)
        if not _verify(tx, marker)["ready"]:
            raise ValueError("Складская проекция не прошла проверку. Изменения отменены.")
        report["applied"] = True
        return report


def upgrade_litres(conn):
    """Expand the existing typed projection in one transaction."""
    tables = ("stock_catalog_items", "stock_lot_mappings", "stock_balance_totals")
    with crm.write_transaction(conn) as tx:
        marker = _marker(tx)
        if not marker:
            raise ValueError("Сначала примените миграцию typed-stock-v1.")
        if crm.get_record(tx, MARKERS, LITRES_VERSION):
            return {"version": LITRES_VERSION, "ready": True, "alreadyApplied": True}
        if not _verify(tx, marker)["ready"]:
            raise ValueError("Сначала устраните расхождения складской проекции.")
        for definition in SCHEMA[:3]:
            for table in tables:
                definition = definition.replace(table, table + "_litres")
            tx.execute(definition)
        for table in tables:
            tx.execute(f"INSERT INTO {table}_litres SELECT * FROM {table}")
        for table in reversed(tables):
            tx.execute(f"DROP TABLE {table}")
        for table in tables:
            tx.execute(f"ALTER TABLE {table}_litres RENAME TO {table}")
        tx.execute(SCHEMA[3])
        if not _verify(tx, marker)["ready"]:
            raise ValueError("Сверка обновлённой проекции не пройдена.")
        crm._write(tx, MARKERS, {"id": LITRES_VERSION, "appliedAt": crm._now()}, LITRES_VERSION)
        return {"version": LITRES_VERSION, "ready": True, "applied": True}


@contextmanager
def read_snapshot(conn):
    if isinstance(conn, sqlite3.Connection):
        conn.execute("BEGIN")
        try:
            yield conn
        finally:
            conn.rollback()
    else:
        with conn.transaction() as tx:
            tx.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield tx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--dry-run", action="store_true")
    actions.add_argument("--apply", action="store_true")
    actions.add_argument("--upgrade-litres", action="store_true")
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    try:
        mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else {}
        if not db.IS_POSTGRES and not db.DB_PATH.is_file():
            raise ValueError("Укажите DB_PATH существующей базы SQLite.")
        if not db.IS_POSTGRES and not args.apply:
            connection = sqlite3.connect(db.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        else:
            connection = db.connect()
        with closing(connection) as conn:
            report = upgrade_litres(conn) if args.upgrade_litres else migrate(conn, mapping, apply=args.apply)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Миграция остановлена: {error}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
