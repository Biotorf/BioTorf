"""Migration safeguards for warehouse aliases, document links, and projections."""

import sqlite3
import unittest

import crm
import stock_catalog
import stock_migration as migration


def seed(conn):
    with crm.write_transaction(conn) as tx:
        crm._write(tx, "skus", {"name": "Бутылка", "stockType": "packaging"}, "BOTTLE")
        crm._write(tx, "skus", {"name": "Неизвестная фасовка"}, "UNKNOWN")
        for rid, warehouse, quantity, reserved in (
            ("lot-1", "Основной", "2", "1"),
            ("lot-2", stock_catalog.RAW_WAREHOUSE, "3", "0"),
        ):
            crm._write(tx, migration.BALANCES, {
                "sku": "BOTTLE", "lot": "b-13", "warehouse": warehouse, "unit": "шт.",
                "onHand": quantity, "reserved": reserved, "available": str(int(quantity) - int(reserved)),
                "reservations": {"order-1": reserved} if reserved != "0" else {},
            }, rid)
        crm._write(tx, migration.EVENTS, {
            "type": "receipt_goods", "source": {"collection": "logistics", "id": "s-1"}, "reversedBy": "e-2",
        }, "e-1")
        crm._write(tx, migration.EVENTS, {"type": "reversal", "reverseOf": "e-1"}, "e-2")
        crm._write(tx, migration.SOURCE_POSTINGS, {"eventId": "e-1"}, "post-1")
        crm._write(tx, migration.ORDER_STOCK, {"orderId": "order-1", "sku": "BOTTLE", "reserved": "1"}, "ord-1")
        crm._write(tx, "warehouse", {"sku": "BOTTLE", "qty": 400}, "unreconciled-legacy")


MAPPING = {
    "catalog": {"UNKNOWN": {"type": "FINISHED", "unit": "pcs"}},
    "lots": {"lot-1": "RAW"},
}


class StockMigrationTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(crm.SCHEMA_CRM)
        seed(self.conn)

    def test_rejects_unmapped_records_without_creating_tables(self):
        for apply in (False, True):
            report = migration.migrate(self.conn, {}, apply=apply)
            self.assertFalse(report["ready"])
            self.assertEqual(len(report["issues"]), 2)
            self.assertIsNone(crm.get_record(self.conn, "skus", "PASTE"))
            self.assertIsNone(self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='stock_balance_totals'"
            ).fetchone())

    def test_materializes_metadata_and_aggregates_without_rewriting_history(self):
        history_collections = (migration.BALANCES, migration.EVENTS, migration.SOURCE_POSTINGS,
                               migration.ORDER_STOCK, "warehouse")
        before = {key: crm.list_records(self.conn, key) for key in history_collections}
        report = migration.migrate(self.conn, MAPPING, apply=True)
        self.assertTrue(report["applied"])
        self.assertEqual(report["history"]["separateLegacyWarehouseRows"], 1)
        self.assertEqual(before, {key: crm.list_records(self.conn, key) for key in history_collections})
        self.assertEqual(crm.get_record(self.conn, "skus", "PASTE")["unit"], "kg")
        self.assertEqual(crm.get_record(self.conn, "skus", "UNKNOWN")["type"], "FINISHED")
        self.assertEqual(migration.lot_types(self.conn), {"lot-1": "RAW", "lot-2": "RAW"})
        self.assertEqual(migration.balance_totals(self.conn), [{
            "catalogItemId": "BOTTLE", "warehouseType": "RAW", "stockUnit": "pcs",
            "onHand": "5", "reserved": "1", "available": "4",
        }])
        self.assertTrue(migration.migrate(self.conn, MAPPING, apply=True)["alreadyApplied"])
        self.assertTrue(migration.migrate(self.conn, {})["ready"])

    def test_projection_shares_ledger_transaction(self):
        migration.migrate(self.conn, MAPPING, apply=True)
        with crm.write_transaction(self.conn) as tx:
            balance = crm.get_record(tx, migration.BALANCES, "lot-1")
            updated = crm._write(tx, migration.BALANCES, {
                **crm._record_data(balance, "lot-1"), "onHand": "4", "available": "3",
            }, "lot-1")
            migration.sync_lot(tx, updated)
        self.assertEqual(migration.balance_totals(self.conn)[0]["onHand"], "7")
        self.assertTrue(migration.migrate(self.conn, {})["ready"])

        with self.assertRaisesRegex(ValueError, "Склад или единица"):
            with crm.write_transaction(self.conn) as tx:
                invalid = crm._write(tx, migration.BALANCES, {
                    **crm._record_data(updated, "lot-bad"), "warehouse": stock_catalog.FINISHED_WAREHOUSE,
                }, "lot-bad")
                migration.sync_lot(tx, invalid)
        self.assertIsNone(crm.get_record(self.conn, migration.BALANCES, "lot-bad"))
        self.assertEqual(migration.balance_totals(self.conn)[0]["onHand"], "7")

    def test_verification_detects_drift_without_writing(self):
        migration.migrate(self.conn, MAPPING, apply=True)
        self.conn.execute("UPDATE stock_balance_totals SET on_hand_minor=90000")
        self.conn.commit()
        self.assertFalse(migration.migrate(self.conn, {})["ready"])
        self.assertEqual(migration.balance_totals(self.conn)[0]["onHand"], "9")


if __name__ == "__main__":
    unittest.main()
