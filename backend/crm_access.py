"""Client ownership scope for the sales-manager CRM role."""

LINKS = (
    ("leadId", "leads"), ("dealId", "deals"), ("journeyId", "journeys"),
    ("quoteId", "quotes"), ("orderId", "orders"), ("invoiceId", "invoices"),
    ("shipmentId", "shipments"), ("purchaseOrderId", "purchaseOrders"),
)
SCOPED = {"farms", "leads", "deals", "journeys", "quotes", "orders", "invoices", "shipments",
          "payments", "contacts", "clientNotes", "clientDocs", "production", "purchaseOrders", "tasks",
          "pilots", "applications"}


class SalesScope:
    def __init__(self, state, login, name):
        self.rows = {coll: {row["id"]: row for row in state.get(coll, [])} for coll in SCOPED}
        self.owners = {value for value in (login, name, "Менеджер А") if value}

    def permits(self, coll, row, seen=frozenset()):
        if coll not in SCOPED or not row:
            return True
        identity = (coll, str(row.get("id") or ""))
        if identity in seen:
            return True
        if coll == "farms":
            return row.get("owner") in self.owners
        farm_id = row.get("farmId")
        if farm_id:
            farm = self.rows["farms"].get(str(farm_id))
            if not farm or not self.permits("farms", farm):
                return False
        for key, target in LINKS:
            linked = self.rows[target].get(str(row.get(key) or ""))
            if linked and not self.permits(target, linked, seen | {identity}):
                return False
        if coll == "tasks" and row.get("refId"):
            target = {"farm": "farms", "lead": "leads", "deal": "deals", "journey": "journeys",
                      "invoice": "invoices", "order": "orders"}.get(row.get("refKind"))
            if target and not self.permits(target, self.rows[target].get(str(row["refId"])), seen | {identity}):
                return False
        return True

    def filter(self, state):
        return {key: [row for row in value if self.permits(key, row)] if key in SCOPED else value
                for key, value in state.items()}
