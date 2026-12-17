"""One-time invitation links (owner asks for a name, the person sets a password).

The owner types a name; the server creates the account **without a password**
(an empty hash never verifies), the membership, and a one-time link
``/join/<token>``.  The person opens it - in a browser or pasted into the
desktop app - chooses a password and is in.  Nobody hands a password over.

The same link, for an account that already has a password, is a password reset.
A project owner may create one only for people who are in this project alone;
anything wider is the server admin's decision (an account can open other
projects too).

Why the token is stored as it is and not hashed: the owner can show the same
link again (the mail got lost) without silently invalidating the one already
sent.  It is deleted when used, expires after ``INVITE_DAYS`` and is readable by
the project owner only.
"""

from __future__ import annotations

import html
import secrets
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from online_shared.naming import pick_tag, slug_username

from . import DEFAULT_MEMBER_TASKS, ROLES, TASKS
from .auth import APIError, client_ip, fail, issue_token, require_owner
from .browser import _STYLE, page_headers
from .db import (
    audit,
    get_db,
    get_member_row,
    get_project,
    get_user_by_id,
    insert_user,
    iso_after,
    list_members,
    list_users,
    public_user,
    revoke_user_tokens,
    transaction,
    update_user,
    upsert_member,
    utcnow,
)
from .security import hash_password

router = APIRouter(tags=["invites"])

INVITE_DAYS = 30
MIN_PASSWORD = 8
GONE = ("This invitation link was already used, has expired or was withdrawn. "
        "If you have already chosen a password, just sign in. Otherwise ask the "
        "project owner for a new link.")


class InviteBody(BaseModel):
    display_name: str
    role: str = "coder"
    tasks: list[str] | None = None
    tag: str = ""


class AcceptBody(BaseModel):
    password: str


# -- helpers ------------------------------------------------------------------


def used_tags(conn, pid: str) -> set[str]:
    """Tags of members and of files already in the project."""
    tags = {t for m in list_members(conn, pid) for t in m["tags"]}
    rows = conn.execute(
        "SELECT DISTINCT tag FROM files WHERE project_id = ? AND tag IS NOT NULL", (pid,)
    ).fetchall()
    return tags | {str(r["tag"]) for r in rows}


def _issue(conn, pid: str, user_id: int, by: int) -> dict[str, Any]:
    conn.execute("DELETE FROM invites WHERE project_id = ? AND user_id = ?", (pid, user_id))
    token = secrets.token_urlsafe(24)
    expires = iso_after(INVITE_DAYS * 86400)
    conn.execute(
        "INSERT INTO invites (token, project_id, user_id, created, expires, created_by)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (token, pid, user_id, utcnow(), expires, by),
    )
    return {"user_id": user_id, "token": token, "path": f"/join/{token}", "expires": expires}


def _live(conn, token: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM invites WHERE token = ? AND expires > ?", (token or "", utcnow())
    ).fetchone()
    if row is None:
        return None
    user = get_user_by_id(conn, int(row["user_id"]))
    project = get_project(conn, row["project_id"])
    member = get_member_row(conn, row["project_id"], int(row["user_id"]))
    if user is None or project is None or member is None or user["disabled"]:
        return None
    return {"invite": dict(row), "user": user, "project": project}


def _may_reset(conn, pid: str, target: dict[str, Any], member: dict[str, Any]) -> None:
    """A link for an account with a password takes that account over."""
    if not target["pw_hash"] or member.get("is_admin"):
        return
    if target["is_admin"]:
        raise fail(403, "forbidden", "Only a server admin can reset a server admin's password.")
    other = conn.execute(
        "SELECT 1 FROM members WHERE user_id = ? AND project_id != ? LIMIT 1",
        (int(target["id"]), pid),
    ).fetchone()
    if other is not None:
        raise fail(403, "forbidden",
                   "This account is also used in other projects, so only the server admin "
                   "can create a new password link for it.")


# -- owner --------------------------------------------------------------------


@router.get("/api/p/{pid}/invites")
def list_invites(
    member: dict[str, Any] = Depends(require_owner),
    conn=Depends(get_db),
) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT token, user_id, created, expires FROM invites WHERE project_id = ?",
        (member["project_id"],),
    ).fetchall()
    now = utcnow()
    return {"invites": [
        {"user_id": int(r["user_id"]), "token": r["token"], "path": f"/join/{r['token']}",
         "created": r["created"], "expires": r["expires"], "expired": r["expires"] <= now}
        for r in rows]}


