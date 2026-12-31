"""Google sign-in once, then our own signed session cookie (httpOnly, Secure, SameSite=Lax).
Google's token is verified and thrown away; it is never stored."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, Response
from google.auth.exceptions import TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .config import get_settings

COOKIE = "gp_session"


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret.get_secret_value(), salt="session")


async def verify_google(credential: str) -> dict:
    s = get_settings()
    try:
        info = await asyncio.to_thread(id_token.verify_oauth2_token, credential, google_requests.Request(),
                                       s.google_client_id)
    except ValueError:
        raise HTTPException(401, "Google sign-in could not be verified.")
    except TransportError:
        raise HTTPException(503, "Google sign-in is unavailable right now. Try again in a minute.")
    if not info.get("email_verified"):
        raise HTTPException(401, "Your Google email is not verified.")
    return {"uid": info["sub"], "name": info.get("given_name") or info.get("name") or ""}


GUEST_DAYS = 365  # the trial count lives on this cookie, so it should outlast a normal session


def set_session(response: Response, user: dict):
    s = get_settings()
    days = GUEST_DAYS if user.get("guest") else s.session_days
    response.set_cookie(COOKIE, _serializer().dumps(user), max_age=days * 86400, httponly=True,
                        secure=s.cookie_secure, samesite="lax", path="/api")


def new_guest() -> dict:
    return {"uid": f"guest-{uuid.uuid4().hex}", "name": "", "guest": True}


def clear_session(response: Response):
    response.delete_cookie(COOKIE, path="/api")


def optional_user(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        user, signed_at = _serializer().loads(token, max_age=GUEST_DAYS * 86400, return_timestamp=True)
    except BadSignature:
        return None
    age = datetime.now(timezone.utc) - signed_at
    if not user.get("guest") and age > timedelta(days=get_settings().session_days):
        return None
    return user


def current_user(request: Request) -> dict:
    """A signed-in member or a trial guest."""
    user = optional_user(request)
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


def member_user(request: Request) -> dict:
    """Signed in with Google. Guests get a clear reason instead of a silent failure."""
    user = current_user(request)
    if user.get("guest"):
        raise HTTPException(403, "Sign in to save this to your account.")
    return user


def admin_user(request: Request) -> dict:
    user = current_user(request)
    admin = get_settings().admin_google_id
    if not admin or user["uid"] != admin:
        raise HTTPException(403, "Admins only.")
    return user
