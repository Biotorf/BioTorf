"""Catalog recipes and atomic posting of completed manufacturing batches."""

from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import crm
import inventory
import stock_catalog

RAW_WAREHOUSE = stock_catalog.RAW_WAREHOUSE
FINISHED_WAREHOUSE = stock_catalog.FINISHED_WAREHOUSE
RECIPE_VERSIONS = "stockRecipeVersions"
POSTING_FIELDS = (
    "sku", "status", "qcStatus", "lot", "actualQty", "pasteUsedKg", "inputLot",
    "recipeVersion", "manualComponents", "orderId",
)
POSTING_METADATA = {"stockEventId", "stockReversed", "consumptionSnapshot", "materialsCost", "unitCost", "productionReserveId"}


def sku(conn, key):
    return stock_catalog.catalog_item(conn, key) or {}


def _positive(value, unit, label):
    try:
        amount = inventory._number(value, unit)
    except ValueError as exc:
        raise ValueError(f"Поле «{label}»: {exc}") from exc
    if amount <= 0:
        raise ValueError(f"Укажите положительное значение: {label}.")
    return amount


def _unit_label(item):
    unit = stock_catalog.LEDGER_UNITS.get(stock_catalog.item_unit(item))
    if not unit:
        raise ValueError("У компонента не указана складская единица.")
    return unit


def _component_rows(tx, rows, *, manual=False):
    if not isinstance(rows, list) or len(rows) > 50:
        raise ValueError("Укажите до 50 компонентов.")
    normalized = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("sku"), str):
            raise ValueError("Выберите компонент из каталога сырья.")
        key = row["sku"]
        component = sku(tx, key)
        if key in seen or component.get("archived") or stock_catalog.item_type(component) != "RAW":
            raise ValueError("Каждый компонент должен быть позицией каталога сырья и встречаться один раз.")
        seen.add(key)
        label = "общий расход" if manual else "расход на единицу"
        qty = _positive(row.get("qty"), _unit_label(component), label)
        normalized.append({"sku": key, "qty": inventory._decimal(qty)})
    return normalized


def _save_recipe_version(tx, sku_id, version, components):
    rid = inventory._hash([sku_id, version])
    canonical = sorted(components, key=lambda row: row["sku"])
    previous = crm.get_record(tx, RECIPE_VERSIONS, rid)
    if previous:
        if previous["components"] != canonical:
            raise ValueError("Состав рецептуры изменился. Укажите новую версию.")
        return
    crm._write(tx, RECIPE_VERSIONS, {
        "id": rid, "sku": sku_id, "version": version, "components": canonical,
        "createdAt": crm._now(),
    }, rid)


def normalize_catalog(tx, record, current):
    explicit_type = record.get("type")
    legacy_type = record.get("stockType")
    if explicit_type not in (None, "", "RAW", "FINISHED") or legacy_type not in (
        None, "", "raw", "packaging", "finished"
    ):
        raise ValueError("Выберите тип товара: сырьё или готовая продукция.")
    if record["id"] in inventory.RAW_SKUS and record["id"] != "PASTE":
        raise ValueError("Этот артикул зарезервирован для системного сырья.")
    kind = stock_catalog.item_type(record)
    if not kind:
        if current and stock_catalog.item_type(current):
            raise ValueError("Тип существующего товара обязателен.")
        return record  # Backwards-compatible untyped CRM items remain outside typed stock.

    unit = (stock_catalog.UNIT_ALIASES.get(str(record.get("unit") or "").strip().lower())
            if explicit_type else stock_catalog.item_unit(record))
    if record["id"] == "PASTE" and (kind != "RAW" or unit != "kg"):
        raise ValueError("Системная карточка пасты должна оставаться сырьём в кг.")
    if (kind == "FINISHED" and unit != "pcs") or (kind == "RAW" and unit not in {"kg", "pcs", "l"}):
        raise ValueError("Для сырья выберите кг, л или шт., для готовой продукции — шт.")
    previous_type = stock_catalog.item_type(current or {})
    previous_unit = stock_catalog.item_unit(current or {})
    if current and previous_type and (previous_type, previous_unit) != (kind, unit):
        if any(row["sku"] == record["id"] for row in crm.list_records(tx, inventory.BALANCES)):
            raise ValueError("Тип и единицу товара со складской историей менять нельзя. Создайте новый артикул.")

    compatibility_type = "finished" if kind == "FINISHED" else ("packaging" if unit == "pcs" else "raw")
    previous = current or {}
    record = {**record, "type": kind, "unit": unit, "stockType": compatibility_type,
              "createdAt": previous.get("createdAt") or previous.get("_updatedAt") or crm._now()}
    if "components" not in record or kind != "FINISHED":
        if kind == "RAW" and record.get("components"):
            raise ValueError("Рецептура задаётся для готовой продукции.")
        return record

    components = _component_rows(tx, record["components"])
    if current and current.get("components") and current.get("recipeVersion"):
        previous = _component_rows(tx, current["components"])
        _save_recipe_version(tx, record["id"], str(current["recipeVersion"]).strip(), previous)
    if components:
        version = inventory._text(record.get("recipeVersion"), "Версия рецептуры")
        _save_recipe_version(tx, record["id"], version, components)
        return {**record, "recipeVersion": version, "components": components}
    return {**record, "components": components}


