"""Housekeeping for the Χάμπος automation.

python maintenance.py cleanup    delete social/preview videos from the WordPress media library (not mp3, not images)
python maintenance.py watchdog   check that today's podcast and recent articles exist, alert on Telegram if not
python maintenance.py chatid     show the private chats that pressed Start on the bot (to set ALERT_CHAT_ID)
python maintenance.py test       send a test alert
python maintenance.py weekly     weekly report on Telegram (articles, episodes, YouTube views, failed runs)
"""
import json
import os
import re
import sys
import time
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
DELETE_ANY_AGE = re.compile(r"^kristi-(video|video-tall|short-\d+)-preview(-\d+)?\.mp4$")   # old test previews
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
    r = None
    for wait in (30, 90, 180, 0):  # the host sometimes drops a request: alert only if it keeps doing so
        try:
            r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts", headers=UA, timeout=60,
                             auth=WP_AUTH if all(WP_AUTH) else None,
                             params={"categories": cat, "per_page": 1, "_fields": "date_gmt,title"})
            if r.status_code < 500:
                break
        except requests.RequestException as e:
            r = None
            if not wait:
                problems.append(f"Το site δεν απάντησε σε 4 προσπάθειες μέσα σε 5 λεπτά ({type(e).__name__}).")
        if wait:
            log(f"[watchdog] site did not answer, trying again in {wait}s")
            time.sleep(wait)
    if r is None:
        pass
    elif r.status_code == 200 and r.json():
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


# ---------------- weekly report ----------------
REPO = os.environ.get("GITHUB_REPOSITORY", "cryptoagora-gr/cryptoagora-news")


def send(text):
    """Plain (non alert) private message."""
    if not (TG_TOKEN and ALERT_CHAT):
        log("[weekly] ALERT_CHAT_ID not set, report not sent")
        return False
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                      data={"chat_id": ALERT_CHAT, "text": text[:4000], "disable_web_page_preview": "true"},
                      timeout=30)
    ok = r.status_code == 200 and r.json().get("ok")
    log(f"[weekly] report {'sent' if ok else 'failed HTTP ' + str(r.status_code)}")
    return ok


def yt_stats(ids):
    """{id: (title, views)}. Uses the channel's OAuth token, falls back to the public video page."""
    out = {}
    cid, sec, ref = (os.environ.get(k, "").strip() for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
    if cid and sec and ref and ids:
        try:
            tok = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
                "client_id": cid, "client_secret": sec, "refresh_token": ref,
                "grant_type": "refresh_token"}).json()["access_token"]
            for i in range(0, len(ids), 50):
                r = requests.get("https://www.googleapis.com/youtube/v3/videos", timeout=30,
                                 params={"part": "snippet,statistics", "id": ",".join(ids[i:i + 50])},
                                 headers={"Authorization": f"Bearer {tok}"})
                if r.status_code != 200:
                    log(f"[weekly] YouTube API HTTP {r.status_code}, using public pages")
                    break
                for v in r.json().get("items", []):
                    out[v["id"]] = (v["snippet"]["title"], int(v["statistics"].get("viewCount", 0)))
        except Exception as e:
            log(f"[weekly] YouTube API failed: {type(e).__name__}")
    for vid in ids:
        if vid in out:
            continue
        try:
            h = requests.get(f"https://www.youtube.com/watch?v={vid}", timeout=30,
                             headers={**UA, "Accept-Language": "el,en"}, cookies={"CONSENT": "YES+1"}).text
            m = re.search(r'"viewCount":"(\d+)"', h)
            t = re.search(r'<meta name="title" content="([^"]*)"', h)
            if m:
                out[vid] = (t.group(1) if t else vid, int(m.group(1)))
        except Exception:
            pass
    log(f"[weekly] YouTube stats for {len(out)} of {len(ids)} videos")
    return out


