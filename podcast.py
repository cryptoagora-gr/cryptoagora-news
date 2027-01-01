"""Kristi daily podcast: script from today's Kristi articles, Greek TTS (voice Kore), mp3 on WordPress, RSS feed.

Env: GEMINI_API_KEY, WP_URL, WP_USER, WP_APP_PASSWORD, WP_CATEGORY,
     PODCAST_EMAIL (owner email for the feed), FEED_URL (public URL where docs/feed.xml is served, optional)
Files: state/podcast.json (episodes + cover url), docs/feed.xml, docs/cover.jpg
"""
import io
import json
import os
import re
import subprocess
import sys
import time
import wave
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

import market
import news_engine as ne
from news_engine import log, write_run_report

STATE = "state/podcast.json"
# Two presenters take turns, one day each. PODCAST_HOST=champos|fotis forces one (tests).
HOSTS = {
    "champos": {"name": "Χάμπος", "acc": "Χάμπο", "voice": "Orus", "avatar": "docs/champos-avatar.jpg"},
    "fotis": {"name": "Φώτης", "acc": "Φώτη", "voice": "Puck", "avatar": "docs/fotis-avatar.jpg"},
}
FIRST_FOTIS_DAY = datetime(2026, 12, 23).date()


def host_for(day):
    forced = os.environ.get("PODCAST_HOST", "").strip().lower()
    key = forced if forced in HOSTS else (
        "fotis" if (datetime.fromisoformat(day).date() - FIRST_FOTIS_DAY).days % 2 == 0 else "champos")
    if not os.path.exists(HOSTS[key]["avatar"]):  # never a video without a face
        key = "champos"
    return key, HOSTS[key]


HOST = HOSTS["champos"]
VOICE = os.environ.get("PODCAST_VOICE", "").strip() or HOST["voice"]
TTS_MODELS = ["gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]
SHOW_TITLE = os.environ.get("PODCAST_TITLE", "Crypto Ειδήσεις με τον Χάμπο και τον Φώτη: Bitcoin και κρυπτονομίσματα κάθε πρωί").strip()
SHOW_DESC = ("Κάθε πρωί, ο Χάμπος ή ο Φώτης, οι AI δημοσιογράφοι του cryptoagora.gr, σου λένε σε 5 λεπτά τα σημαντικότερα "
             "νέα του crypto στα ελληνικά: πρώτα τις τιμές Bitcoin, Ethereum, χρυσού και πετρελαίου, μετά τα "
             "θέματα της ημέρας. Τα επεισόδια δημιουργούνται αυτόματα με τεχνητή νοημοσύνη από "
             "δημοσιευμένες πηγές και δεν αποτελούν επενδυτική συμβουλή.\n\n"
             "Νέα άρθρα κάθε μέρα: https://cryptoagora.gr\n"
             "Βίντεο: https://www.youtube.com/@cryptobutcher\n"
             "Telegram: https://t.me/AlphaReaperCrypto\n"
             "Instagram, Facebook, TikTok: champos.kai.fotis\n"
             "Όλα τα links: https://linktr.ee/Crypt0butcher")
SHOW_AUTHOR = "Χάμπος και Φώτης, cryptoagora.gr"
LINKS = [
    ("📰 Όλα τα άρθρα με τις πηγές", "https://cryptoagora.gr"),
    ("▶️ YouTube", "https://www.youtube.com/@cryptobutcher"),
    ("💬 Κανάλι Telegram", "https://t.me/AlphaReaperCrypto"),
    ("📸 Instagram", "https://www.instagram.com/champos.kai.fotis/"),
    ("📲 Facebook", "https://www.facebook.com/champos.kai.fotis"),
    ("🎵 TikTok", "https://www.tiktok.com/@champos.kai.fotis"),
    ("📚 Τα βιβλία μας", "https://www.amazon.com/stores/CryptoAgora/author/B0HC56KVX1"),
    ("✉️ Επικοινωνία", "https://t.me/CryptoButche"),
    ("🔗 Όλα μαζί", "https://linktr.ee/Crypt0butcher"),
]


def episode_html(e):
    """Episode notes for Spotify/Apple: summary, the day's video, all links."""
    parts = [f"<p>{escape(e['description'])}</p>"]
    yt = [u for u in e.get("youtube", []) if u]
    if yt:
        parts.append(f'<p>▶️ Δες το σημερινό βίντεο: <a href="{escape(yt[0])}">{escape(yt[0])}</a></p>')
    parts.append("<p>" + "<br>".join(f'{t}: <a href="{u}">{u}</a>' for t, u in LINKS) + "</p>")
    return "".join(parts).replace("]]>", "]]&gt;")
EMAIL = os.environ.get("PODCAST_EMAIL", "").strip()
FEED_URL = os.environ.get("FEED_URL", "").strip()
SITE = "https://cryptoagora.gr"
SPOTIFY_SHOW = "https://open.spotify.com/show/2ewvFSPZ4pYPJkkzvBeAGZ"
VIDEO_TEST = os.environ.get("VIDEO_TEST", "").lower() == "true"
SHORT_ONLY = os.environ.get("SHORT_ONLY", "").lower() == "true"
# No style/instruction text is ever sent to TTS: the model can read it out loud.
TEXT_MODEL = os.environ.get("CHECK_MODEL", "gemini-flash-latest")

DAYS = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]
MONTHS = ["Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου", "Ιουλίου",
          "Αυγούστου", "Σεπτεμβρίου", "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου"]