@router.post("/api/p/{pid}/invites", status_code=201)
def create_invite(
    body: InviteBody,
    member: dict[str, Any] = Depends(require_owner),
    conn=Depends(get_db),
) -> dict[str, Any]:
    pid = member["project_id"]
    name = " ".join((body.display_name or "").split())
    if not name or len(name) > 80:
        raise fail(400, "bad_request", "Type the person's name (up to 80 characters).")
    if body.role not in ROLES:
        raise fail(400, "bad_request", f"role must be one of {', '.join(ROLES)}.")
    # no list sent = every task but the analysis right (an admin grants that on purpose)
    wanted = DEFAULT_MEMBER_TASKS if body.tasks is None else body.tasks
    tasks = [t for t in TASKS if t in wanted]
    with transaction(conn, immediate=True):
        taken = used_tags(conn, pid)
        tag = (body.tag or "").strip()
        if tag:
            holder = next((m for m in list_members(conn, pid)
                           if tag.upper() in {t.upper() for t in m["tags"]}), None)
            if holder is not None:
                raise fail(409, "conflict",
                           f"The tag {tag} already belongs to "
                           f"{holder['display_name'] or holder['username']}.")
        else:
            tag = pick_tag(name, taken)
        username = slug_username(name, [u["username"] for u in list_users(conn)])
        user = insert_user(conn, username, "", display_name=name)
        uid = int(user["id"])
        upsert_member(conn, pid, uid, body.role, [tag], tasks)
        invite = _issue(conn, pid, uid, int(member["user_id"]))
        audit(conn, pid, int(member["user_id"]), "member.invite",
              {"user_id": uid, "username": username, "role": body.role, "tag": tag})
    row = next(m for m in list_members(conn, pid) if m["user_id"] == uid)
    return {"member": row, "invite": invite}


@router.post("/api/p/{pid}/invites/{user_id}", status_code=201)
def renew_invite(
    user_id: int,
    member: dict[str, Any] = Depends(require_owner),
    conn=Depends(get_db),
) -> dict[str, Any]:
    """A fresh link: first sign-in, or a new password for someone who lost it."""
    pid = member["project_id"]
    target = get_user_by_id(conn, user_id)
    if target is None or get_member_row(conn, pid, user_id) is None:
        raise fail(404, "not_found", "That person is not in this project.")
    _may_reset(conn, pid, target, member)
    with transaction(conn, immediate=True):
        invite = _issue(conn, pid, user_id, int(member["user_id"]))
        audit(conn, pid, int(member["user_id"]), "member.invite_link",
              {"user_id": user_id, "username": target["username"],
               "reset": bool(target["pw_hash"])})
    return {"invite": invite}


@router.delete("/api/p/{pid}/invites/{user_id}")
def withdraw_invite(
    user_id: int,
    member: dict[str, Any] = Depends(require_owner),
    conn=Depends(get_db),
) -> dict[str, Any]:
    pid = member["project_id"]
    conn.execute("DELETE FROM invites WHERE project_id = ? AND user_id = ?", (pid, user_id))
    audit(conn, pid, int(member["user_id"]), "member.invite_withdraw", {"user_id": user_id})
    return {"ok": True}


# -- the invited person -------------------------------------------------------


def _guarded(request: Request, conn, token: str) -> dict[str, Any]:
    limiter = request.app.state.rate_limiter
    key = limiter.key(client_ip(request), "invite")
    if limiter.is_blocked(key):
        raise fail(429, "rate_limited", headers={"Retry-After": str(limiter.retry_after(key))})
    live = _live(conn, token)
    if live is None:
        limiter.record_failure(key)
        raise fail(404, "not_found", GONE)
    return live


def _describe(live: dict[str, Any]) -> dict[str, Any]:
    return {"project": live["project"]["name"], "project_id": live["project"]["id"],
            "username": live["user"]["username"],
            "display_name": live["user"]["display_name"] or live["user"]["username"],
            "expires": live["invite"]["expires"], "min_password": MIN_PASSWORD}


def _accept(conn, live: dict[str, Any], password: str) -> dict[str, Any]:
    if len(password or "") < MIN_PASSWORD:
        raise fail(400, "bad_request", f"Choose a password with at least {MIN_PASSWORD} characters.")
    uid, pid = int(live["user"]["id"]), live["project"]["id"]
    hashed = hash_password(password)
    with transaction(conn, immediate=True):
        gone = conn.execute(
            "DELETE FROM invites WHERE token = ? AND expires > ?",
            (live["invite"]["token"], utcnow()),
        ).rowcount
        if not gone:                                   # used in the meantime
            raise fail(404, "not_found", GONE)
        update_user(conn, uid, pw_hash=hashed)
        revoke_user_tokens(conn, uid)
        audit(conn, pid, uid, "member.join", {"username": live["user"]["username"]})
    return get_user_by_id(conn, uid) or live["user"]