def active_posting(tx, batch_id):
    index = crm.get_record(tx, inventory.SOURCE_POSTINGS,
                           inventory._hash(["production", "production", batch_id]))
    event = index and crm.get_record(tx, inventory.EVENTS, index["eventId"])
    return event if event and not event.get("reversedBy") else None


def _component_plan(tx, batch):
    from stock_migration import lot_type, lot_types

    product = sku(tx, str(batch.get("sku") or ""))
    if stock_catalog.item_type(product) != "FINISHED":
        raise ValueError("Выберите готовую продукцию из каталога.")
    count = _positive(batch.get("actualQty"), "шт.", "количество выпуска")
    recipe = product.get("components") or []
    if not recipe:
        raise ValueError("У продукта не задана рецептура.")
    if batch.get("manualComponents") or batch.get("pasteUsedKg") not in (None, ""):
        raise ValueError("Расход для нового выпуска рассчитывается по рецептуре.")
    version = inventory._text(product.get("recipeVersion"), "Версия рецептуры")
    rows = _component_rows(tx, recipe)
    report = {"mode": "recipe", "recipeVersion": version, "ready": True, "components": []}
    effects = []

    component_keys = {row["sku"] for row in rows}
    mapped = lot_types(tx)
    balances = sorted(
        (row for row in crm.list_records(tx, inventory.BALANCES)
         if row["sku"] in component_keys and Decimal(row["available"]) > 0
         and lot_type(tx, row, mapped=mapped) == "RAW"),
        key=lambda row: (row["lot"], row["warehouse"], row["id"]),
    )
    input_lot = inventory._text(batch.get("inputLot"), "Партия пасты", required=False)
    for row in rows:
        key = row["sku"]
        component = sku(tx, key)
        unit = _unit_label(component)
        qty = Decimal(row["qty"]) * count
        if unit in {"кг", "л"}:
            qty = qty.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        needed = _positive(qty, unit, "расход компонента")
        candidates = [balance for balance in balances if balance["sku"] == key and balance["unit"] == unit
                      and (key != "PASTE" or not input_lot or balance["lot"] == input_lot)]
        available = sum((Decimal(balance["available"]) for balance in candidates), Decimal(0))
        shortage = max(Decimal(0), needed - available)
        report["components"].append({
            "sku": key, "name": component.get("name") or key, "unit": unit,
            "required": inventory._decimal(needed), "available": inventory._decimal(available),
            "shortage": inventory._decimal(shortage),
        })
        if shortage:
            report["ready"] = False
        remaining = needed
        for balance in candidates:
            take = min(remaining, Decimal(balance["available"]))
            effects.append({
                "sku": key, "lot": balance["lot"], "warehouse": balance["warehouse"],
                "unit": unit, "qty": inventory._decimal(-take),
            })
            remaining -= take
            if not remaining:
                break
    return report, effects, count