def failed_runs(since):
    tok = os.environ.get("GITHUB_TOKEN", "")
    if not tok:
        return None
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    base = {"created": ">=" + since.strftime("%Y-%m-%d"), "per_page": 100}
    r = requests.get(f"https://api.github.com/repos/{REPO}/actions/runs", timeout=30, headers=h, params=base)
    f = requests.get(f"https://api.github.com/repos/{REPO}/actions/runs", timeout=30, headers=h,
                     params={**base, "status": "failure"})
    if r.status_code != 200 or f.status_code != 200:
        log(f"[weekly] GitHub runs HTTP {r.status_code}/{f.status_code}")
        return None
    return r.json().get("total_count", 0), f.json().get("workflow_runs", [])


def weekly():
    now = datetime.now(ATHENS)
    since = now - timedelta(days=7)
    lines = [f"📊 Εβδομαδιαία αναφορά Χάμπου ({since.strftime('%d/%m')} έως {now.strftime('%d/%m')})", ""]

    # articles
    cat = os.environ.get("WP_CATEGORY", "13")
    r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts", headers=UA, timeout=60,
                     params={"categories": cat, "per_page": 1, "_fields": "id",
                             "after": since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")})
    n_art = r.headers.get("X-WP-Total", "?") if r.status_code == 200 else "?"
    lines.append(f"📰 Άρθρα στο cryptoagora.gr: {n_art}")

    # episodes and videos
    try:
        eps = json.load(open("state/podcast.json", encoding="utf-8")).get("episodes", [])
    except FileNotFoundError:
        eps = []
    week = [e for e in eps if e.get("date", "") >= since.strftime("%Y-%m-%d")]
    links = [u for e in week for u in e.get("youtube", [])]
    lines.append(f"🎙 Επεισόδια podcast: {len(week)} από 7")
    lines.append(f"▶️ Βίντεο στο YouTube: {len(links)} (κύρια και Shorts), τα ίδια και σε FB/IG")
    missing = [(since + timedelta(days=d)).strftime("%d/%m") for d in range(1, 8)
               if (since + timedelta(days=d)).strftime("%Y-%m-%d") not in {e["date"] for e in week}]
    if missing:
        lines.append("   Μέρες χωρίς επεισόδιο: " + ", ".join(missing))

    ids = [u.rstrip("/").split("/")[-1].split("=")[-1] for u in links]
    stats = yt_stats(ids)
    if stats:
        total = sum(v for _, v in stats.values())
        lines += ["", f"👀 Προβολές YouTube στα βίντεο της εβδομάδας: {total}"]
        top = sorted(stats.items(), key=lambda kv: -kv[1][1])[:3]
        for vid, (title, views) in top:
            lines.append(f"   {views} · {title[:60]} · https://youtu.be/{vid}")

    # failures
    fr = failed_runs(since)
    if fr is not None:
        total_runs, bad = fr
        lines += ["", f"⚙️ Αυτόματες εκτελέσεις: {total_runs}, αποτυχίες: {len(bad)}"]
        names = {}
        for b in bad:
            names[b.get("name", "?")] = names.get(b.get("name", "?"), 0) + 1
        for n, c in names.items():
            lines.append(f"   {n}: {c}")

    lines += ["", "💶 Κόστος Gemini: https://aistudio.google.com/usage",
              "Λεπτομέρειες: https://github.com/" + REPO + "/actions"]
    text = "\n".join(lines)
    log(text)
    send(text)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "watchdog"
    try:
        {"cleanup": cleanup, "watchdog": watchdog, "chatid": chatid, "weekly": weekly,
         "fail": lambda: alert(f"Η εργασία «{sys.argv[2] if len(sys.argv) > 2 else '?'}» απέτυχε στο GitHub.\n"
                               "https://github.com/cryptoagora-gr/cryptoagora-news/actions"),
         "test": lambda: alert("Δοκιμή: οι ειδοποιήσεις του Χάμπου δουλεύουν.")}[cmd]()
    except Exception as e:
        log(f"[{cmd}] crashed: {type(e).__name__}: {e}")
        alert(f"Η εργασία «{cmd}» απέτυχε: {type(e).__name__}")
        raise
    finally:
        summary()
