"""Transactional confirmation of sales orders and their stock requirements."""
from decimal import Decimal
from uuid import uuid4

import crm
import inventory


def confirm_order(tx, source, source_id, *, actor):
    journey = None
    quote = None
    if source == "journeys":
        journey = crm.get_record(tx, "journeys", source_id)
        quote = journey and crm.get_record(tx, "quotes", journey.get("quoteId"))
        if not quote or quote.get("status") not in {"Отправлено", "Принят", "Отправка пропущена"}:
            raise ValueError("Сначала отправьте коммерческое предложение.")
        existing = crm.get_record(tx, "orders", journey.get("orderId")) or next(
            (row for row in crm.list_records(tx, "orders") if row.get("quoteId") == quote["id"]), None)
        if existing:
            return {"orderId": existing["id"]}
        order_id = "O-" + str(uuid4())
        order = {
            "id": order_id, "farmId": journey.get("farmId"), "journeyId": source_id,
            "dealId": journey.get("dealId"), "quoteId": quote["id"], "items": quote.get("items"),
            "amount": quote.get("total"), "date": crm._now()[:10],
        }
    else:
        order_id = source_id
        order = crm.get_record(tx, "orders", order_id)
        if not order:
            raise ValueError("Заказ не найден.")
        if order.get("stockConfirmedAt"):
            return {"orderId": order_id}
        if order.get("status") not in {"Черновик", "Подтверждён", "Подтвержден", "Новый"}:
            raise ValueError("Подтверждение доступно для новых заказов и черновиков.")
        if not order.get("items") and order.get("sku"):
            order["items"] = [{"sku": order["sku"], "qty": order.get("qty"), "unit": order.get("unit")}]

    if not order.get("farmId") or not crm.get_record(tx, "farms", order["farmId"]):
        raise ValueError("Выберите клиента из справочника.")
    inventory.validate_dispatch_items(tx, order)
    amount = inventory._number(order.get("amount"), "л")
    if amount <= 0:
        raise ValueError("Сумма заказа должна быть больше нуля.")
    suffix = order_id[-8:]
    order = {**order, "number": order.get("number") or "З-" + suffix,
             "date": order.get("date") or crm._now()[:10],
             "status": "Подтверждён", "stockConfirmedAt": crm._now()}
    crm._write(tx, "orders", crm._record_data(order, order_id), order_id)
    reservation = inventory.reserve_order(tx, order_id, actor=actor)

    existing_plans = {row.get("sku") for row in crm.list_records(tx, "production")
                      if row.get("orderId") == order_id}
    for sku, shortage in reservation["remaining"].items():
        if sku in existing_plans:
            continue
        product = crm.get_record(tx, "skus", sku)
        count = int(shortage["qty"])
        pack = next((item["pack"] for item in order["items"]
                     if (item.get("sku") or item.get("skuId")) == sku and item.get("pack")), product.get("pack"))
        pack = inventory._number(pack or 0, "л")
        plan_id = "PLAN-" + str(uuid4())
        crm._write(tx, "production", {
            "id": plan_id, "date": order["date"], "sku": sku, "product": shortage["name"],
            "qty": count, "unit": "шт.", "plannedVolumeL": float(count * pack),
            "status": "План", "orderId": order_id,
            "notes": "Дефицит готовой продукции после резервирования заказа.",
        }, plan_id)

    invoice = next((row for row in crm.list_records(tx, "invoices") if row.get("orderId") == order_id), None)
    if not invoice:
        invoice_id = "INV-" + str(uuid4())
        invoice = {
            "id": invoice_id, "number": "СЧ-" + suffix, "farmId": order["farmId"], "orderId": order_id,
            "dealId": order.get("dealId"), "journeyId": order.get("journeyId"), "date": order["date"],
            "amount": order["amount"], "due": (quote or {}).get("paymentDue") or order.get("paymentDue"),
            "paid": False, "status": "Выставлен",
        }
        crm._write_crm_record(tx, "invoices", invoice, invoice_id, None, actor=actor)
    if journey and quote:
        crm._write(tx, "quotes", crm._record_data({**quote, "status": "Принят"}, quote["id"]), quote["id"])
        deal = crm.get_record(tx, "deals", journey.get("dealId"))
        if deal:
            crm._write(tx, "deals", crm._record_data({**deal, "stage": "Счёт выставлен"}, deal["id"]), deal["id"])
        history = [{"ts": crm._now(), "text": f"Подтверждён заказ {order['number']}, счёт {invoice['number']}."},
                   *(journey.get("history") or [])]
        journey.update(orderId=order_id, invoiceId=invoice["id"], stage="Счёт выставлен", history=history[:60])
        crm._write(tx, "journeys", crm._record_data(journey, source_id), source_id)
    return {"orderId": order_id, "invoiceId": invoice["id"], **reservation}


def cancel_order(tx, order_id, *, actor):
    """Cancel an unfulfilled, unpaid order and release its stock in one write."""
    order = crm.get_record(tx, "orders", order_id)
    if not order:
        raise ValueError("Заказ не найден.")
    positions = [row for row in crm.list_records(tx, inventory.ORDER_STOCK) if row.get("orderId") == order_id]
    shipments = [row for row in crm.list_records(tx, "shipments") if row.get("orderId") == order_id]
    if any(Decimal(row.get("shipped", "0")) > 0 for row in positions) or any(
        row.get("stockEventId") or row.get("received") for row in shipments
    ):
        raise ValueError("По заказу есть отгрузка. Сначала оформите возврат или сторно.")
    invoices = [row for row in crm.list_records(tx, "invoices") if row.get("orderId") == order_id]
    invoice_ids = {row["id"] for row in invoices}
    if any(row.get("paid") or row.get("status") == "Оплачен" for row in invoices) or any(
        row.get("invoiceId") in invoice_ids for row in crm.list_records(tx, "payments")
    ):
        raise ValueError("По заказу есть оплата. Сначала урегулируйте возврат с финансами.")
    released = inventory.release_order_stock(tx, order_id, actor=actor)
    if order.get("cancelledAt"):
        return {"orderId": order_id, "released": released}

    for invoice in invoices:
        crm._write_crm_record(tx, "invoices", crm._record_data({**invoice, "status": "Отменён"}, invoice["id"]),
                              invoice["id"], invoice, actor=actor)
    for collection, rows in (("shipments", shipments), ("production", crm.list_records(tx, "production"))):
        for row in rows:
            if row.get("orderId") == order_id and row.get("status") in {"План", "В работе", "Запланирована", "Черновик"}:
                crm._write(tx, collection, crm._record_data({**row, "status": "Отменена"}, row["id"]), row["id"])
    for collection, key in (("journeys", "journeyId"), ("deals", "dealId")):
        row = crm.get_record(tx, collection, order.get(key))
        if row:
            row["stage"] = "Отменён"
            if collection == "journeys":
                row["history"] = [{"ts": crm._now(), "text": "Заказ отменён, складской резерв снят."},
                                  *(row.get("history") or [])][:60]
            crm._write(tx, collection, crm._record_data(row, row["id"]), row["id"])
    crm._write(tx, "orders", crm._record_data({**order, "status": "Отменён", "cancelledAt": crm._now()}, order_id), order_id)
    return {"orderId": order_id, "released": released}
