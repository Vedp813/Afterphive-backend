# AfterPhive Backend — Free Render Hosting & APK Guide

FastAPI + Motor (MongoDB Atlas Free M0) + Native WebSockets backend for **AfterPhive** — the 100% free after-5 PM hobby, sports & evening walk matcher with Tinder-style hobby swiping, 1-on-1 chats, public & private Group Squads, and interactive Meetup Plan RSVP cards.

Zero paid APIs required:
- **Auth**: Built-in HS256 JWT (Email + Password & 1-Tap Guest mode) — free forever, no OTP/SMS fees.
- **Database**: MongoDB Atlas Free M0 (with automatic zero-config in-memory fallback for local dev & tests).
- **Rate Limiting**: Optional Redis (automatic in-memory fallback when `REDIS_URL` is unset).
- **Real-time Chat**: Native FastAPI WebSockets (`/ws/chat/{conversation_id}`) + REST endpoints.

---

## 1. Run Locally (Zero Config Required!)

```bash
cd Afterphive/afterphive-backend
.venv/bin/python run.py
```
- Opens on `http://0.0.0.0:8000` (Swagger docs at `http://localhost:8000/docs`).
- Even if local MongoDB or Redis isn't running, development mode automatically boots with in-memory storage and starter hobby profiles + group squads!

---

## 2. Host on Render for Free (~5 Minutes)

### Step A — Free MongoDB Atlas Cluster
1. Go to https://www.mongodb.com/cloud/atlas/register and create a free **M0** cluster (or create an `afterphive` database on your existing Atlas cluster!).
2. Under **Network Access**, ensure `0.0.0.0/0` (Allow Access from Anywhere) is enabled so Render can connect.
3. Copy your connection string (`mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority`).

### Step B — Deploy on Render
1. Push `afterphive-backend` to GitHub (notice `.gitignore` keeps `.env` safe and private).
2. On https://dashboard.render.com → **New + → Web Service** → connect your repo:
   - **Runtime**: `Python 3`
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn main:app --host 0.0.0.0 --port $PORT`
   - **Instance Type**: `Free`
   - **Health Check Path**: `/health`
3. Under **Environment Variables**, add:
   - `PYTHON_VERSION` = `3.12.8`
   - `ENVIRONMENT` = `production`
   - `MONGODB_URI` = *(your MongoDB Atlas URI)*
   - `MONGODB_DB_NAME` = `afterphive`
   - `JWT_SECRET` = *(any long random 40+ character string)*
   - `SEED_DEMO_PROFILES` = `true`
4. Click **Create Web Service** and verify `https://<your-service>.onrender.com/health` returns `"status": "healthy"`.

---

## 3. Point Flutter App & Build Release `.apk`

1. Update `Afterphive/afterphive/lib/config.dart`:
   ```dart
   const String defaultBaseUrl = 'https://<your-service>.onrender.com/api/v1';
   ```
2. Build the Android APK:
   ```bash
   cd ../afterphive
   flutter build apk --release
   ```
3. Share `build/app/outputs/flutter-apk/app-release.apk` with your friends!
