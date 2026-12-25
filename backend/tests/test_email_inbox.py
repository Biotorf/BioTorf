from types import SimpleNamespace
import sqlite3
import unittest
from unittest.mock import patch

import chat_inbox
import crm
from crm_access import SalesScope
import db
import inventory
import logistics
import main
import sales
import stock_catalog as catalog
import users


class EmailInboxTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.executescript(crm.SCHEMA_CRM + db.SCHEMA + users.SCHEMA_USERS + logistics.SCHEMA_LOGISTICS)
        crm.upsert(self.conn, "farms", {"id": "BUYER", "name": "Покупатель"})
        crm.upsert(self.conn, "contacts", {"id": "CONTACT", "farmId": "BUYER", "email": "Sales@Example.com"})
        self.conn.execute(
            "INSERT INTO comms (id, kind, dir, handle, text, ts, peer_key) VALUES (?,?,?,?,?,?,?)",
            ("MAIL", "email", "in", "sales@example.com", "Тема: Заказ канистр\nНужно 20 штук.",
             "2026-12-19T10:00:00Z", "tg:sales@example.com"),
        )
        self.conn.commit()

    def test_company_and_contact_addresses_produce_unique_candidates(self):
        self.assertEqual(crm.email_client_ids(self.conn, "Менеджер <SALES@example.com>"), {"BUYER"})
        crm.upsert(self.conn, "farms", {"id": "OTHER", "name": "Другая компания", "email": "sales@example.com"})
        self.assertEqual(crm.email_client_ids(self.conn, "sales@example.com"), {"BUYER", "OTHER"})
        self.assertEqual(crm.email_client_ids(self.conn, "missing@example.com"), set())

    def test_create_lead_preserves_subject_source_address_and_conversation(self):
        with patch.object(db, "connect", return_value=self.conn):
            first = chat_inbox.create_lead("tg:sales@example.com", None, "sales", "sales")
            retry = chat_inbox.create_lead("tg:sales@example.com", None, "sales", "sales")
        lead = first["lead"]
        self.assertEqual(lead["id"], retry["lead"]["id"])
        self.assertEqual(lead["farmId"], "BUYER")
        self.assertEqual(lead["name"], "Заказ канистр")
        self.assertEqual(lead["email"], "sales@example.com")
        self.assertEqual(lead["source"], "Email")
        self.assertIn("Нужно 20 штук.", lead["notes"])
        self.assertEqual(lead["commsPeerKey"], "tg:sales@example.com")


    def test_sales_scope_hides_other_managers_client_and_linked_payment(self):
        crm.upsert(self.conn, "farms", {"id": "BUYER", "owner": "Первая"}, merge=True)
        crm.upsert(self.conn, "farms", {"id": "OTHER", "name": "Другой", "owner": "Вторая"})
        crm.upsert(self.conn, "orders", {"id": "O", "farmId": "OTHER"})
        crm.upsert(self.conn, "invoices", {"id": "I", "orderId": "O", "amount": 100})
        crm.upsert(self.conn, "payments", {"id": "P", "invoiceId": "I", "amount": 20})
        state = crm.get_state(self.conn)
        scoped = SalesScope(state, "first", "Первая").filter(state)
        self.assertEqual([row["id"] for row in scoped["farms"]], ["BUYER"])
        for coll in ("orders", "invoices", "payments", "tasks"):
            self.assertEqual(scoped[coll], [])


    def test_incoming_request_to_production_payment_and_delivery(self):
        with patch.object(db, "connect", return_value=self.conn):
            lead = chat_inbox.create_lead("tg:sales@example.com", None, "sales", "sales")["lead"]
        crm.upsert(self.conn, "skus", {"id": "PRODUCT", "type": "FINISHED", "unit": "pcs",
                   "name": "BioTorf Home", "pack": 1, "recipeVersion": "1",
                   "components": [{"sku": "PASTE", "qty": "0.5"}]})
        crm.upsert(self.conn, "quotes", {"id": "QUOTE", "status": "Отправлено", "total": 100,
                   "items": [{"sku": "PRODUCT", "packs": 2, "pack": 1}]})
        crm.upsert(self.conn, "journeys", {"id": "SALE", "farmId": lead["farmId"],
                   "leadId": lead["id"], "quoteId": "QUOTE"})
        with crm.write_transaction(self.conn) as tx:
            sale = sales.confirm_order(tx, "journeys", "SALE", actor="sales")
        self.assertEqual(sale["remaining"]["PRODUCT"]["qty"], "2")
        receipt = main.LogisticsIn(kind="supply", number="RAW", status="Принят", date="2026-12-19", party="Поставщик",
                                   items=[{"skuId": "PASTE", "qty": 2, "unit": "kg", "lot": "PASTE-A",
                                           "price": 5, "qcStatus": "Пройден"}])
        with crm.write_transaction(self.conn) as tx:
            main.save_logistics_document(tx, receipt, "RAW", "warehouse")
        [plan] = crm.list_records(self.conn, "production")
        crm.upsert(self.conn, "production", {**plan, "lot": "FG", "qcStatus": "Пройден",
                   "actualQty": 2, "status": "Завершено"}, actor="production")
        lot = inventory.get_state(self.conn, warehouse_type=catalog.FINISHED)["balances"][0]
        self.assertEqual(lot["reserved"], "2")
        crm.upsert(self.conn, "payments", {"id": "PAY", "invoiceId": sale["invoiceId"], "amount": 100})
        shipment = {"id": "SHIP", "farmId": lead["farmId"], "journeyId": "SALE",
                    "orderId": sale["orderId"], "date": "2026-12-19",
                    "items": [{"sku": "PRODUCT", "packs": 2}]}
        crm.upsert(self.conn, "shipments", shipment)
        with crm.write_transaction(self.conn) as tx:
            inventory.dispatch_event(tx, "shipments", "SHIP", actor="warehouse")
        delivered = crm.upsert(self.conn, "shipments", {**shipment, "received": True, "status": "Получено клиентом"})
        self.assertTrue(delivered["received"])
        self.assertEqual(inventory.get_state(self.conn, warehouse_type=catalog.FINISHED)["balances"][0]["onHand"], "0")


    def test_only_director_sees_every_crm_task(self):
        crm.upsert(self.conn, "tasks", {"id": "T1", "owner": "Первый"})
        crm.upsert(self.conn, "tasks", {"id": "T2", "owner": "Второй"})
        request = SimpleNamespace(state=SimpleNamespace(user="first", role="operations"))
        with patch.object(users, "get", return_value={"name": "Первый"}):
            state = main._scoped_crm_state(request, crm.get_state(self.conn))
        self.assertEqual([task["id"] for task in state["tasks"]], ["T1"])
        request.state.role = "director"
        state = main._scoped_crm_state(request, crm.get_state(self.conn))
        self.assertEqual({task["id"] for task in state["tasks"]}, {"T1", "T2"})

    def test_journey_deletion_preserves_client_and_rejects_an_active_order(self):
        crm.upsert(self.conn, "journeys", {"id": "DRAFT", "farmId": "BUYER"})
        self.assertTrue(crm.delete(self.conn, "journeys", "DRAFT"))
        self.assertIsNotNone(crm.get_record(self.conn, "farms", "BUYER"))
        crm.upsert(self.conn, "journeys", {"id": "SALE", "farmId": "BUYER"})
        crm.upsert(self.conn, "orders", {"id": "ORDER", "journeyId": "SALE", "status": "Подтверждён"})
        with self.assertRaisesRegex(ValueError, "действующий заказ"):
            crm.delete(self.conn, "journeys", "SALE")
        with crm.write_transaction(self.conn) as tx:
            sales.cancel_order(tx, "ORDER", actor="test")
        self.assertTrue(crm.delete(self.conn, "journeys", "SALE"))
        self.assertEqual(crm.get_record(self.conn, "orders", "ORDER")["status"], "Отменён")


    def test_collection_writes_follow_operational_roles(self):
        self.assertTrue(main.auth.can_write_crm_collection("director", "payments"))
        self.assertTrue(main.auth.can_write_crm_collection("finance", "payments"))
        self.assertFalse(main.auth.can_write_crm_collection("operations", "payments"))
        self.assertTrue(main.auth.can_write_crm_collection("sales", "quotes"))
        self.assertFalse(main.auth.can_write_crm_collection("sales", "payments"))
        self.assertFalse(main.auth.can_write_crm_collection("sales", "skus"))
        self.assertTrue(main.auth.can_write_crm_collection("dispatcher", "leads"))
        self.assertFalse(main.auth.can_write_crm_collection("dispatcher", "orders"))
        self.assertTrue(main.auth.can_write_crm_collection("logistics", "purchaseOrders"))
