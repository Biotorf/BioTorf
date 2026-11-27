"""Read-only preview of production consumption and shortages."""

from contextlib import closing

from fastapi import APIRouter, HTTPException, Request

import auth
import db as store
import manufacturing

router = APIRouter(prefix="/api/production", tags=["Production"])


@router.post("/preview")
def preview(body: dict, request: Request):
    if not auth.can_write_crm_collection(request.state.role, "production"):
        raise HTTPException(403, "Недостаточно прав для расчёта выпуска.")
    try:
        with closing(store.connect()) as conn:
            return manufacturing.preview(conn, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