SCRIPT_PROMPT = """Είσαι ο {host}, ο AI δημοσιογράφος του cryptoagora.gr. Γράψε το σενάριο για το σημερινό
επεισόδιο του καθημερινού σου podcast με τα νέα του crypto. Θα το διαβάσει φωνή AI, άρα γράφεις για ΑΚΟΥΣΜΑ.

Κανόνες:
1. Χρησιμοποίησε ΜΟΝΟ στοιχεία από τα άρθρα παρακάτω. Μην προσθέτεις τίποτα που δεν γράφουν.
2. Διάλεξε τα 4 έως 5 σημαντικότερα θέματα, με το πιο σημαντικό πρώτο. Αν δύο ή
   περισσότερα άρθρα ανήκουν στην ίδια ιστορία ή στο ίδιο ζήτημα (για παράδειγμα όλα για κβαντικούς υπολογιστές),
   ένωσέ τα σε ΕΝΑ θέμα. Δύο θέματα δεν μιλούν ποτέ για το ίδιο ζήτημα. Αν έτσι μείνουν μόνο 3, το επεισόδιο μπορεί να βγει λίγο μικρότερο.
3. Μήκος: 680 έως 740 λέξεις συνολικά, μοιρασμένες στα θέματα ανάλογα με τη σημασία τους.
   Κανένα θέμα πάνω από 190 λέξεις. Το μήκος βγαίνει από την ουσία
   των άρθρων: τι έγινε, ποιοι εμπλέκονται, τα νούμερα, τι σημαίνει ο δύσκολος όρος με απλά λόγια, τι μένει ανοιχτό.
   Μη λες το ίδιο πράγμα δύο φορές και μη γεμίζεις με γενικότητες. Αν τα άρθρα δεν φτάνουν, γράψε λιγότερα.
4. Φυσικός προφορικός λόγος, σαν να μιλάς σε φίλο που ξέρει λίγα από crypto. Μικρές προτάσεις. Ομαλές μεταβάσεις
   ανάμεσα στα θέματα ("Πάμε τώρα στο...", "Και κάτι ακόμα..."), όχι επαναλαμβανόμενες.
5. ΑΠΑΓΟΡΕΥΟΝΤΑΙ: παύλες (—, –, " - "), σύμβολα ($, €, %, &, #), συντομογραφίες (εκατ., δισ., π.χ., κ.λπ.),
   markdown, εισαγωγικά, emoji. Γράψε "570 εκατομμύρια δολάρια", "12 τοις εκατό", "για παράδειγμα".
6. Τους διεθνείς όρους (Bitcoin, Ethereum, ETF, stablecoin) γράψ' τους όπως είναι. Το site το γράφεις πάντα
   "cryptoagora τελεία gr".
7. Για κατηγορίες, hacks ή έρευνες: "σύμφωνα με". Καμία επενδυτική συμβουλή, καμία πρόβλεψη τιμής.
   Αν ένα άρθρο μεταφέρει πρόβλεψη τιμής, πες ποιος την κάνει και πες καθαρά μέσα στο ίδιο θέμα ότι είναι δική του
   εκτίμηση, όχι δική μας πρόβλεψη, και ότι τέτοιες εκτιμήσεις συχνά δεν επιβεβαιώνονται.
8. Ξεκίνα ακριβώς με: "Καλημέρα, είμαι ο {host} και αυτά είναι τα νέα του crypto για σήμερα, {date}."
   Μετά μια πρόταση με το τι θα ακούσουμε. Η εισαγωγή είναι ξεχωριστή παράγραφος.
   Αμέσως μετά την εισαγωγή μπαίνει αυτόματα ενότητα με τις τιμές Bitcoin, Ethereum, χρυσού και πετρελαίου, που τελειώνει με
   "Πάμε τώρα στα νέα". Μην τη γράψεις εσύ και μην ξεκινάς το πρώτο θέμα με "Πάμε". Όταν ένα άρθρο αναφέρει τιμή,
   πες πότε ίσχυε (για παράδειγμα "χθες"), γιατί μπορεί να έχει αλλάξει.
   Κάθε θέμα είναι ΜΙΑ παράγραφος. Το κλείσιμο είναι ξεχωριστή παράγραφος.
10. Μνήμη: παρακάτω είναι τα ΠΡΟΗΓΟΥΜΕΝΑ ΕΠΕΙΣΟΔΙΑ. Μην παρουσιάζεις σαν καινούριο κάτι που ήδη είπαμε.
   Αν ένα θέμα έχει νέα εξέλιξη, κάνε μια σύντομη αναφορά ("Θυμάσαι που λέγαμε χθες για...") και πήγαινε στο
   καινούριο. Τέτοιες αναφορές το πολύ 2 στο επεισόδιο. Μην ανοίγεις με το ίδιο κύριο θέμα με το χθεσινό, εκτός αν
   υπάρχει μεγάλη εξέλιξη. Για τα παλιά επεισόδια χρησιμοποίησε μόνο ό,τι γράφει η λίστα.
9. Κλείσε με: "Τα πλήρη άρθρα με τις πηγές τους θα τα βρεις στο cryptoagora τελεία gr. Αν σου αρέσει,
   follow me για να μη χάνεις κανένα επεισόδιο. Θυμήσου ότι τίποτα από όσα άκουσες δεν αποτελεί επενδυτική συμβουλή. Τα λέμε αύριο."

11. Τα "title" και "headline" ΔΙΑΒΑΖΟΝΤΑΙ στην οθόνη, δεν ακούγονται, άρα ο κανόνας 5 για τους αριθμούς δεν ισχύει εκεί.
   Γράψε τους αριθμούς με ψηφία και σύντομα: "1,2 δισ. δολάρια", "86 εκατ. δολάρια", "12%". Ποτέ "ένα κόμμα δύο".
   Στα "text" οι αριθμοί μένουν όπως λέει ο κανόνας 5. Παύλες δεν μπαίνουν πουθενά.

Επίστρεψε ΜΟΝΟ JSON:
{{
  "title": "τίτλος επεισοδίου έως 80 χαρακτήρες, με το κύριο θέμα της ημέρας",
  "description": "περιγραφή 2 έως 3 προτάσεων για τις εφαρμογές podcast",
  "paragraphs": [
    {{"headline": "", "text": "η εισαγωγή"}},
    {{"headline": "σύντομος τίτλος του θέματος 1 για την οθόνη, έως 70 χαρακτήρες, χωρίς παύλες", "text": "θέμα 1"}},
    {{"headline": "...", "text": "θέμα 2"}},
    {{"headline": "", "text": "το κλείσιμο"}}
  ],
  "memory": ["για κάθε θέμα του επεισοδίου μία σύντομη πρόταση με το βασικό στοιχείο που είπες"]
}}

ΠΡΟΗΓΟΥΜΕΝΑ ΕΠΕΙΣΟΔΙΑ:
{history}

ΑΡΘΡΑ:
{articles}
"""


