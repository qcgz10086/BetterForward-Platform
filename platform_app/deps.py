"""FastAPI authentication and ownership dependencies."""

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from platform_app.db import connection
from platform_app.security import decode_access_token


bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
):
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    with connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="User not found")
    user = dict(row)
    if not user["is_active"]:
        raise HTTPException(status_code=403, detail="Account is disabled")
    return user


def require_admin(current_user=Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
    return current_user


def get_owned_bot(bot_id: int, current_user=Depends(get_current_user)):
    with connection() as conn:
        row = conn.execute("SELECT * FROM tenant_bots WHERE id = ?", (bot_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Bot not found")
    bot = dict(row)
    if current_user["role"] != "admin" and bot["owner_id"] != current_user["id"]:
        raise HTTPException(status_code=404, detail="Bot not found")
    return bot
