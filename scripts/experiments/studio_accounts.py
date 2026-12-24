"""One private workspace per account. Only a locally paired operator can claim old data."""

import hashlib
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from uuid import uuid4

from fastapi import FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from fastapi.responses import FileResponse
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import SecretStr
from starlette.concurrency import run_in_threadpool

from scripts.experiments.studio_access import install

SESSION = "studio_session"


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    password: SecretStr


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024 * 1024)


def platform(root):
    from scripts.experiments.benchmark_studio import ASSETS
    from scripts.experiments.benchmark_studio import HOST
    from scripts.experiments.benchmark_studio import create_app

    root.mkdir(parents=True, exist_ok=True)
    db = root / "accounts.sqlite3"

    def connection():
        return sqlite3.connect(db, timeout=5)

    with closing(connection()) as conn:
        conn.executescript("""CREATE TABLE IF NOT EXISTS users(uid TEXT PRIMARY KEY,name TEXT UNIQUE,salt BLOB,pw BLOB,admin INTEGER DEFAULT 0);
        CREATE UNIQUE INDEX IF NOT EXISTS sole_owner ON users(admin) WHERE admin=1;
        CREATE TABLE IF NOT EXISTS sessions(token BLOB PRIMARY KEY,uid TEXT,expires REAL,legacy INTEGER DEFAULT 0);""")
    db.chmod(0o600)
    app = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)
    require = install(app, root)
    workspaces = {}
    mutex = threading.Lock()
    slots = threading.BoundedSemaphore(2)
    failures = {}

    def resolve(token):
        if not token:
            return None
        with closing(connection()) as conn:
            return conn.execute(
                "SELECT uid,name,admin,legacy FROM sessions JOIN users USING(uid) WHERE token=? AND expires>?",
                (digest(token), time.time()),
            ).fetchone()

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        if request.headers.get("host") != HOST or (
            request.method != "GET" and request.headers.get("origin") != "http://" + HOST
        ):
            return Response(status_code=403)
        path = request.url.path
        if (
            path in ("/register", "/login", "/access")
            and request.method == "POST"
            and (
                not request.headers.get("content-length", "").isdigit() or int(request.headers["content-length"]) > 4096
            )
        ):
            return Response(status_code=413)
        user = await run_in_threadpool(resolve, request.cookies.get(SESSION))
        request.state.user = user
        stamp = digest(request.cookies.get(SESSION, "") + str(user[3])).hex()[:24] if user else ""
        request.state.stamp = stamp
        if request.headers.get("X-Workspace-Stamp", stamp) != stamp:
            return Response(status_code=412)
        if not user and path not in ("/", "/login.js", "/style.css", "/account", "/login", "/register"):
            return Response(
                '{"detail":"请先登录。"}', 401, media_type="application/json", headers={"X-Session-Expired": "1"}
            )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    @app.get("/")
    def home(request: Request):
        if not request.state.user:
            return FileResponse(ASSETS / "login.html")
        return HTMLResponse(
            (ASSETS / "index.html")
            .read_text()
            .replace("<title>", f'<meta name="workspace" content="{request.state.stamp}"><title>', 1)
        )

    @app.get("/ranking/")
    def ranking(request: Request):
        return HTMLResponse(
            (ASSETS / "ranking" / "index.html")
            .read_text()
            .replace("<title>", f'<meta name="workspace" content="{request.state.stamp}"><title>', 1)
        )

    @app.get("/ranking/ranking.js")
    def ranking_script():
        return FileResponse(ASSETS / "ranking" / "ranking.js")

    @app.get("/ranking/ranking.css")
    def ranking_style():
        return FileResponse(ASSETS / "ranking" / "ranking.css")

    @app.get("/login.js")
    def script():
        return FileResponse(ASSETS / "login.js")

    @app.get("/style.css")
    def style():
        return FileResponse(ASSETS / "studio.css")

    @app.get("/account")
    def account(request: Request):
        u = request.state.user
        return {"name": u[1], "admin": bool(u[2]), "legacy": bool(u[3])} if u else {"name": None}

    @app.post("/register")
    @app.post("/login")
    def enter(body: Identity, request: Request, response: Response):
        name = body.name.strip().lower()
        pw = body.password.get_secret_value()
        if not re.fullmatch(r"[a-z0-9_-]{3,32}", name) or not 12 <= len(pw) <= 128:
            raise HTTPException(422, "账号限 3–32 位字母、数字、下划线或短横线，密码需 12–128 位。")
        with mutex:
            if len(failures) > 256:
                for old in [key for key, entries in failures.items() if time.monotonic() - entries[-1] >= 60]:
                    failures.pop(old)
                if len(failures) > 256:
                    raise HTTPException(429, "请稍后再试。")
            recent = [t for t in failures.get(name, []) if time.monotonic() - t < 60]
            if len(recent) >= 6:
                raise HTTPException(429, "请稍后再试。")
            failures[name] = recent + [time.monotonic()]
        with slots, closing(connection()) as conn, conn:
            if request.url.path == "/register":
                salt = secrets.token_bytes(16)
                uid = uuid4().hex
                try:
                    conn.execute(
                        "INSERT INTO users(uid,name,salt,pw) VALUES (?,?,?,?)",
                        (uid, name, salt, password_hash(pw, salt)),
                    )
                except sqlite3.IntegrityError as exc:
                    raise HTTPException(409, "此账号不可用。") from exc
            else:
                row = conn.execute("SELECT uid,salt,pw FROM users WHERE name=?", (name,)).fetchone()
                hashed = password_hash(pw, row[1] if row else bytes(16))
                if not row or not secrets.compare_digest(hashed, row[2]):
                    raise HTTPException(401, "账号或密码错误。")
                uid = row[0]
            token = secrets.token_urlsafe(32)
            conn.execute(
                "DELETE FROM sessions WHERE expires<=? OR token=?",
                (time.time(), digest(request.cookies.get(SESSION, ""))),
            )
            conn.execute(
                "INSERT INTO sessions(token,uid,expires) VALUES(?,?,?)", (digest(token), uid, time.time() + 43200)
            )
        with mutex:
            failures.pop(name, None)
        response.set_cookie(SESSION, token, httponly=True, samesite="strict", max_age=43200)
        response.delete_cookie("studio_owner")
        return {"name": name}

    @app.post("/logout")
    def logout(request: Request, response: Response):
        with closing(connection()) as conn, conn:
            conn.execute("DELETE FROM sessions WHERE token=?", (digest(request.cookies[SESSION]),))
        response.delete_cookie(SESSION)
        response.delete_cookie("studio_owner")
        return {"ok": True}

    @app.post("/personal")
    def personal(request: Request):
        with closing(connection()) as conn, conn:
            conn.execute("UPDATE sessions SET legacy=0 WHERE token=?", (digest(request.cookies[SESSION]),))
        return {"legacy": False}

    @app.post("/claim")
    def claim(request: Request):
        require(request)
        with closing(connection()) as conn, conn:
            try:
                conn.execute("UPDATE users SET admin=1 WHERE uid=?", (request.state.user[0],))
                conn.execute("UPDATE sessions SET legacy=1 WHERE token=?", (digest(request.cookies[SESSION]),))
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "本机工作区已有管理员。") from exc
        return {"admin": True}

    async def dispatch(scope, receive, send):
        uid, _, admin, legacy = scope["state"]["user"]
        admin = bool(admin and legacy)
        with mutex:
            key = (uid, admin)
            if key not in workspaces:
                directory = root if admin else root / "tenants" / uid
                workspaces[key] = create_app(directory, operator=require if admin else None, private=not admin)
            tenant = workspaces[key]
        await tenant(scope, receive, send)

    app.mount("/", dispatch)
    return app
