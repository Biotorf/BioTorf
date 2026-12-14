"""Explicit valuation migration. Use --dry-run before --apply."""

import argparse
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import crm
import db
import stock_costing as costing
import stock_migration as stock


def migrate(conn, prices, *, apply=False, expected_quantities=None):
    if not isinstance(prices, dict):
        raise ValueError("Ожидается объект с ценой по ключу RAW:<артикул> или FINISHED:<артикул>.")
    with (crm.write_transaction(conn) if apply else stock.read_snapshot(conn)) as tx:
        totals = stock.balance_totals(tx)
        if totals is None or not stock._verify(tx, stock._marker(tx))["ready"]:
            return {"version": costing.VERSION, "ready": False,
                    "issues": ["Сначала выполните и сверьте миграцию склада typed-stock-v1."]}
        if costing.enabled(tx):
            values = {row["id"]: row for row in crm.list_records(tx, costing.VALUES)}
            expected = {costing.value_id(total["catalogItemId"], total["warehouseType"]): Decimal(total["onHand"])
                        for total in totals}
            issues = []
            for key in sorted(expected.keys() | values.keys()):
                state = values.get(key, {})
                qty = Decimal(state.get("quantity", "0"))
                value = Decimal(state.get("stockValue", "0"))
                if qty != expected.get(key, 0) or not value.is_finite() or value < 0 or (not qty and value != 0):
                    issues.append({"key": key, "issue": "Количество или стоимость расходятся с оценкой склада."})
            return {"version": costing.VERSION, "ready": not issues, "alreadyApplied": True, "issues": issues}
        if expected_quantities is not None:
            current = {costing.value_id(row["catalogItemId"], row["warehouseType"]): row["onHand"]
                       for row in totals if Decimal(row["onHand"]) > 0}
            if current != expected_quantities:
                return {"version": costing.VERSION, "ready": False,
                        "issues": ["Остатки изменились. Обновите склад и повторите сверку."]}
        rows, issues = [], []
        keys = set()
        for total in totals:
            sku, kind = total["catalogItemId"], total["warehouseType"]
            key = costing.value_id(sku, kind)
            keys.add(key)
            qty = Decimal(total["onHand"])
            try:
                unit_price = costing.price(prices[key]) if qty else Decimal(0)
            except (KeyError, ValueError):
                issues.append({"key": key, "quantity": total["onHand"], "issue": "Нужна подтверждённая средняя цена."})
                continue
            rows.append({"id": key, "sku": sku, "warehouseType": kind, "quantity": total["onHand"],
                         "stockValue": costing.amount(costing.rounded(qty * unit_price)), "lastEvent": None})
        issues.extend({"key": key, "issue": "Нет такого складского остатка."} for key in sorted(prices.keys() - keys))
        report = {"version": costing.VERSION, "ready": not issues, "issues": issues, "openingValues": rows}
        if apply and not issues:
            for row in rows:
                crm._write(tx, costing.VALUES, row, row["id"])
            crm._write(tx, stock.MARKERS, {"id": costing.VERSION, "appliedAt": crm._now()}, costing.VERSION)
            report["applied"] = True
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--prices", type=Path)
    args = parser.parse_args()
    try:
        prices = json.loads(args.prices.read_text(encoding="utf-8"), parse_float=Decimal) if args.prices else {}
        if not db.IS_POSTGRES and not db.DB_PATH.is_file():
            raise ValueError("Укажите DB_PATH существующей базы SQLite.")
        conn = (sqlite3.connect(db.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
                if not db.IS_POSTGRES and args.dry_run else db.connect())
        with closing(conn):
            report = migrate(conn, prices, apply=args.apply)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
