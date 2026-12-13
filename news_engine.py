"""cryptoagora.gr news engine.

Fetches crypto news from RSS feeds, picks the newest unique stories,
and asks Gemini to write original Greek articles. Results are written
to output/ and to the GitHub Actions job summary for review.
"""
import json
import os
import re
import sys
import time
import html
from datetime import datetime, timezone

import feedparser
import requests
from bs4 import BeautifulSoup

API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest").strip()
PERSONA = os.environ.get("PERSONA_NAME", "Kristi").strip()
COUNT = int(os.environ.get("ARTICLE_COUNT", "3"))
MAX_AGE_HOURS = int(os.environ.get("MAX_AGE_HOURS", "24"))

FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("Bitcoin Magazine", "https://bitcoinmagazine.com/.rss/full/"),
]

UA = {"User-Agent": "Mozilla/5.0 (compatible; cryptoagora-news/1.0)"}
API_ROOT = "https://generativelanguage.googleapis.com/v1beta"


def log(msg):
    print(msg, flush=True)


def fetch_items():
    items = []
    now = time.time()
    for source, url in FEEDS:
        try:
            r = requests.get(url, headers=UA, timeout=20)
            feed = feedparser.parse(r.content)
        except Exception as e:  # one bad feed must not stop the run
            log(f"[feed] {source} failed: {e}")
            continue
        for e in feed.entries[:15]:
            ts = None
            for key in ("published_parsed", "updated_parsed"):
                if e.get(key):
                    ts = time.mktime(e[key])
                    break
            if ts and now - ts > MAX_AGE_HOURS * 3600:
                continue
            summary = BeautifulSoup(e.get("summary", ""), "html.parser").get_text(" ", strip=True)
            items.append({
                "source": source,
                "title": e.get("title", "").strip(),
                "link": e.get("link", "").strip(),
                "summary": summary[:1200],
                "ts": ts or 0,
            })
        log(f"[feed] {source}: ok")
    items.sort(key=lambda x: x["ts"], reverse=True)
    return items


def similar(a, b):
    wa = set(re.findall(r"[a-z0-9]{4,}", a.lower()))
    wb = set(re.findall(r"[a-z0-9]{4,}", b.lower()))
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) > 0.5


ROUNDUP = re.compile(
    r"what happened in crypto|this week in|weekly (recap|roundup)|daily (recap|roundup|brief)|"
    r"morning (brief|minute)|newsletter|podcast|price prediction|price analysis|sponsored|"
    r"press release|live updates|\bquiz\b",
    re.I,
)


def pick(items, n):
    chosen = []
    for it in items:
        if not it["title"] or not it["link"]:
            continue
        if ROUNDUP.search(it["title"]) or "/sponsored/" in it["link"] or "/press-release" in it["link"]:
            log(f"[pick] skip roundup/promo: {it['title'][:70]}")
            continue
        if any(similar(it["title"], c["title"]) for c in chosen):
            continue
        chosen.append(it)
        if len(chosen) == n:
            break
    return chosen


def page_text(url):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
            tag.decompose()
        paras = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
        text = "\n".join(p for p in paras if len(p) > 60)
        return text[:7000]
    except Exception as e:
        log(f"[page] {url} failed: {e}")
        return ""


def resolve_model():
    """Use MODEL if it exists, otherwise fall back to a Flash model the key can use."""
    r = requests.get(f"{API_ROOT}/models", params={"key": API_KEY, "pageSize": 200}, timeout=30)
    r.raise_for_status()
    names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    if MODEL in names:
        return MODEL
    flash = [n for n in names if "flash" in n and "lite" not in n and "image" not in n
             and "tts" not in n and "audio" not in n and "live" not in n]
    if not flash:
        raise SystemExit(f"No usable Flash model. Available: {names}")
    flash.sort(reverse=True)
    log(f"[model] {MODEL} not found, using {flash[0]}")
    return flash[0]


