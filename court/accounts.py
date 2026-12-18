"""Account endpoints for the private workspace."""
from hashlib import sha256
import os
import secrets
import smtplib
from email.message import EmailMessage
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from psycopg.errors import UniqueViolation
from pydantic import ConfigDict, Field

from .limits import digest, limit_request
from .schemas import Input
from .storage import database

router = APIRouter(prefix="/api/account")
hasher = PasswordHasher()
dummy_hash = hasher.hash(secrets.token_urlsafe(24))
COOKIE = "tingsong_session"
WEEK = 7 * 86400


class Email(Input):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class Credentials(Email):
    model_config = ConfigDict(str_strip_whitespace=False, extra="forbid")
    password: str = Field(min_length=12, max_length=128)


class Reset(Input):
    model_config = ConfigDict(str_strip_whitespace=False, extra="forbid")
    token: str = Field(min_length=40, max_length=100)
    password: str = Field(min_length=12, max_length=128)


def digest(token):
    return sha256(token.encode()).hexdigest()


def rate_limit(request, action, maximum, subject=""):
    limit_request(request, action, maximum, 300, subject)


def current_user(request: Request):
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 100:
        raise HTTPException(401, "请先登录。")
    with database() as db:
        account = db.execute("""
            SELECT u.id, u.email FROM court_sessions s JOIN court_users u ON u.id=s.user_id
            WHERE s.token_hash=%s AND s.expires_at > now()
        """, (digest(token),)).fetchone()
    if not account:
        raise HTTPException(401, "登录已过期，请重新登录。")
    request.state.user = account
    return account


def sign_in(db, user, request, response):
    previous = request.cookies.get(COOKIE)
    if previous and len(previous) <= 100:
        db.execute("DELETE FROM court_sessions WHERE token_hash=%s", (digest(previous),))
    db.execute("DELETE FROM court_sessions WHERE user_id=%s AND expires_at <= now()", (user["id"],))
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO court_sessions VALUES (%s, %s, now() + interval '7 days')",
               (digest(token), user["id"]))
    secure = request.url.scheme == "https" or os.getenv("COURT_SECURE_COOKIES") == "1"
    response.set_cookie(COOKIE, token, max_age=WEEK, httponly=True, secure=secure, samesite="lax")
    return {"id": user["id"], "email": user["email"]}


@router.post("/register", status_code=201)
def register(data: Credentials, request: Request, response: Response):
    rate_limit(request, "register", 8)
    user = {"id": uuid4().hex, "email": data.email.lower()}
    try:
        with database() as db:
            db.execute("INSERT INTO court_users (id,email,password_hash) VALUES (%s,%s,%s)",
                       (user["id"], user["email"], hasher.hash(data.password)))
            return sign_in(db, user, request, response)
    except UniqueViolation:
        raise HTTPException(409, "该邮箱已注册，请登录。") from None


@router.post("/login")
def login(data: Credentials, request: Request, response: Response):
    rate_limit(request, "login", 20, subject="login:" + data.email.lower())
    with database() as db:
        user = db.execute("SELECT id,email,password_hash FROM court_users WHERE email=%s",
                          (data.email.lower(),)).fetchone()
        try:
            hasher.verify(user["password_hash"] if user else dummy_hash, data.password)
        except VerificationError:
            raise HTTPException(401, "邮箱或密码错误。") from None
        if not user:
            raise HTTPException(401, "邮箱或密码错误。")
        if hasher.check_needs_rehash(user["password_hash"]):
            db.execute("UPDATE court_users SET password_hash=%s WHERE id=%s",
                       (hasher.hash(data.password), user["id"]))
        return sign_in(db, user, request, response)


@router.get("/me")
def me(request: Request):
    return current_user(request)


