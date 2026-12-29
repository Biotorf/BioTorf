"""Transactional stock ledger, separate from editable CRM records."""

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import crm
import logistics
import stock_catalog

RAW_SKUS = frozenset({"POWDER", "PASTE"})
EVENTS = "inventoryEvents"
BALANCES = "inventoryBalances"
SOURCE_POSTINGS = "inventorySourcePostings"
ORDER_STOCK = "inventoryOrderStock"
CANCELLED = {"Отменён", "Отменен", "Отменена", "Отменено"}
TYPES = frozenset({
    "opening", "receipt_paste", "receipt_powder", "receipt_goods", "production", "production_recipe", "reserve", "release",
    "dispatch", "return", "adjustment", "reversal",
})
RECEIPT_TYPES = {"receipt_paste": "paste", "receipt_powder": "powder", "receipt_goods": ""}
SOURCE_TYPES = {
    "receipt_goods": {"logistics"},
    "receipt_paste": {"logistics"},
    "receipt_powder": {"logistics"},
    "production": {"production"},
    "production_recipe": {"production"},
    "reserve": {"orders"},
    "release": {"orders"},
    "dispatch": {"shipments", "logistics"},
    "return": {"shipments", "logistics"},
}


class InventoryConflict(ValueError):
    """Another posting already consumed, reserved or claimed this stock."""


def may_post(role: str, event_type: str) -> bool:
    if event_type == "production_recipe":
        return False
    return role in {"director", "programmer", "operations", "warehouse"} or (role == "production" and event_type == "production")


def _text(value, label: str, *, required: bool = True, limit: int = 200) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f"Поле «{label}» должно быть строкой до {limit} символов")
    return value.strip()


