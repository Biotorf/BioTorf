"""Moving weighted-average inventory valuation, based on posted movements."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import crm
import stock_catalog
import stock_migration

VALUES = "inventoryValuation"
VERSION = "stock-cost-v2"
QUANTUM = Decimal("0.0001")
ZERO = Decimal(0)


def enabled(tx):
    return crm.get_record(tx, stock_migration.MARKERS, VERSION) is not None


def rounded(value):
    return value.quantize(QUANTUM, rounding=ROUND_HALF_UP)


def amount(value):
    from inventory import _decimal
    return _decimal(value)


def price(value):
    if isinstance(value, bool):
        raise ValueError("Укажите цену за единицу.")
    try:
        number = Decimal(str(value).replace(",", "."))
        if number.is_finite() and 0 <= number <= Decimal("99999999999.9999") and rounded(number) == number:
            return number
    except (InvalidOperation, ValueError):
        pass
    raise ValueError("Цена должна быть неотрицательной, до четырёх знаков после запятой.")


def value_id(sku, warehouse_type):
    return f"{warehouse_type}:{sku}"


def receipt_values(document, material, *, warehouse=None):
    values = {}
    for row in document["items"]:
        if (row.get("material") or "") != material:
            continue
        sku = material.upper() if material else row["skuId"]
        unit = "кг" if material else row["unit"]
        if unit not in stock_catalog.LEDGER_UNITS.values():
            unit = stock_catalog.LEDGER_UNITS[stock_catalog.UNIT_ALIASES[unit]]
        key = sku, row["lot"], warehouse or document["warehouse"], unit
        values[key] = values.get(key, ZERO) + Decimal(str(row["qty"])) * price(row.get("price"))
    return {key: rounded(value) for key, value in values.items()}


def _proportional(qty, value, removed):
    if removed <= 0 or removed > qty:
        raise ValueError("Количество складского расхода превышает оценённый остаток.")
    return value if removed == qty else rounded(value * removed / qty)


def apply(tx, event, effects, source=None, original=None):
    """Write valuation and movement amounts in the stock document transaction."""
    from inventory import RECEIPT_TYPES, _hash, _key

    if not enabled(tx):
        return
    kind = event["type"]
    if original and any(Decimal(row["stockChange"]) and "valueChange" not in row for row in original["lines"]):
        raise ValueError("Старое движение без себестоимости исправляется документом корректировки после сверки.")
    receipt = receipt_values(source, RECEIPT_TYPES[kind], warehouse=effects[0]["warehouse"]) if kind in RECEIPT_TYPES and source else {}
    states = {}
    carried = ZERO
    prior_heads = {}
    previous_heads = (original or {}).get("valuationPrevious", {})

    # Manufacturing output receives the sum of material costs, regardless of SKU sort order.
    ordered = sorted(effects, key=lambda row: Decimal(row["stockChange"]) >= 0) if kind in {"production", "production_recipe"} else effects
    for row in ordered:
        delta = Decimal(row["stockChange"])
        if not delta:
            continue
        dimension = stock_migration.lot_type(tx, {**row, "id": _hash(_key(row))})
        if not dimension:
            raise ValueError(f"Склад партии {row['lot']} не сопоставлен. Проверьте перенос остатков.")
        rid = value_id(row["sku"], dimension)
        if rid not in states:
            state = crm.get_record(tx, VALUES, rid) or {}
            qty = Decimal(state.get("quantity", "0"))
            value = Decimal(state.get("stockValue", "0"))
            head = state.get("lastEvent")
            if original and head != original["id"]:
                raise ValueError("Сначала сторнируйте более поздние движения этого товара.")
            prior_heads[rid] = head
        else:
            qty, value = states[rid][:2]
        if original:
            change = -Decimal(row["valueChange"])
        elif delta < 0:
            change = -_proportional(qty, value, -delta)
            if kind in {"production", "production_recipe"}:
                carried -= change
        elif kind in {"production", "production_recipe"}:
            change = carried
            carried = ZERO
        elif receipt:
            change = receipt[_key(row)]
        elif kind == "return" and qty and row.get("unitCost") is None:
            change = rounded(value * delta / qty)
        else:
            change = rounded(price(row.get("unitCost")) * delta)
        qty, value = qty + delta, value + change
        if qty < 0 or value < 0 or (qty == 0 and value != 0):
            raise ValueError("Корректировка нарушает количество или стоимость складского остатка.")
        row.update({"warehouseType": dimension, "valueChange": amount(change),
                    "unitCost": amount(rounded(abs(change / delta)))})
        states[rid] = (qty, value, row["sku"], dimension)

    for rid, (qty, value, sku, dimension) in states.items():
        crm._write(tx, VALUES, {"id": rid, "sku": sku, "warehouseType": dimension,
                                "quantity": amount(qty), "stockValue": amount(value),
                                "lastEvent": previous_heads.get(rid) if original else event["id"]}, rid)
    if states:
        event["valuationPrevious"] = prior_heads


def decorate_totals(tx, totals):
    if not enabled(tx):
        return
    values = {row["id"]: row for row in crm.list_records(tx, VALUES)}
    for total in totals:
        value = values.get(value_id(total["catalogItemId"], total["warehouseType"]))
        qty = Decimal(total["onHand"])
        if value and Decimal(value["quantity"]) == qty:
            total["stockValue"] = value["stockValue"]
            total["avgCost"] = amount(rounded(Decimal(value["stockValue"]) / qty)) if qty else "0"