def history(st, today, days=7):
    """What the show said in recent episodes, so it does not repeat itself."""
    lines = []
    for e in st["episodes"][-days:]:
        if e.get("date") == today or not e.get("memory"):
            continue
        try:
            ago = (datetime.fromisoformat(today) - datetime.fromisoformat(e["date"])).days
        except ValueError:
            continue
        if ago < 1 or ago > days:
            continue
        when = "χθες" if ago == 1 else f"πριν από {ago} μέρες"
        lines.append(f"{e['date']} ({when}):\n" + "\n".join(f"- {m}" for m in e["memory"]))
    return "\n\n".join(lines) or "(κανένα ακόμα)"


# ---------------- state ----------------
def load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"episodes": [], "cover_url": ""}


def save(st):
    os.makedirs("state", exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


# ---------------- articles ----------------
def recent_articles(hours=26):
    after = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S")
    params = {"categories": ne.WP_CATEGORY, "after": after, "per_page": 15, "_fields": "title,excerpt,content,link,date"}
    auth = (ne.WP_USER, ne.WP_APP_PASSWORD) if ne.WP_USER and ne.WP_APP_PASSWORD else None
    for wait in (20, 60, 120, 0):  # the host sometimes drops a request: try again before giving up
        try:
            r = requests.get(f"{ne.WP_URL}/wp-json/wp/v2/posts", params=params, headers=ne.UA, auth=auth, timeout=30)
            r.raise_for_status()
            break
        except requests.RequestException as e:
            if not wait:
                raise
            log(f"[podcast] site did not answer ({type(e).__name__}), trying again in {wait}s")
            time.sleep(wait)
    out = []
    for p in r.json():
        soup = BeautifulSoup(p["content"]["rendered"], "html.parser")
        for tag in soup.select(".ai-disclosure, .ca-affiliate"):
            tag.decompose()
        text = soup.get_text("\n", strip=True)
        text = text.split("Πηγή:")[0]
        out.append({"title": BeautifulSoup(p["title"]["rendered"], "html.parser").get_text(),
                    "text": text[:5000], "link": p["link"]})
    return out


SYMBOLS = [(r"\s*%", " τοις εκατό"), (r"\$\s*", ""), (r"€\s*", ""), (r"\bεκατ\.", "εκατομμύρια"),
           (r"\bδισ\.", "δισεκατομμύρια"), (r"[\"«»“”*#]", "")]


def speakable(s):
    s = ne.clean(s)
    for pat, rep in SYMBOLS:
        s = re.sub(pat, rep, s)
    return re.sub(r"\s{2,}", " ", s).strip()


NUM_WORDS = {w: str(n) for n, ws in enumerate([
    "μηδέν", "ένα ένας ενός μία μια μίας μιας έναν", "δύο δυο", "τρία τρεις τριών", "τέσσερα τέσσερις τεσσάρων", "πέντε",
    "έξι", "επτά εφτά", "οκτώ οχτώ", "εννέα εννιά", "δέκα", "έντεκα", "δώδεκα"]) for w in ws.split()}


TENS = {w: n for n, ws in {20: "είκοσι", 30: "τριάντα", 40: "σαράντα", 50: "πενήντα", 60: "εξήντα", 70: "εβδομήντα",
                           80: "ογδόντα", 90: "ενενήντα"}.items() for w in ws.split()}
BIG = re.compile(r"(εκατό|εκατόν|\w+κόσι\w+|χίλι\w+|χιλιάδες)$", re.I)


def screen_numbers(s):
    """Headlines are read, not heard: 'ενός κόμμα δύο δισ.' becomes '1,2 δισ.'. Anything not fully understood stays as it is."""
    w = s.split(" ")
    num = lambda x: NUM_WORDS.get(x.lower(), x if x.isdigit() else None)
    i = 1
    while i < len(w) - 1:
        m = re.fullmatch(r"(\w+)(\W*)", w[i + 1]) if w[i] == "κόμμα" else None
        a, b = num(w[i - 1]), num(m.group(1)) if m else None
        start = i - 1
        if m and not a and w[start].lower() in TENS:
            a = str(TENS[w[start].lower()])
        elif a and start and w[start - 1].lower() in TENS and len(a) == 1 and a != "0":
            start -= 1
            a = str(TENS[w[start].lower()] + int(a))
        after = re.sub(r"\W", "", w[i + 2]) if i + 2 < len(w) and m and not m.group(2) else ""
        if a and b and not (start and BIG.match(w[start - 1])) and not num(after) and after.lower() not in TENS:
            w[start:i + 2] = [f"{a},{b}{m.group(2)}"]
            i = start
        i += 1
    return " ".join(w)


# ---------------- TTS ----------------
def tts_chunk(text):
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}}}}
    last = ""
    for model in TTS_MODELS:
        for attempt in range(3):
            try:
                r = requests.post(f"{ne.API_ROOT}/models/{model}:generateContent",
                                  headers={"x-goog-api-key": ne.API_KEY}, json=body, timeout=300)
            except requests.RequestException as e:
                last = f"{model}: {type(e).__name__}"
                time.sleep(10)
                continue
            if r.status_code == 200:
                for part in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []):
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        import base64
                        raw = base64.b64decode(inline["data"])
                        mime = inline.get("mimeType", "")
                        if raw.startswith(b"RIFF"):
                            with wave.open(io.BytesIO(raw)) as w:
                                return w.readframes(w.getnframes()), w.getframerate()
                        rate = int(re.search(r"rate=(\d+)", mime).group(1)) if "rate=" in mime else 24000
                        return raw, rate
                last = f"{model}: no audio"
            else:
                last = f"{model}: HTTP {r.status_code} {r.text[:120]}"
                if r.status_code in (429, 500, 503):
                    time.sleep(15 * (attempt + 1))
                    continue
            break
    raise RuntimeError(f"TTS failed: {last}")


