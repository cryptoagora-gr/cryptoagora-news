"""Housekeeping for the Χάμπος automation.

python maintenance.py cleanup    delete social/preview videos from the WordPress media library (not mp3, not images)
python maintenance.py watchdog   check that today's podcast and recent articles exist, alert on Telegram if not
python maintenance.py chatid     show the private chats that pressed Start on the bot (to set ALERT_CHAT_ID)
python maintenance.py test       send a test alert
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

WP_URL = os.environ.get("WP_URL", "https://cryptoagora.gr").rstrip("/")
WP_AUTH = (os.environ.get("WP_USER", "").strip(), os.environ.get("WP_APP_PASSWORD", "").strip().replace(" ", ""))
UA = {"User-Agent": "Mozilla/5.0 (compatible; cryptoagora-news/1.0)"}
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
ALERT_CHAT = os.environ.get("ALERT_CHAT_ID", "").strip()
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "3"))
ATHENS = ZoneInfo("Europe/Athens")
REPORT = []


def log(msg):
    print(msg, flush=True)
    REPORT.append(str(msg))


def summary():
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("## Αναφορά\n\n```\n" + "\n".join(REPORT) + "\n```\n")


def alert(text):
    """Private Telegram message to Butcher. Never raises."""
    if not (TG_TOKEN and ALERT_CHAT):
        log("[alert] ALERT_CHAT_ID not set, alert not sent: " + text[:200])
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          data={"chat_id": ALERT_CHAT, "text": "⚠️ " + text[:3800],
                                "disable_web_page_preview": "true"}, timeout=30)
        ok = r.status_code == 200 and r.json().get("ok")
        log(f"[alert] {'sent' if ok else 'failed HTTP ' + str(r.status_code)}")
        return ok
    except Exception as e:
        log(f"[alert] failed: {type(e).__name__}")
        return False


# ---------------- cleanup ----------------
DELETE_ANY_AGE = re.compile(r"^kristi-(video|short-\d+)-preview(-\d+)?\.mp4$")   # old test previews
DELETE_AFTER_DAYS = re.compile(r"^champos-\d{4}-\d{2}-\d{2}-.+\.mp4$")            # videos sent to Make


def cleanup():
    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    page, seen, removed, kept = 1, 0, 0, 0
    victims = []
    while True:
        r = requests.get(f"{WP_URL}/wp-json/wp/v2/media", auth=WP_AUTH, headers=UA, timeout=60,
                         params={"media_type": "video", "per_page": 100, "page": page,
                                 "_fields": "id,source_url,date_gmt,mime_type"})
        if r.status_code == 400 and page > 1:
            break
        r.raise_for_status()
        items = r.json()
        if not items:
            break
        for m in items:
            seen += 1
            name = m["source_url"].rsplit("/", 1)[-1]
            if m.get("mime_type") != "video/mp4":
                continue
            when = datetime.fromisoformat(m["date_gmt"]).replace(tzinfo=timezone.utc)
            if DELETE_ANY_AGE.match(name) or (DELETE_AFTER_DAYS.match(name) and when < cutoff):
                victims.append((m["id"], name))
            elif DELETE_AFTER_DAYS.match(name):
                kept += 1
        if len(items) < 100:
            break
        page += 1
    for mid, name in victims:
        d = requests.delete(f"{WP_URL}/wp-json/wp/v2/media/{mid}", params={"force": "true"},
                            auth=WP_AUTH, headers=UA, timeout=60)
        ok = d.status_code == 200
        removed += ok
        log(f"[cleanup] {'deleted' if ok else 'FAILED HTTP ' + str(d.status_code)} {name}")
    log(f"[cleanup] videos checked {seen}, deleted {removed}, recent social videos kept {kept}")
    if victims and removed < len(victims):
        alert(f"Καθάρισμα βίντεο: απέτυχε η διαγραφή {len(victims) - removed} αρχείων στο cryptoagora.gr.")


# ---------------- watchdog ----------------
def watchdog():
    problems = []
    now = datetime.now(ATHENS)
    today = now.strftime("%Y-%m-%d")
    try:
        st = json.load(open("state/podcast.json", encoding="utf-8"))
        ep = next((e for e in st.get("episodes", []) if e.get("date") == today), None)
        if not ep:
            problems.append(f"Δεν βγήκε το σημερινό podcast ({today}).")
        elif not ep.get("youtube"):
            problems.append("Το σημερινό podcast βγήκε, αλλά τα βίντεο δεν ανέβηκαν στο YouTube.")
        else:
            log(f"[watchdog] podcast ok, YouTube uploads: {len(ep['youtube'])}")
    except FileNotFoundError:
        problems.append("Δεν βρέθηκε το αρχείο του podcast.")
    cat = os.environ.get("WP_CATEGORY", "13")
    r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts", headers=UA, timeout=60,
                     params={"categories": cat, "per_page": 1, "_fields": "date_gmt,title"})
    if r.status_code == 200 and r.json():
        last = datetime.fromisoformat(r.json()[0]["date_gmt"]).replace(tzinfo=timezone.utc)
        hours = (datetime.now(timezone.utc) - last).total_seconds() / 3600
        log(f"[watchdog] last article {hours:.1f} hours ago")
        if hours > 8:
            problems.append(f"Δεν έχει βγει νέο άρθρο εδώ και {hours:.0f} ώρες.")
    else:
        problems.append(f"Δεν μπόρεσα να διαβάσω τα άρθρα του site (HTTP {r.status_code}).")
    if problems:
        alert("Έλεγχος Χάμπου:\n• " + "\n• ".join(problems) +
              "\n\nΔες: https://github.com/cryptoagora-gr/cryptoagora-news/actions")
    else:
        log("[watchdog] all good")


def chatid():
    r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates", timeout=30)
    me = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getMe", timeout=30).json().get("result", {})
    log(f"[chatid] bot username: @{me.get('username')}")
    found = {}
    for u in r.json().get("result", []):
        msg = u.get("message") or u.get("edited_message") or {}
        chat = msg.get("chat", {})
        if chat.get("type") == "private":
            found[chat["id"]] = chat.get("username") or chat.get("first_name")
    for cid, name in found.items():
        log(f"[chatid] {name}: {cid}")
    if not found:
        log("[chatid] nobody has pressed Start on the bot in the last 24 hours")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "watchdog"
    try:
        {"cleanup": cleanup, "watchdog": watchdog, "chatid": chatid,
         "fail": lambda: alert(f"Η εργασία «{sys.argv[2] if len(sys.argv) > 2 else '?'}» απέτυχε στο GitHub.\n"
                               "https://github.com/cryptoagora-gr/cryptoagora-news/actions"),
         "test": lambda: alert("Δοκιμή: οι ειδοποιήσεις του Χάμπου δουλεύουν.")}[cmd]()
    except Exception as e:
        log(f"[{cmd}] crashed: {type(e).__name__}: {e}")
        alert(f"Η εργασία «{cmd}» απέτυχε: {type(e).__name__}")
        raise
    finally:
        summary()
