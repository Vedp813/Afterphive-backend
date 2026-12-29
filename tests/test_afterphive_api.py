import os
import unittest
from datetime import datetime, timedelta, timezone

# Force clean in-memory DB & no external Redis for deterministic tests
os.environ["MONGODB_URI"] = "memory"
os.environ["REDIS_URL"] = ""
os.environ["JWT_SECRET"] = "test-secret-afterphive-2026-key"
os.environ["SEED_DEMO_PROFILES"] = "true"

from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402


class TestAfterPhiveBackend(unittest.TestCase):
    def test_full_matching_groups_and_realtime_chat_flow(self) -> None:
        with TestClient(app) as client:
            # 1. Health, Security Headers & Hobby Catalog
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["status"], "healthy")
            self.assertEqual(health.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(health.headers.get("X-Frame-Options"), "DENY")

            catalog = client.get("/api/v1/hobbies")
            self.assertEqual(catalog.status_code, 200)
            self.assertGreaterEqual(len(catalog.json()["categories"]), 4)

            # 2. Register User A (Ved) and User B (Neha) + un-matched Stranger C
            reg_a = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "ved@afterphive.app",
                    "password": "password123",
                    "name": "Ved",
                    "city": "blr · Indiranagar",
                    "hobbies": ["badminton", "Evening Walk", "Pickleball"],
                },
            )
            self.assertEqual(reg_a.status_code, 201, reg_a.text)
            self.assertEqual(reg_a.json()["user"]["city"], "Bengaluru · Indiranagar")
            self.assertIn("Badminton", reg_a.json()["user"]["hobbies"])
            token_a = reg_a.json()["access_token"]
            uid_a = reg_a.json()["user"]["id"]
            headers_a = {"Authorization": f"Bearer {token_a}"}

            # Brand-new account must have 0 pre-populated un-consented matches!
            initial_matches_a = client.get("/api/v1/discover/matches", headers=headers_a)
            self.assertEqual(initial_matches_a.json()["count"], 0)

            reg_b = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "neha@afterphive.app",
                    "password": "password123",
                    "name": "Neha",
                    "city": "Bengaluru · Indiranagar",
                    "bio": "Intermediate doubles badminton & golden-hour park walks after 6 PM!",
                    "hobbies": ["Badminton", "Evening Walk", "Chess"],
                },
            )
            self.assertEqual(reg_b.status_code, 201, reg_b.text)
            token_b = reg_b.json()["access_token"]
            uid_b = reg_b.json()["user"]["id"]
            headers_b = {"Authorization": f"Bearer {token_b}"}

            reg_stranger = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "stranger.spam@afterphive.app",
                    "password": "password123",
                    "name": "AaravQA",
                    "city": "Bengaluru · Indiranagar",
                    "bio": "",
                    "hobbies": ["badminton", "Extreme_Ultra_Long_After_Five_Evening_Activity"],
                },
            )
            self.assertEqual(reg_stranger.status_code, 201)
            uid_stranger = reg_stranger.json()["user"]["id"]
            # Custom hobby is normalized & capped at <= 28 chars
            for h in reg_stranger.json()["user"]["hobbies"]:
                self.assertLessEqual(len(h), 28)

            # 3. Profile update & custom hobby tag
            patch_a = client.patch(
                "/api/v1/profile/me",
                headers=headers_a,
                json={
                    "bio": "Free after 6 PM for badminton doubles or sunset walks!",
                    "hobbies": ["Badminton", "Evening Walk", "frisbee"],
                    "skill_level": "Intermediate",
                },
            )
            self.assertEqual(patch_a.status_code, 200)
            self.assertIn("Frisbee", patch_a.json()["hobbies"])

            # 4. Discovery feed: complete Neha profile outranks 0-bio AaravQA (whose match_score <= 66)
            feed_a = client.get("/api/v1/discover/feed?hobby=Badminton", headers=headers_a)
            self.assertEqual(feed_a.status_code, 200)
            feed_items = feed_a.json()["items"]
            neha_idx = next((i for i, c in enumerate(feed_items) if c["id"] == uid_b), None)
            stranger_idx = next((i for i, c in enumerate(feed_items) if c["id"] == uid_stranger), None)
            self.assertIsNotNone(neha_idx)
            self.assertIsNotNone(stranger_idx)
            self.assertLess(neha_idx, stranger_idx)
            self.assertGreaterEqual(feed_items[neha_idx]["match_score"], 75)
            self.assertLessEqual(feed_items[stranger_idx]["match_score"], 66)

            # 5. Test Pass (must NOT deduct from 10 daily likes!) + Free Rewind
            pass_res = client.post(
                "/api/v1/discover/swipe",
                headers=headers_a,
                json={"target_user_id": uid_b, "action": "pass"},
            )
            self.assertEqual(pass_res.status_code, 200)
            self.assertFalse(pass_res.json()["matched"])
            self.assertEqual(pass_res.json()["daily_likes_remaining"], 10)

            rewind_res = client.post("/api/v1/discover/rewind", headers=headers_a)
            self.assertEqual(rewind_res.status_code, 200)
            self.assertTrue(rewind_res.json()["rewound"])
            self.assertEqual(rewind_res.json()["restored_profile"]["id"], uid_b)

            # 6. Ved sends a Spark Invite to Neha (deducts 1 daily like -> 9 remaining!) -> Neha swipes right -> Match!
            spark_a = client.post(
                "/api/v1/discover/swipe",
                headers=headers_a,
                json={
                    "target_user_id": uid_b,
                    "action": "spark",
                    "note": "Hey Neha! Badminton at 6:30 PM today?",
                    "hobby_focus": "Badminton",
                },
            )
            self.assertEqual(spark_a.status_code, 200)
            self.assertFalse(spark_a.json()["matched"])
            self.assertEqual(spark_a.json()["daily_likes_remaining"], 9)

            likes_b = client.get("/api/v1/discover/likes-you", headers=headers_b)
            self.assertEqual(likes_b.status_code, 200)
            ved_incoming = next((x for x in likes_b.json()["items"] if x["id"] == uid_a), None)
            self.assertIsNotNone(ved_incoming)
            self.assertEqual(
                ved_incoming["incoming_spark_note"],
                "Hey Neha! Badminton at 6:30 PM today?",
            )

            like_b = client.post(
                "/api/v1/discover/swipe",
                headers=headers_b,
                json={"target_user_id": uid_a, "action": "like"},
            )
            self.assertEqual(like_b.status_code, 200)
            self.assertTrue(like_b.json()["matched"])
            self.assertEqual(like_b.json()["daily_likes_remaining"], 10)
            dm_conv_id = like_b.json()["conversation_id"]
            self.assertTrue(dm_conv_id.startswith("dm_"))

            # 7. Check 1-on-1 Chat has the Spark note + propose an interactive Meetup Plan card + RSVP!
            msgs_dm = client.get(f"/api/v1/chats/{dm_conv_id}/messages", headers=headers_b)
            self.assertEqual(msgs_dm.status_code, 200)
            self.assertEqual(len(msgs_dm.json()["items"]), 1)
            self.assertIn("Badminton at 6:30 PM", msgs_dm.json()["items"][0]["text"])

            tonight_dt = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            plan_msg = client.post(
                f"/api/v1/chats/{dm_conv_id}/messages",
                headers=headers_b,
                json={
                    "message_type": "plan",
                    "client_message_id": "plan-uuid-001",
                    "plan": {
                        "hobby": "Badminton",
                        "title": "Evening Rally",
                        "starts_at": tonight_dt,
                        "location_text": "Indiranagar Smash Court",
                    },
                },
            )
            self.assertEqual(plan_msg.status_code, 201)
            plan_msg_id = plan_msg.json()["id"]
            short_code = plan_msg.json()["plan"]["short_code"]
            self.assertTrue(len(short_code) >= 6)
            self.assertEqual(plan_msg.json()["plan"]["rsvp_user_ids"], [uid_b])

            # Client idempotency check: retrying same client_message_id does not duplicate
            plan_msg_dup = client.post(
                f"/api/v1/chats/{dm_conv_id}/messages",
                headers=headers_b,
                json={
                    "message_type": "plan",
                    "client_message_id": "plan-uuid-001",
                    "plan": {
                        "hobby": "Badminton",
                        "title": "Evening Rally",
                        "starts_at": tonight_dt,
                        "location_text": "Indiranagar Smash Court",
                    },
                },
            )
            self.assertEqual(plan_msg_dup.json()["id"], plan_msg_id)

            rsvp_a = client.post(
                f"/api/v1/chats/{dm_conv_id}/messages/{plan_msg_id}/rsvp",
                headers=headers_a,
            )
            self.assertEqual(rsvp_a.status_code, 200)
            self.assertIn(uid_a, rsvp_a.json()["plan"]["rsvp_user_ids"])
            self.assertIn(uid_b, rsvp_a.json()["plan"]["rsvp_user_ids"])

            # 8. Real-time WebSocket chat test on 1-on-1 room
            with client.websocket_connect(f"/ws/chat/{dm_conv_id}?token={token_a}") as ws_a:
                with client.websocket_connect(f"/ws/chat/{dm_conv_id}?token={token_b}") as ws_b:
                    ws_a.send_json({"action": "message", "text": "See you at Court 2!"})
                    evt_b = ws_b.receive_json()
                    self.assertEqual(evt_b["event"], "message_created")
                    self.assertEqual(evt_b["data"]["text"], "See you at Court 2!")

            # 9. Public Hobby Group Squads & Opt-In Mutual-Match Group Consent!
            groups_res = client.get("/api/v1/groups", headers=headers_a)
            self.assertEqual(groups_res.status_code, 200)
            self.assertGreaterEqual(groups_res.json()["count"], 4)
            first_group_id = groups_res.json()["items"][0]["id"]

            join_res = client.post(f"/api/v1/groups/{first_group_id}/join", headers=headers_a)
            self.assertEqual(join_res.status_code, 200)
            self.assertTrue(join_res.json()["is_member"])

            # Attempt to invite both mutual-match Neha (uid_b) AND un-matched stranger (uid_stranger)
            new_grp = client.post(
                "/api/v1/groups",
                headers=headers_a,
                json={
                    "title": "Indiranagar 7 PM Walkers",
                    "hobby": "Evening Walk",
                    "city": "Bengaluru · Indiranagar",
                    "description": "45-min evening walk & talk!",
                    "starts_at": tonight_dt,
                    "recurrence_rule": "Weekdays",
                    "venue_name": "Indiranagar Park Gate",
                    "is_public": True,
                    "member_ids": [uid_b, uid_stranger],
                },
            )
            self.assertEqual(new_grp.status_code, 201)
            # Creator only until invitee accepts; un-matched stranger is rejected from invites!
            self.assertEqual(new_grp.json()["member_count"], 1)
            self.assertEqual(new_grp.json()["pending_invited_ids"], [uid_b])

            pending_b = client.get("/api/v1/groups/invites/pending", headers=headers_b)
            self.assertEqual(pending_b.status_code, 200)
            self.assertEqual(pending_b.json()["count"], 1)
            inv_id = pending_b.json()["items"][0]["id"]

            accept_b = client.post(
                f"/api/v1/groups/invites/{inv_id}/respond",
                headers=headers_b,
                json={"accept": True},
            )
            self.assertEqual(accept_b.status_code, 200)
            self.assertTrue(accept_b.json()["accepted"])
            self.assertEqual(accept_b.json()["conversation"]["member_count"], 2)

            # 10. Firebase RS256 X.509 Google Sign-In verification + account linking!
            import datetime as dt
            import jwt
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.x509.oid import NameOID
            import common.util.firebase_verify as fb_mod

            private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "firebase-test")])
            now_utc = dt.datetime.now(dt.timezone.utc)
            cert = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(issuer)
                .public_key(private_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now_utc - dt.timedelta(minutes=5))
                .not_valid_after(now_utc + dt.timedelta(hours=1))
                .sign(private_key, hashes.SHA256())
            )
            cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("utf-8")
            fb_mod._cert_cache = ({"test-kid-1": cert_pem}, now_utc.timestamp() + 3600)

            fb_id_token = jwt.encode(
                {
                    "iss": f"https://securetoken.google.com/{fb_mod.FIREBASE_PROJECT_ID}",
                    "aud": fb_mod.FIREBASE_PROJECT_ID,
                    "sub": "firebase_google_uid_ved",
                    "user_id": "firebase_google_uid_ved",
                    "email": "ved@afterphive.app",
                    "name": "Ved Patel",
                    "iat": int(now_utc.timestamp()),
                    "exp": int(now_utc.timestamp()) + 1800,
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "test-kid-1"},
            )

            fb_res = client.post(
                "/api/v1/auth/firebase",
                json={"id_token": fb_id_token, "city": "Bengaluru"},
            )
            self.assertEqual(fb_res.status_code, 200, fb_res.text)
            self.assertEqual(fb_res.json()["user"]["id"], uid_a)

    def test_cities_photos_guest_upgrade_waitlist_and_notifications(self) -> None:
        with TestClient(app) as client:
            cities_res = client.get("/api/v1/cities?q=Toronto")
            self.assertEqual(cities_res.status_code, 200)
            self.assertTrue(any(c["city"] == "Toronto" for c in cities_res.json()["items"]))

            guest_res = client.post("/api/v1/auth/guest", json={})
            self.assertEqual(guest_res.status_code, 201)
            guest_token = guest_res.json()["access_token"]
            guest_id = guest_res.json()["user"]["id"]
            self.assertTrue(guest_res.json()["user"]["is_guest"])
            guest_headers = {
                "Authorization": f"Bearer {guest_token}",
                "X-Timezone-Offset-Minutes": "330",
            }

            tiny_jpeg = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA=="
            patch_guest = client.patch(
                "/api/v1/profile/me",
                headers=guest_headers,
                json={
                    "city": "Pune · Koregaon Park",
                    "hobbies": ["Pickleball", "Volleyball"],
                    "photos": [tiny_jpeg],
                },
            )
            self.assertEqual(patch_guest.status_code, 200)
            self.assertEqual(patch_guest.json()["photos"], [tiny_jpeg])

            feed_res = client.get("/api/v1/discover/feed?limit=40", headers=guest_headers)
            self.assertEqual(feed_res.status_code, 200)
            self.assertIn("next_reset_at", feed_res.json())
            self.assertGreater(feed_res.json()["seconds_until_reset"], 0)
            items = feed_res.json()["items"]
            pune_idx = next(i for i, c in enumerate(items) if "Pune" in c["city"])
            mumbai_idx = next(i for i, c in enumerate(items) if "Mumbai" in c["city"])
            toronto_idx = next(i for i, c in enumerate(items) if "Toronto" in c["city"])
            self.assertLess(pune_idx, mumbai_idx)
            self.assertLess(mumbai_idx, toronto_idx)

            target_demo_id = items[0]["id"]
            guest_pass = client.post(
                "/api/v1/discover/swipe",
                headers=guest_headers,
                json={"target_user_id": target_demo_id, "action": "pass"},
            )
            self.assertEqual(guest_pass.status_code, 200)

            guest_like = client.post(
                "/api/v1/discover/swipe",
                headers=guest_headers,
                json={"target_user_id": items[1]["id"], "action": "like"},
            )
            self.assertEqual(guest_like.status_code, 403)

            upgraded_res = client.post(
                "/api/v1/auth/register",
                headers=guest_headers,
                json={
                    "email": "upgraded.pune@afterphive.app",
                    "password": "password123",
                    "name": "Aarush Pune",
                },
            )
            self.assertEqual(upgraded_res.status_code, 201, upgraded_res.text)
            self.assertEqual(upgraded_res.json()["user"]["id"], guest_id)
            self.assertFalse(upgraded_res.json()["user"]["is_guest"])
            self.assertEqual(upgraded_res.json()["user"]["city"], "Pune · Koregaon Park")
            self.assertEqual(upgraded_res.json()["user"]["hobbies"], ["Pickleball", "Volleyball"])
            self.assertEqual(upgraded_res.json()["user"]["photos"], [tiny_jpeg])
            u1_headers = {"Authorization": f"Bearer {upgraded_res.json()['access_token']}"}

            compatible_demo = next(c for c in items if c["shared_hobbies"])
            upgraded_like = client.post(
                "/api/v1/discover/swipe",
                headers=u1_headers,
                json={"target_user_id": compatible_demo["id"], "action": "like"},
            )
            self.assertEqual(upgraded_like.status_code, 200)
            self.assertTrue(upgraded_like.json()["matched"])
            new_dm_id = upgraded_like.json()["conversation_id"]
            dm_msgs = client.get(f"/api/v1/chats/{new_dm_id}/messages", headers=u1_headers)
            self.assertEqual(len(dm_msgs.json()["items"]), 0)
            matches_u1 = client.get("/api/v1/discover/matches", headers=u1_headers).json()["items"]
            self.assertEqual(sum(1 for m in matches_u1 if m["has_messages"] is False), 1)

            # Meetup Plan Spot Cap (2 spots) + Auto-Waitlist Promotion!
            u2 = client.post(
                "/api/v1/auth/register",
                json={"email": "p2@afterphive.app", "password": "password123", "name": "Player Two", "hobbies": ["Badminton"]},
            ).json()
            u3 = client.post(
                "/api/v1/auth/register",
                json={"email": "p3@afterphive.app", "password": "password123", "name": "Player Three", "hobbies": ["Badminton"]},
            ).json()
            u2_headers = {"Authorization": f"Bearer {u2['access_token']}"}
            u3_headers = {"Authorization": f"Bearer {u3['access_token']}"}

            grp = client.post(
                "/api/v1/groups",
                headers=u1_headers,
                json={
                    "title": "Pune Singles Rally",
                    "hobby": "Badminton",
                    "city": "Pune",
                    "description": "Quick spot-cap test",
                    "starts_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
                    "venue_name": "Koregaon Court",
                    "is_public": True,
                },
            ).json()
            gid = grp["id"]
            client.post(f"/api/v1/groups/{gid}/join", headers=u2_headers)
            client.post(f"/api/v1/groups/{gid}/join", headers=u3_headers)

            plan_created = client.post(
                f"/api/v1/chats/{gid}/messages",
                headers=u1_headers,
                json={
                    "message_type": "plan",
                    "plan": {
                        "hobby": "Badminton",
                        "title": "1v1 Court 1",
                        "starts_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
                        "location_text": "Koregaon Court",
                        "max_spots": 2,
                    },
                },
            )
            self.assertEqual(plan_created.status_code, 201)
            pmid = plan_created.json()["id"]

            r2 = client.post(f"/api/v1/chats/{gid}/messages/{pmid}/rsvp", headers=u2_headers)
            self.assertEqual(len(r2.json()["plan"]["rsvp_user_ids"]), 2)
            r3 = client.post(f"/api/v1/chats/{gid}/messages/{pmid}/rsvp", headers=u3_headers)
            self.assertEqual(r3.json()["plan"]["waitlist_user_ids"], [u3["user"]["id"]])
            r2_cancel = client.post(f"/api/v1/chats/{gid}/messages/{pmid}/rsvp", headers=u2_headers)
            self.assertIn(u3["user"]["id"], r2_cancel.json()["plan"]["rsvp_user_ids"])

    def test_v2_beacons_game_pass_vouch_ugc_read_cursors_and_account_lifecycle(self) -> None:
        with TestClient(app) as client:
            u1 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "v2.host@afterphive.app",
                    "password": "password123",
                    "name": "Host Kiran",
                    "city": "Bengaluru · Indiranagar",
                    "bio": "Doubles badminton organizer every Tuesday & Thursday evening!",
                    "hobbies": ["Badminton", "Pickleball"],
                },
            ).json()
            u2 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "v2.player@afterphive.app",
                    "password": "password123",
                    "name": "Player Sana",
                    "city": "Bengaluru · Indiranagar",
                    "bio": "Intermediate badminton player free after 5:30 PM!",
                    "hobbies": ["Badminton"],
                },
            ).json()
            h1 = {"Authorization": f"Bearer {u1['access_token']}", "X-Timezone-Offset-Minutes": "330"}
            h2 = {"Authorization": f"Bearer {u2['access_token']}", "X-Timezone-Offset-Minutes": "330"}

            # 1. Free Tonight Flare & Tonight Beacons
            flare_res = client.post(
                "/api/v1/profile/free-tonight",
                headers=h2,
                json={"active": True, "activity": "Badminton"},
            )
            self.assertEqual(flare_res.status_code, 200)
            self.assertTrue(flare_res.json()["is_free_tonight"])
            self.assertIn("Badminton", flare_res.json()["free_tonight_text"])

            tonight_res = client.get("/api/v1/discover/tonight", headers=h1)
            self.assertEqual(tonight_res.status_code, 200)
            self.assertGreaterEqual(len(tonight_res.json()["beacons"]), 1)
            self.assertTrue(any(p["id"] == u2["user"]["id"] for p in tonight_res.json()["free_players"]))

            # 2. Viral Game Pass HTML OpenGraph Preview & 1-Tap Beacon RSVP
            first_beacon = tonight_res.json()["beacons"][0]
            short_code = first_beacon["short_code"]
            html_page = client.get(f"/plan/{short_code}")
            self.assertEqual(html_page.status_code, 200)
            self.assertIn('property="og:title"', html_page.text)
            self.assertIn(f"afterphive://plan/{short_code}", html_page.text)

            rsvp_pass = client.post(f"/api/v1/plans/{short_code}/rsvp", headers=h1)
            self.assertEqual(rsvp_pass.status_code, 200)
            self.assertIn(u1["user"]["id"], rsvp_pass.json()["message"]["plan"]["rsvp_user_ids"])

            # 3. Post-Game 'GG' Show-Up Vouch Streak on a 4-spot Doubles Plan where both u1 and u2 are confirmed!
            conv_id = first_beacon["conversation_id"]
            vouch_plan = client.post(
                f"/api/v1/chats/{conv_id}/messages",
                headers=h1,
                json={
                    "message_type": "plan",
                    "plan": {
                        "hobby": "Badminton",
                        "title": "Court 3 Doubles Check-In",
                        "starts_at": (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat(),
                        "location_text": "Smash Arena Court 3",
                        "max_spots": 4,
                    },
                },
            ).json()
            msg_id = vouch_plan["id"]
            client.post(f"/api/v1/chats/{conv_id}/messages/{msg_id}/rsvp", headers=h2)
            vouch_res = client.post(
                f"/api/v1/chats/{conv_id}/messages/{msg_id}/vouch",
                headers=h1,
                json={"attended_user_ids": [u2["user"]["id"]]},
            )
            self.assertEqual(vouch_res.status_code, 200, vouch_res.text)
            self.assertEqual(vouch_res.json()["awarded_count"], 1)
            # Duplicate vouch on same plan must NOT double-increment!
            vouch_dup = client.post(
                f"/api/v1/chats/{conv_id}/messages/{msg_id}/vouch",
                headers=h1,
                json={"attended_user_ids": [u2["user"]["id"]]},
            )
            self.assertEqual(vouch_dup.json()["awarded_count"], 0)
            u2_profile = client.get("/api/v1/profile/me", headers=h2).json()
            self.assertEqual(u2_profile["verified_meetups_count"], 1)
            self.assertEqual(u2_profile["reliability_label"], "1 Meetup · 100% Show-Up")

            # 4. Read Cursors & UGC Message/Group Moderation
            spam_msg = client.post(
                f"/api/v1/chats/{conv_id}/messages",
                headers=h2,
                json={"text": "Spammy link message"},
            ).json()
            chats_u1 = client.get("/api/v1/chats", headers=h1).json()["items"]
            target_conv = next(c for c in chats_u1 if c["id"] == conv_id)
            self.assertGreaterEqual(target_conv["unread_count"], 1)

            client.post(f"/api/v1/chats/{conv_id}/read", headers=h1)
            chats_u1_after = client.get("/api/v1/chats", headers=h1).json()["items"]
            target_conv_after = next(c for c in chats_u1_after if c["id"] == conv_id)
            self.assertEqual(target_conv_after["unread_count"], 0)

            rep_msg = client.post(
                "/api/v1/safety/report",
                headers=h1,
                json={
                    "target_type": "message",
                    "target_id": spam_msg["id"],
                    "conversation_id": conv_id,
                    "reason": "Spam",
                },
            )
            self.assertEqual(rep_msg.status_code, 200)
            # Reported message is immediately hidden from reporter's view!
            msgs_after_report = client.get(f"/api/v1/chats/{conv_id}/messages", headers=h1).json()["items"]
            self.assertFalse(any(m["id"] == spam_msg["id"] for m in msgs_after_report))

            # 5. Forgot Password -> Reset Password -> Delete Account
            forgot = client.post(
                "/api/v1/auth/forgot-password",
                json={"email": "v2.player@afterphive.app"},
            )
            self.assertEqual(forgot.status_code, 200)
            reset_code = forgot.json()["dev_reset_code"]

            reset_ok = client.post(
                "/api/v1/auth/reset-password",
                json={
                    "email": "v2.player@afterphive.app",
                    "code": reset_code,
                    "new_password": "newPassword789",
                },
            )
            self.assertEqual(reset_ok.status_code, 200)
            h2_fresh = {"Authorization": f"Bearer {reset_ok.json()['access_token']}"}

            del_res = client.delete("/api/v1/auth/account", headers=h2_fresh)
            self.assertEqual(del_res.status_code, 200)
            self.assertTrue(del_res.json()["deleted"])

            me_after_del = client.get("/api/v1/auth/me", headers=h2_fresh)
            self.assertEqual(me_after_del.status_code, 401)


if __name__ == "__main__":
    unittest.main()