def chunks(paragraphs, limit=900):
    out, cur = [], ""
    for p in paragraphs:
        if cur and len(cur) + len(p) > limit:
            out.append(cur)
            cur = p
        else:
            cur = (cur + "\n\n" + p).strip()
    if cur:
        out.append(cur)
    return out


def _norm_words(s, n):
    s = re.sub(r"[^\w\s]", " ", s.lower())
    for a, b in zip("άέήίόύώϊϋΐΰ", "αεηιουωιυιυ"):
        s = s.replace(a, b)
    return s.split()[:n]


def heard_start(pcm, rate, seconds=6):
    """Ask Gemini what the first seconds of the audio say."""
    import base64
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm[: int(rate * seconds) * 2])
    body = {"contents": [{"parts": [
        {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(buf.getvalue()).decode()}},
        {"text": "Γράψε ακριβώς τις λέξεις που ακούγονται σε αυτό το ηχητικό, στα ελληνικά, χωρίς σχόλια."}]}]}
    for attempt in range(3):
        try:
            r = requests.post(f"{ne.API_ROOT}/models/{TEXT_MODEL}:generateContent",
                              headers={"x-goog-api-key": ne.API_KEY}, json=body, timeout=120)
            if r.status_code == 200:
                parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                return "".join(p.get("text", "") for p in parts if not p.get("thought"))
            time.sleep(10)
        except requests.RequestException:
            time.sleep(10)
    return None