PROMPT = """Είσαι η {persona}, η AI δημοσιογράφος του cryptoagora.gr, ενός ελληνικού site για crypto.
Γράψε ένα ΠΡΩΤΟΤΥΠΟ ελληνικό άρθρο ειδήσεων βασισμένο ΜΟΝΟ στα στοιχεία της πηγής παρακάτω.

Κανόνες:
1. Χρησιμοποίησε μόνο γεγονότα, αριθμούς και ονόματα που υπάρχουν στην πηγή. Μην επινοείς τίποτα. Αν ένα στοιχείο δεν είναι σαφές, μην το γράψεις.
2. Γράψε με δικά σου λόγια και δική σου δομή. ΜΗΝ μεταφράζεις προτάσεις της πηγής. Καμία παράθεση πάνω από 10 λέξεις.
3. Ζωντανά, φυσικά ελληνικά, σαν έμπειρος δημοσιογράφος που μιλάει στον αναγνώστη. Πρώτη πρόταση: το βασικό νέο, απλά και καθαρά. Όχι γραφειοκρατικό ύφος: απόφυγε το "η συγκεκριμένη", "εν λόγω", "εν τω μεταξύ", "στο επίκεντρο", "αξίζει να σημειωθεί". Μην επαναλαμβάνεις την ίδια πληροφορία. Κράτα τους διεθνείς όρους (Bitcoin, ETF, stablecoin, DeFi) όπως είναι.
4. ΜΗΝ χρησιμοποιείς παύλες (—, –) ούτε " - " για να ενώνεις προτάσεις. Χρησιμοποίησε κόμματα, τελείες, άνω και κάτω τελεία.
5. Μήκος σώματος: 250 έως 400 λέξεις. Αν η πηγή έχει λίγα στοιχεία, γράψε λιγότερα αντί να γεμίζεις.
6. Καμία επενδυτική συμβουλή. Μην λες σε κανέναν να αγοράσει ή να πουλήσει.
7. Ένα άρθρο, ένα θέμα. Αν η πηγή καλύπτει πολλά άσχετα θέματα, γράψε μόνο για το πιο σημαντικό.
8. Για κατηγορίες, έρευνες, hacks ή δικαστικές υποθέσεις, γράψε "σύμφωνα με" την πηγή και μην παρουσιάζεις ισχυρισμούς ως αποδεδειγμένα γεγονότα.
9. Στο τέλος, ενότητα "Η γνώμη της {persona}": 2 έως 4 προτάσεις με έξυπνη, λίγο καυστική ματιά. Σχολιάζει την είδηση και τι σημαίνει για τον αναγνώστη. ΔΕΝ κατηγορεί και ΔΕΝ γενικεύει αρνητικά για εταιρείες, coins ή πρόσωπα πέρα από όσα λέει η πηγή. Χωρίς προβλέψεις τιμής.

Πρώτα κρίνε την είδηση:
"crypto_relevant": true μόνο αν το κύριο θέμα είναι crypto, blockchain, Web3, stablecoins ή ρυθμίσεις/αγορές που αφορούν άμεσα τα crypto. Αλλιώς false.
"sensitive": true αν το κύριο θέμα αφορά αυτοκτονία, αυτοτραυματισμό, θάνατο ή βία κατά προσώπων, ή εθισμό στον τζόγο. Αλλιώς false.

Επίστρεψε ΜΟΝΟ JSON με αυτά τα πεδία:
{{
  "crypto_relevant": true,
  "sensitive": false,
  "title": "ελκυστικός τίτλος έως 90 χαρακτήρες",
  "excerpt": "περίληψη 1 έως 2 προτάσεων για meta description, έως 155 χαρακτήρες",
  "body_html": "το σώμα σε απλό HTML με <p>, <h2>, <ul>/<li>, <strong>. Χωρίς <h1>.",
  "opinion": "η γνώμη της {persona} ως απλό κείμενο",
  "tags": ["3 έως 5 tags στα ελληνικά ή διεθνείς όρους"],
  "focus_keyword": "μία κύρια λέξη κλειδί για SEO"
}}

ΠΗΓΗ: {source}
ΤΙΤΛΟΣ: {title}
ΠΕΡΙΛΗΨΗ: {summary}
ΚΕΙΜΕΝΟ:
{text}
"""


