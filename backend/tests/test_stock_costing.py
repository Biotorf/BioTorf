import sqlite3
import unittest

import crm
import inventory
import logistics
import main
import sales
import stock_catalog as catalog
import stock_cost_migration as migration
import stock_migration as typed


class ValuationTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(crm.SCHEMA_CRM + logistics.SCHEMA_LOGISTICS)
        crm.upsert(self.conn, "skus", {"id": "Bottle", "type": "RAW", "unit": "pcs", "name": "Бутылка"})
        crm.upsert(self.conn, "skus", {"id": "Home", "type": "FINISHED", "unit": "pcs", "name": "Home",
                                     "recipeVersion": "v1", "components": [
                                         {"sku": "PASTE", "qty": "0.5"}, {"sku": "Bottle", "qty": "1"}]})


    def receipt(self, rid, items):
        body = main.LogisticsIn(kind="supply", number=rid, status="Принят", party="Поставщик",
                                date="2026-11-29", warehouse=catalog.RAW_WAREHOUSE, items=items)
        with crm.write_transaction(self.conn) as tx:
            return main.save_logistics_document(tx, body, rid, "test", logistics.get_doc(tx, rid))

    def paste(self, lot, price, qty=10):
        return {"skuId": "PASTE", "lot": lot, "price": price, "qty": qty, "unit": "кг", "qcStatus": "Пройден"}

    def totals(self):
        return {row["catalogItemId"]: (row["onHand"], row["stockValue"], row["avgCost"])
                for row in inventory.get_state(self.conn)["totals"]}

    def finish(self):
        return crm.upsert(self.conn, "production", {"id": "Batch", "sku": "Home", "lot": "H-1",
                                                  "actualQty": 4, "status": "Завершено", "qcStatus": "Пройден"})

    def reverse(self, key, event):
        return inventory.post_event(self.conn, {"id": key, "type": "reversal", "reverseOf": event,
                                               "reference": "Тест"}, actor="test", role="warehouse")

    def test_initialize_valuation_requires_matching_opening_quantities(self):
        self.receipt("P-1", [self.paste("A", 10, qty=4)])
        self.assertTrue(typed.migrate(self.conn, {}, apply=True)["ready"])
        prices = {"RAW:PASTE": "10"}
        stale = migration.migrate(self.conn, prices, apply=True, expected_quantities={"RAW:PASTE": "3"})
        self.assertFalse(stale["ready"])
        self.assertFalse(inventory.get_state(self.conn)["valuationEnabled"])
        applied = migration.migrate(self.conn, prices, apply=True, expected_quantities={"RAW:PASTE": "4"})
        self.assertTrue(applied["ready"])
        self.assertEqual(self.totals()["PASTE"], ("4", "40", "10"))

    def test_receipt_production_shipment_and_reversals(self):
        self.assertTrue(typed.migrate(self.conn, {}, apply=True)["ready"])
        self.assertTrue(migration.migrate(self.conn, {}, apply=True)["ready"])
        self.receipt("P-1", [self.paste("A", 100)])
        self.receipt("P-2", [self.paste("B", 120)])
        self.assertEqual(self.totals()["PASTE"], ("20", "2200", "110"))
        with self.assertRaisesRegex(ValueError, "не хватает"):
            self.finish()
        self.assertEqual(self.totals()["PASTE"], ("20", "2200", "110"))
        self.receipt("P-3", [{"skuId": "Bottle", "lot": "C", "price": 5, "qty": 10, "unit": "шт."}])
        batch = self.finish()
        self.assertEqual(batch["materialsCost"], "240")
        self.assertEqual(self.totals()["Home"], ("4", "240", "60"))
        self.assertEqual(self.totals()["PASTE"], ("18", "1980", "110"))
        self.assertEqual(self.totals()["Bottle"], ("6", "30", "5"))
        for doc_id, sku, qty in [("Bad", "Bottle", 1), ("TooMuch", "Home", 5), ("S-1", "Home", 2)]:
            logistics.upsert_doc(self.conn, {"number": doc_id, "kind": "dispatch", "party": "Клиент",
                                            "status": "Создан", "items": [{"skuId": sku, "qty": qty,
                                            "price": 90, "unit": "шт."}]}, doc_id)
        for doc_id in ("Bad", "TooMuch"):
            with self.assertRaises(ValueError), crm.write_transaction(self.conn) as tx:
                inventory.dispatch_event(tx, "logistics", doc_id, actor="test")
        self.assertEqual(self.totals()["Home"], ("4", "240", "60"))
        with crm.write_transaction(self.conn) as tx:
            event = inventory.dispatch_event(tx, "logistics", "S-1", actor="test")
            self.assertEqual(inventory.dispatch_event(tx, "logistics", "S-1", actor="test")["id"], event["id"])
        self.assertEqual(self.totals()["Home"], ("2", "120", "60"))
        self.assertEqual(event["lines"][0]["valueChange"], "-120")
        with self.assertRaisesRegex(ValueError, "более поздние|Недостаточно"):
            self.reverse("EARLY", batch["stockEventId"])
        self.reverse("RS", event["id"])
        self.reverse("RB", batch["stockEventId"])
        self.assertEqual(self.totals()["PASTE"], ("20", "2200", "110"))
        self.assertEqual(self.totals()["Home"], ("0", "0", "0"))

    def test_linked_shipment_consumes_all_own_reservations_before_free_stock(self):
        self.assertTrue(typed.migrate(self.conn, {}, apply=True)["ready"])
        self.assertTrue(migration.migrate(self.conn, {}, apply=True)["ready"])
        rows = [{"sku": "Home", "warehouse": catalog.FINISHED_WAREHOUSE, "unit": "шт.",
                 "lot": lot, "qty": 5, "unitCost": 42} for lot in ("A", "B")]
        inventory.post_event(self.conn, {"id": "opening-home", "type": "opening",
                                         "reference": "Тест", "lines": rows}, actor="test", role="warehouse")
        crm.upsert(self.conn, "orders", {"id": "ORDER", "items": [{"sku": "Home", "packs": 4}]})
        crm.upsert(self.conn, "shipments", {"id": "CRM-SHIP", "date": "2026-11-29", "farmId": "CLIENT",
                                           "orderId": "ORDER", "items": [{"sku": "Home", "packs": 4}]})
        logistics.upsert_doc(self.conn, {"number": "LINK", "kind": "dispatch", "shipmentId": "CRM-SHIP",
                                         "items": [{"skuId": "Home", "qty": 4, "unit": "шт."}]}, "LINK")
        inventory.post_event(self.conn, {"id": "reserve-home", "type": "reserve", "orderId": "ORDER",
                                         "lines": [{**row, "qty": 2} for row in rows]}, actor="test", role="warehouse")
        with crm.write_transaction(self.conn) as tx:
            event = inventory.dispatch_event(tx, "logistics", "LINK", actor="test")
            self.assertEqual(inventory.dispatch_event(tx, "shipments", "CRM-SHIP", actor="test")["id"], event["id"])
        self.assertEqual([line["reservedChange"] for line in event["lines"]], ["-2", "-2"])
        self.assertEqual(self.totals()["Home"], ("6", "252", "42"))
        self.assertEqual(crm.get_record(self.conn, "shipments", "CRM-SHIP")["stockEventId"], event["id"])
        self.reverse("undo-ship", event["id"])
        self.assertNotIn("stockEventId", crm.get_record(self.conn, "shipments", "CRM-SHIP"))
        self.assertEqual(self.totals()["Home"], ("10", "420", "42"))

    def test_confirmation_reserves_once_and_plans_only_the_shortage(self):
        crm.upsert(self.conn, "farms", {"id": "BUYER", "name": "Покупатель"})
        inventory.post_event(self.conn, {
            "id": "opening", "type": "opening", "reference": "Тест",
            "lines": [{"sku": "Home", "warehouse": catalog.FINISHED_WAREHOUSE,
                       "unit": "шт.", "lot": "L", "qty": 10}],
        }, actor="test", role="warehouse")
        for suffix in ("1", "2"):
            crm.upsert(self.conn, "quotes", {"id": "Q" + suffix, "status": "Отправлено" if suffix == "1" else "Отправка пропущена",
                       "items": [{"sku": "Home", "packs": 8, "pack": 1}], "total": "850.50",
                       "paymentDue": "2027-01-18"})
            crm.upsert(self.conn, "journeys", {"id": "J" + suffix, "farmId": "BUYER", "quoteId": "Q" + suffix})
        with crm.write_transaction(self.conn) as tx:
            first = sales.confirm_order(tx, "journeys", "J1", actor="sales")
        with crm.write_transaction(self.conn) as tx:
            second = sales.confirm_order(tx, "journeys", "J2", actor="sales")
        with crm.write_transaction(self.conn) as tx:
            retry = sales.confirm_order(tx, "journeys", "J2", actor="sales")
        self.assertEqual((first["reservedNow"], second["reservedNow"]), ("8", "2"))
        self.assertEqual(second["orderId"], retry["orderId"])
        self.assertEqual(len(crm.list_records(self.conn, "invoices")), 2)
        self.assertEqual(crm.get_record(self.conn, "invoices", second["invoiceId"])["due"], "2027-01-18")
        plans = crm.list_records(self.conn, "production")
        self.assertEqual([(plan["orderId"], plan["qty"]) for plan in plans], [(second["orderId"], 6)])
        self.assertEqual(inventory.get_state(self.conn)["balances"][0]["reserved"], "10")

    def test_full_payment_unlocks_dispatch_and_payment_correction_reopens_task(self):
        crm.upsert(self.conn, "farms", {"id": "BUYER", "name": "Покупатель"})
        inventory.post_event(self.conn, {"id": "opening", "type": "opening", "reference": "Тест",
            "lines": [{"sku": "Home", "warehouse": catalog.FINISHED_WAREHOUSE,
                       "unit": "шт.", "lot": "L", "qty": 2}]}, actor="test", role="warehouse")
        crm.upsert(self.conn, "orders", {"id": "ORDER", "farmId": "BUYER", "status": "Новый",
                   "items": [{"sku": "Home", "packs": 2}], "amount": "100.50"})
        with crm.write_transaction(self.conn) as tx:
            sale = sales.confirm_order(tx, "orders", "ORDER", actor="test")
        crm.upsert(self.conn, "shipments", {"id": "SHIP", "farmId": "BUYER", "date": "2026-12-19",
                                           "orderId": "ORDER", "items": [{"sku": "Home", "packs": 2}]})
        payment = {"invoiceId": sale["invoiceId"]}
        crm.upsert(self.conn, "payments", {**payment, "id": "PART", "amount": "50.25"})
        with self.assertRaisesRegex(ValueError, "после полной оплаты"):
            with crm.write_transaction(self.conn) as tx:
                inventory.dispatch_event(tx, "shipments", "SHIP", actor="test")
        crm.upsert(self.conn, "payments", {**payment, "id": "FINAL", "amount": "50.25"})
        self.assertEqual(crm.list_records(self.conn, "tasks")[0]["status"], "Выполнена")
        crm.delete(self.conn, "payments", "FINAL")
        self.assertEqual(crm.list_records(self.conn, "tasks")[0]["status"], "Открыта")
        crm.upsert(self.conn, "payments", {**payment, "id": "FINAL-2", "amount": "50.25"})
        with crm.write_transaction(self.conn) as tx:
            inventory.dispatch_event(tx, "shipments", "SHIP", actor="test")
        self.assertEqual(inventory.get_state(self.conn)["balances"][0]["onHand"], "0")

    def test_manual_order_uses_the_same_confirmation_and_accepts_legacy_single_item(self):
        crm.upsert(self.conn, "farms", {"id": "BUYER", "name": "Покупатель"})
        crm.upsert(self.conn, "orders", {"id": "MANUAL", "farmId": "BUYER",
                   "status": "Новый", "sku": "Home", "qty": 2, "amount": "150.50"})
        with crm.write_transaction(self.conn) as tx:
            result = sales.confirm_order(tx, "orders", "MANUAL", actor="sales")
        self.assertEqual(result["remaining"]["Home"]["qty"], "2")
        self.assertEqual(crm.get_record(self.conn, "orders", "MANUAL")["status"], "Подтверждён")
        self.assertEqual(crm.get_record(self.conn, "invoices", result["invoiceId"])["orderId"], "MANUAL")
        self.assertEqual(crm.list_records(self.conn, "production")[0]["qty"], 2)

    def test_linked_production_reserves_the_new_lot_and_reversal_frees_it(self):
        self.assertTrue(typed.migrate(self.conn, {}, apply=True)["ready"])
        self.assertTrue(migration.migrate(self.conn, {}, apply=True)["ready"])
        self.receipt("PASTE", [self.paste("A", 10)])
        self.receipt("BOTTLE", [{"skuId": "Bottle", "lot": "B", "price": 5, "qty": 10, "unit": "шт."}])
        crm.upsert(self.conn, "orders", {"id": "ORDER", "items": [{"sku": "Home", "packs": 3}]})
        draft = {"id": "LINKED", "orderId": "ORDER", "sku": "Home", "lot": "NEW",
                 "actualQty": 4, "status": "Завершено", "qcStatus": "Пройден"}
        batch = crm.upsert(self.conn, "production", draft)
        self.assertEqual(crm.upsert(self.conn, "production", draft)["productionReserveId"], batch["productionReserveId"])
        [lot] = inventory.get_state(self.conn, warehouse_type="FINISHED")["balances"]
        self.assertEqual((lot["onHand"], lot["reserved"], lot["available"]), ("4", "3", "1"))
        self.reverse("UNDO-LINKED", batch["stockEventId"])
        [lot] = inventory.get_state(self.conn, warehouse_type="FINISHED")["balances"]
        self.assertEqual((lot["onHand"], lot["reserved"]), ("0", "0"))
        self.assertEqual(self.totals()["PASTE"][0], "10")

    def test_cancellation_releases_stock_once_and_closes_related_documents(self):
        crm.upsert(self.conn, "farms", {"id": "BUYER", "name": "Покупатель"})
        inventory.post_event(self.conn, {"id": "opening", "type": "opening", "reference": "Тест",
            "lines": [{"sku": "Home", "warehouse": catalog.FINISHED_WAREHOUSE,
                       "unit": "шт.", "lot": "L", "qty": 2}]}, actor="test", role="warehouse")
        crm.upsert(self.conn, "orders", {"id": "ORDER", "farmId": "BUYER", "status": "Новый",
                   "items": [{"sku": "Home", "packs": 3}], "amount": 100})
        with crm.write_transaction(self.conn) as tx:
            result = sales.confirm_order(tx, "orders", "ORDER", actor="test")
        with self.assertRaisesRegex(ValueError, "резервом"):
            crm.delete(self.conn, "orders", "ORDER")
        with crm.write_transaction(self.conn) as tx:
            first = sales.cancel_order(tx, "ORDER", actor="test")
            retry = sales.cancel_order(tx, "ORDER", actor="test")
        self.assertEqual((first["released"], retry["released"]), ("2", "0"))
        [lot] = inventory.get_state(self.conn, warehouse_type="FINISHED")["balances"]
        self.assertEqual((lot["onHand"], lot["available"]), ("2", "2"))
        self.assertEqual(crm.get_record(self.conn, "invoices", result["invoiceId"])["status"], "Отменён")
        self.assertEqual(crm.list_records(self.conn, "production")[0]["status"], "Отменена")
        self.assertEqual(crm.list_records(self.conn, "tasks")[0]["status"], "Отменена")

    def test_sale_reserves_available_units_then_dispatches_once(self):
        self.assertTrue(typed.migrate(self.conn, {}, apply=True)["ready"])
        self.assertTrue(migration.migrate(self.conn, {}, apply=True)["ready"])
        lot = {"sku": "Home", "warehouse": catalog.FINISHED_WAREHOUSE, "unit": "шт.",
               "lot": "A", "qty": 3, "unitCost": 42}
        inventory.post_event(self.conn, {"id": "initial", "type": "opening", "reference": "Тест",
                                         "lines": [lot]}, actor="test", role="warehouse")
        items = [{"sku": "Home", "packs": 4}]
        crm.upsert(self.conn, "orders", {"id": "ORDER", "items": items})
        shipment = {"id": "SHIP", "date": "2026-11-29", "farmId": "BUYER",
                    "journeyId": "SALE", "orderId": "ORDER", "items": items}
        crm.upsert(self.conn, "shipments", shipment)
        with self.assertRaisesRegex(ValueError, "Сначала проведите"):
            crm.upsert(self.conn, "shipments", {**shipment, "received": True})
        with crm.write_transaction(self.conn) as tx:
            first = inventory.reserve_order(tx, "ORDER", actor="test")
            duplicate = inventory.reserve_order(tx, "ORDER", actor="test")
        self.assertEqual(first["reservedNow"], "3")
        self.assertEqual(first["remaining"]["Home"]["qty"], "1")
        self.assertEqual(duplicate["reservedNow"], "0")
        with self.assertRaisesRegex(inventory.InventoryConflict, "не хватает"):
            with crm.write_transaction(self.conn) as tx:
                inventory.dispatch_event(tx, "shipments", "SHIP", actor="test")
        self.assertEqual(self.totals()["Home"], ("3", "126", "42"))
        inventory.post_event(self.conn, {"id": "additional", "type": "opening", "reference": "Тест",
                                         "lines": [{**lot, "lot": "B", "qty": 2}]}, actor="test", role="warehouse")
        with crm.write_transaction(self.conn) as tx:
            self.assertEqual(inventory.reserve_order(tx, "ORDER", actor="test")["remaining"], {})
            event = inventory.dispatch_event(tx, "shipments", "SHIP", actor="test")
            self.assertEqual(inventory.dispatch_event(tx, "shipments", "SHIP", actor="test")["id"], event["id"])
        crm.upsert(self.conn, "shipments", {**shipment, "received": True})
        self.assertEqual(self.totals()["Home"], ("1", "42", "42"))

    def test_opening_values_require_confirmed_prices_and_are_idempotent(self):
        self.receipt("P-1", [self.paste("A", 100, 5)])
        self.assertTrue(typed.migrate(self.conn, {}, apply=True)["ready"])
        with self.assertRaisesRegex(ValueError, "начальной себестоимости"):
            self.receipt("P-2", [self.paste("B", 100)])
        report = migration.migrate(self.conn, {})
        self.assertFalse(report["ready"])
        self.assertEqual(report["issues"][0]["key"], "RAW:PASTE")
        self.assertTrue(migration.migrate(self.conn, {"RAW:PASTE": "9.5"}, apply=True)["applied"])
        self.assertTrue(migration.migrate(self.conn, {}, apply=True)["alreadyApplied"])
        self.assertEqual(self.totals()["PASTE"], ("5", "47.5", "9.5"))
