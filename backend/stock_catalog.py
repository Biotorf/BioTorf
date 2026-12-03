"""Stable identifiers and units shared by the catalog and stock services."""

import crm

RAW = "RAW"
FINISHED = "FINISHED"
RAW_WAREHOUSE = "Склад сырья"
FINISHED_WAREHOUSE = "Склад готовой продукции"

WAREHOUSES = {RAW: RAW_WAREHOUSE, FINISHED: FINISHED_WAREHOUSE}
LEGACY_TYPES = {"raw": RAW, "packaging": RAW, "finished": FINISHED}
LEDGER_UNITS = {"kg": "кг", "pcs": "шт.", "l": "л"}
UNIT_ALIASES = {"l": "l", "л": "l", "kg": "kg", "кг": "kg", "pcs": "pcs", "шт.": "pcs",
                "шт": "pcs", "штук": "pcs", "упак": "pcs", "упак.": "pcs"}

PASTE = {"id": "PASTE", "name": "Паста-концентрат", "type": RAW, "unit": "kg", "stockType": "raw"}
POWDER = {"id": "POWDER", "name": "Порошок (архив)", "type": RAW, "unit": "kg",
          "stockType": "raw", "archived": True}


def item_type(product):
    product = product or {}
    kind = product.get("type")
    if kind in (RAW, FINISHED):
        return kind
    legacy = product.get("stockType")
    return LEGACY_TYPES.get(legacy) if isinstance(legacy, str) else None


def item_unit(product):
    product = product or {}
    unit = UNIT_ALIASES.get(str(product.get("unit") or "").strip().lower())
    if unit:
        return unit
    if item_type(product) == FINISHED or product.get("stockType") == "packaging":
        return "pcs"
    return "kg" if item_type(product) == RAW and product.get("stockType") == "raw" else None


def warehouse_type(name):
    name = str(name or "").strip().casefold()
    return next((kind for kind, label in WAREHOUSES.items() if name == label.casefold()), None)


def catalog_item(conn, key):
    if key == "PASTE":
        return crm.get_record(conn, "skus", key) or dict(PASTE)
    if key == "POWDER":
        return crm.get_record(conn, "skus", key) or dict(POWDER)
    return crm.get_record(conn, "skus", key) or {}
