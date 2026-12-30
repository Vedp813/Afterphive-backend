import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Dict, Optional

from dotenv import load_dotenv

load_dotenv()

_IS_PROD_ENV = (os.getenv("ENVIRONMENT") or "development").strip().lower() == "production"
_RAW_JWT_SECRET = (
    os.getenv("JWT_SECRET")
    or os.getenv("SECRET_KEY_TO_REFRESH_RUNTIME_DF")
    or ""
).strip()
if _IS_PROD_ENV and (
    not _RAW_JWT_SECRET
    or _RAW_JWT_SECRET == "afterphive-dev-secret-change-in-production-2026"
):
    raise RuntimeError("A strong JWT_SECRET must be configured when ENVIRONMENT=production.")

JWT_SECRET = _RAW_JWT_SECRET or "afterphive-dev-secret-change-in-production-2026"
ACCESS_TOKEN_EXPIRE_SECONDS = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "10080")) * 60  # 7 days
REFRESH_TOKEN_EXPIRE_SECONDS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30")) * 86400  # 30 days
PBKDF2_ITERATIONS = 260_000


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    try:
        algo, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            int(iter_str),
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def create_jwt_token(
    user_id: str,
    email: str,
    token_type: str = "access",
    expires_in: Optional[int] = None,
    token_version: int = 0,
) -> str:
    now = int(time.time())
    ttl = expires_in or (
        ACCESS_TOKEN_EXPIRE_SECONDS if token_type == "access" else REFRESH_TOKEN_EXPIRE_SECONDS
    )
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "email": email,
        "identifier": email,
        "type": token_type,
        "ver": int(token_version),
        "iat": now,
        "exp": now + ttl,
        "iss": "afterphive",
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_jwt_token(token: str, expected_type: Optional[str] = "access") -> Dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    actual_sig = _b64url_decode(sig_b64)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid JWT signature")

    payload: Dict[str, Any] = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    now = int(time.time())
    if int(payload.get("exp", 0)) < now:
        raise ValueError("Token has expired")
    if expected_type and payload.get("type") != expected_type:
        raise ValueError(f"Expected {expected_type} token")
    return payload