EDITOR_PROMPT = """Είσαι ο αρχισυντάκτης του cryptoagora.gr. Έλεγξε το ΠΡΟΣΧΕΔΙΟ άρθρου απέναντι στην ΠΗΓΗ και διόρθωσέ το.

Έλεγχοι:
1. Κάθε γεγονός, αριθμός, ημερομηνία, όνομα και απόδοση ("σύμφωνα με", "προειδοποίησε ο Χ") πρέπει να στηρίζεται ξεκάθαρα στην πηγή. Ό,τι δεν στηρίζεται ή αποδίδεται σε λάθος πρόσωπο/οργανισμό, ΣΒΗΣ' ΤΟ ή διόρθωσέ το.
2. Ισχυρισμοί για παρανομίες, κατηγορίες, hacks: πρέπει να γράφονται ως "σύμφωνα με [πηγή]", όχι ως αποδεδειγμένα.
3. Η "γνώμη" δεν επιτρέπεται να κατηγορεί ή να γενικεύει αρνητικά για εταιρείες, coins ή πρόσωπα (π.χ. "το αγαπημένο εργαλείο των εγκληματιών"). Ξαναγράψ' την ώστε να σχολιάζει την είδηση χωρίς τέτοιες γενικεύσεις. Χωρίς προβλέψεις τιμής, χωρίς συμβουλές αγοράς/πώλησης.
4. Ύφος: φυσικά, ζωντανά ελληνικά. Αντικατέστησε τις φράσεις "η συγκεκριμένη/ο συγκεκριμένος/το συγκεκριμένο", "εν λόγω", "στο επίκεντρο", "αξίζει να σημειωθεί". Καμία παύλα (—, –, " - ").
5. Κράτα την ίδια δομή JSON και το HTML του σώματος.

Αν το άρθρο έχει σοβαρό πρόβλημα που δεν διορθώνεται (π.χ. η πηγή δεν στηρίζει το βασικό νέο, ή το θέμα δεν είναι crypto), βάλε "verdict": "reject".

Επίστρεψε ΜΟΝΟ JSON:
{{
  "verdict": "ok" ή "reject",
  "issues": ["σύντομη λίστα με ό,τι διόρθωσες ή απέρριψες"],
  "title": "...", "excerpt": "...", "body_html": "...", "opinion": "...", "tags": [...], "focus_keyword": "..."
}}

ΠΡΟΣΧΕΔΙΟ:
{draft}

ΠΗΓΗ: {source}
ΤΙΤΛΟΣ ΠΗΓΗΣ: {title}
ΚΕΙΜΕΝΟ ΠΗΓΗΣ:
{text}
"""

THINKING = {"thinkingConfig": {"thinkingLevel": "low"}}


def gemini(model, prompt):
    global THINKING
    for attempt in range(4):
        cfg = {"temperature": 0.6, "responseMimeType": "application/json", **THINKING}
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": cfg}
        t0 = time.time()
        try:
            r = requests.post(f"{API_ROOT}/models/{model}:generateContent",
                              params={"key": API_KEY}, json=body, timeout=300)
        except requests.RequestException as e:
            log(f"[gemini] network error after {time.time()-t0:.0f}s: {type(e).__name__}")
            time.sleep(10)
            continue
        log(f"[gemini] HTTP {r.status_code} in {time.time()-t0:.0f}s")
        if r.status_code == 200:
            data = r.json()
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            m = re.search(r"\{.*\}", text, re.S)
            if not m:
                log(f"[gemini] no JSON in reply: {text[:200]}")
                continue
            return json.loads(m.group(0))
        log(f"[gemini] error body: {r.text[:300]}")
        if r.status_code == 400 and THINKING and "thinking" in r.text.lower():
            log("[gemini] model rejects thinkingLevel, retrying without it")
            THINKING = {}
            continue
        if r.status_code in (429, 500, 503):
            time.sleep(15 * (attempt + 1))
            continue
        break
    raise RuntimeError("Gemini call failed")


