"""Log in with a Sanad account.

Thiqa keeps no passwords and no accounts. It passes the login to Sanad, and
asks Sanad who a session belongs to. Browsers share cookies between the ports
of one address, so logging in to one app logs you in to both.
"""
import hashlib
import time

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel, Field

import sanad

router = APIRouter()
ASK_AGAIN = 10  # seconds. A deactivated account stops working here after this long.
WITHOUT_SANAD = 60 * 60  # if Sanad stops, people who are logged in can keep watching for an hour
SESSION_SECONDS = 8 * 60 * 60  # the same as in Sanad
OFFLINE = "Sanad is not running. Thiqa uses its accounts, so start Sanad first."

known = {}  # hash of a session: (user, when Sanad confirmed it)


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=8, max_length=200)


async def ask_sanad(method, path, session=None, body=None):
    cookies = {"session": session} if session else None
    async with httpx.AsyncClient(timeout=5, cookies=cookies) as client:
        return await client.request(method, sanad.URL + path, json=body)


def name_of(session):
    return hashlib.sha256(session.encode()).hexdigest()


async def current_user(session: str | None = Cookie(None)):
    if not session:
        raise HTTPException(401, "Please log in")
    key, now = name_of(session), time.monotonic()
    user, confirmed = known.get(key, (None, None))
    if user and now - confirmed < ASK_AGAIN:
        return user
    try:
        response = await ask_sanad("GET", "/me", session)
    except httpx.TransportError:
        if user and now - confirmed < WITHOUT_SANAD:
            return user
        raise HTTPException(503, OFFLINE)
    if response.status_code != 200:
        known.pop(key, None)
        raise HTTPException(401, "Please log in")
    for old in [k for k, (_, when) in known.items() if now - when > WITHOUT_SANAD]:
        del known[old]
    user = {field: response.json()[field] for field in ("username", "role")}
    known[key] = user, now
    return user


async def manager(user=Depends(current_user)):
    """Technicians can watch. Engineers and supervisors can also change things."""
    if user["role"] not in ("engineer", "supervisor"):
        raise HTTPException(403, "Only an engineer or a supervisor can do this")
    return user


@router.get("/login-status")
async def login_status():
    try:
        needs_setup = (await ask_sanad("GET", "/setup")).json()["needed"]
    except httpx.TransportError:
        return {"message": OFFLINE}
    return {"message": "Sanad has no accounts yet. Open Sanad and create the first one." if needs_setup else ""}


@router.post("/login")
async def log_in(login: Login, response: Response):
    try:
        answer = await ask_sanad("POST", "/login", body=login.model_dump())
    except httpx.TransportError:
        raise HTTPException(503, OFFLINE)
    if answer.status_code != 200:
        detail = answer.json().get("detail")
        raise HTTPException(answer.status_code, detail if isinstance(detail, str) else "Check the username and password")
    response.set_cookie("session", answer.cookies["session"], httponly=True, samesite="strict", max_age=SESSION_SECONDS)
    return answer.json()


@router.post("/logout")
async def log_out(response: Response, session: str | None = Cookie(None)):
    if session:
        known.pop(name_of(session), None)
        try:
            await ask_sanad("POST", "/logout", session)
        except httpx.TransportError:
            raise HTTPException(503, "Sanad is not running, so it cannot end your session.")
    response.delete_cookie("session")
    return {"ok": True}


@router.get("/me")
async def me(user=Depends(current_user)):
    return {**user, "sanad": sanad.URL}