def starts_right(pcm, rate, text):
    """True if the audio starts with the first words of the script (no spoken instructions)."""
    heard = heard_start(pcm, rate)
    if heard is None:
        log("[tts-check] could not transcribe, accepting audio")
        return True
    want, got = _norm_words(text, 3), _norm_words(heard, 6)
    hits = sum(1 for w in want if any(w[:4] == g[:4] for g in got[:5]))
    ok = hits >= 2 and not any(g.startswith(("διαβασ", "ζεστο", "τονο")) for g in got[:4])
    log(f"[tts-check] {'ok' if ok else 'WRONG START'}, heard: {heard.strip()[:70]!r}")
    return ok


def synthesize(paragraphs, wav_path, gap=0.6):
    """TTS each paragraph separately so we know where each one starts (for video slides and subtitles)."""
    pcm, rate, segments = b"", 24000, []
    for i, p in enumerate(paragraphs, 1):
        t0 = time.time()
        for tries in range(4):
            data, rate = tts_chunk(p)
            if starts_right(data, rate, p):
                break
            if tries == 3:
                raise RuntimeError(f"TTS part {i} keeps starting with the wrong words")
        dur = len(data) / (2 * rate)
        log(f"[tts] part {i}: {len(p)} chars -> {dur:.1f}s audio in {time.time() - t0:.0f}s")
        segments.append({"start": len(pcm) / (2 * rate), "dur": dur, "slot": dur + gap})
        pcm += data + b"\x00\x00" * int(rate * gap)
    with wave.open(wav_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return len(pcm) / (2 * rate), segments


def to_mp3(wav_path, mp3_path, title):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav_path, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                    "-ac", "1", "-ar", "44100", "-b:a", "64k", "-metadata", f"title={title}",
                    "-metadata", f"artist={HOST['name']} AI", "-metadata", f"album={SHOW_TITLE}", mp3_path], check=True)


# ---------------- WordPress ----------------
def wp_upload(data, filename, mime):
    r = requests.post(f"{ne.WP_URL}/wp-json/wp/v2/media", data=data, auth=(ne.WP_USER, ne.WP_APP_PASSWORD),
                      headers={**ne.UA, "Content-Type": mime,
                               "Content-Disposition": f'attachment; filename="{filename}"'}, timeout=180)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"WP upload HTTP {r.status_code} {r.text[:150]}")
    return r.json()["source_url"]


# ---------------- cover art ----------------
def make_show_cover(path="docs/cover.jpg"):
    from PIL import Image, ImageDraw, ImageFont
    S = 3000
    img = Image.new("RGB", (S, S), (10, 21, 36))
    d = ImageDraw.Draw(img)
    gold = (184, 134, 47)
    for i, r in enumerate(range(2300, 600, -340)):
        c = tuple(int(x * (0.18 + 0.1 * i)) for x in gold)
        d.ellipse([S - r * 0.75 - r, S * 0.32 - r, S - r * 0.75 + r, S * 0.32 + r], outline=c, width=10)
    # microphone glyph
    cx, cy = 2150, 960
    d.rounded_rectangle([cx - 190, cy - 420, cx + 190, cy + 220], radius=190, fill=gold)
    d.arc([cx - 300, cy - 160, cx + 300, cy + 400], start=0, end=180, fill=gold, width=55)
    d.rectangle([cx - 28, cy + 395, cx + 28, cy + 600], fill=gold)
    d.rounded_rectangle([cx - 200, cy + 580, cx + 200, cy + 640], radius=30, fill=gold)
    fb = ImageFont.truetype(ne.FONT_BOLD, 430)
    fm = ImageFont.truetype(ne.FONT_BOLD, 190)
    fs = ImageFont.truetype(ne.FONT_REG, 120)
    d.rounded_rectangle([220, 1700, 1040, 1880], radius=90, fill=gold)
    d.text((300, 1705), "PODCAST", font=ImageFont.truetype(ne.FONT_BOLD, 130), fill=(10, 21, 36))
    d.text((220, 1950), "Kristi", font=fb, fill=(255, 255, 255))
    d.text((230, 2420), "Τα νέα του crypto", font=fm, fill=gold)
    d.text((230, 2680), "κάθε πρωί · cryptoagora.gr", font=fs, fill=(170, 185, 205))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, "JPEG", quality=88)
    return path