DASHES = re.compile(r"\s*[\u2014\u2013]\s*|\s+-\s+")


def clean(s):
    return DASHES.sub(", ", s) if isinstance(s, str) else s


# ---------------- WordPress ----------------
WP_URL = os.environ.get("WP_URL", "").strip().rstrip("/")
WP_USER = os.environ.get("WP_USER", "").strip()
WP_APP_PASSWORD = os.environ.get("WP_APP_PASSWORD", "").strip().replace(" ", "")
WP_CATEGORY = os.environ.get("WP_CATEGORY", "").strip()      # category id
PUBLISH = os.environ.get("PUBLISH", "false").lower() == "true"
MAX_PER_DAY = int(os.environ.get("MAX_PER_DAY", "12"))
STATE_FILE = "state/published.json"

DISCLOSURE = (
    '<p class="ai-disclosure"><em>Το άρθρο γράφτηκε αυτόματα από την {persona}, την AI δημοσιογράφο '
    'του cryptoagora.gr, με βάση δημοσιευμένες πηγές. Δεν αποτελεί επενδυτική συμβουλή.</em></p>'
)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"published": [], "skipped": []}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    state["published"] = state["published"][-500:]
    state["skipped"] = state.get("skipped", [])[-500:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def published_today(state):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return sum(1 for p in state["published"] if p.get("date", "").startswith(today))


def build_content(a):
    opinion = html.escape(a["opinion"])
    src = html.escape(a["source_name"])
    url = html.escape(a["source_url"], quote=True)
    return (
        a["body_html"]
        + f'\n<h2>Η γνώμη της {PERSONA}</h2>\n<p>{opinion}</p>\n'
        + f'<p>Πηγή: <a href="{url}" target="_blank" rel="nofollow noopener">{src}</a></p>\n'
        + DISCLOSURE.format(persona=PERSONA)
    )


def wp_publish(a):
    slug = make_slug(a["title"])
    payload = {
        "title": a["title"],
        "slug": slug,
        "content": build_content(a),
        "excerpt": a["excerpt"],
        "status": "publish",
    }
    try:
        payload["featured_media"] = wp_upload_cover(a["title"], slug)
    except Exception as e:
        log(f"[wp] cover image failed, publishing without it: {str(e)[:200]}")
    if WP_CATEGORY:
        payload["categories"] = [int(c) for c in WP_CATEGORY.split(",") if c.strip()]
    r = requests.post(f"{WP_URL}/wp-json/wp/v2/posts", json=payload,
                      auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=60)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"WordPress HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    return data.get("id"), data.get("link")



# ---------------- cover image + slug ----------------
import io
import textwrap
import unicodedata

GREEK_LATIN = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i", "θ": "th", "ι": "i",
    "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x", "ο": "o", "π": "p", "ρ": "r", "σ": "s",
    "ς": "s", "τ": "t", "υ": "y", "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o",
}


def make_slug(title):
    t = unicodedata.normalize("NFD", title.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = t.replace("ου", "ou").replace("αυ", "af").replace("ευ", "ef").replace("αι", "ai").replace("ει", "ei").replace("οι", "oi")
    t = "".join(GREEK_LATIN.get(c, c) for c in t)
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    words = t.split("-")
    out = []
    for w in words:
        if len("-".join(out + [w])) > 70:
            break
        out.append(w)
    return "-".join(out) or "eidisi"


FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _wrap_px(text, font, max_w):
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if font.getlength(trial) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def make_cover(title):
    from PIL import Image, ImageDraw, ImageFont
    W, H = 1200, 630
    img = Image.new("RGB", (W, H), (10, 21, 36))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    for k, r in enumerate((430, 340, 250)):
        g.ellipse([W - 170 - r, 120 - r, W - 170 + r, 120 + r], outline=(212, 164, 66, 70 - k * 15), width=3)
    img.paste(glow, (0, 0), glow)
    d = ImageDraw.Draw(img)
    d.rectangle([0, H - 10, W, H], fill=(212, 164, 66))
    tag = ImageFont.truetype(FONT_BOLD, 26)
    d.rounded_rectangle([70, 64, 70 + d.textlength("ΕΙΔΗΣΕΙΣ", font=tag) + 40, 112], radius=24, fill=(212, 164, 66))
    d.text((90, 72), "ΕΙΔΗΣΕΙΣ", font=tag, fill=(10, 21, 36))
    max_w = W - 140
    for size in range(66, 34, -4):
        f = ImageFont.truetype(FONT_BOLD, size)
        lines = _wrap_px(title, f, max_w)
        if len(lines) <= 4 and all(f.getlength(l) <= max_w for l in lines):
            break
    lines = lines[:4]
    step = int(size * 1.22)
    y = 150 + (4 * step - len(lines) * step) // 2
    for i, line in enumerate(lines):
        d.text((70, y), line, font=f, fill=(240, 196, 98) if i == 0 else (255, 255, 255))
        y += step
    small = ImageFont.truetype(FONT_REG, 26)
    d.text((70, H - 70), "Kristi AI  ·  cryptoagora.gr", font=small, fill=(170, 182, 200))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88, optimize=True)
    return buf.getvalue()


