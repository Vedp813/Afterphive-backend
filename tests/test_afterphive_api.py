import os
import unittest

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
            # 1. Health & Hobby Catalog
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["status"], "healthy")

            catalog = client.get("/api/v1/hobbies")
            self.assertEqual(catalog.status_code, 200)
            self.assertGreaterEqual(len(catalog.json()["categories"]), 4)

            # 2. Register User A (Ved) and User B (Neha) with overlapping hobbies
            reg_a = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "ved@afterphive.app",
                    "password": "password123",
                    "name": "Ved",
                    "city": "Bengaluru · Indiranagar",
                    "hobbies": ["Badminton", "Evening Walk", "Pickleball"],
                },
            )
            self.assertEqual(reg_a.status_code, 201, reg_a.text)
            token_a = reg_a.json()["access_token"]
            uid_a = reg_a.json()["user"]["id"]
            headers_a = {"Authorization": f"Bearer {token_a}"}

            reg_b = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "neha@afterphive.app",
                    "password": "password123",
                    "name": "Neha",
                    "city": "Bengaluru · Indiranagar",
                    "hobbies": ["Badminton", "Evening Walk", "Chess"],
                },
            )
            self.assertEqual(reg_b.status_code, 201, reg_b.text)
            token_b = reg_b.json()["access_token"]
            uid_b = reg_b.json()["user"]["id"]
            headers_b = {"Authorization": f"Bearer {token_b}"}

            # 3. Profile update & custom hobby tag
            patch_a = client.patch(
                "/api/v1/profile/me",
                headers=headers_a,
                json={
                    "bio": "Free after 6 PM for badminton doubles or sunset walks!",
                    "hobbies": ["Badminton", "Evening Walk", "Frisbee"],
                    "skill_level": "Intermediate",
                },
            )
            self.assertEqual(patch_a.status_code, 200)
            self.assertIn("Frisbee", patch_a.json()["hobbies"])

            # 4. Discovery feed should include Neha with high compatibility & shared hobbies
            feed_a = client.get("/api/v1/discover/feed?hobby=Badminton", headers=headers_a)
            self.assertEqual(feed_a.status_code, 200)
            feed_items = feed_a.json()["items"]
            neha_card = next((c for c in feed_items if c["id"] == uid_b), None)
            self.assertIsNotNone(neha_card)
            self.assertIn("Badminton", neha_card["shared_hobbies"])
            self.assertGreaterEqual(neha_card["match_score"], 70)

            # 5. Test Pass + Free Rewind
            pass_res = client.post(
                "/api/v1/discover/swipe",
                headers=headers_a,
                json={"target_user_id": uid_b, "action": "pass"},
            )
            self.assertEqual(pass_res.status_code, 200)
            self.assertFalse(pass_res.json()["matched"])

            rewind_res = client.post("/api/v1/discover/rewind", headers=headers_a)
            self.assertEqual(rewind_res.status_code, 200)
            self.assertTrue(rewind_res.json()["rewound"])
            self.assertEqual(rewind_res.json()["restored_profile"]["id"], uid_b)

            # 6. Ved sends a Spark Invite to Neha -> Neha sees Ved in Free 'Who Liked You' -> Neha swipes right -> Match!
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
            self.assertFalse(spark_a.json()["matched"])  # Real users require mutual match!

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
            dm_conv_id = like_b.json()["conversation_id"]
            self.assertTrue(dm_conv_id.startswith("dm_"))

            # 7. Check 1-on-1 Chat has the Spark note + propose an interactive Meetup Plan card + RSVP!
            msgs_dm = client.get(f"/api/v1/chats/{dm_conv_id}/messages", headers=headers_b)
            self.assertEqual(msgs_dm.status_code, 200)
            self.assertEqual(len(msgs_dm.json()["items"]), 1)
            self.assertIn("Badminton at 6:30 PM", msgs_dm.json()["items"][0]["text"])

            plan_msg = client.post(
                f"/api/v1/chats/{dm_conv_id}/messages",
                headers=headers_b,
                json={
                    "message_type": "plan",
                    "plan": {
                        "hobby": "Badminton",
                        "title": "Evening Rally",
                        "when_text": "Today 6:30 PM",
                        "location_text": "Indiranagar Smash Court",
                    },
                },
            )
            self.assertEqual(plan_msg.status_code, 201)
            plan_msg_id = plan_msg.json()["id"]
            self.assertEqual(plan_msg.json()["plan"]["rsvp_user_ids"], [uid_b])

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

            # 9. Public Hobby Group Squads: list seeded groups, join one, and create a new squad
            groups_res = client.get("/api/v1/groups", headers=headers_a)
            self.assertEqual(groups_res.status_code, 200)
            self.assertGreaterEqual(groups_res.json()["count"], 4)
            first_group_id = groups_res.json()["items"][0]["id"]

            join_res = client.post(f"/api/v1/groups/{first_group_id}/join", headers=headers_a)
            self.assertEqual(join_res.status_code, 200)
            self.assertTrue(join_res.json()["is_member"])

            new_grp = client.post(
                "/api/v1/groups",
                headers=headers_a,
                json={
                    "title": "Indiranagar 7 PM Walkers",
                    "hobby": "Evening Walk",
                    "city": "Bengaluru",
                    "description": "45-min evening walk & talk!",
                    "next_session_text": "Daily · 7:00 PM",
                    "is_public": True,
                    "member_ids": [uid_b],
                },
            )
            self.assertEqual(new_grp.status_code, 201)
            self.assertEqual(new_grp.json()["member_count"], 2)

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
            # Links seamlessly to Ved's existing account!
            self.assertEqual(fb_res.json()["user"]["id"], uid_a)

            # Also creates a brand-new user when signing in with a fresh Google account
            fb_new_token = jwt.encode(
                {
                    "iss": f"https://securetoken.google.com/{fb_mod.FIREBASE_PROJECT_ID}",
                    "aud": fb_mod.FIREBASE_PROJECT_ID,
                    "sub": "firebase_google_uid_friend",
                    "user_id": "firebase_google_uid_friend",
                    "email": "friend@gmail.com",
                    "name": "Riya Friend",
                    "iat": int(now_utc.timestamp()),
                    "exp": int(now_utc.timestamp()) + 1800,
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "test-kid-1"},
            )
            fb_new_res = client.post(
                "/api/v1/auth/firebase",
                json={"id_token": fb_new_token, "city": "Mumbai"},
            )
            self.assertEqual(fb_new_res.status_code, 200, fb_new_res.text)
            self.assertEqual(fb_new_res.json()["user"]["email"], "friend@gmail.com")
            self.assertEqual(fb_new_res.json()["user"]["name"], "Riya Friend")


if __name__ == "__main__":
    unittest.main()
