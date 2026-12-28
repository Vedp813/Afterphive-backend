# AfterPhive Backend — Free Render Hosting, Firebase Auth & APK Guide

FastAPI + Motor (MongoDB Atlas Free M0) + Firebase Google Auth + Native WebSockets backend for **AfterPhive** — the 100% free after-5 PM hobby, sports & evening walk matcher with swipe cards, 1-on-1 chats, public & private Group Squads, and interactive Meetup Invite RSVP cards.

### All 3 Auth Modes Included (100% Free):
1. **Continue with Google (Firebase Auth)**: `POST /api/v1/auth/firebase` — verifies Firebase RS256 ID tokens against Google's official rotating X.509 public certificates (`FIREBASE_PROJECT_ID=awalk-145dc`) with **zero service-account private key JSON required**! Automatically links existing email accounts too.
2. **Email + Password**: `POST /api/v1/auth/register` & `POST /api/v1/auth/email-login` (PBKDF2-SHA256 + HS256 JWT).
3. **Continue as Guest**: `POST /api/v1/auth/guest` (instant 1-tap trial).

---

## 1. Host Backend on Render for Free (~5 Minutes)

1. Create a free **MongoDB Atlas M0** cluster (or use your existing Atlas cluster; it creates an `afterphive` database automatically) and allow `0.0.0.0/0` under **Network Access**.
2. Push `afterphive-backend` to GitHub.
3. On **Render → New + → Web Service**:
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn main:app --host 0.0.0.0 --port $PORT`
   - **Instance Type**: `Free`
   - **Health Check Path**: `/health`
4. Set **Environment Variables**:
   - `PYTHON_VERSION` = `3.12.8`
   - `ENVIRONMENT` = `production`
   - `MONGODB_URI` = *(your MongoDB Atlas URI)*
   - `MONGODB_DB_NAME` = `afterphive`
   - `FIREBASE_PROJECT_ID` = `awalk-145dc`
   - `JWT_SECRET` = *(any long random 40+ character string)*
   - `SEED_DEMO_PROFILES` = `true`

---

## 2. Enable Firebase Google Sign-In & Build Release `.apk`

1. In **Firebase Console** (`afterphive` project):
   - Under **Authentication → Sign-in method**, enable **Google**.
   - Register Android app with package name **`com.afterphive.app`**, add your signing **SHA-1** (`cd afterphive/android && ./gradlew signingReport`), and place the downloaded **`google-services.json`** inside `Afterphive/afterphive/android/app/google-services.json` *(Gradle automatically detects and activates it!)*.
   - *(Optional for iOS)*: Register iOS app in Firebase, download **`GoogleService-Info.plist`** into `Afterphive/afterphive/ios/Runner/GoogleService-Info.plist`, and add your `REVERSED_CLIENT_ID` URL scheme to `ios/Runner/Info.plist`.
   - *(Optional)*: Paste your Web Client ID (`client_type: 3` from `google-services.json`) into `googleWebClientId` in `Afterphive/afterphive/lib/config.dart`.
2. Update `productionRenderUrl` in `Afterphive/afterphive/lib/config.dart`:
   ```dart
   const String productionRenderUrl = 'https://<your-service>.onrender.com/api/v1';
   ```
3. Build the release APK:
   ```bash
   cd ../afterphive
   flutter build apk --release
   ```
4. Share `build/app/outputs/flutter-apk/app-release.apk` with your friends!
