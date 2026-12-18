import sqlite3
import unittest
from unittest.mock import patch

import chat_inbox
import crm
import db
import users


class EmailInboxTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.executescript(crm.SCHEMA_CRM + db.SCHEMA + users.SCHEMA_USERS)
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