def _number(value, unit: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("Количество должно быть числом")
    try:
        number = Decimal(str(value).strip().replace(",", "."))
        quantum = Decimal("0.0001") if unit in {"кг", "л"} else Decimal("1")
        if not number.is_finite() or abs(number) > Decimal("99999999999.9999") or number.quantize(quantum) != number:
            raise ValueError("Укажите до четырёх знаков после запятой для кг и л, целое число для шт.")
        return number.quantize(quantum)
    except (InvalidOperation, ArithmeticError) as exc:
        raise ValueError("Некорректное количество") from exc


def _decimal(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _key(row: dict) -> tuple[str, str, str, str]:
    return row["sku"], row["lot"], row["warehouse"], row["unit"]


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _clean(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in {"_updatedAt", "requestHash"}}


def get_state(conn, event: dict | None = None, *, warehouse_type=None, catalog_item_id=None) -> dict:
    import stock_migration

    rows = conn.execute(
        "SELECT id,data,updated,coll FROM crm_records WHERE coll IN (?,?) ORDER BY updated DESC,id",
        (BALANCES, EVENTS),
    ).fetchall()
    mapping = stock_migration.lot_types(conn)
    data = {"balances": [], "events": [], "totals": []}
    computed_totals = {}
    catalog_dimensions = {product["id"]: (stock_catalog.item_type(product), stock_catalog.item_unit(product))
                          for product in crm.list_records(conn, "skus")}
    catalog_dimensions.update({sku: (stock_catalog.RAW, "kg") for sku in RAW_SKUS})
    for row in rows:
        if row[3] == BALANCES:
            balance = _clean(crm._row_to_rec(row))
            warehouse = stock_migration.lot_type(conn, balance, mapped=mapping)
            stock_unit = stock_catalog.UNIT_ALIASES.get(balance["unit"])
            if (warehouse, stock_unit) != catalog_dimensions.get(balance["sku"]):
                warehouse = None
            balance["warehouseType"] = warehouse
            balance["catalogItemId"] = balance["sku"]
            if (warehouse_type and warehouse_type != warehouse) or (catalog_item_id and catalog_item_id != balance["sku"]):
                continue
            data["balances"].append(balance)
            if warehouse:
                key = (balance["sku"], warehouse)
                total = computed_totals.setdefault(key, {
                    "catalogItemId": balance["sku"], "warehouseType": warehouse,
                    "stockUnit": stock_unit,
                    "onHand": Decimal(0), "reserved": Decimal(0), "available": Decimal(0),
                })
                for field in ("onHand", "reserved", "available"):
                    total[field] += Decimal(balance[field])
        elif len(data["events"]) < 150:
            data["events"].append(_clean(crm._row_to_rec(row)))
    data["balances"].sort(key=lambda row: (row["warehouse"], row["sku"], row["lot"]))
    totals = stock_migration.balance_totals(conn)
    if totals is None:
        totals = [{**total, **{key: _decimal(total[key]) for key in ("onHand", "reserved", "available")}}
                  for total in computed_totals.values()]
    data["totals"] = [total for total in totals if
                      (not warehouse_type or total["warehouseType"] == warehouse_type) and
                      (not catalog_item_id or total["catalogItemId"] == catalog_item_id)]
    import stock_costing
    stock_costing.decorate_totals(conn, data["totals"])
    data["valuationEnabled"] = stock_costing.enabled(conn)
    data["valuationCanInitialize"] = stock_migration._marker(conn) is not None
    if event:
        data["event"] = _clean(event)
    return data


def movement_page(conn, offset, limit):
    rows = conn.execute(
        "SELECT id,data,updated FROM crm_records WHERE coll=? ORDER BY updated DESC,id LIMIT ? OFFSET ?",
        (EVENTS, limit + 1, offset),
    ).fetchall()
    return {"items": [_clean(crm._row_to_rec(row)) for row in rows[:limit]],
            "nextOffset": offset + limit if len(rows) > limit else None}


def _normalize(raw: dict) -> dict:
    event_id = _text(raw.get("id"), "ID операции", limit=128)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", event_id):
        raise ValueError("ID операции содержит недопустимые символы")
    kind = _text(raw.get("type"), "Операция")
    if kind not in TYPES:
        raise ValueError("Неизвестная складская операция")
    reference = _text(raw.get("reference"), "Основание", required=False, limit=500)
    order = _text(raw.get("orderId"), "Заказ", required=False)
    reverse_of = _text(raw.get("reverseOf"), "Исходная операция", required=False, limit=128)
    source = raw.get("source")
    if source is not None:
        if not isinstance(source, dict):
            raise ValueError("Укажите документ-основание")
        collection = _text(source.get("collection"), "Тип документа")
        if collection not in SOURCE_TYPES.get(kind, ()):
            raise ValueError("Этот документ нельзя использовать для выбранной операции")
        source = {"collection": collection, "id": _text(source.get("id"), "Документ")}
    if kind in {"reserve", "release"}:
        if source:
            if order and order != source["id"]:
                raise ValueError("Заказ и документ-основание должны совпадать")
            order = source["id"]
        if not order:
            raise ValueError("Для резерва или его снятия укажите заказ")
    if kind not in {"reserve", "release"} and not source and not reference:
        raise ValueError("Выберите документ-основание или укажите основание вручную")
    if kind not in {"reserve", "release", "dispatch", "return"} and order:
        raise ValueError("В этой операции заказ определяется документом-основанием")
    event = {
        "id": event_id, "type": kind, "reference": reference,
        "source": source, "orderId": order or None, "reverseOf": reverse_of or None,
    }
    raw_lines = raw.get("lines", [])
    if not isinstance(raw_lines, list) or len(raw_lines) > 200:
        raise ValueError("В операции может быть не больше 200 строк")
    if kind == "reversal":
        if not reverse_of or raw_lines:
            raise ValueError("Для отмены укажите исходную операцию без новых строк")
        return {**event, "lines": []}
    if reverse_of or not raw_lines:
        raise ValueError("Добавьте хотя бы одну складскую строку")
    parsed, prices = {}, {}
    for line in raw_lines:
        if not isinstance(line, dict):
            raise ValueError("Проверьте формат складской строки")
        sku = _text(line.get("sku"), "SKU")
        lot = _text(line.get("lot"), "Партия")
        wh = _text(line.get("warehouse"), "Склад")
        unit = _text(line.get("unit"), "Единица")
        expected_unit = "кг" if sku in RAW_SKUS else "шт."
        if unit not in ({expected_unit} if sku in RAW_SKUS else {"шт.", "кг", "л"}):
            raise ValueError(f"Для SKU «{sku}» единица учёта — {expected_unit}")
        qty = _number(line.get("qty"), unit)
        if not qty or (kind not in {"adjustment", "production_recipe"} and qty < 0):
            raise ValueError("Укажите положительное количество по каждой строке")
        key = (sku, lot, wh, unit)
        if kind in {"opening", "adjustment", "return"} and line.get("unitCost") is not None:
            from stock_costing import price
            cost = _decimal(price(line["unitCost"]))
            if key in prices and prices[key] != cost:
                raise ValueError("Одна партия не может иметь две цены в одной корректировке.")
            prices[key] = cost
        parsed[key] = parsed.get(key, Decimal(0)) + qty
    lines = [
        {"sku": sku, "lot": lot, "warehouse": wh, "unit": unit, "qty": _decimal(_number(qty, unit))}
        for (sku, lot, wh, unit), qty in sorted(parsed.items()) if qty
    ]
    for row in lines:
        if _key(row) in prices:
            row["unitCost"] = prices[_key(row)]
    if not lines:
        raise ValueError("Операция не меняет остаток ни по одной партии")
    if raw.get("clearBalance") is True:
        if kind != "adjustment" or len(lines) != 1 or Decimal(lines[0]["qty"]) >= 0:
            raise ValueError("Для удаления укажите одну партию с отрицательным количеством")
        event["clearBalance"] = True
    return {**event, "lines": lines}


def _posting_source(tx, event: dict) -> tuple[dict | None, str | None]:
    source = event["source"]
    if not source:
        return None, None
    coll, rid = source["collection"], source["id"]
    record = logistics.get_doc(tx, rid) if coll == "logistics" else crm.get_record(tx, coll, rid)
    if not record:
        raise ValueError("Документ-основание не найден")
    kind = event["type"]
    if coll == "logistics" and record["kind"] != ("supply" if kind in RECEIPT_TYPES else "dispatch"):
        raise ValueError("Тип документа логистики не подходит для этой операции")
    if coll == "logistics" and kind in {"dispatch", "return"} and record.get("shipmentId"):
        raise ValueError("Проведите складскую операцию по связанной отгрузке CRM.")
    source_order = record.get("orderId") or (rid if coll == "orders" else None)
    if source_order and kind in {"reserve", "release", "dispatch", "return"}:
        if event["orderId"] and event["orderId"] != source_order:
            raise ValueError("Заказ должен совпадать с заказом в документе")
        event["orderId"] = source_order
    unique_source = kind in RECEIPT_TYPES or kind in {"production", "production_recipe", "dispatch"}
    source_kind = "production" if kind == "production_recipe" else kind
    return record, _hash([source_kind, coll, rid]) if unique_source else None


def _document_quantities(doc: dict | None) -> dict:
    """Use registered SKU and package counts where the document provides them."""
    if not doc:
        return {}
    items = doc.get("items") or [doc]
    limits = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not (sku := item.get("sku") or item.get("skuId")) or not isinstance(sku, str):
            continue
        packs = item.get("packs")
        if packs is None and (not item.get("unit") or stock_catalog.UNIT_ALIASES.get(item["unit"]) == "pcs"):
            packs = item.get("qty")
        previous = limits.get(sku, Decimal(0))
        try:
            limits[sku] = None if previous is None else previous + _number(packs, "шт.")
        except ValueError:
            limits[sku] = None
    return limits


def _quantities_by_sku(lines):
    quantities = {}
    for row in lines:
        sku = row["sku"]
        quantities[sku] = quantities.get(sku, Decimal(0)) + Decimal(row["qty"])
    return quantities


def reserve_order(tx, order_id, *, actor, produced_lot=None):
    """Allocate available finished lots up to the outstanding order quantity."""
    import stock_migration

    order = crm.get_record(tx, "orders", order_id)
    if not order or order.get("status") in CANCELLED | {"Черновик"}:
        raise ValueError("Для резерва нужен подтверждённый заказ.")
    required = validate_dispatch_items(tx, order)
    mapped = stock_migration.lot_types(tx)
    balances = sorted((row for row in crm.list_records(tx, BALANCES)
                       if (produced_lot is None or _key(row) == _key(produced_lot)) and row["unit"] == "шт." and
                       stock_migration.lot_type(tx, row, mapped=mapped) == stock_catalog.FINISHED),
                      key=lambda row: (row["lot"], row["id"]))
    remaining = {}
    lines = []
    for sku, qty in sorted(required.items()):
        current = crm.get_record(tx, ORDER_STOCK, _hash([order_id, sku])) or {}
        qty = max(Decimal(0), qty - Decimal(current.get("reserved", "0")) - Decimal(current.get("shipped", "0")))
        for row in balances:
            if row["sku"] != sku:
                continue
            take = min(qty, Decimal(row["available"]))
            if produced_lot is not None:
                take = min(take, Decimal(produced_lot["qty"]))
            if take > 0:
                lines.append({**row, "qty": _decimal(take)})
                qty -= take
            if not qty:
                break
        if qty:
            product = stock_catalog.catalog_item(tx, sku)
            remaining[sku] = {"name": product.get("name") or sku, "qty": _decimal(qty)}
    event_id = None
    if lines:
        event = _normalize({"id": str(uuid4()), "type": "reserve", "lines": lines,
                            "source": {"collection": "orders", "id": order_id}})
        event_id = _post_event(tx, event, actor=actor)["id"]
    return {"eventId": event_id, "remaining": remaining, "reservedNow": _decimal(sum(Decimal(line["qty"]) for line in lines))}


def release_order_stock(tx, order_id, *, actor, reservation_event=None):
    if reservation_event:
        candidates = [
            (crm.get_record(tx, BALANCES, _hash(_key(row))), Decimal(row["reservedChange"]))
            for row in reservation_event["lines"]
        ]
    else:
        candidates = [(row, Decimal(row["reservations"].get(order_id, "0")))
                      for row in crm.list_records(tx, BALANCES)]
    lines = []
    for row, limit in candidates:
        held = Decimal((row or {}).get("reservations", {}).get(order_id, "0"))
        qty = min(held, limit)
        if qty > 0:
            lines.append({**row, "qty": _decimal(qty)})
    if lines:
        event = _normalize({"id": str(uuid4()), "type": "release", "lines": lines,
                            "source": {"collection": "orders", "id": order_id}})
        _post_event(tx, event, actor=actor)
    return _decimal(sum(Decimal(line["qty"]) for line in lines))


def dispatch_event(tx, collection, doc_id, *, actor):
    """Post exactly one complete shipment, allocating physical finished lots."""
    import stock_migration

    if collection not in {"logistics", "shipments"}:
        raise ValueError("Выберите документ отгрузки.")
    doc = logistics.get_doc(tx, doc_id) if collection == "logistics" else crm.get_record(tx, collection, doc_id)
    if not doc or (collection == "logistics" and doc["kind"] != "dispatch"):
        raise ValueError("Документ отгрузки не найден.")
    if collection == "logistics" and doc.get("shipmentId"):
        return dispatch_event(tx, "shipments", doc["shipmentId"], actor=actor)
    previous = active_dispatch(tx, collection, doc_id)
    if previous:
        return previous
    if doc.get("status") in CANCELLED | {"Черновик"}:
        raise ValueError("Подготовьте документ отгрузки перед проведением.")
    if not doc.get("date") or not (doc.get("farmId") or doc.get("party")):
        raise ValueError("Укажите дату и клиента в документе отгрузки.")
    required = validate_dispatch_items(tx, doc)
    order = doc.get("orderId")
    mapped = stock_migration.lot_types(tx)
    balances = [row for row in crm.list_records(tx, BALANCES)
                if row["unit"] == "шт." and stock_migration.lot_type(tx, row, mapped=mapped) == stock_catalog.FINISHED]
    balances.sort(key=lambda row: (row["lot"], row["id"]))
    lines = []
    for sku, qty in sorted(required.items()):
        candidates = [row for row in balances if row["sku"] == sku]
        for field in ("reserved", "available"):
            for row in candidates:
                if not qty:
                    break
                available = row["reservations"].get(order, "0") if field == "reserved" else row["available"]
                take = min(qty, Decimal(available))
                if take:
                    lines.append({**row, "qty": _decimal(take)})
                    qty -= take
        if qty:
            product = stock_catalog.catalog_item(tx, sku)
            raise InventoryConflict(f"На складе ГП не хватает «{product.get('name', sku)}»: {_decimal(qty)} шт.")
    event = _normalize({"id": str(uuid4()), "type": "dispatch", "lines": lines,
                        "source": {"collection": collection, "id": doc_id}})
    return _post_event(tx, event, actor=actor)


def validate_dispatch_items(tx, doc):
    rows = doc.get("items") or []
    if not rows:
        raise ValueError("Добавьте позиции отгрузки из каталога готовой продукции.")
    required = {}
    for row in rows:
        sku = (row.get("sku") or row.get("skuId")) if isinstance(row, dict) else None
        product = stock_catalog.catalog_item(tx, sku) if isinstance(sku, str) else None
        if stock_catalog.item_type(product) != stock_catalog.FINISHED or product.get("archived"):
            raise ValueError("Для отгрузки выберите готовый товар из каталога.")
        if row.get("unit") and stock_catalog.UNIT_ALIASES.get(row["unit"]) != "pcs":
            raise ValueError("Количество готовой продукции в отгрузке указывается в штуках.")
        qty = _number(row.get("packs", row.get("qty")), "шт.")
        if qty <= 0:
            raise ValueError("Укажите положительное целое количество готовой продукции.")
        required[sku] = required.get(sku, Decimal(0)) + qty
    return required


def active_dispatch(tx, collection, doc_id):
    key = _hash(["dispatch", collection, doc_id])
    index = crm.get_record(tx, SOURCE_POSTINGS, key)
    event = index and crm.get_record(tx, EVENTS, index["eventId"])
    return event if event and not event.get("reversedBy") else None


def _check_document_lines(lines: list[dict], limits: dict) -> None:
    if not limits:
        return
    quantities = {}
    for row in lines:
        sku = row["sku"]
        if sku not in limits:
            raise ValueError(f"SKU «{sku}» отсутствует в документе")
        quantities[sku] = quantities.get(sku, Decimal(0)) + Decimal(row["qty"])
    for sku, qty in quantities.items():
        if limits[sku] is not None and qty > limits[sku]:
            raise ValueError(f"Количество SKU «{sku}» превышает указанное в документе")


def prepare_raw_receipt(tx, document):
    """Enforce the new receiving flow before storing or posting the document."""
    from datetime import date

    if document.get("warehouse") and stock_catalog.warehouse_type(document["warehouse"]) != stock_catalog.RAW:
        raise ValueError("Поступления принимаются только на склад сырья.")
    document["warehouse"] = stock_catalog.RAW_WAREHOUSE
    document["receiptModel"] = stock_catalog.RAW
    if document.get("status") == "Принят":
        try:
            document["date"] = date.fromisoformat(document.get("date") or "").isoformat()
        except ValueError as exc:
            raise ValueError("Укажите дату поступления.") from exc
        if not str(document.get("party") or "").strip():
            raise ValueError("Укажите поставщика сырья.")
    for row in document.get("items", []):
        if not any(row.get(key) for key in ("skuId", "name", "material")):
            continue
        sku = str(row.get("skuId") or "").strip()
        item = stock_catalog.catalog_item(tx, sku)
        stock_unit = stock_catalog.item_unit(item)
        if stock_catalog.item_type(item) != stock_catalog.RAW or item.get("archived") or not stock_unit:
            raise ValueError("В поступлении выбирайте позиции из каталога сырья.")
        if document.get("status") == "Принят":
            from stock_costing import price
            price(row.get("price"))
        unit = stock_catalog.UNIT_ALIASES.get(str(row.get("unit") or "").strip())
        if unit != stock_unit:
            raise ValueError(f"Для «{item.get('name') or sku}» выберите единицу «{stock_catalog.LEDGER_UNITS[stock_unit]}».")
        row["skuId"] = sku
        row["name"] = item.get("name") or sku
        row["unit"] = stock_catalog.LEDGER_UNITS[stock_unit]
        row["material"] = "paste" if sku == "PASTE" else ""


def receipt_lines(tx, doc: dict, kind: str, *, fallback_warehouse: str = "", preserve_history: bool = False) -> list[dict]:
    material = RECEIPT_TYPES[kind]
    warehouse = str(doc.get("warehouse") or "").strip() or fallback_warehouse
    lines = []
    for item in doc["items"]:
        if (item.get("material") or "") != material:
            continue
        if not warehouse:
            raise ValueError("Укажите склад назначения поставки.")
        lot = str(item.get("lot") or "").strip()
        if not lot:
            raise ValueError("Укажите номер партии каждой позиции поставки.")
        if material:
            if item.get("qcStatus") != "Пройден" or item.get("unit") not in {"кг", "т"}:
                raise ValueError("Проверьте контроль качества и единицу приёмки сырья.")
            sku = material.upper()
            if material == "paste" and item.get("skuId") == "PASTE":
                from manufacturing import RAW_WAREHOUSE
                if warehouse != RAW_WAREHOUSE or item["unit"] != "кг":
                    raise ValueError("Пасту из каталога принимайте в килограммах на «Склад сырья».")
            unit = "кг"
            qty = Decimal(str(item["qty"])) * (1000 if item["unit"] == "т" else 1)
        else:
            sku = item.get("skuId")
            product = crm.get_record(tx, "skus", sku) if sku and sku not in RAW_SKUS else None
            if not product:
                raise ValueError("Выберите товар из каталога для каждой позиции поставки.")
            stock_type = stock_catalog.item_type(product)
            stock_unit = (stock_catalog.UNIT_ALIASES.get(item.get("unit")) if preserve_history else
                          stock_catalog.item_unit(product)) or "pcs"
            if doc.get("receiptModel") == stock_catalog.RAW:
                if stock_type != stock_catalog.RAW or warehouse != stock_catalog.RAW_WAREHOUSE:
                    raise ValueError("Поступления принимаются только из каталога сырья на склад сырья.")
            elif stock_type and not preserve_history:
                destination = stock_catalog.WAREHOUSES[stock_type]
                if warehouse != destination:
                    raise ValueError(f"Для «{product.get('name') or sku}» выберите «{destination}».")
            if stock_catalog.UNIT_ALIASES.get(str(item.get("unit") or "")) != stock_unit:
                raise ValueError(f"Единица позиции должна совпадать с каталогом: {stock_catalog.LEDGER_UNITS[stock_unit]}.")
            unit = stock_catalog.LEDGER_UNITS[stock_unit]
            qty = item["qty"]
        lines.append({"sku": sku, "lot": lot, "warehouse": warehouse,
                      "unit": unit, "qty": _decimal(_number(qty, unit))})
    return lines


def supply_receipts(tx, doc_id: str) -> dict:
    result = {}
    for kind in RECEIPT_TYPES:
        index = crm.get_record(tx, SOURCE_POSTINGS, _hash([kind, "logistics", doc_id]))
        if index:
            event = crm.get_record(tx, EVENTS, index["eventId"])
            if event:
                result[kind] = event
    return result


def receipt_quantities(lines):
    result = {}
    for row in lines:
        key = _key(row)
        result[key] = result.get(key, Decimal(0)) + Decimal(row["qty"])
    return result


def _validate_event(tx, event: dict, source: dict | None) -> None:
    import stock_costing
    import stock_migration

    kind, lines, order_id = event["type"], event["lines"], event["orderId"]
    if kind == "production_recipe":
        return  # Only the manufacturing workflow can submit the derived lines.
    if kind in {"opening", "adjustment"}:
        for row in lines:
            product = stock_catalog.catalog_item(tx, row["sku"])
            stock_unit = stock_catalog.item_unit(product)
            item_type = stock_catalog.item_type(product)
            if item_type and stock_unit and row["unit"] != stock_catalog.LEDGER_UNITS[stock_unit]:
                raise ValueError("Единица складского учёта должна совпадать с типом товара.")
            if item_type and (row["sku"] not in RAW_SKUS or stock_catalog.warehouse_type(row["warehouse"])):
                existing = crm.get_record(tx, BALANCES, _hash(_key(row)))
                if not existing and stock_catalog.warehouse_type(row["warehouse"]) != item_type:
                    raise ValueError(f"Для этой позиции выберите «{stock_catalog.WAREHOUSES[item_type]}».")
    raw = [row for row in lines if row["sku"] in RAW_SKUS]
    finished = [row for row in lines if row["sku"] not in RAW_SKUS]
    if order_id and kind in {"reserve", "dispatch"}:
        order = crm.get_record(tx, "orders", order_id)
        if not order or order.get("status") in CANCELLED:
            raise ValueError("Для операции нужен действующий заказ")
        _check_document_lines(finished, _document_quantities(order))
    if kind == "dispatch" and order_id:
        import crm_automation
        invoices = [row for row in crm.list_records(tx, "invoices") if row.get("orderId") == order_id]
        if invoices and not all(crm_automation.invoice_paid(tx, invoice) for invoice in invoices):
            raise ValueError("Отгрузка доступна после полной оплаты счетов заказа.")
    if kind == "dispatch" and source:
        if source.get("status") in CANCELLED:
            raise ValueError("Нельзя провести отменённую отгрузку")
        _check_document_lines(finished, _document_quantities(source))
    if kind in {"reserve", "release", "dispatch", "return"} and stock_costing.enabled(tx):
        if kind == "dispatch" and not source:
            raise ValueError("Выберите документ отгрузки.")
        mapped = stock_migration.lot_types(tx)
        for row in lines:
            item = stock_catalog.catalog_item(tx, row["sku"])
            dimension = stock_migration.lot_type(tx, {**row, "id": _hash(_key(row))}, mapped=mapped)
            if stock_catalog.item_type(item) != stock_catalog.FINISHED or dimension != stock_catalog.FINISHED:
                raise ValueError("Операция доступна только для готовой продукции со склада ГП.")
        if kind == "dispatch":
            required = validate_dispatch_items(tx, source)
            if _quantities_by_sku(lines) != required:
                raise ValueError("Складская отгрузка должна совпадать с позициями и количеством документа.")
    if kind == "production" and stock_costing.enabled(tx):
        raise ValueError("Проведите выпуск из производственного документа с рецептурой.")
    if kind in {"reserve", "release", "dispatch", "return"} and (raw or any(
        stock_catalog.item_type(stock_catalog.catalog_item(tx, row["sku"])) == stock_catalog.RAW
        or row["unit"] != "шт." for row in finished
    )):
        raise ValueError("Резерв, отгрузка и возврат относятся к готовой продукции")
    if kind in RECEIPT_TYPES and stock_costing.enabled(tx) and (
        not source or source.get("receiptModel") != stock_catalog.RAW
    ):
        raise ValueError("Проведите поступление сырья из карточки поставки с ценой каждой позиции.")
    if kind == "receipt_goods":
        if not source:
            raise ValueError("Для прихода товара выберите документ поставки.")
        if any(stock_catalog.item_type(stock_catalog.catalog_item(tx, row["sku"])) != stock_catalog.RAW
               for row in lines):
            raise ValueError("Поступление разрешено только для позиций каталога сырья.")
    if kind in {"receipt_paste", "receipt_powder"}:
        material = "paste" if kind == "receipt_paste" else "powder"
        if finished or any(row["sku"] != material.upper() for row in raw):
            raise ValueError("Тип сырья в строках должен совпадать с видом приёмки")
    if kind in RECEIPT_TYPES and source:
        if source.get("status") != "Принят":
            raise ValueError("Приёмка возможна после подтверждения документа поставки")
        expected = receipt_lines(tx, source, kind, fallback_warehouse=lines[0]["warehouse"])
        if receipt_quantities(lines) != receipt_quantities(expected):
            raise ValueError("Партии, склад и количество должны совпадать с позициями поставки")
    if kind == "production":
        if not raw or len({row["sku"] for row in raw}) != 1:
            raise ValueError("Для производства укажите расход одного вида сырья")
        rejected = source and source.get("qcStatus") == "Отклонён"
        if (rejected and finished) or (not rejected and not finished):
            raise ValueError("Брак проводится только как расход сырья, успешная партия — с фактическим выпуском")
        if source:
            if stock_catalog.item_type(stock_catalog.catalog_item(tx, str(source.get("sku") or ""))) == stock_catalog.FINISHED:
                raise ValueError("Для готового товара со складской рецептурой сохраните завершённую партию в производстве.")
            if source.get("status") != "Завершено" or source.get("qcStatus") not in {"Пройден", "Отклонён"}:
                raise ValueError("Для проведения завершите производственную партию и подтвердите результат контроля")
            raw_sku = raw[0]["sku"]
            supply = logistics.get_doc(tx, source["supplyId"]) if source.get("supplyId") else None
            if supply and not any(item.get("material") == raw_sku.lower()
                                  and item.get("lot") == source.get("inputLot")
                                  and item.get("qcStatus") == "Пройден"
                                  for item in supply.get("items", [])):
                raise ValueError("В поставке нет принятой партии выбранного вида сырья")
            usage_field = "pasteUsedKg" if raw_sku == "PASTE" else "powderUsedKg"
            if any(row["lot"] != source.get("inputLot") for row in raw) or (
                sum(Decimal(row["qty"]) for row in raw) != _number(source.get(usage_field), "кг")
            ):
                raise ValueError("Входящая партия и расход сырья должны совпадать с производственным документом")
            if not rejected and (
                any(row["lot"] != source.get("lot") or row["sku"] != source.get("sku") for row in finished)
                or sum(Decimal(row["qty"]) for row in finished) != _number(source.get("actualQty"), "шт.")
            ):
                raise ValueError("SKU, партия и выпуск должны совпадать с производственным документом")


def _effect(event: dict, row: dict, balance: dict | None) -> dict:
    kind, order = event["type"], event["orderId"]
    qty = Decimal(row["qty"])
    stock, reserve = qty, Decimal(0)
    if kind in {"reserve", "release"}:
        stock, reserve = Decimal(0), qty if kind == "reserve" else -qty
    elif kind == "production" and row["sku"] in RAW_SKUS:
        stock = -qty
    elif kind == "dispatch":
        stock = -qty
        held = Decimal((balance or {}).get("reservations", {}).get(order, "0"))
        reserve = -min(held, qty)
    shipped = qty if order and kind == "dispatch" else -qty if order and kind == "return" else Decimal(0)
    return {
        **row, "stockChange": _decimal(stock), "reservedChange": _decimal(reserve),
        "shippedChange": _decimal(shipped), "orderId": order,
    }


def _apply_effect(tx, row: dict, balance: dict | None) -> None:
    sku, lot, wh, unit = _key(row)
    qty = Decimal((balance or {}).get("onHand", "0")) + Decimal(row["stockChange"])
    reservations = dict((balance or {}).get("reservations", {}))
    if row["reservedChange"] != "0":
        order = row["orderId"]
        held = Decimal(reservations.get(order, "0")) + Decimal(row["reservedChange"])
        if held < 0:
            raise InventoryConflict(f"Заказ «{order}» не имеет нужного резерва для партии «{lot}»")
        if held:
            reservations[order] = _decimal(held)
        else:
            reservations.pop(order, None)
    reserved = sum((Decimal(value) for value in reservations.values()), Decimal(0))
    available = qty - reserved
    if available < 0 or reserved < 0:
        raise InventoryConflict(f"Недостаточно свободного остатка SKU «{sku}», партия «{lot}», склад «{wh}»")
    _number(qty, unit)
    if not balance and sku not in RAW_SKUS and not crm.get_record(tx, "skus", sku):
        raise ValueError(f"SKU «{sku}» отсутствует в справочнике товаров")
    rid = _hash(_key(row))
    saved = crm._write(tx, BALANCES, {
        "id": rid, "sku": sku, "lot": lot, "warehouse": wh, "unit": unit,
        "onHand": _decimal(qty), "reserved": _decimal(reserved),
        "available": _decimal(available), "reservations": reservations,
    }, rid)
    import stock_migration
    stock_migration.sync_lot(tx, saved)


def _apply_order_effect(tx, row: dict, *, enforce_limit: bool) -> None:
    order_id, sku = row["orderId"], row["sku"]
    reserved_delta = Decimal(row["reservedChange"])
    shipped_delta = Decimal(row["shippedChange"])
    if not order_id or not (reserved_delta or shipped_delta):
        return
    rid = _hash([order_id, sku])
    current = crm.get_record(tx, ORDER_STOCK, rid) or {}
    reserved = Decimal(current.get("reserved", "0")) + reserved_delta
    shipped = Decimal(current.get("shipped", "0")) + shipped_delta
    if reserved < 0 or shipped < 0:
        raise InventoryConflict(f"Операция превышает проведённое количество SKU «{sku}» по заказу")
    if enforce_limit:
        order = crm.get_record(tx, "orders", order_id)
        limit = _document_quantities(order).get(sku)
        if limit is not None and reserved + shipped > limit:
            raise InventoryConflict(f"Резерв и отгрузка SKU «{sku}» превышают количество в заказе")
    crm._write(tx, ORDER_STOCK, {
        "id": rid, "orderId": order_id, "sku": sku,
        "reserved": _decimal(reserved), "shipped": _decimal(shipped),
    }, rid)


def post_event(conn, payload: dict, *, actor: str, role: str) -> dict:
    event = _normalize(payload)
    if not may_post(role, event["type"]):
        raise PermissionError("Нет прав проводить эту складскую операцию")
    with crm.write_transaction(conn) as tx:
        return get_state(tx, _post_event(tx, event, actor=actor))


def post_supply_receipt(tx, doc, kind, lines, *, actor):
    event = _normalize({
        "id": str(uuid4()), "type": kind, "lines": lines,
        "source": {"collection": "logistics", "id": doc["id"]},
        "reference": "Автоматическая приёмка " + doc["number"][:450],
    })
    return _post_event(tx, event, actor=actor)


def _post_event(tx, event, *, actor):
    import stock_migration
    import stock_costing

    if stock_migration._marker(tx) and not stock_costing.enabled(tx):
        raise ValueError("Завершите перенос начальной себестоимости перед проведением операций.")
    req_hash = _hash(event)
    posted = crm.get_record(tx, EVENTS, event["id"])
    if posted:
        if posted.get("requestHash") != req_hash:
            raise InventoryConflict("ID уже используется для другой складской операции")
        return posted

    original = None
    source_key = None
    if event["type"] == "reversal":
        original = crm.get_record(tx, EVENTS, event["reverseOf"])
        if not original or original["type"] == "reversal":
            raise ValueError("Исходная складская операция не найдена или уже является отменой")
        if original.get("reversedBy"):
            raise InventoryConflict("Эта операция уже отменена")
        if original["type"] == "production_recipe":
            batch = crm.get_record(tx, "production", original["source"]["id"]) or {}
            reserve_id = batch.get("productionReserveId")
            reservation = reserve_id and crm.get_record(tx, EVENTS, reserve_id)
            if reservation and not reservation.get("reversedBy"):
                release_order_stock(tx, reservation["orderId"], actor=actor, reservation_event=reservation)
        for effect in original["lines"]:
            if effect.get("orderId") and Decimal(effect["reservedChange"]) < 0:
                order = crm.get_record(tx, "orders", effect["orderId"])
                if not order or order.get("status") in CANCELLED:
                    raise InventoryConflict("Сторно восстановит резерв отменённого заказа.")
        prepared = [
            {**effect,
             "stockChange": _decimal(-Decimal(effect["stockChange"])),
             "reservedChange": _decimal(-Decimal(effect["reservedChange"])),
             "shippedChange": _decimal(-Decimal(effect.get("shippedChange", "0")))}
            for effect in original["lines"]
        ]
    else:
        record, source_key = _posting_source(tx, event)
        indexed = source_key and crm.get_record(tx, SOURCE_POSTINGS, source_key)
        if indexed:
            previous = crm.get_record(tx, EVENTS, indexed["eventId"])
            if previous and not previous.get("reversedBy"):
                raise InventoryConflict("Этот документ уже проведён на складе")
        _validate_event(tx, event, record)
        if record:
            event["sourceSnapshot"] = {
                key: record[key] for key in ("number", "date", "status", "lot") if record.get(key)
            }
        prepared = event["lines"]

    effects = []
    for row in prepared:
        balance = crm.get_record(tx, BALANCES, _hash(_key(row)))
        if event.get("clearBalance"):
            if Decimal((balance or {}).get("onHand", "0")) != -Decimal(row["qty"]):
                raise InventoryConflict("Остаток изменился. Обновите склад и выберите партию снова.")
            if Decimal(balance.get("reserved", "0")):
                raise InventoryConflict("Сначала снимите резерв по этой партии.")
        if event["type"] == "opening" and balance:
            raise InventoryConflict("Начальный остаток для этой партии уже задан. Используйте корректировку.")
        effect = row if original else _effect(event, row, balance)
        _apply_effect(tx, effect, balance)
        _apply_order_effect(tx, effect, enforce_limit=event["type"] in {"reserve", "dispatch"})
        effects.append(effect)

    stock_costing.apply(tx, event, effects, source=None if original else record, original=original)
    event.update({"lines": effects, "createdAt": crm._now(), "createdBy": actor, "requestHash": req_hash})
    event = crm._write(tx, EVENTS, event, event["id"])
    if event["type"] == "dispatch" and event.get("source") and event["source"]["collection"] == "shipments":
        shipment_id = event["source"]["id"]
        crm._write(tx, "shipments", crm._record_data({**record, "stockEventId": event["id"]}, shipment_id), shipment_id)
    if original:
        original["reversedBy"] = event["id"]
        crm._write(tx, EVENTS, {k: v for k, v in original.items() if k != "_updatedAt"}, original["id"])
        if original["type"] == "dispatch" and (original.get("source") or {}).get("collection") == "shipments":
            shipment_id = original["source"]["id"]
            shipment = crm.get_record(tx, "shipments", shipment_id)
            if shipment and shipment.get("stockEventId") == original["id"]:
                shipment.pop("stockEventId")
                crm._write(tx, "shipments", crm._record_data(shipment, shipment_id), shipment_id)
        if original["type"] == "production_recipe":
            batch_id = original["source"]["id"]
            batch = crm.get_record(tx, "production", batch_id)
            if batch and batch.get("stockEventId") == original["id"]:
                crm._write(tx, "production", crm._record_data({**batch, "stockReversed": True}, batch_id), batch_id)
    if source_key:
        crm._write(tx, SOURCE_POSTINGS, {"id": source_key, "eventId": event["id"]}, source_key)
    return event
