"""Password, JWT, Telegram signature, and bot-token cryptography helpers."""

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import parse_qsl

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from platform_app.settings import get_settings


_PASSWORD_HASHER = PasswordHasher()


class InvalidTelegramData(ValueError):
    """Raised when Telegram authentication data is invalid or expired."""


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user_id: int, expires_in: int = 7 * 24 * 3600) -> str:
    settings = get_settings()
    if not settings.jwt_secret_key:
        raise ValueError("JWT_SECRET_KEY must be configured")
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user_id), "iat": now, "exp": now + timedelta(seconds=expires_in)},
        settings.jwt_secret_key,
        algorithm="HS256",
    )


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    if not settings.jwt_secret_key:
        raise jwt.InvalidTokenError("JWT_SECRET_KEY is not configured")
    return jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"])


def _encryption_key() -> bytes:
    raw = get_settings().master_encryption_key
    if not raw:
        raise ValueError("MASTER_ENCRYPTION_KEY must be configured")
    if re.fullmatch(r"[0-9a-fA-F]{64}", raw):
        return bytes.fromhex(raw)
    padded = raw + "=" * (-len(raw) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded)
        if len(decoded) == 32:
            return decoded
    except (ValueError, base64.binascii.Error):
        pass
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_bot_token(token: str) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_encryption_key()).encrypt(nonce, token.encode("utf-8"), None)
    encode = lambda value: base64.urlsafe_b64encode(value).decode("ascii")
    return f"v1:{encode(nonce)}:{encode(ciphertext)}"


def decrypt_bot_token(value: str) -> str:
    try:
        version, nonce_text, ciphertext_text = value.split(":", 2)
        if version != "v1":
            raise ValueError("Unsupported encrypted token version")
        decode = lambda part: base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
        plaintext = AESGCM(_encryption_key()).decrypt(
            decode(nonce_text), decode(ciphertext_text), None
        )
        return plaintext.decode("utf-8")
    except Exception as exc:
        raise ValueError("Unable to decrypt bot token") from exc


def mask_bot_token(token: str) -> str:
    if ":" not in token:
        return token[:2] + "***" + token[-2:]
    bot_id, secret = token.split(":", 1)
    return f"{bot_id}:{secret[:3]}***...***{secret[-3:]}"


def _check_auth_date(value, max_age: int):
    try:
        auth_date = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidTelegramData("Invalid auth_date") from exc
    if abs(time.time() - auth_date) > max_age:
        raise InvalidTelegramData("Telegram authentication data expired")
    return auth_date


def verify_tma_init_data(init_data_raw: str, bot_token: str, max_age: int = 86400) -> dict:
    pairs = parse_qsl(init_data_raw, keep_blank_values=True)
    values = dict(pairs)
    received_hash = values.pop("hash", "")
    if not received_hash:
        raise InvalidTelegramData("Missing initData hash")
    check_string = chr(10).join(
        f"{key}={value}" for key, value in sorted(values.items())
    )
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not received_hash.isascii() or not hmac.compare_digest(expected, received_hash):
        raise InvalidTelegramData("Invalid initData signature")
    auth_date = _check_auth_date(values.get("auth_date"), max_age)
    try:
        user = json.loads(values["user"])
        tg_user_id = int(user["id"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise InvalidTelegramData("Invalid Telegram user data") from exc
    first_name = str(user.get("first_name") or "")
    last_name = str(user.get("last_name") or "")
    return {
        "tg_user_id": tg_user_id,
        "first_name": first_name,
        "last_name": last_name,
        "username": user.get("username"),
        "photo_url": user.get("photo_url"),
        "display_name": " ".join(part for part in (first_name, last_name) if part),
        "auth_date": auth_date,
        "start_param": values.get("start_param"),
    }


def verify_tg_widget_data(tg_data: dict, bot_token: str, max_age: int = 86400) -> dict:
    values = {key: value for key, value in tg_data.items()
              if key != "hash" and value is not None}
    received_hash = str(tg_data.get("hash") or "")
    if not received_hash:
        raise InvalidTelegramData("Missing Telegram Login Widget hash")
    check_string = chr(10).join(f"{key}={values[key]}" for key in sorted(values))
    secret_key = hashlib.sha256(bot_token.encode("utf-8")).digest()
    expected = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not received_hash.isascii() or not hmac.compare_digest(expected, received_hash):
        raise InvalidTelegramData("Invalid Telegram Login Widget signature")
    auth_date = _check_auth_date(values.get("auth_date"), max_age)
    try:
        tg_user_id = int(values["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidTelegramData("Invalid Telegram user id") from exc
    first_name = str(values.get("first_name") or "")
    last_name = str(values.get("last_name") or "")
    return {
        "tg_user_id": tg_user_id,
        "first_name": first_name,
        "last_name": last_name,
        "username": values.get("username"),
        "photo_url": values.get("photo_url"),
        "display_name": " ".join(part for part in (first_name, last_name) if part),
        "auth_date": auth_date,
        "start_param": None,
    }
