import os
from dotenv import load_dotenv
load_dotenv(encoding="utf-8-sig")
env = os.environ.get
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_CHAT_ID = int(os.environ["ADMIN_CHAT_ID"])
ADMIN_IDS = {int(x) for x in os.environ["ADMIN_IDS"].split(",") if x.strip()}
WEBAPP_URL = os.environ["WEBAPP_URL"].strip().rstrip("/")
SHEET_ID = os.environ["SHEET_ID"]
CREDS_JSON = env("GOOGLE_CREDS_JSON")
CREDS_FILE = env("GOOGLE_CREDS_FILE", "creds.json")
