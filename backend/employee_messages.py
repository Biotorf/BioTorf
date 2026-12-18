"""Private, in-app text messages between active CRM employees."""

from contextlib import closing
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import crm
import db
import users

router = APIRouter(prefix="/api/employee-messages")


def init_tables(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS employee_messages (
            id TEXT PRIMARY KEY,
            sender TEXT NOT NULL REFERENCES users(login) ON DELETE CASCADE,
            recipient TEXT NOT NULL REFERENCES users(login) ON DELETE CASCADE,
            body TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employee_messages_pair ON employee_messages(sender,recipient,created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_employee_messages_unread ON employee_messages(recipient,read_at)")


def employee(login):
    account = users.get(login)
    if not account or not account["active"] or account["role"] == "pending":
        raise HTTPException(404, "Сотрудник недоступен.")
    return account


def own_login(request):
    login = request.state.user
    employee(login)
    return login


@router.get("/people")
def people(request: Request):
    me = own_login(request)
    return [{"login": item["login"], "name": item["name"], "position": item["position"]}
            for item in users.list_all() if item["active"] and item["login"] != me and item["role"] != "pending"]


@router.get("/unread")
def unread(request: Request):
    me = own_login(request)
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT sender, COUNT(*) AS count, MAX(created_at) AS latest FROM employee_messages "
            "WHERE recipient=? AND read_at IS NULL GROUP BY sender ORDER BY latest DESC", (me,),
        ).fetchall()
    return [{"login": row[0], "count": row[1], "name": (users.get(row[0]) or {}).get("name") or row[0]}
            for row in rows]


@router.get("/threads/{peer}")
def thread(peer: str, request: Request, before: str = "", before_id: str = ""):
    me = own_login(request)
    cursor = " AND (created_at < ? OR (created_at = ? AND id < ?))" if before and before_id else ""
    params = (me, peer, peer, me) + ((before, before, before_id) if cursor else ())
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT id,sender,recipient,body,created_at,read_at FROM employee_messages "
            "WHERE ((sender=? AND recipient=?) OR (sender=? AND recipient=?))"
            + cursor + " ORDER BY created_at DESC,id DESC LIMIT 100", params,
        ).fetchall()
    fields = ("id", "sender", "recipient", "body", "createdAt", "readAt")
    return [{key: row[index] for index, key in enumerate(fields)} for row in reversed(rows)]


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/threads/{peer}", status_code=201)
def send(peer: str, body: MessageIn, request: Request):
    me = own_login(request)
    employee(peer)
    content = body.text.strip()
    if not content or me == peer:
        raise HTTPException(422, "Выберите коллегу и введите сообщение.")
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO employee_messages (id,sender,recipient,body,created_at) VALUES (?,?,?,?,?)",
            (uuid4().hex, me, peer, content, crm._now()),
        )
    return {"ok": True}


class ReadIn(BaseModel):
    ids: list[str] = Field(max_length=100)


@router.post("/threads/{peer}/read")
def mark_read(peer: str, body: ReadIn, request: Request):
    me = own_login(request)
    with closing(db.connect()) as conn, conn:
        conn.executemany(
            "UPDATE employee_messages SET read_at=? WHERE id=? AND sender=? AND recipient=? AND read_at IS NULL",
            [(crm._now(), message_id, peer, me) for message_id in body.ids],
        )
    return {"ok": True}
