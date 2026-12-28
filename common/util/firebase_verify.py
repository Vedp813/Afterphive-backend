import os
import re
import time
from typing import Any, Dict, Tuple

import httpx
import jwt
from cryptography.x509 import load_pem_x509_certificate
from dotenv import load_dotenv
from fastapi import HTTPException, status

load_dotenv()

FIREBASE_PROJECT_ID = (os.getenv("FIREBASE_PROJECT_ID") or "awalk-145dc").strip()
GOOGLE_SECURETOKEN_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)

# In-memory cache of Google's rotating public X.509 certs: (certs_dict, expires_epoch)
_cert_cache: Tuple[Dict[str, str], float] = ({}, 0.0)


async def _fetch_google_public_certs() -> Dict[str, str]:
    global _cert_cache
    certs, expires_at = _cert_cache
    now = time.time()
    if certs and now < expires_at:
        return certs

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(GOOGLE_SECURETOKEN_CERTS_URL)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        if certs:
            return certs
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to reach Google certificate service: {exc}",
        ) from exc

    ttl = 3600
    cache_ctrl = resp.headers.get("cache-control", "")
    match = re.search(r"max-age=(\d+)", cache_ctrl)
    if match:
        ttl = max(300, int(match.group(1)))

    fresh_certs: Dict[str, str] = resp.json()
    _cert_cache = (fresh_certs, now + ttl)
    return fresh_certs


async def verify_firebase_id_token(id_token: str) -> Dict[str, Any]:
    """
    Verify a Firebase Auth RS256 ID token (from Google Sign-In or Firebase Email Auth)
    using Google's public X.509 certificates — zero private service-account key required!
    """
    if not FIREBASE_PROJECT_ID:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="FIREBASE_PROJECT_ID is not configured on this server.",
        )

    token = (id_token or "").strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Firebase ID token.",
        )

    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not kid:
            raise ValueError("Missing 'kid' in token header")

        certs = await _fetch_google_public_certs()
        cert_pem = certs.get(kid)
        if not cert_pem:
            # Force one cache refresh in case Google rotated keys
            global _cert_cache
            _cert_cache = ({}, 0.0)
            certs = await _fetch_google_public_certs()
            cert_pem = certs.get(kid)
        if not cert_pem:
            raise ValueError("Unknown Google signing key ID")

        cert = load_pem_x509_certificate(cert_pem.encode("utf-8"))
        decoded: Dict[str, Any] = jwt.decode(
            token,
            cert.public_key(),
            algorithms=["RS256"],
            audience=FIREBASE_PROJECT_ID,
            issuer=f"https://securetoken.google.com/{FIREBASE_PROJECT_ID}",
        )
        if not decoded.get("sub"):
            raise ValueError("Empty subject in Firebase token")
        return decoded
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired Firebase ID token: {exc}",
        ) from exc
