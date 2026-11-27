"""Run from backend with python -m unittest discover -s tests."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

import crm
import inventory
import manufacturing
import stock_catalog
import stock_migration


class ManufacturingTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript(crm.SCHEMA_CRM)
        self.add_item("BOTTLE", "RAW", "pcs")
        self.add_item("LABEL", "RAW", "pcs")

    def add_item(self, code, kind, unit, **extra):
        return crm.upsert(self.conn, "skus", {
            "id": code, "name": code, "type": kind, "unit": unit, **extra,
        })

    def opening(self, sku, qty, unit, lot=None):
        return inventory.post_event(self.conn, {
            "id": "opening-" + sku + "-" + (lot or "1"),
            "type": "opening", "reference": "Тест",
            "lines": [{"sku": sku, "warehouse": stock_catalog.RAW_WAREHOUSE,
                       "lot": lot or f"lot-{sku}", "unit": unit, "qty": qty}],
        }, role="director", actor="tests")

    def get_stock(self):
        return {(row["sku"], row["warehouse"], row["lot"]): row["onHand"]
                for row in inventory.get_state(self.conn)["balances"]}

    def finish(self, reference, sku, qty, **extra):
        return crm.upsert(self.conn, "production", {
            "id": reference, "sku": sku, "lot": "finished-" + reference,
            "actualQty": qty, "status": "Завершено", "qcStatus": "Пройден", **extra,
        }, merge=True, actor="tests")

    def test_recipe_previews_all_components_and_shortage_is_atomic(self):
        self.add_item("AGRO", "FINISHED", "pcs", recipeVersion="v1", components=[
            {"sku": "PASTE", "qty": "0.2534"},
            {"sku": "BOTTLE", "qty": "1"},
            {"sku": "LABEL", "qty": "1"},
        ])
        self.opening("PASTE", "0.3", "кг", "P-001")
        self.opening("PASTE", "0.9", "кг", "P-002")
        self.opening("BOTTLE", "5", "шт.")
        original = self.get_stock()
        report = manufacturing.preview(self.conn, {"sku": "AGRO", "actualQty": "3"})
        self.assertEqual(report["mode"], "recipe")
        self.assertEqual(report["recipeVersion"], "v1")
        self.assertFalse(report["ready"])
        self.assertEqual([(item["sku"], item["shortage"]) for item in report["components"]],
                         [("PASTE", "0"), ("BOTTLE", "0"), ("LABEL", "3")])
        with self.assertRaisesRegex(ValueError, "LABEL» — 3"):
            self.finish("B-001", "AGRO", "3")
        self.assertEqual(self.get_stock(), original)
        self.assertIsNone(crm.get_record(self.conn, "production", "B-001"))

        self.opening("LABEL", "5", "шт.")
        document = self.finish("B-001", "AGRO", "3")
        raw, finished = stock_catalog.RAW_WAREHOUSE, stock_catalog.FINISHED_WAREHOUSE
        expected = {("PASTE", raw, "P-001"): "0", ("PASTE", raw, "P-002"): "0.4398",
                    ("BOTTLE", raw, "lot-BOTTLE"): "2", ("LABEL", raw, "lot-LABEL"): "2",
                    ("AGRO", finished, "finished-B-001"): "3"}
        self.assertEqual(self.get_stock(), expected)
        self.assertEqual(document["consumptionSnapshot"]["version"], "v1")
        self.assertEqual(document["consumptionSnapshot"]["components"][1]["qty"], "0.4602")
        event = crm.get_record(self.conn, inventory.EVENTS, document["stockEventId"])
        self.assertEqual(event["source"], {"collection": "production", "id": "B-001"})
        self.assertEqual(self.finish("B-001", "AGRO", "3")["stockEventId"], document["stockEventId"])
        self.assertEqual(self.get_stock(), expected)

    def test_manual_fallback_uses_total_quantities_and_checks_type(self):
        self.add_item("HOME", "FINISHED", "pcs")
        self.opening("BOTTLE", "10", "шт.")
        report = manufacturing.preview(self.conn, {"sku": "HOME", "actualQty": "4"})
        self.assertEqual(report, {"mode": "manual", "recipeVersion": None, "ready": False, "components": []})
        with self.assertRaisesRegex(ValueError, "сырья вручную"):
            self.finish("B-002", "HOME", "4")
        with self.assertRaisesRegex(ValueError, "каталога сырья"):
            self.finish("B-002", "HOME", "4", manualComponents=[{"sku": "HOME", "qty": "1"}])
        contents = [{"sku": "BOTTLE", "qty": "4"}]
        document = self.finish("B-002", "HOME", "4", manualComponents=contents)
        self.assertEqual(document["consumptionSnapshot"]["mode"], "manual")
        self.assertEqual(document["consumptionSnapshot"]["components"][0]["qty"], "4")
        self.assertEqual(self.get_stock()[("BOTTLE", stock_catalog.RAW_WAREHOUSE, "lot-BOTTLE")], "6")
        with self.assertRaisesRegex(ValueError, "сторно"):
            crm.upsert(self.conn, "production", {"manualComponents": [{"sku": "BOTTLE", "qty": "5"}]},
                       "B-002", merge=True)

    def test_concurrent_batches_recheck_stock_after_preview(self):
        self.add_item("HOME", "FINISHED", "pcs", recipeVersion="v1",
                      components=[{"sku": "BOTTLE", "qty": "1"}])
        self.opening("BOTTLE", "4", "шт.")
        self.assertTrue(manufacturing.preview(self.conn, {"sku": "HOME", "actualQty": "4"})["ready"])
        with TemporaryDirectory() as directory:
            path = Path(directory, "ledger.sqlite")
            with closing(sqlite3.connect(path)) as storage:
                self.conn.backup(storage)
            ready = Barrier(2, timeout=5)

            def conduct(batch):
                with closing(sqlite3.connect(path, timeout=5)) as conn:
                    ready.wait()
                    try:
                        crm.upsert(conn, "production", {
                            "id": batch, "sku": "HOME", "actualQty": 4, "lot": batch,
                            "status": "Завершено", "qcStatus": "Пройден",
                        })
                        return "conducted"
                    except ValueError as exc:
                        self.assertIn("не хватает", str(exc))
                        return "shortage"

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertCountEqual(pool.map(conduct, ["B-003", "B-004"]), ["conducted", "shortage"])
            with closing(sqlite3.connect(path)) as conn:
                state = inventory.get_state(conn)
                self.assertEqual(len(crm.list_records(conn, "production")), 1)
                self.assertEqual(len([row for row in state["events"] if row["type"] == "production_recipe"]), 1)
                self.assertEqual({row["sku"]: row["onHand"] for row in state["balances"]},
                                 {"HOME": "4", "BOTTLE": "0"})

    def test_mapped_legacy_lot_remains_available_for_production_and_reversal(self):
        self.add_item("HOME", "FINISHED", "pcs", recipeVersion="v1",
                      components=[{"sku": "BOTTLE", "qty": "1"}])
        legacy = {"sku": "BOTTLE", "warehouse": "Участок упаковки", "lot": "old-lot", "unit": "шт."}
        identity = inventory._hash(inventory._key(legacy))
        with crm.write_transaction(self.conn) as tx:
            crm._write(tx, inventory.BALANCES, {
                **legacy, "id": identity, "onHand": "2", "reserved": "0", "available": "2", "reservations": {},
            }, identity)
        self.assertFalse(manufacturing.preview(self.conn, {"sku": "HOME", "actualQty": 1})["ready"])

        report = stock_migration.migrate(self.conn, {"lots": {identity: "RAW"}}, apply=True)
        self.assertTrue(report["ready"], report["issues"])
        result = self.finish("B-005", "HOME", "1")
        usage = result["consumptionSnapshot"]["components"][0]
        self.assertEqual(usage["warehouse"], legacy["warehouse"])
        self.assertEqual(usage["lot"], legacy["lot"])
        projected = {row["catalogItemId"]: row for row in stock_migration.balance_totals(self.conn)}
        self.assertEqual(projected["BOTTLE"]["onHand"], "1")
        inventory.post_event(self.conn, {
            "id": "undo-B-005", "type": "reversal", "reference": "Тест",
            "reverseOf": result["stockEventId"],
        }, role="director", actor="tests")
        restored = {row["catalogItemId"]: row for row in stock_migration.balance_totals(self.conn)}
        self.assertEqual(restored["BOTTLE"]["onHand"], "2")
        self.assertEqual(restored["HOME"]["onHand"], "0")

    def test_recipe_versions_cannot_be_overwritten(self):
        self.add_item("HOME", "FINISHED", "pcs", recipeVersion="v1",
                      components=[{"sku": "BOTTLE", "qty": "1"}])
        changed = [{"sku": "BOTTLE", "qty": "2"}]
        with self.assertRaisesRegex(ValueError, "новую версию"):
            crm.upsert(self.conn, "skus", {"components": changed}, "HOME", merge=True)
        crm.upsert(self.conn, "skus", {"recipeVersion": "v2", "components": changed}, "HOME", merge=True)
        versions = {row["version"]: row["components"] for row in
                    crm.list_records(self.conn, manufacturing.RECIPE_VERSIONS)}
        self.assertEqual(versions["v1"], [{"sku": "BOTTLE", "qty": "1"}])
        self.assertEqual(versions["v2"], changed)


if __name__ == "__main__":
    unittest.main()
