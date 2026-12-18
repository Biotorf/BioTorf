"""Tests for typed receiving without touching the configured application database."""

import sqlite3
import unittest

import crm
import inventory
import logistics
import main
import purchases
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

    def test_requirement_totals_subtract_free_stock_and_only_unreceived_purchase(self):
        crm.upsert(self.conn, "skus", {"id": "HOME", "recipeVersion": "1",
                   "components": [{"sku": "PASTE", "qty": "0.5"}, {"sku": "BOTTLE", "qty": "1"}]}, merge=True)
        for key, qty in (("PLAN-1", 4), ("PLAN-2", 6)):
            crm.upsert(self.conn, "production", {"id": key, "sku": "HOME", "status": "План", "qty": qty})
        crm.upsert(self.conn, "production", {"id": "SKIP", "sku": "HOME", "status": "План"})
        crm.upsert(self.conn, "production", {"id": "CANCEL", "sku": "HOME", "status": "Отменена", "qty": 10})
        crm.upsert(self.conn, "farms", {"type": "Поставщик", "name": "Поставка"}, "VENDOR")
        for key, status in (("PO", "Заказан"), ("DRAFT", "Черновик")):
            crm.upsert(self.conn, "purchaseOrders", {"id": key, "farmId": "VENDOR",
                       "number": key, "status": status, "items": [{"skuId": "BOTTLE", "qty": 6, "price": 5}]})
        self.save([{"skuId": "PASTE", "lot": "PASTE", "qty": 2, "unit": "kg",
                    "qcStatus": "Пройден", "price": 2}])
        receipt = main.LogisticsIn(kind="supply", number="B", purchaseOrderId="PO", date="2026-11-27",
                                   status="Принят", items=[{"skuId": "BOTTLE", "lot": "B",
                                                          "qty": 2, "unit": "pcs", "price": 5}])
        with crm.write_transaction(self.conn) as tx:
            main.save_logistics_document(tx, receipt, "B", "test")
        report = purchases.material_requirements(self.conn)
        rows = {line["skuId"]: line for line in report["items"]}
        self.assertEqual([rows["BOTTLE"][key] for key in ("required", "available", "incoming", "shortage")],
                         ["10", "2", "4", "4"])
        self.assertEqual(rows["PASTE"]["shortage"], "3")
        self.assertEqual([plan["id"] for plan in report["skipped"]], ["SKIP"])

    def test_purchase_receipt_tracks_partial_acceptance_and_storno(self):
        crm.upsert(self.conn, "farms", {"type": "Поставщик", "name": "Поставка"}, "VENDOR")
        order = crm.upsert(self.conn, "purchaseOrders", {
            "id": "PO", "farmId": "VENDOR", "number": "ЗП-1", "status": "Заказан",
            "items": [{"skuId": "BOTTLE", "qty": 10, "price": 5}],
        })
        self.assertEqual(order["items"][0]["unit"], "pcs")

        def receive(doc_id, qty):
            body = main.LogisticsIn(kind="supply", number=doc_id, date="2026-11-27", status="Принят",
                                    purchaseOrderId="PO", items=[
                                        {"skuId": "BOTTLE", "lot": doc_id, "qty": qty, "unit": "pcs", "price": 5},
                                    ])
            with crm.write_transaction(self.conn) as tx:
                return main.save_logistics_document(tx, body, doc_id, "test", logistics.get_doc(tx, doc_id))

        first = receive("FIRST", 6)
        self.assertEqual(first["farmId"], "VENDOR")
        self.assertEqual(first["purchaseOrderId"], "PO")
        self.assertEqual(purchases.received_quantities(self.conn, "PO")["BOTTLE"], 6)
        with self.assertRaisesRegex(ValueError, "превышает"):
            receive("SECOND", 5)
        self.assertIsNone(logistics.get_doc(self.conn, "SECOND"))
        receive("SECOND", 4)
        receive("SECOND", 4)
        self.assertEqual(purchases.received_quantities(self.conn, "PO")["BOTTLE"], 10)
        event = inventory.supply_receipts(self.conn, "SECOND")["receipt_goods"]
        inventory.post_event(self.conn, {"id": "UNDO", "type": "reversal", "reverseOf": event["id"],
                                         "reference": "Тест"}, actor="test", role="warehouse")
        self.assertEqual(purchases.received_quantities(self.conn, "PO")["BOTTLE"], 6)
        with self.assertRaisesRegex(ValueError, "удалить нельзя"):
            crm.delete(self.conn, "purchaseOrders", "PO")

    def test_receipt_uses_supplier_card_and_preserves_issued_requisites(self):
        profile = {"legalName": "ОсОО BioTorf", "shortName": "BioTorf", "country": "Кыргызстан",
                   "taxId": "123", "legalAddress": "Бишкек"}
        crm.upsert(self.conn, main.ORGANIZATION_COLLECTION, profile, main.ORGANIZATION_ID)
        supplier = {"name": "Поставка", "legalName": "ОсОО Поставка", "taxId": "456",
                    "legalAddress": "Ош", "type": "Поставщик"}
        crm.upsert(self.conn, "farms", supplier, "VENDOR")
        body = main.LogisticsIn(kind="supply", number="П-2", date="2026-11-27", farmId="VENDOR",
                                issueAct=True, status="Принят", items=[
                                    {"skuId": "BOTTLE", "qty": 2, "unit": "pcs", "lot": "L", "price": 5},
                                ])
        with crm.write_transaction(self.conn) as tx:
            saved = main.save_logistics_document(tx, body, "SUPPLIER", "test")
        self.assertEqual((saved["farmId"], saved["party"]), ("VENDOR", "Поставка"))
        self.assertEqual(saved["act"]["counterparty"]["taxId"], "456")
        crm.upsert(self.conn, "farms", {**supplier, "taxId": "789"}, "VENDOR")
        with crm.write_transaction(self.conn) as tx:
            retry = main.save_logistics_document(tx, body, "SUPPLIER", "test",
                                                 logistics.get_doc(tx, "SUPPLIER"))
        self.assertEqual(retry["act"]["counterparty"]["taxId"], "456")
        self.assertEqual(len(inventory.get_state(self.conn)["events"]), 1)
        crm.upsert(self.conn, "farms", {"name": "Покупатель", "type": "Клиент"}, "BUYER")
        with self.assertRaisesRegex(ValueError, "Выберите поставщика"):
            main.prepare_logistics_document(self.conn, body.model_copy(update={"farmId": "BUYER"}))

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

    def test_second_line_with_litres_can_be_added_to_a_draft_and_consumed(self):
        crm.upsert(self.conn, "skus", {"id": "WATER", "name": "Вода", "type": "RAW", "unit": "l"})
        crm.upsert(self.conn, "skus", {"recipeVersion": "1", "components": [
            {"sku": "WATER", "qty": "0.375"}, {"sku": "BOTTLE", "qty": "1"}
        ]}, "HOME", merge=True)
        bottle = {"skuId": "BOTTLE", "lot": "B", "qty": 12, "price": 2, "unit": "pcs"}
        water = {"skuId": "WATER", "lot": "W", "qty": 6.5, "price": 4, "unit": "l"}
        self.save([bottle], status="Черновик")
        self.save([bottle, water], status="Черновик")
        self.save([bottle, water])
        with self.assertRaises(inventory.InventoryConflict):
            self.save([bottle, water, {**bottle, "lot": "another"}])
        crm.upsert(self.conn, "production", {"id": "RUN", "sku": "HOME", "lot": "FG",
            "status": "Завершено", "qcStatus": "Пройден", "actualQty": 4})
        totals = {row["catalogItemId"]: (row["stockUnit"], row["onHand"], row["stockValue"])
                  for row in inventory.get_state(self.conn)["totals"]}
        self.assertEqual(totals, {"WATER": ("l", "5", "20"), "BOTTLE": ("pcs", "8", "16"),
                                  "HOME": ("pcs", "4", "14")})

    def test_depleted_item_disappears_from_card_but_remains_in_receipt(self):
        items = [{"skuId": "BOTTLE", "lot": "B", "qty": 2, "price": 5, "unit": "pcs"},
                 {"skuId": "PASTE", "lot": "P", "qty": 3, "price": 4, "unit": "kg", "qcStatus": "Пройден"}]
        self.assertEqual(self.save(items)["depletedReceiptItems"], [])
        event = inventory.post_event(self.conn, {
            "id": "ADJUST", "type": "adjustment", "reference": "Инвентаризация", "lines": [
                {"sku": "BOTTLE", "lot": "B", "warehouse": stock_catalog.RAW_WAREHOUSE,
                 "qty": "-2", "unit": "шт."}
            ],
        }, actor="test", role="warehouse")["event"]
        doc = logistics.get_doc(self.conn, "SUP-1")
        self.assertEqual(main.logistics_stock_status(self.conn, doc)["depletedReceiptItems"], [0])
        self.assertEqual(len(doc["items"]), 2)
        inventory.post_event(self.conn, {"id": "UNDO", "type": "reversal", "reverseOf": event["id"],
                                         "reference": "Повторная сверка"}, actor="test", role="warehouse")
        self.assertEqual(main.logistics_stock_status(self.conn, doc)["depletedReceiptItems"], [])

    def test_finished_items_and_incorrect_warehouse_are_rejected_atomically(self):
        paste = {"skuId": "PASTE", "lot": "LOT-1", "qty": 1, "price": 5, "unit": "kg", "qcStatus": "Пройден"}
        finished = {"skuId": "HOME", "lot": "LOT-2", "qty": 3, "unit": "pcs"}
        with self.assertRaisesRegex(ValueError, "каталога сырья"):
            self.save([paste, finished])
        with self.assertRaisesRegex(ValueError, "склад сырья"):
            self.save([paste], warehouse=stock_catalog.FINISHED_WAREHOUSE)
        self.assertIsNone(logistics.get_doc(self.conn, "SUP-1"))
        self.assertFalse(inventory.get_state(self.conn)["events"])
