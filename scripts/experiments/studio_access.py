"""Local owner approval for model spending and loading trusted Python agents."""

import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

from fastapi import HTTPException
from fastapi import Request
from fastapi import Response
from pydantic import BaseModel
from pydantic import SecretStr

COOKIE = "studio_owner"
SESSION_TTL = 3600


class Pairing(BaseModel):
    code: SecretStr


def issue(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    code = secrets.token_urlsafe(24)
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as f:
        json.dump({"digest": hashlib.sha256(code.encode()).hexdigest(), "expires": time.time() + 300}, f)
    os.replace(f.name, directory / ".approval")
    return code


def install(app, directory):
    lock = threading.Lock()
    sessions = {}

    def session(request):
        return request.cookies.get(COOKIE), request.cookies.get("studio_session")

    def owner(request: Request):
        with lock:
            return sessions.get(session(request), 0) > time.monotonic()

    def require(request: Request):
        if not owner(request):
            raise HTTPException(401, "请先完成本机授权。")

    @app.get("/access")
    def status(request: Request):
        return {"owner": owner(request)}

    @app.post("/access")
    def approve(body: Pairing, response: Response, request: Request):
        digest = hashlib.sha256(body.code.get_secret_value().encode()).hexdigest()
        with lock:
            path = directory / ".approval"
            try:
                info = json.loads(path.read_text())
                if time.time() >= info["expires"] or not secrets.compare_digest(digest, info["digest"]):
                    raise ValueError
                path.unlink()
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise HTTPException(401, "授权码无效、已使用或已过期。") from exc
            token = secrets.token_urlsafe(32)
            sessions.clear()
            sessions[token, request.cookies.get("studio_session")] = time.monotonic() + SESSION_TTL
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=SESSION_TTL)
        return {"owner": True}

    @app.delete("/access")
    def revoke(request: Request, response: Response):
        with lock:
            sessions.pop(session(request), None)
        response.delete_cookie(COOKIE)
        return {"owner": False}

    return require
