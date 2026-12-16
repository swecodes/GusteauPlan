"""Google sign-in once, then our own signed session cookie (httpOnly, Secure, SameSite=Lax).
Google's token is verified and thrown away; it is never stored."""
import asyncio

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


def set_session(response: Response, user: dict):
    s = get_settings()
    response.set_cookie(COOKIE, _serializer().dumps(user), max_age=s.session_days * 86400, httponly=True,
                        secure=s.cookie_secure, samesite="lax", path="/api")


def clear_session(response: Response):
    response.delete_cookie(COOKIE, path="/api")


def current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Please sign in.")
    try:
        return _serializer().loads(token, max_age=get_settings().session_days * 86400)
    except BadSignature:
        raise HTTPException(401, "Your session expired. Please sign in again.")


def admin_user(request: Request) -> dict:
    user = current_user(request)
    admin = get_settings().admin_google_id
    if not admin or user["uid"] != admin:
        raise HTTPException(403, "Admins only.")
    return user
