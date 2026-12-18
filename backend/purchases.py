"""Supplier orders and progress derived from posted warehouse receipts."""
from decimal import Decimal

import crm
import inventory
import logistics
import stock_catalog as catalog
import stock_costing


def normalize_order(tx, order, previous):
    supplier = crm.get_record(tx, "farms", order.get("farmId"))
    if not supplier or supplier.get("type") != "Поставщик":
        raise ValueError("Выберите поставщика из справочника.")
    number = str(order.get("number") or "").strip()
    if not number or order.get("status") not in {"Черновик", "Заказан"}:
        raise ValueError("Укажите номер и статус закупки.")
    rows = order.get("items")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Добавьте позиции сырья.")
    items = []
    used = set()
    for row in rows:
        sku = row.get("skuId") if isinstance(row, dict) else None
        product = catalog.catalog_item(tx, sku) if isinstance(sku, str) else None
        unit = catalog.item_unit(product)
        if catalog.item_type(product) != catalog.RAW or product.get("archived") or not unit:
            raise ValueError("Выберите позицию из каталога сырья.")
        if sku in used:
            raise ValueError("Объедините одинаковые позиции в одну строку заказа.")
        used.add(sku)
        qty = inventory._number(row.get("qty"), catalog.LEDGER_UNITS[unit])
        if qty <= 0:
            raise ValueError("Количество должно быть больше нуля.")
        items.append({"skuId": sku, "name": product.get("name") or sku, "unit": unit,
                      "qty": inventory._decimal(qty), "price": inventory._decimal(stock_costing.price(row.get("price")))})
    if previous and linked_receipts(tx, {order["id"]}):
        old_rows = [{key: row.get(key) for key in ("skuId", "unit", "qty", "price")} for row in previous["items"]]
        new_rows = [{key: row[key] for key in ("skuId", "unit", "qty", "price")} for row in items]
        if old_rows != new_rows or any(previous.get(key) != order.get(key) for key in ("farmId", "status")):
            raise ValueError("К закупке уже привязано поступление. Поставщика, статус и позиции менять нельзя.")
    return {**order, "number": number, "items": items}


def linked_receipts(tx, purchase_ids):
    return [doc for doc in logistics.list_docs(tx, "supply") if doc.get("purchaseOrderId") in purchase_ids]


def received_quantities(tx, purchase_id, *, excluding=None):
    received = {}
    for doc in linked_receipts(tx, {purchase_id}):
        if doc["id"] == excluding:
            continue
        for event in inventory.supply_receipts(tx, doc["id"]).values():
            if event.get("reversedBy"):
                continue
            for line in event["lines"]:
                sku = line["sku"]
                received[sku] = received.get(sku, Decimal(0)) + Decimal(line["stockChange"])
    return received


def validate_receipt(tx, purchase, document):
    allowed = {row["skuId"]: Decimal(row["qty"]) for row in purchase["items"]}
    for row in document["items"]:
        if row["skuId"] not in allowed:
            raise ValueError("В поступлении можно выбрать только позиции связанной закупки.")
    if document["status"] != "Принят":
        return
    received = received_quantities(tx, purchase["id"], excluding=document["id"])
    for row in document["items"]:
        sku = row["skuId"]
        received[sku] = received.get(sku, Decimal(0)) + Decimal(str(row["qty"]))
        if received[sku] > allowed[sku]:
            raise ValueError(f"Количество «{row['name']}» превышает остаток к приёмке по закупке.")


def material_requirements(tx):
    """Combine the recipe quantities for open production plans with raw stock and inbound orders."""
    import manufacturing

    demand = {}
    skipped = []
    for plan in crm.list_records(tx, "production"):
        if plan.get("status") not in {"План", "В работе"}:
            continue
        try:
            report = manufacturing.preview(tx, {"sku": plan.get("sku"), "actualQty": plan.get("qty")})
        except ValueError as exc:
            skipped.append({"id": plan["id"], "name": plan.get("product") or plan.get("sku") or "Партия",
                            "reason": str(exc)})
            continue
        for line in report["components"]:
            row = demand.setdefault(line["sku"], {"skuId": line["sku"], "name": line["name"], "unit": line["unit"],
                                                  "required": Decimal(0), "available": Decimal(0), "incoming": Decimal(0)})
            row["required"] += Decimal(line["required"])
            row["available"] = Decimal(line["available"])

    for purchase in crm.list_records(tx, "purchaseOrders"):
        if purchase.get("status") != "Заказан":
            continue
        received = received_quantities(tx, purchase["id"])
        for line in purchase["items"]:
            sku = line["skuId"]
            if sku in demand:
                demand[sku]["incoming"] += max(Decimal(0), Decimal(line["qty"]) - received.get(sku, Decimal(0)))

    rows = []
    for row in sorted(demand.values(), key=lambda row: (row["name"].casefold(), row["skuId"])):
        row["shortage"] = max(Decimal(0), row["required"] - row["available"] - row["incoming"])
        rows.append({key: inventory._decimal(value) if isinstance(value, Decimal) else value
                     for key, value in row.items()})
    return {"items": rows, "skipped": skipped}