def wp_upload_cover(title, slug):
    data = make_cover(title)
    r = requests.post(
        f"{WP_URL}/wp-json/wp/v2/media", data=data, auth=(WP_USER, WP_APP_PASSWORD), timeout=60,
        headers={**UA, "Content-Type": "image/jpeg",
                 "Content-Disposition": f'attachment; filename="{slug[:60]}.jpg"'},
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"media HTTP {r.status_code}: {r.text[:200]}")
    mid = r.json()["id"]
    requests.post(f"{WP_URL}/wp-json/wp/v2/media/{mid}", json={"alt_text": title},
                  auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=30)
    return mid


def backfill(state):
    """Give Kristi's recent posts a cover image and a Latin slug if they lack them."""
    ids = [p["wp_id"] for p in state.get("published", [])[-20:] if p.get("wp_id")]
    for pid in ids:
        try:
            r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts/{pid}",
                             params={"context": "edit", "_fields": "id,title,slug,featured_media"},
                             auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=30)
            if r.status_code != 200:
                log(f"[backfill] cannot read #{pid}: HTTP {r.status_code}")
                continue
            p = r.json()
        except Exception as e:
            log(f"[backfill] cannot read #{pid}: {e}")
            continue
        title = BeautifulSoup(p["title"].get("raw") or p["title"].get("rendered", ""), "html.parser").get_text()
        upd = {}
        if not p.get("featured_media"):
            try:
                upd["featured_media"] = wp_upload_cover(title, make_slug(title))
            except Exception as e:
                log(f"[backfill] cover failed for #{pid}: {e}")
        slug = p.get("slug", "")
        if "%" in slug or re.search(r"[^\x00-\x7f]", slug):
            upd["slug"] = make_slug(title)
        if upd:
            r = requests.post(f"{WP_URL}/wp-json/wp/v2/posts/{pid}", json=upd,
                              auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=30)
            log(f"[backfill] post #{pid} {sorted(upd)} -> HTTP {r.status_code}")