# ---------------- RSS ----------------
def cover_for(st, host=None):
    """Both faces for the show, the presenter's own face for each episode. Covers live next to the feed."""
    champos = st.get("cover_url", "")
    name = {None: "podcast-cover.jpg", "fotis": "podcast-cover-fotis.jpg"}.get(host)
    if name and FEED_URL.startswith("http") and os.path.exists(f"docs/{name}"):
        return FEED_URL.rsplit("/", 1)[0] + "/" + name
    return champos


def write_feed(st, path="docs/feed.xml"):
    now = format_datetime(datetime.now(timezone.utc))
    items = []
    for e in reversed(st["episodes"][-300:]):
        items.append(f"""    <item>
      <title>{escape(e['title'])}</title>
      <description><![CDATA[{episode_html(e)}]]></description>
      <content:encoded><![CDATA[{episode_html(e)}]]></content:encoded>
      <itunes:summary>{escape(e['description'])}</itunes:summary>
      <enclosure url="{escape(e['audio_url'])}" length="{e['bytes']}" type="audio/mpeg"/>
      <guid isPermaLink="false">{escape(e['guid'])}</guid>
      <pubDate>{e['pub_date']}</pubDate>
      <itunes:duration>{int(e['duration'])}</itunes:duration>
      <itunes:image href="{escape(cover_for(st, e.get('host') or 'champos'))}"/>
      <itunes:episodeType>full</itunes:episodeType>
      <itunes:explicit>false</itunes:explicit>
      <link>{SITE}/category/eidiseis/</link>
    </item>""")
    self_link = f'\n    <atom:link href="{escape(FEED_URL)}" rel="self" type="application/rss+xml"/>' if FEED_URL else ""
    owner = (f"\n    <itunes:owner><itunes:name>cryptoagora.gr</itunes:name>"
             f"<itunes:email>{escape(EMAIL)}</itunes:email></itunes:owner>") if EMAIL else ""
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>{escape(SHOW_TITLE)}</title>
    <link>{SITE}/champos/</link>
    <language>el</language>
    <description>{escape(SHOW_DESC)}</description>
    <itunes:summary>{escape(SHOW_DESC)}</itunes:summary>
    <itunes:author>{escape(SHOW_AUTHOR)}</itunes:author>{owner}
    <itunes:image href="{escape(cover_for(st))}"/>
    <image><url>{escape(cover_for(st))}</url><title>{escape(SHOW_TITLE)}</title><link>{SITE}/champos/</link></image>
    <itunes:category text="Business"><itunes:category text="Investing"/></itunes:category>
    <itunes:category text="News"><itunes:category text="Tech News"/></itunes:category>
    <itunes:explicit>false</itunes:explicit>
    <itunes:type>episodic</itunes:type>
    <lastBuildDate>{now}</lastBuildDate>{self_link}
{chr(10).join(items)}
  </channel>
</rss>
"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(xml)


# ---------------- main ----------------
def remove_all_episodes(st):
    """Take every episode out of the feed (Spotify follows the feed) and delete the mp3 files on WordPress."""
    for ep in st["episodes"]:
        stem = ep["audio_url"].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        r = requests.get(f"{ne.WP_URL}/wp-json/wp/v2/media", params={"search": stem, "per_page": 20},
                         auth=(ne.WP_USER, ne.WP_APP_PASSWORD), headers=ne.UA, timeout=30)
        gone = 0
        for m in r.json() if r.status_code == 200 else []:
            if m.get("source_url", "").rsplit("/", 1)[-1].startswith(stem):
                d = requests.delete(f"{ne.WP_URL}/wp-json/wp/v2/media/{m['id']}", params={"force": "true"},
                                    auth=(ne.WP_USER, ne.WP_APP_PASSWORD), headers=ne.UA, timeout=30)
                gone += d.status_code == 200
        log(f"[podcast] removed episode {ep['date']} ({ep['title'][:50]}), mp3 files deleted: {gone}")
    st["episodes"] = []
    save(st)
    write_feed(st)
    log("[podcast] feed now has 0 episodes")


def script_words(s):
    return sum(len(str(x.get("text", "") if isinstance(x, dict) else x).split()) for x in s.get("paragraphs", []))


