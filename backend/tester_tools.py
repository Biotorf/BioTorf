"""Direct record editing for the isolated tester service."""

import json
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request

import crm
import db
import inventory
import logistics
import manufacturing
import stock_costing

router = APIRouter(prefix="/api/tester")
TABLES = {
    **{collection: collection for collection in crm.COLLECTIONS},
    "logistics": "Поставки и отгрузки",
    inventory.EVENTS: "Складские движения",
    inventory.BALANCES: "Складские партии",
    inventory.SOURCE_POSTINGS: "Связи складских документов",
    inventory.ORDER_STOCK: "Резервы и выдача по заказам",
    stock_costing.VALUES: "Себестоимость",
    manufacturing.RECIPE_VERSIONS: "Версии рецептур",
}


def require_tester(request):
    if not getattr(request.state, "tester", False):
        raise HTTPException(403, "Инструменты доступны в режиме тестера.")


def require_table(request, table):
    require_tester(request)
    if table not in TABLES:
        raise HTTPException(404, "Таблица не найдена.")


@router.get("/tables")
def tables(request: Request):
    require_tester(request)
    return TABLES


@router.get("/tables/{table}")
def records(table: str, request: Request):
    require_table(request, table)
    with closing(db.connect()) as conn:
        return logistics.list_docs(conn) if table == "logistics" else crm.list_records(conn, table)


@router.put("/tables/{table}/{record_id}")
def save(table: str, record_id: str, body: dict, request: Request):
    require_table(request, table)
    try:
        record = crm._record_data(body, record_id)
        content = json.dumps(record, ensure_ascii=False, allow_nan=False)
        with closing(db.connect()) as conn, crm.write_transaction(conn) as tx:
            if table == "logistics":
                if record.get("kind") not in logistics.KINDS:
                    raise ValueError("Для документа укажите kind supply или dispatch.")
                tx.execute(
                    "INSERT INTO logistics_docs (id,kind,data,updated) VALUES (?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,data=excluded.data,updated=excluded.updated",
                    (record_id, record["kind"], content, crm._now()),
                )
            else:
                tx.execute(
                    "INSERT INTO crm_records (id,coll,data,updated) VALUES (?,?,?,?) "
                    "ON CONFLICT(coll,id) DO UPDATE SET data=excluded.data,updated=excluded.updated",
                    (record_id, table, content, crm._now()),
                )
        return record
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/tables/{table}/{record_id}", status_code=204)
def remove(table: str, record_id: str, request: Request):
    require_table(request, table)
    with closing(db.connect()) as conn, crm.write_transaction(conn) as tx:
        if table == "logistics":
            tx.execute("DELETE FROM logistics_docs WHERE id=?", (record_id,))
        else:
            crm._remember_deletions(tx, table, record_id)
            tx.execute("DELETE FROM crm_records WHERE coll=? AND id=?", (table, record_id))
