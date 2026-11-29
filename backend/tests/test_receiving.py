"""Tests for typed receiving without touching the configured application database."""

import sqlite3
import unittest

import crm
import inventory
import logistics
import main
import stock_catalog
import stock_migration
import stock_cost_migration


class RawReceiptTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(crm.SCHEMA_CRM + logistics.SCHEMA_LOGISTICS)
        crm.upsert(self.conn, "skus", {"id": "BOTTLE", "name": "Бутылка", "type": "RAW", "unit": "pcs"})
        crm.upsert(self.conn, "skus", {"id": "HOME", "name": "Home", "type": "FINISHED", "unit": "pcs"})
        self.assertTrue(stock_migration.migrate(self.conn, {}, apply=True)["ready"])
        self.assertTrue(stock_cost_migration.migrate(self.conn, {}, apply=True)["ready"])

    def save(self, items, *, status="Принят", warehouse=stock_catalog.RAW_WAREHOUSE):
        document = main.LogisticsIn(kind="supply", number="П-1", date="2026-11-27",
                                    party="Поставщик", status=status, warehouse=warehouse, items=items)
        with crm.write_transaction(self.conn) as tx:
            return main.save_logistics_document(tx, document, "SUP-1", "test",
                                                logistics.get_doc(tx, "SUP-1"))

    def test_mixed_raw_receipt_is_exact_and_repeat_save_has_no_effect(self):
        items = [{"skuId": "PASTE", "lot": "LOT-1", "qty": 1.2345, "price": 5, "unit": "kg", "qcStatus": "Пройден"},
                 {"skuId": "BOTTLE", "lot": "LOT-2", "qty": 12, "price": 2, "unit": "pcs"}]
        self.save(items, status="Черновик")
        self.assertEqual(inventory.get_state(self.conn)["totals"], [])
        self.assertEqual(self.save(items)["receiptStatus"], "posted")
        self.assertEqual(self.save(items)["receiptStatus"], "posted")
        state = inventory.get_state(self.conn)
        self.assertEqual(len(state["events"]), 2)
        self.assertEqual({(row["catalogItemId"], row["warehouseType"]): row["onHand"] for row in state["totals"]},
                         {("PASTE", "RAW"): "1.2345", ("BOTTLE", "RAW"): "12"})

    def test_finished_items_and_incorrect_warehouse_are_rejected_atomically(self):
        paste = {"skuId": "PASTE", "lot": "LOT-1", "qty": 1, "price": 5, "unit": "kg", "qcStatus": "Пройден"}
        finished = {"skuId": "HOME", "lot": "LOT-2", "qty": 3, "unit": "pcs"}
        with self.assertRaisesRegex(ValueError, "каталога сырья"):
            self.save([paste, finished])
        with self.assertRaisesRegex(ValueError, "склад сырья"):
            self.save([paste], warehouse=stock_catalog.FINISHED_WAREHOUSE)
        self.assertIsNone(logistics.get_doc(self.conn, "SUP-1"))
        self.assertFalse(inventory.get_state(self.conn)["events"])