# ---------------- main ----------------
def main():
    if not API_KEY:
        sys.exit("GEMINI_API_KEY secret is missing.")
    if PUBLISH and not (WP_URL and WP_USER and WP_APP_PASSWORD):
        sys.exit("PUBLISH is on but WP_URL / WP_USER / WP_APP_PASSWORD is missing.")

    state = load_state()
    if PUBLISH:
        backfill(state)
    state.setdefault("skipped", [])
    done_urls = {p["source_url"] for p in state["published"]} | set(state["skipped"])
    done_titles = [p.get("original_title", "") for p in state["published"][-200:]]
    left_today = MAX_PER_DAY - published_today(state)
    if PUBLISH and left_today <= 0:
        log(f"[limit] daily limit of {MAX_PER_DAY} reached, nothing to do")
        return
    want = min(COUNT, left_today) if PUBLISH else COUNT

    model = resolve_model()
    log(f"[model] using {model}")
    items = fetch_items()
    log(f"[feed] {len(items)} recent items")
    fresh = [i for i in items if i["link"] not in done_urls
             and not any(similar(i["title"], t) for t in done_titles)]
    log(f"[feed] {len(fresh)} not yet covered")
    chosen = pick(fresh, want + 4)
    if not chosen:
        log("[feed] nothing new to write about")
        return

    os.makedirs("output", exist_ok=True)
    results = []
    for it in chosen:
        if len(results) >= want:
            break
        log(f"[story] {it['source']}: {it['title'][:80]}")
        text = page_text(it["link"]) or it["summary"]
        if len(text) < 200:
            log("[story] skipped: source text too short to write from")
            continue
        try:
            draft = gemini(model, PROMPT.format(persona=PERSONA, source=it["source"], title=it["title"],
                                                summary=it["summary"], text=text))
        except Exception as e:
            log(f"[story] skipped (writer): {type(e).__name__}: {str(e)[:200]}")
            continue
        if draft.get("crypto_relevant") is False or draft.get("sensitive") is True:
            log("[story] skipped: " + ("not about crypto" if draft.get("crypto_relevant") is False else "sensitive topic"))
            state["skipped"].append(it["link"])
            if PUBLISH:
                save_state(state)
            continue

        # Editor pass: fact check against the source, tone, rules.
        draft_view = {k: draft.get(k) for k in ("title", "excerpt", "body_html", "opinion", "tags", "focus_keyword")}
        try:
            art = gemini(model, EDITOR_PROMPT.format(
                draft=json.dumps(draft_view, ensure_ascii=False), source=it["source"],
                title=it["title"], text=text))
        except Exception as e:
            log(f"[story] skipped (editor): {type(e).__name__}: {str(e)[:200]}")
            continue
        for issue in art.get("issues", [])[:8]:
            log(f"[editor] {str(issue)[:160]}")
        if art.get("verdict") != "ok":
            log("[story] rejected by editor, not published")
            state["skipped"].append(it["link"])
            if PUBLISH:
                save_state(state)
            continue
        if not all(art.get(k) for k in ("title", "body_html", "opinion")):
            log("[story] skipped: editor returned incomplete article")
            continue

        for k in ("title", "excerpt", "body_html", "opinion"):
            art[k] = clean(art.get(k, ""))
        art["source_name"] = it["source"]
        art["source_url"] = it["link"]
        art["original_title"] = it["title"]

        if PUBLISH:
            try:
                post_id, link = wp_publish(art)
            except Exception as e:
                log(f"[wp] publish failed: {str(e)[:300]}")
                sys.exit(1)  # stop the run so the failure is visible
            art["wp_id"], art["wp_link"] = post_id, link
            state["published"].append({
                "date": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                "source_url": it["link"], "original_title": it["title"],
                "wp_id": post_id, "wp_link": link,
            })
            save_state(state)
            log(f"[wp] published #{post_id}: {link}")
        results.append(art)
        log(f"[ok] {art['title']}")

    if not results:
        log("No article passed all checks this run.")
        return

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    with open(f"output/articles-{stamp}.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    head = "Δημοσιεύτηκαν" if PUBLISH else "Δοκιμαστικά άρθρα"
    md = [f"# {head} ({len(results)})\n", f"Μοντέλο: `{model}`\n"]
    for a in results:
        body = BeautifulSoup(a["body_html"], "html.parser").get_text("\n\n", strip=True)
        md += ["---", f"## {a['title']}"]
        if a.get("wp_link"):
            md.append(f"Στο site: {a['wp_link']}")
        md += [f"*{a['excerpt']}*", "", body, "",
               f"**Η γνώμη της {PERSONA}:** {a['opinion']}", "",
               f"Πηγή: [{a['source_name']}]({a['source_url']}) ({html.escape(a['original_title'])})", ""]
    out = "\n".join(md)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(out)
    with open(f"output/articles-{stamp}.md", "w", encoding="utf-8") as f:
        f.write(out)


if __name__ == "__main__":
    main()