def preview(tx, batch):
    report, _, _ = _component_plan(tx, batch)
    return report


def finish(tx, current, batch, actor):
    batch = {key: value for key, value in batch.items() if key not in POSTING_METADATA}
    posted = active_posting(tx, batch["id"])
    if posted and posted["type"] == "production_recipe":
        if "recipeVersion" not in batch and current:
            batch["recipeVersion"] = current.get("recipeVersion")
        if any(batch.get(key) != (current or {}).get(key) for key in POSTING_FIELDS):
            raise ValueError("Для изменения проведённого выпуска сначала сделайте сторно в журнале.")
        return {**batch, **{key: current[key] for key in POSTING_METADATA if key in current}}

    product = sku(tx, str(batch.get("sku") or ""))
    product_type = stock_catalog.item_type(product)
    if product_type == "RAW" or (not product and batch.get("status") == "Завершено" and not posted):
        raise ValueError("В производство выберите готовый товар из каталога.")
    if batch.get("status") != "Завершено" or posted:
        return batch
    if product_type != "FINISHED":
        if current and current.get("status") == "Завершено" and not any(
            batch.get(key) != current.get(key) for key in POSTING_FIELDS
        ):
            return batch
        raise ValueError("В производство выберите готовый товар из каталога.")
    order = batch.get("orderId") and crm.get_record(tx, "orders", batch["orderId"])
    if order and order.get("status") in inventory.CANCELLED:
        raise ValueError("Заказ отменён. Для выпуска оформите отдельную производственную партию.")
    if current and current.get("stockEventId") and current.get("status") == "Завершено":
        raise ValueError("Выпуск сторнирован. Сначала верните партию в работу.")
    if batch.get("qcStatus") not in {"Пройден", "Отклонён"}:
        raise ValueError("Укажите результат контроля качества.")
    lot = inventory._text(batch.get("lot"), "Номер готовой партии")

    report, consumption, count = _component_plan(tx, batch)
    if not report["ready"]:
        missing = ", ".join(f"«{item['name']}» — {item['shortage']} {item['unit']}"
                            for item in report["components"] if item["shortage"] != "0")
        raise ValueError(f"На складе сырья не хватает: {missing}.")

    lines = list(consumption)
    if batch["qcStatus"] == "Пройден":
        lines.append({"sku": product["id"], "lot": lot, "warehouse": FINISHED_WAREHOUSE,
                      "unit": "шт.", "qty": inventory._decimal(count)})
    event = inventory._normalize({
        "id": str(uuid4()), "type": "production_recipe",
        "source": {"collection": "production", "id": batch["id"]}, "lines": lines,
    })
    snapshot = {
        "mode": report["mode"], "version": report["recipeVersion"],
        "components": [
            {**row, "qty": inventory._decimal(-Decimal(row["qty"]))}
            for row in consumption
        ],
    }
    saved = {**batch, "stockEventId": event["id"], "recipeVersion": report["recipeVersion"],
             "consumptionSnapshot": snapshot}
    # Source validation reads the batch from the same transaction.
    crm._write(tx, "production", saved, batch["id"])
    posted = inventory._post_event(tx, event, actor=actor)
    if order and batch["qcStatus"] == "Пройден":
        if product["id"] in inventory._document_quantities(order):
            reserved = inventory.reserve_order(tx, order["id"], actor=actor, produced_lot=lines[-1])
            if reserved["eventId"]:
                saved["productionReserveId"] = reserved["eventId"]
    valued = [row for row in posted["lines"] if "valueChange" in row]
    if valued:
        saved["materialsCost"] = inventory._decimal(-sum(
            (Decimal(row["valueChange"]) for row in valued if Decimal(row["stockChange"]) < 0), Decimal(0)
        ))
        saved["unitCost"] = next((row["unitCost"] for row in valued if Decimal(row["stockChange"]) > 0), None)
    crm._write(tx, "production", saved, batch["id"])
    return saved