@router.get("/overview")
def overview(request: Request):
    """账号级资料概览：案卷、对话与已归集材料。仅读取当前账号自己的数据。"""
    user = current_user(request)
    with database() as db:
        counts = db.execute("""
            SELECT
                (SELECT count(*) FROM court_cases WHERE owner_id=%(uid)s) AS cases,
                (SELECT count(*) FROM court_runs r JOIN court_cases c ON c.id=r.case_id
                  WHERE c.owner_id=%(uid)s) AS runs,
                (SELECT count(*) FROM court_materials m JOIN court_cases c ON c.id=m.case_id
                  WHERE c.owner_id=%(uid)s) AS materials
        """, {"uid": user["id"]}).fetchone()
        documents = db.execute("""
            SELECT m.id, m.filename, m.media_type, m.evidence_code,
                   c.id AS case_id, c.docket->>'title' AS case_title,
                   COALESCE((SELECT e->>'submission_state' FROM jsonb_array_elements(COALESCE(c.docket->'evidence','[]'::jsonb)) e
                             WHERE e->>'id' = m.evidence_code LIMIT 1), 'submitted') AS submission_state,
                   COALESCE((SELECT e->>'text_review' FROM jsonb_array_elements(COALESCE(c.docket->'evidence','[]'::jsonb)) e
                             WHERE e->>'id' = m.evidence_code LIMIT 1), 'confirmed') AS text_review
            FROM court_materials m JOIN court_cases c ON c.id=m.case_id
            WHERE c.owner_id=%s
            ORDER BY c.updated_at DESC, m.filename
            LIMIT 8
        """, (user["id"],)).fetchall()
    return {"account": user, "counts": counts, "documents": documents}


@router.get("/documents")
def documents(request: Request):
    """当前账号资料空间中的全部材料（含所属案件与证据编号）。"""
    user = current_user(request)
    with database() as db:
        rows = db.execute("""
            SELECT m.id, m.filename, m.media_type, m.evidence_code, m.version,
                   c.id AS case_id, c.docket->>'title' AS case_title,
                   COALESCE((SELECT e->>'submission_state' FROM jsonb_array_elements(COALESCE(c.docket->'evidence','[]'::jsonb)) e
                             WHERE e->>'id' = m.evidence_code LIMIT 1), 'submitted') AS submission_state,
                   COALESCE((SELECT e->>'text_review' FROM jsonb_array_elements(COALESCE(c.docket->'evidence','[]'::jsonb)) e
                             WHERE e->>'id' = m.evidence_code LIMIT 1), 'confirmed') AS text_review
            FROM court_materials m JOIN court_cases c ON c.id=m.case_id
            WHERE c.owner_id=%s
            ORDER BY c.updated_at DESC, m.filename
            LIMIT 200
        """, (user["id"],)).fetchall()
    return {"documents": rows}


@router.post("/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token and len(token) <= 100:
        with database() as db:
            db.execute("DELETE FROM court_sessions WHERE token_hash=%s", (digest(token),))
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.post("/forgot")
def forgot(data: Email, request: Request):
    rate_limit(request, "forgot", 6)
    host = os.getenv("COURT_SMTP_HOST")
    sender = os.getenv("COURT_SMTP_FROM")
    if not host or not sender:
        raise HTTPException(503, "找回密码尚未配置邮件服务。")
    with database() as db:
        user = db.execute("SELECT id,email FROM court_users WHERE email=%s", (data.email.lower(),)).fetchone()
        if user:
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM court_password_resets WHERE user_id=%s", (user["id"],))
            db.execute("INSERT INTO court_password_resets VALUES (%s,%s,now()+interval '30 minutes')",
                       (digest(token), user["id"]))
    if user:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, user["email"], "听讼 · 重设密码"
        origin = (os.getenv("COURT_PUBLIC_URL") or str(request.base_url)).rstrip("/")
        message.set_content(f"请在 30 分钟内打开 {origin}/#reset={token} 重设密码。")
        try:
            with smtplib.SMTP(host, int(os.getenv("COURT_SMTP_PORT", "587")), timeout=10) as smtp:
                smtp.starttls()
                if os.getenv("COURT_SMTP_USER"):
                    smtp.login(os.environ["COURT_SMTP_USER"], os.environ["COURT_SMTP_PASSWORD"])
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException):
            # Return the same response for existing and unknown accounts.
            pass
    return {"ok": True}


@router.post("/reset")
def reset(data: Reset, request: Request):
    rate_limit(request, "reset", 10)
    with database() as db:
        record = db.execute("""
            DELETE FROM court_password_resets WHERE token_hash=%s AND expires_at>now() RETURNING user_id
        """, (digest(data.token),)).fetchone()
        if not record:
            raise HTTPException(400, "此重设链接无效或已过期。")
        db.execute("UPDATE court_users SET password_hash=%s WHERE id=%s",
                   (hasher.hash(data.password), record["user_id"]))
        db.execute("DELETE FROM court_sessions WHERE user_id=%s", (record["user_id"],))
    return {"ok": True}
