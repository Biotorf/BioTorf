"""Private, in-app text messages between active CRM employees."""

import base64
import json
from contextlib import closing
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

import crm
import db
import users
import record_photos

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
    conn.execute(
        "CREATE TABLE IF NOT EXISTS employee_message_attachments ("
        "message_id TEXT PRIMARY KEY REFERENCES employee_messages(id) ON DELETE CASCADE, "
        "kind TEXT NOT NULL, mime TEXT NOT NULL, content BYTEA NOT NULL)"
    )

    conn.execute(
        "CREATE TABLE IF NOT EXISTS employee_message_edits ("
        "message_id TEXT PRIMARY KEY REFERENCES employee_messages(id) ON DELETE CASCADE, edited_at TEXT NOT NULL)"
    )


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
    with closing(db.connect()) as conn:
        rows = conn.execute(
            """WITH conversations AS (
                SELECT m.id, m.body, m.created_at, m.sender, m.recipient, m.read_at, a.kind,
                       CASE WHEN m.sender=? THEN m.recipient ELSE m.sender END AS peer
                FROM employee_messages m
                LEFT JOIN employee_message_attachments a ON a.message_id=m.id
                WHERE m.sender=? OR m.recipient=?
            ), ranked AS (
                SELECT *,
                       ROW_NUMBER() OVER (PARTITION BY peer ORDER BY created_at DESC,id DESC) AS position,
                       SUM(CASE WHEN recipient=? AND read_at IS NULL THEN 1 ELSE 0 END)
                           OVER (PARTITION BY peer) AS unread
                FROM conversations
            )
            SELECT peer,body,created_at,kind,unread FROM ranked WHERE position=1""", (me, me, me, me),
        ).fetchall()
    conversations = {row[0]: {"preview": row[1], "latestAt": row[2], "attachment": row[3], "unread": row[4]}
                     for row in rows}
    return [
        {"login": item["login"], "name": item["name"], "position": item["position"],
         **conversations.get(item["login"], {})}
        for item in users.list_all() if item["active"] and item["login"] != me and item["role"] != "pending"
    ]


@router.get("/people/{peer}")
def colleague_profile(peer: str, request: Request):
    own_login(request)
    account = employee(peer)
    public = {key: account.get(key) for key in ("login", "name", "position", "phone", "email")}
    with closing(db.connect()) as conn:
        profile = conn.execute("SELECT details,photo FROM employee_profiles WHERE login=?", (peer,)).fetchone()
    if profile:
        details = json.loads(profile[0])
        public.update({key: details.get(key) for key in ("department", "location", "telegram", "extension", "workHours")})
        if profile[1]:
            public["photo"] = "data:image/webp;base64," + base64.b64encode(profile[1]).decode("ascii")
    return public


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
            "SELECT id,sender,recipient,body,created_at,read_at,a.kind,e.edited_at FROM employee_messages "
            "LEFT JOIN employee_message_attachments a ON a.message_id=employee_messages.id "
            "LEFT JOIN employee_message_edits e ON e.message_id=employee_messages.id "
            "WHERE ((sender=? AND recipient=?) OR (sender=? AND recipient=?))"
            + cursor + " ORDER BY created_at DESC,id DESC LIMIT 100", params,
        ).fetchall()
    fields = ("id", "sender", "recipient", "body", "createdAt", "readAt", "attachment", "editedAt")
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


@router.patch("/messages/{message_id}")
def edit_message(message_id: str, body: MessageIn, request: Request):
    me = own_login(request)
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Сообщение не может быть пустым.")
    with closing(db.connect()) as conn, conn:
        changed = conn.execute(
            "UPDATE employee_messages SET body=? WHERE id=? AND sender=? AND body<>''",
            (text, message_id, me),
        )
        if not changed.rowcount:
            raise HTTPException(404, "Сообщение для редактирования не найдено.")
        conn.execute(
            "INSERT INTO employee_message_edits(message_id,edited_at) VALUES (?,?) "
            "ON CONFLICT(message_id) DO UPDATE SET edited_at=excluded.edited_at",
            (message_id, crm._now()),
        )
    return {"ok": True}


@router.delete("/messages/{message_id}", status_code=204)
def delete_message(message_id: str, request: Request):
    me = own_login(request)
    with closing(db.connect()) as conn, conn:
        removed = conn.execute("DELETE FROM employee_messages WHERE id=? AND sender=?", (message_id, me))
        if not removed.rowcount:
            raise HTTPException(404, "Сообщение не найдено.")


MAX_VIDEO_BYTES = 20 * 1024 * 1024
MAX_VOICE_BYTES = 8 * 1024 * 1024


@router.post("/threads/{peer}/attachment", status_code=201)
def attach(peer: str, request: Request, file: UploadFile = File(...), kind: str = Form(...)):
    me = own_login(request)
    employee(peer)
    if peer == me or kind not in {"photo", "voice", "video"}:
        raise HTTPException(422, "Выберите коллегу и допустимый тип вложения.")
    max_bytes = {"photo": record_photos.MAX_BYTES, "voice": MAX_VOICE_BYTES, "video": MAX_VIDEO_BYTES}[kind]
    try:
        content = file.file.read(max_bytes + 1)
    finally:
        file.file.close()
    if len(content) > max_bytes:
        raise HTTPException(413, f"Вложение должно весить до {max_bytes // (1024 * 1024)} МБ.")
    if kind == "photo":
        content, _, _, _ = record_photos._prepare_image(content)
        mime = "image/webp"
    elif content.startswith(b"\x1a\x45\xdf\xa3"):
        mime = "video/webm" if kind == "video" else "audio/webm"
    elif kind == "voice" and content.startswith(b"OggS"):
        mime = "audio/ogg"
    elif content[4:8] == b"ftyp":
        mime = "video/mp4" if kind == "video" else "audio/mp4"
    else:
        raise HTTPException(422, "Формат вложения не поддерживается.")
    message_id = uuid4().hex
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO employee_messages (id,sender,recipient,body,created_at) VALUES (?,?,?,?,?)",
            (message_id, me, peer, "", crm._now()),
        )
        conn.execute(
            "INSERT INTO employee_message_attachments (message_id,kind,mime,content) VALUES (?,?,?,?)",
            (message_id, kind, mime, content),
        )
    return {"ok": True}


@router.get("/attachments/{message_id}")
def attachment(message_id: str, request: Request):
    me = own_login(request)
    with closing(db.connect()) as conn:
        row = conn.execute(
            "SELECT a.mime,a.content FROM employee_message_attachments a "
            "JOIN employee_messages m ON m.id=a.message_id "
            "WHERE m.id=? AND (m.sender=? OR m.recipient=?)",
            (message_id, me, me),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Вложение не найдено.")
    return Response(bytes(row[1]), media_type=row[0],
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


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
