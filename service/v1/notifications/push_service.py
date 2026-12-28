import asyncio
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import jwt

from config.db.mongo_db import users_collection
from config.log.logger import logger
from service.v1.realtime.ws_manager import ws_manager

_oauth_token_cache: Tuple[str, float] = ("", 0.0)


def should_notify_direct_member(conv: Dict[str, Any], member_id: str) -> bool:
    muted = {str(x) for x in (conv.get("muted_user_ids") or [])}
    return member_id not in muted


def should_notify_group_member(
    conv: Dict[str, Any],
    member_id: str,
    is_plan_or_waitlist: bool,
) -> bool:
    """
    Default noise control for Group Squads:
    - Muted users get 0 pushes.
    - Meetup Plans & Waitlist Auto-Promotions notify all non-muted members by default.
    - Casual text chatter only notifies members who opted into 'all' alerts for that squad.
    """
    muted = {str(x) for x in (conv.get("muted_user_ids") or [])}
    if member_id in muted:
        return False
    if is_plan_or_waitlist:
        return True
    all_alerts = {str(x) for x in (conv.get("all_alerts_user_ids") or [])}
    return member_id in all_alerts


def _load_service_account() -> Optional[Dict[str, Any]]:
    raw_json = (os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON") or "").strip()
    if not raw_json:
        sa_path = (os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH") or "").strip()
        if sa_path and os.path.isfile(sa_path):
            try:
                with open(sa_path, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            except Exception as exc:
                logger.warning(f"Failed reading FIREBASE_SERVICE_ACCOUNT_PATH: {exc}")
        return None
    try:
        return json.loads(raw_json, strict=False)
    except Exception as exc:
        logger.warning(f"Invalid FIREBASE_SERVICE_ACCOUNT_JSON format: {exc}")
        return None


def _get_fcm_access_token_sync(sa: Dict[str, Any]) -> Optional[str]:
    global _oauth_token_cache
    now_ts = time.time()
    if _oauth_token_cache[0] and _oauth_token_cache[1] > now_ts + 60:
        return _oauth_token_cache[0]

    client_email = sa.get("client_email")
    private_key = sa.get("private_key")
    token_uri = sa.get("token_uri") or "https://oauth2.googleapis.com/token"
    if not client_email or not private_key:
        return None

    assertion = jwt.encode(
        {
            "iss": client_email,
            "scope": "https://www.googleapis.com/auth/firebase.messaging",
            "aud": token_uri,
            "iat": int(now_ts),
            "exp": int(now_ts) + 3600,
        },
        private_key,
        algorithm="RS256",
    )
    body = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        token_uri,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
        token = str(payload.get("access_token") or "")
        expires_in = int(payload.get("expires_in") or 3500)
        if token:
            _oauth_token_cache = (token, now_ts + expires_in)
            return token
    return None


def _send_fcm_http_v1_sync(
    sa: Dict[str, Any],
    device_token: str,
    title: str,
    body: str,
    data: Dict[str, str],
) -> Tuple[bool, bool]:
    """Returns (delivered, should_remove_stale_token)."""
    project_id = sa.get("project_id") or os.getenv("FIREBASE_PROJECT_ID") or "awalk-145dc"
    access_token = _get_fcm_access_token_sync(sa)
    if not access_token:
        return (False, False)

    url = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
    message_payload = {
        "message": {
            "token": device_token,
            "notification": {"title": title, "body": body},
            "data": {str(k): str(v) for k, v in data.items()},
            "android": {
                "priority": "high",
                "notification": {"sound": "default"},
            },
            "apns": {
                "payload": {"aps": {"sound": "default"}},
            },
        }
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(message_payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return (200 <= resp.status < 300, False)
    except urllib.error.HTTPError as err:
        if err.code in (404, 410):
            return (False, True)
        try:
            err_body = err.read().decode("utf-8")
            if "UNREGISTERED" in err_body:
                return (False, True)
        except Exception:
            pass
        return (False, False)
    except Exception:
        return (False, False)


async def _dispatch_notification_async(
    user_id: str,
    title: str,
    body: str,
    data: Dict[str, str],
) -> None:
    try:
        # 1. Instant real-time user-channel WebSocket notification (works with 0 cloud credentials!)
        await ws_manager.send_to_user(
            user_id,
            {
                "event": "notification",
                "data": {
                    "title": title,
                    "body": body,
                    **data,
                },
            },
        )

        # 2. Remote Firebase Cloud Messaging HTTP v1 push (for locked / backgrounded phones)
        user_doc = await users_collection.find_one({"id": user_id})
        if not user_doc or user_doc.get("is_demo"):
            return
        tokens: List[str] = [str(t) for t in (user_doc.get("fcm_tokens") or []) if str(t).strip()]
        if not tokens:
            return

        sa = _load_service_account()
        if not sa:
            return

        stale_tokens: List[str] = []
        for tok in tokens:
            _, is_stale = await asyncio.to_thread(
                _send_fcm_http_v1_sync, sa, tok, title, body, data
            )
            if is_stale:
                stale_tokens.append(tok)

        if stale_tokens:
            for st in stale_tokens:
                await users_collection.update_one(
                    {"id": user_id},
                    {"$pull": {"fcm_tokens": st}},
                )
    except Exception as exc:
        logger.debug(f"Push dispatch skipped for {user_id}: {exc}")


def notify_user(
    user_id: str,
    title: str,
    body: str,
    data: Optional[Dict[str, str]] = None,
) -> None:
    """Fire-and-forget push & real-time notification so API responses stay fast."""
    if not user_id or user_id.startswith("demo_"):
        return
    clean_data = {str(k): str(v) for k, v in (data or {}).items()}
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_dispatch_notification_async(user_id, title, body, clean_data))
    except RuntimeError:
        pass