def telegram_episode(st, day):
    """Announce today's episode in the Telegram channel, once per day. Never fails the run."""
    eps = [e for e in st["episodes"] if e["date"] == day]
    if not (eps and ne.TG_TOKEN and ne.TG_CHAT) or any(e.get("telegram") for e in eps):
        return
    e = eps[-1]
    about = e["description"].split(" Τα πλήρη άρθρα στο")[0].strip()[:500]
    text = (f"🎙️ <b>{escape(e['title'])}</b>\n\n{escape(about)}\n\n"
            f"⏱️ {e['duration'] // 60}:{e['duration'] % 60:02d} λεπτά με τον {HOSTS.get(e.get('host', 'champos'), HOST)['acc']}\n\n"
            f"🎧 <a href=\"{SPOTIFY_SHOW}\">Άκουσέ το στο Spotify</a>")
    if e.get("youtube"):
        text += f"\n▶️ <a href=\"{e['youtube'][0]}\">Δες το στο YouTube</a>"
    text += "\n\n<i>Δημιουργήθηκε με AI. Δεν αποτελεί επενδυτική συμβουλή.</i>"
    try:
        base = f"https://api.telegram.org/bot{ne.TG_TOKEN}"
        r = requests.post(f"{base}/sendPhoto", data={"chat_id": ne.TG_CHAT, "photo": st.get("cover_url", ""),
                                                     "caption": text, "parse_mode": "HTML"}, timeout=30)
        if r.status_code == 400:  # Telegram could not use the cover: send the text alone
            r = requests.post(f"{base}/sendMessage", data={"chat_id": ne.TG_CHAT, "text": text,
                                                           "parse_mode": "HTML"}, timeout=30)
        if r.status_code == 200 and r.json().get("ok"):
            e["telegram"] = True
            save(st)
            log("[telegram] episode sent")
        else:
            log(f"[telegram] episode failed: {r.text[:160].replace(ne.TG_TOKEN, '***')}")
    except requests.exceptions.ReadTimeout:
        e["telegram"] = True  # it may have arrived: better no post than a double one
        save(st)
        log("[telegram] no answer in time, not sending again")
    except Exception as ex:
        log(f"[telegram] episode failed: {type(ex).__name__}")


