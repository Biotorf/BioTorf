import json
import sqlite3
import unittest

import crm


class CardNumbersTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript(crm.SCHEMA_CRM)

    def test_existing_links_survive_and_new_numbers_are_monotonic(self):
        old_id = "client-4829c998-34db-4c62-a6c0"
        self.conn.execute(
            "INSERT INTO crm_records VALUES (?,?,?,?)",
            (old_id, "farms", json.dumps({"name": "Клиент"}), "2026-01-01"),
        )
        self.conn.commit()
        crm.upsert(self.conn, "orders", {"farmId": old_id}, "ORDER")
        crm.backfill_card_numbers(self.conn)
        crm.backfill_card_numbers(self.conn)

        self.assertEqual(crm.get_record(self.conn, "farms", old_id)["cardNumber"], 1)
        self.assertEqual(crm.get_record(self.conn, "orders", "ORDER")["farmId"], old_id)
        self.assertEqual(crm.upsert(self.conn, "skus", {"name": "Товар"}, "SKU")["cardNumber"], 1)
        second = crm.upsert(self.conn, "farms", {"name": "Второй", "cardNumber": 1}, "F2")
        self.assertEqual(second["cardNumber"], 2)
        self.assertEqual(crm.upsert(self.conn, "farms", {"name": "Другое имя"}, "F2")["cardNumber"], 2)
        crm.delete(self.conn, "farms", "F2")
        self.assertEqual(crm.upsert(self.conn, "farms", {"name": "Третий"}, "F3")["cardNumber"], 3)

    def test_new_records_receive_short_actual_ids_and_keep_existing_references(self):
        crm.upsert(self.conn, "farms", {"name": "Старый клиент"}, "uuid-client")
        crm.upsert(self.conn, "farms", {"name": "Занятый номер"}, "1")
        crm.upsert(self.conn, "orders", {"farmId": "uuid-client"}, "ORDER")
        self.assertEqual(crm.upsert(self.conn, "farms", {"name": "Новый"})["id"], "2")
        crm.delete(self.conn, "farms", "2")
        imported = crm.import_collection(self.conn, "farms", [
            {"name": "Новый из файла"}, {"id": "3", "name": "Явный ID"},
        ])
        self.assertEqual([row["id"] for row in imported["records"]], ["4", "3"])
        self.assertEqual(crm.upsert(self.conn, "skus", {"name": "Новый товар"})["id"], "1")
        self.assertEqual(crm.get_record(self.conn, "orders", "ORDER")["farmId"], "uuid-client")
