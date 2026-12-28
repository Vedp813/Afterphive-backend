import os

from dotenv import load_dotenv

load_dotenv()
MOJOAUTH_KEY = os.getenv("MOJO_AUTH_API_KEY")
MOJOAUTH_BASE_URL = "https://api.mojoauth.com"
HEADERS = {
    "x-api-key": MOJOAUTH_KEY,
    "Content-Type": "application/x-www-form-urlencoded",
}