def main():
    st = load()
    if os.environ.get("REMOVE_EPISODES") == "true":
        remove_all_episodes(st)
        return
    cover = os.environ.get("PODCAST_COVER_URL", "").strip()
    if cover and cover != st.get("cover_url"):
        st["cover_url"] = cover
        save(st)
        log(f"[podcast] cover set to {cover}")
    athens = datetime.now(ZoneInfo("Europe/Athens"))
    day = athens.strftime("%Y-%m-%d")
    global HOST, VOICE
    host_key, HOST = host_for(day)
    VOICE = os.environ.get("PODCAST_VOICE", "").strip() or HOST["voice"]
    os.environ["AVATAR_FILE"], os.environ["PERSONA_NAME"], os.environ["PERSONA_ACC"] = \
        HOST["avatar"], HOST["name"], HOST["acc"]
    vid = sys.modules.get("video")
    if vid:  # already imported: give it today's presenter too
        vid.AVATAR, vid.NAME, vid.NAME_ACC = HOST["avatar"], HOST["name"], HOST["acc"]
    log(f"[podcast] presenter: {HOST['name']}, voice {VOICE}")
    if any(e["date"] == day for e in st["episodes"]) and os.environ.get("FORCE") != "true" and not VIDEO_TEST and not SHORT_ONLY:
        log(f"[podcast] episode for {day} already exists")
        telegram_episode(st, day)  # sends only if an earlier run could not
        write_feed(st)
        return
    if not st.get("cover_url"):
        st["cover_url"] = wp_upload(open(make_show_cover(), "rb").read(), "kristi-podcast-cover.jpg", "image/jpeg")
        log(f"[podcast] cover uploaded {st['cover_url']}")
        save(st)

    arts = recent_articles()
    log(f"[podcast] {len(arts)} Kristi articles in the last 26h")
    if len(arts) < 2:
        log("[podcast] not enough news for an episode, skipping")
        write_feed(st)
        return
    date_words = f"{DAYS[athens.weekday()]} {athens.day} {MONTHS[athens.month - 1]}"
    block = "\n\n".join(f"### {a['title']}\n{a['text']}" for a in arts)
    model = ne.resolve_model()
    past = history(st, day)
    log("[memory] previous episodes in prompt: " + str(past.count(":\n")))
    prompt = SCRIPT_PROMPT.format(host=HOST["name"], date=date_words, articles=block, history=past)
    s = ne.gemini(model, prompt)
    n = script_words(s)
    if not 600 <= n <= 790:  # about 5 minutes with the market section: ask once more, keep the closest
        log(f"[podcast] script has {n} words, asking once for the right length")
        try:
            s2 = ne.gemini(model, prompt + f"\n\nΗ προηγούμενη προσπάθεια βγήκε {n} λέξεις. Γράψε το ξανά με 680 έως "
                           "740 λέξεις συνολικά, " + ("με περισσότερα στοιχεία από τα άρθρα και χωρίς επαναλήψεις."
                                                      if n < 600 else "κρατώντας μόνο τα πιο σημαντικά στοιχεία."))
            n2 = script_words(s2)
            log(f"[podcast] second script has {n2} words")
            if abs(n2 - 700) < abs(n - 700):
                s = s2
        except Exception as e:
            log(f"[podcast] keeping the first script: {type(e).__name__}")
    memory = [ne.clean(str(m)).strip()[:300] for m in (s.get("memory") or []) if str(m).strip()][:8]
    raw = s.get("paragraphs", [])
    items = [(x.get("headline", ""), x.get("text", "")) if isinstance(x, dict) else ("", x) for x in raw]
    items = [(screen_numbers(ne.clean(h).strip()), speakable(t)) for h, t in items if t and t.strip()]
    has_market = False
    try:
        items.insert(1, market.section(log))
        has_market = True
        log("[market] " + items[1][0].replace("\n", ", ").replace("|", " "))
    except Exception as e:
        log(f"[market] prices failed, episode goes out without them: {type(e).__name__}: {str(e)[:80]}")
    paras = [t for _, t in items]
    words = sum(len(p.split()) for p in paras)
    log(f"[podcast] script: {len(paras)} paragraphs, {words} words")
    if words < 250:
        raise RuntimeError("script too short")

    title = screen_numbers(ne.clean(s.get("title", "")).strip()) or f"Τα νέα του crypto, {date_words}"
    vtitle = title  # the date is shown by every app, the first words of the title are kept for the topic
    desc = f"{date_words}. " + ne.clean(s.get("description", "")).strip() + " Τα πλήρη άρθρα στο cryptoagora.gr. Δεν αποτελεί επενδυτική συμβουλή."

    os.makedirs("output", exist_ok=True)
    with open(f"output/podcast-{day}.txt", "w", encoding="utf-8") as f:
        f.write(title + "\n\n" + "\n\n".join(paras))
    dur, segs = synthesize(paras, "output/ep.wav")
    for seg, (h, t) in zip(segs, items):
        seg["headline"], seg["text"] = h, t
    if has_market:
        segs[1]["market"] = True  # own slide label, never a Short
    to_mp3("output/ep.wav", "output/ep.mp3", title)
    data = open("output/ep.mp3", "rb").read()

    if SHORT_ONLY:
        log("[podcast] short only mode: one public Short to YouTube, Facebook and Instagram, podcast not changed")
        import video
        video.publish_all(segs, "output/ep.mp3", vtitle, desc, date_words, arts, social_upload=wp_upload,
                          only_short=True)
        return

    if VIDEO_TEST:
        log("[podcast] video test mode: podcast feed and state are not changed, YouTube uploads are private")
        os.environ["YT_PRIVACY"] = "private"
        import video
        video.publish_all(segs, "output/ep.mp3", vtitle, desc, date_words, arts, preview_upload=wp_upload)
        return

    url = wp_upload(data, f"kristi-podcast-{day}.mp3", "audio/mpeg")
    log(f"[podcast] uploaded {url} ({len(data) / 1e6:.1f} MB, {dur / 60:.1f} min)")

    ep = {"date": day, "title": title, "description": desc, "audio_url": url,
          "bytes": len(data), "duration": round(dur), "guid": f"kristi-{day}", "host": host_key,
          "pub_date": format_datetime(datetime.now(timezone.utc)), "memory": memory}
    st["episodes"].append(ep)
    save(st)
    write_feed(st)

    if os.environ.get("VIDEO", "true").lower() == "true":
        try:
            import video
            res = video.publish_all(segs, "output/ep.mp3", vtitle, desc, date_words, arts, social_upload=wp_upload)
            ep["youtube"] = [u for k, _, u in res if not k.endswith("preview")]
            save(st)
            write_feed(st)  # episode notes now include the day's video
        except Exception as e:
            log(f"[video] failed: {e}")
    telegram_episode(st, day)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"# 🎙️ {title}\n\nΆκου: {url}\n\nΔιάρκεια: {dur / 60:.1f} λεπτά\n\n*{desc}*\n\n---\n\n"
                    + "\n\n".join(paras) + "\n")


if __name__ == "__main__":
    import signal

    def _term(signum, frame):
        log(f"[podcast] stopped by signal {signum}")
        write_run_report()
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, _term)
    crash = None
    try:
        main()
    except BaseException as e:
        crash = e
        raise
    finally:
        write_run_report()
        try:
            import maintenance
            issues = [l for l in ne.RUN_LOG if re.search(r"failed|WRONG START|crashed|Traceback", l)]
            if crash is not None and not isinstance(crash, SystemExit):
                issues.append(f"το podcast σταμάτησε με σφάλμα: {type(crash).__name__}: {str(crash)[:200]}")
            elif isinstance(crash, SystemExit) and crash.code not in (0, None):
                issues.append(f"το podcast σταμάτησε (κωδικός {crash.code})")
            if issues:
                maintenance.alert("Πρόβλημα στο πρωινό podcast/βίντεο:\n• " + "\n• ".join(issues[:8]) +
                                  "\n\nhttps://github.com/cryptoagora-gr/cryptoagora-news/actions")
        except Exception as e:
            print(f"[alert] could not send: {e}")
