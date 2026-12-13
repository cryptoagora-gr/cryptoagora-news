"""cryptoagora.gr news engine (test phase).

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


def main():
    if not API_KEY:
        sys.exit("GEMINI_API_KEY secret is missing.")
    model = resolve_model()
    log(f"[model] using {model}")
    items = fetch_items()
    log(f"[feed] {len(items)} recent items")
    chosen = pick(items, COUNT + 3)  # extra candidates in case some get skipped
    if not chosen:
        sys.exit("No recent news found.")

    os.makedirs("output", exist_ok=True)
    results = []
    for it in chosen:
        log(f"[story] {it['source']}: {it['title'][:80]}")
        text = page_text(it["link"]) or it["summary"]
        log(f"[story] source text {len(text)} chars")
        try:
            art = gemini(model, PROMPT.format(persona=PERSONA, source=it["source"], title=it["title"],
                                              summary=it["summary"], text=text))
        except Exception as e:
            log(f"[story] skipped: {type(e).__name__}: {str(e)[:200]}")
            continue
        if art.get("crypto_relevant") is False:
            log("[story] skipped: not about crypto")
            continue
        if art.get("sensitive") is True:
            log("[story] skipped: sensitive topic")
            continue
        stiff = [w for w in ("συγκεκριμέν", "εν λόγω", "στο επίκεντρο") if w in art.get("body_html", "")]
        if stiff:
            log(f"[style] stiff phrasing left: {stiff}")
        for k in ("title", "excerpt", "body_html", "opinion"):
            art[k] = clean(art.get(k, ""))
        art["source_name"] = it["source"]
        art["source_url"] = it["link"]
        art["original_title"] = it["title"]
        results.append(art)
        log(f"[ok] {art['title']}")
        if len(results) >= COUNT:
            break

    if not results:
        sys.exit("No article was written. See [gemini] lines above.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    with open(f"output/articles-{stamp}.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    md = [f"# Δοκιμαστικά άρθρα ({len(results)})\n", f"Μοντέλο: `{model}`\n"]
    for a in results:
        body = BeautifulSoup(a["body_html"], "html.parser").get_text("\n\n", strip=True)
        md += [
            "---", f"## {a['title']}", f"*{a['excerpt']}*", "", body, "",
            f"**Η γνώμη της {PERSONA}:** {a['opinion']}", "",
            f"Πηγή: [{a['source_name']}]({a['source_url']}) ({html.escape(a['original_title'])})",
            f"Tags: {', '.join(a.get('tags', []))} | Keyword: {a.get('focus_keyword', '')}", "",
        ]
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    out = "\n".join(md)
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(out)
    with open(f"output/articles-{stamp}.md", "w", encoding="utf-8") as f:
        f.write(out)


if __name__ == "__main__":
    main()