@router.get("/api/invites/{token}")
def describe_invite(token: str, request: Request, conn=Depends(get_db)) -> dict[str, Any]:
    return _describe(_guarded(request, conn, token))


@router.post("/api/invites/{token}")
def accept_invite(
    token: str, body: AcceptBody, request: Request, conn=Depends(get_db)
) -> dict[str, Any]:
    """Set the password and sign in (the desktop app)."""
    live = _guarded(request, conn, token)
    user = _accept(conn, live, body.password)
    raw, expires = issue_token(conn, int(user["id"]), request.app.state.cfg.token_ttl_secs)
    return {"token": raw, "expires_at": expires, "user": public_user(user), **_describe(live)}


# -- the page behind the link --------------------------------------------------

_FORM_STYLE = """
main{width:min(430px,92vw)}label{display:block;font-size:.85rem;color:var(--muted);margin:12px 0 4px}
input{width:100%;padding:9px 10px;border:1px solid #c5cad6;border-radius:8px;font:inherit;background:transparent;color:inherit}
input[readonly]{opacity:.7}button,.go{display:block;text-align:center;text-decoration:none;margin-top:18px;width:100%;
padding:10px;border:0;border-radius:8px;background:var(--accent);color:#fff;font:inherit;cursor:pointer}
.err{color:#c0392b;margin:12px 0 0}b{color:var(--fg)}ol{color:var(--muted);padding-left:1.2em;margin:0}
"""


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<meta name=robots content=noindex>"
        f"<title>{html.escape(title)}</title><style>{_STYLE}{_FORM_STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>",
        status_code=status,
        headers={**page_headers(), "Referrer-Policy": "no-referrer"},
    )


def _form(live: dict[str, Any], error: str = "", status: int = 200) -> HTMLResponse:
    info = _describe(live)
    err = f"<p class=err role=alert>{html.escape(error)}</p>" if error else ""
    return _page("CodingStudio - choose a password", f"""
<h1>Welcome, {html.escape(info['display_name'])}</h1>
<p>You are invited to the project <b>{html.escape(info['project'])}</b>. Choose a password to join.</p>
<form method=post>
<label for=u>Your username</label><input id=u name=username value="{html.escape(info['username'])}" readonly autocomplete=username>
<label for=p>Password (at least {MIN_PASSWORD} characters)</label>
<input id=p name=password type=password minlength={MIN_PASSWORD} required autofocus autocomplete=new-password>
<label for=q>Repeat the password</label>
<input id=q name=repeat type=password minlength={MIN_PASSWORD} required autocomplete=new-password>
{err}<button type=submit>Save and join</button></form>""", status)


def _gone_page(exc: APIError) -> HTMLResponse:
    return _page("CodingStudio - invitation", f"<h1>This link does not work</h1>"
                 f"<p>{html.escape(exc.message)}</p>", exc.status_code)


@router.get("/join/{token}", include_in_schema=False)
def join_page(token: str, request: Request, conn=Depends(get_db)) -> Response:
    try:
        return _form(_guarded(request, conn, token))
    except APIError as exc:
        return _gone_page(exc)


async def _form_body(request: Request) -> dict[str, str]:
    raw = (await request.body())[:8192]
    fields = parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
    return {k: v[0] for k, v in fields.items()}


@router.post("/join/{token}", include_in_schema=False)
def join_submit(
    token: str,
    request: Request,
    fields: dict[str, str] = Depends(_form_body),
    conn=Depends(get_db),
) -> Response:
    try:
        live = _guarded(request, conn, token)
    except APIError as exc:
        return _gone_page(exc)
    password = fields.get("password", "")
    if password != fields.get("repeat", ""):
        return _form(live, "The two passwords are not the same.", 400)
    try:
        user = _accept(conn, live, password)
    except APIError as exc:
        return _form(live, exc.message, exc.status_code) if exc.status_code == 400 else _gone_page(exc)
    cfg = request.app.state.cfg
    origin = f"{request.headers.get('x-forwarded-proto', request.url.scheme)}://" \
             f"{request.headers.get('host', request.url.netloc)}"
    browser_link = ("<a class=go href='/app/'>Open the project in the browser</a>"
                    if cfg.browser_mode else "")
    return _page("CodingStudio - you are in", f"""
<h1>Your password is saved</h1>
<p>Your username is <b>{html.escape(user['username'])}</b>. You can join now:</p>
<ol><li>In the CodingStudio app: <b>Open online project</b>, server
<b>{html.escape(origin)}</b>, then your username and password.</li></ol>{browser_link}""")


__all__ = ["router"]
