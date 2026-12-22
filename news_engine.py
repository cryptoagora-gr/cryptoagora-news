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
from datetime import datetime, timedelta, timezone

import feedparser
import requests
from bs4 import BeautifulSoup

API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest").strip()
PERSONA = os.environ.get("PERSONA_NAME", "Χάμπος").strip()
PERSONA_GEN = os.environ.get("PERSONA_GEN", "Χάμπου").strip()     # genitive: η γνώμη του Χάμπου
PERSONA_ACC = os.environ.get("PERSONA_ACC", "Χάμπο").strip()      # accusative: από τον Χάμπο
PERSONA_PAGE = os.environ.get("PERSONA_PAGE", "/champos/").strip()
COUNT = int(os.environ.get("ARTICLE_COUNT", "3"))
MAX_AGE_HOURS = int(os.environ.get("MAX_AGE_HOURS", "24"))

FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("Bitcoin Magazine", "https://bitcoinmagazine.com/.rss/full/"),
    ("Blockworks", "https://blockworks.co/feed"),
    ("CryptoSlate", "https://cryptoslate.com/feed/"),
    ("The Defiant", "https://thedefiant.io/api/feed"),
    ("CryptoPotato", "https://cryptopotato.com/feed/"),
]

UA = {"User-Agent": "Mozilla/5.0 (compatible; cryptoagora-news/1.0)"}
API_ROOT = "https://generativelanguage.googleapis.com/v1beta"


RUN_LOG = []


def log(msg):
    print(msg, flush=True)
    RUN_LOG.append(str(msg))


def write_run_report():
    """Always leave a readable report in the GitHub run summary."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    keep = [l for l in RUN_LOG if not l.startswith("[feed] ") or "recent" in l or "covered" in l or "nothing" in l]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n\n## Αναφορά εκτέλεσης\n\n```\n" + "\n".join(keep[-120:]) + "\n```\n")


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
    r"press release|live updates|\bquiz\b|price target|\bais? weigh in|\bai predicts?|"
    r"\b(can|could|will)\b.{0,40}\b(hit|reach|plunge|crash|surge|soar|drop|fall|rally)( to)?\s*\$",
    re.I,
)


# Articles about where a price may go are allowed, but always carry their own disclaimer.
FORECAST = re.compile(
    r"price (prediction|analysis|target|forecast|outlook|roadmap)|\b(forecasts?|predicts?|predictions?)\b|"
    r"\banalysts?\b.{0,60}\b(rally|breakout|target|roadmap|bottom|upside|downside)\b|"
    r"\b(potential|towards?)\s+\$\s*\d[\d,.]*k?\b(?!\s*(million|billion|trillion|[mb]n))",
    re.I,
)


def is_forecast(draft, original_title):
    return draft.get("price_forecast") is True or bool(FORECAST.search(original_title or ""))


# Stories that matter to a Greek reader come first: rules, tax, exchanges, safety, the EU.
PRIORITY = re.compile(
    r"\bgreece\b|greek|\beu\b|europe|\bmica\b|\besma\b|regulat|\blaw\b|\btax|license|licence|"
    r"kraken|binance|coinbase|revolut|exchange|stablecoin|\bhack|exploit|scam|fraud|phishing|"
    r"\becb\b|digital euro|\bsec\b|\betf\b",
    re.I,
)


def priority(it):
    return 1 if PRIORITY.search(it["title"] + " " + it.get("summary", "")[:300]) else 0


def pick(items, n):
    chosen = []
    items = sorted(items, key=priority, reverse=True)  # stable: newest first within each group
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


PROMPT = """Είσαι ο {persona}, ο AI δημοσιογράφος του cryptoagora.gr, ενός ελληνικού site για crypto.
Γράψε ένα ΠΡΩΤΟΤΥΠΟ ελληνικό άρθρο ειδήσεων βασισμένο ΜΟΝΟ στα στοιχεία της πηγής παρακάτω.

Κανόνες:
1. Χρησιμοποίησε μόνο γεγονότα, αριθμούς και ονόματα που υπάρχουν στην πηγή. Μην επινοείς τίποτα. Αν ένα στοιχείο δεν είναι σαφές, μην το γράψεις.
2. Γράψε με δικά σου λόγια και δική σου δομή. ΜΗΝ μεταφράζεις προτάσεις της πηγής. Καμία παράθεση πάνω από 10 λέξεις.
3. Ζωντανά, φυσικά ελληνικά, σαν έμπειρος δημοσιογράφος που μιλάει στον αναγνώστη. Πρώτη πρόταση: το βασικό νέο, απλά και καθαρά. Όχι γραφειοκρατικό ύφος: απόφυγε το "η συγκεκριμένη", "εν λόγω", "εν τω μεταξύ", "στο επίκεντρο", "αξίζει να σημειωθεί". Μην επαναλαμβάνεις την ίδια πληροφορία. Κράτα τους διεθνείς όρους (Bitcoin, ETF, stablecoin, DeFi) όπως είναι.
4. ΜΗΝ χρησιμοποιείς παύλες (—, –) ούτε " - " για να ενώνεις προτάσεις. Χρησιμοποίησε κόμματα, τελείες, άνω και κάτω τελεία.
5. Μήκος σώματος: 300 έως 480 λέξεις μαζί με την ενότητα για την Ελλάδα. Αν η πηγή έχει λίγα στοιχεία, γράψε λιγότερα αντί να γεμίζεις.
6. Καμία επενδυτική συμβουλή. Μην λες σε κανέναν να αγοράσει ή να πουλήσει.
7. Ένα άρθρο, ένα θέμα. Αν η πηγή καλύπτει πολλά άσχετα θέματα, γράψε μόνο για το πιο σημαντικό.
8. Για κατηγορίες, έρευνες, hacks ή δικαστικές υποθέσεις, γράψε "σύμφωνα με" την πηγή και μην παρουσιάζεις ισχυρισμούς ως αποδεδειγμένα γεγονότα.
10. Εσωτερικοί σύνδεσμοι: πρόσθεσε στο body_html 2 έως 3 links <a href="..."> ΜΟΝΟ προς σελίδες από τη ΛΙΣΤΑ ΣΕΛΙΔΩΝ ΤΟΥ SITE πιο κάτω, και μόνο όπου ταιριάζουν φυσικά στο κείμενο (π.χ. η λέξη stablecoin οδηγεί στον οδηγό για stablecoins, η φορολογία στον υπολογιστή φόρου). Το κείμενο του link να είναι φυσική φράση της πρότασης, όχι "πατήστε εδώ". Αν τίποτα δεν ταιριάζει, μη βάλεις κανένα. ΚΑΝΕΝΑ άλλο link.
11. Μνήμη: παρακάτω υπάρχει η λίστα ΠΡΟΣΦΑΤΑ ΑΡΘΡΑ ΜΑΣ (τελευταίες 4 μέρες). Αν το βασικό νέο της πηγής έχει ήδη γραφτεί σε κάποιο από αυτά και η πηγή δεν φέρνει ουσιαστικά νέο στοιχείο, βάλε "already_covered": true. Αν είναι ΣΥΝΕΧΕΙΑ ή νέα εξέλιξη θέματος που ήδη γράψαμε, γράψε για το καινούριο και βάλε ΜΙΑ φορά link προς το προηγούμενο άρθρο μας με μια φυσική φράση (π.χ. "όπως γράψαμε πρόσφατα"). Μην γράφεις στοιχεία από το παλιό άρθρο που δεν υπάρχουν στην πηγή.
9. Στο τέλος, ενότητα "Η γνώμη του {persona_gen}": 2 έως 4 προτάσεις με έξυπνη, λίγο καυστική ματιά. Σχολιάζει την είδηση και τι σημαίνει για τον αναγνώστη. ΔΕΝ κατηγορεί και ΔΕΝ γενικεύει αρνητικά για εταιρείες, coins ή πρόσωπα πέρα από όσα λέει η πηγή. Χωρίς προβλέψεις τιμής.
12. Αν η πηγή μεταφέρει πρόβλεψη ή στόχο τιμής, γράψε ποιος το λέει και ότι είναι δική του εκτίμηση. Ποτέ σαν γεγονός, ποτέ σαν θέση του cryptoagora.gr.
13. ΥΠΟΧΡΕΩΤΙΚΑ, στο τέλος του body_html, ενότητα <h2>Τι σημαίνει για την Ελλάδα</h2> με 2 έως 4 προτάσεις: τι αλλάζει ή τι πρέπει να προσέξει ένας Έλληνας που έχει ή σκέφτεται να αγοράσει crypto. Αυτό είναι που κάνει το άρθρο μας χρήσιμο και διαφορετικό από την αγγλική πηγή, γράψ' το συγκεκριμένα, όχι γενικόλογα. Κανόνες για την ενότητα:
   α. ΚΑΝΕΝΑ νέο γεγονός: κανένας αριθμός, συντελεστής φόρου, ποσό, ημερομηνία, όνομα νόμου ή απόφαση ελληνικής αρχής που δεν υπάρχει στην πηγή. Μην ισχυρίζεσαι ότι κάτι είναι ή δεν είναι διαθέσιμο στην Ελλάδα αν δεν το λέει η πηγή.
   β. Επιτρέπονται μόνο πρακτικά συμπεράσματα από την πηγή και γενικές αλήθειες: η Ελλάδα είναι στην ΕΕ, άρα ό,τι η πηγή λέει για κανόνες ή αποφάσεις της ΕΕ αφορά και τους Έλληνες, ενώ αποφάσεις άλλων χωρών (ΗΠΑ, Ρωσία κ.ά.) ΔΕΝ ισχύουν άμεσα εδώ, και αυτό το λες ξεκάθαρα. Για ασφάλεια, απάτες και hacks: πρακτική προφύλαξη (π.χ. έλεγχος διευθύνσεων, φύλαξη κλειδιών).
   γ. Όπου ταιριάζει, οδήγησε σε οδηγό του site από τη ΛΙΣΤΑ ΣΕΛΙΔΩΝ (φορολογία, MiCA, Kraken στην Ελλάδα, πορτοφόλια, απάτες) αντί να γράψεις λεπτομέρειες από μνήμης. Αυτά τα links μετράνε στα 2 έως 3 του κανόνα 10.
   δ. Αν η είδηση πραγματικά δεν αλλάζει τίποτα για Έλληνα αναγνώστη, πες το τίμια σε 1 με 2 προτάσεις και εξήγησε γιατί.

Πρώτα κρίνε την είδηση:
"crypto_relevant": true μόνο αν το κύριο θέμα είναι crypto, blockchain, Web3, stablecoins ή ρυθμίσεις/αγορές που αφορούν άμεσα τα crypto. Αλλιώς false.
"sensitive": true αν το κύριο θέμα αφορά αυτοκτονία, αυτοτραυματισμό, θάνατο ή βία κατά προσώπων, ή εθισμό στον τζόγο. Αλλιώς false.
"price_forecast": true αν η πηγή μιλά για το πού μπορεί να φτάσει η τιμή ενός crypto (πρόβλεψη, στόχος τιμής, τεχνική ανάλυση διαγράμματος). Αλλιώς false.

Επίστρεψε ΜΟΝΟ JSON με αυτά τα πεδία:
{{
  "crypto_relevant": true,
  "sensitive": false,
  "price_forecast": false,
  "already_covered": false,
  "title": "σύντομος, ελκυστικός τίτλος έως 60 χαρακτήρες μαζί με τα κενά, με το βασικό νέο στις πρώτες λέξεις",
  "excerpt": "περίληψη 1 έως 2 προτάσεων για meta description, έως 155 χαρακτήρες",
  "body_html": "το σώμα σε απλό HTML με <p>, <h2>, <ul>/<li>, <strong>. Χωρίς <h1>.",
  "opinion": "η γνώμη του {persona_gen} ως απλό κείμενο",
  "tags": ["3 έως 5 tags στα ελληνικά ή διεθνείς όρους"],
  "focus_keyword": "η κύρια φράση αναζήτησης (2 έως 4 λέξεις) που θα έγραφε ένας Έλληνας στη Google για αυτή την είδηση",
  "topic": "ΕΝΑ από: bitcoin, ethereum, altcoins, security, regulation, markets, defi, stablecoins, tech"
}}

SEO: η focus_keyword πρέπει να υπάρχει αυτούσια στον τίτλο, στην πρώτη πρόταση του σώματος και στο excerpt.

ΛΙΣΤΑ ΣΕΛΙΔΩΝ ΤΟΥ SITE (τίτλος | URL):
{links}

ΠΡΟΣΦΑΤΑ ΑΡΘΡΑ ΜΑΣ (ημερομηνία | τίτλος | URL):
{recent}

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
5. Μια σύντομη αναφορά με link σε προηγούμενο άρθρο του cryptoagora.gr ("όπως γράψαμε πρόσφατα") επιτρέπεται, αρκεί να μη φέρνει γεγονότα που δεν είναι στην πηγή.
6. Κράτα την ίδια δομή JSON και το HTML του σώματος, μαζί με τους εσωτερικούς συνδέσμους <a> του cryptoagora.gr. Αφαίρεσε ένα link μόνο αν το κείμενό του δεν ταιριάζει με τη σελίδα στην οποία οδηγεί.
8. Ο τίτλος πρέπει να είναι έως 60 χαρακτήρες μαζί με τα κενά, ολόκληρη φράση, χωρίς αποσιωπητικά. Αν είναι μεγαλύτερος, ξαναγράψ' τον πιο σύντομα και κράτα μέσα τη focus_keyword.
7. Η ενότητα "Τι σημαίνει για την Ελλάδα" πρέπει να υπάρχει στο τέλος του σώματος. Έλεγξέ την αυστηρά: σβήσε κάθε αριθμό, συντελεστή φόρου, ημερομηνία, νόμο ή ισχυρισμό για ελληνικές αρχές ή για διαθεσιμότητα υπηρεσιών στην Ελλάδα που δεν υπάρχει στην πηγή. Αν λέει ότι απόφαση άλλης χώρας εκτός ΕΕ ισχύει στην Ελλάδα, διόρθωσέ το. Αν λείπει, γράψε τη σύντομα με τους ίδιους κανόνες.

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

TITLE_MAX = 60  # Google cuts longer titles in the results

SHORT_TITLE_PROMPT = """Ο παρακάτω τίτλος είδησης είναι πολύ μεγάλος ({n} χαρακτήρες). Γράψε 3 πιο σύντομες εκδοχές.

Κανόνες:
1. Κάθε εκδοχή έως 55 χαρακτήρες μαζί με τα κενά. Μέτρα τους.
2. Ίδιο νόημα. Κανένα νέο γεγονός, αριθμός ή όνομα.
3. Αν ο τίτλος λέει ότι κάτι είναι ισχυρισμός, κατηγορία, εκτίμηση ή ενδεχόμενο, αυτό πρέπει να φαίνεται και στη σύντομη εκδοχή.
4. Ολόκληρη, φυσική ελληνική φράση, χωρίς αποσιωπητικά και χωρίς παύλες.
5. Αν χωράει, κράτα αυτούσια τη φράση: {keyword}

ΤΙΤΛΟΣ: {title}
ΠΕΡΙΛΗΨΗ: {excerpt}

Επίστρεψε ΜΟΝΟ JSON: {{"titles": ["...", "...", "..."]}}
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



# ---------------- internal links ----------------
SKIP_PAGES = re.compile(r"απόρρητ|privacy|όροι|terms|cookie|επικοινων|contact|ευχαρισ|thank|σύνδεσ|login|account|newsletter-conf", re.I)
_SITE_LINKS = None


def site_links():
    """Guides and tool pages of the site that Kristi may link to (public REST, cached per run)."""
    global _SITE_LINKS
    if _SITE_LINKS is not None:
        return _SITE_LINKS
    out = []
    try:
        for kind, extra in (("posts", {"categories_exclude": WP_CATEGORY or "0"}), ("pages", {})):
            for page in (1, 2):
                r = requests.get(f"{WP_URL}/wp-json/wp/v2/{kind}",
                                 params={"per_page": 100, "page": page, "_fields": "title,link", **extra},
                                 headers=UA, timeout=30)
                if r.status_code != 200:
                    break
                batch = r.json()
                for it in batch:
                    t = html.unescape(BeautifulSoup(it["title"]["rendered"], "html.parser").get_text()).strip()
                    if t and it.get("link") and not SKIP_PAGES.search(t + " " + it["link"]):
                        out.append((t[:110], it["link"]))
                if len(batch) < 100:
                    break
    except Exception as e:
        log(f"[links] could not load site links: {e}")
    _SITE_LINKS = out
    log(f"[links] {len(out)} internal pages available")
    return out


_RECENT = None


def recent_own_posts(hours=96):
    """Our own recent articles, used as memory (no duplicates, links to earlier coverage)."""
    global _RECENT
    if _RECENT is not None:
        return _RECENT
    out = []
    try:
        after = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S")
        r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts", headers=UA, timeout=30,
                         params={"categories": WP_CATEGORY, "after": after, "per_page": 60,
                                 "_fields": "title,link,date"})
        if r.status_code == 200:
            for it in r.json():
                t = html.unescape(BeautifulSoup(it["title"]["rendered"], "html.parser").get_text()).strip()
                out.append((it["date"][:10], t[:120], it["link"]))
    except Exception as e:
        log(f"[memory] could not load recent articles: {e}")
    _RECENT = out
    log(f"[memory] {len(out)} own articles from the last {hours // 24} days")
    return out


def recent_block():
    items = recent_own_posts()
    if not items:
        return "(κανένα)"
    return "\n".join(f"- {d} | {t} | {u}" for d, t, u in items)


def links_block():
    items = site_links()
    if not items:
        return "(δεν υπάρχουν διαθέσιμοι σύνδεσμοι)"
    return "\n".join(f"- {t} | {u}" for t, u in items)


def sanitize_links(body_html):
    """Keep only internal links from the allowed list; unwrap every other <a>."""
    allowed = {u.rstrip("/") for _, u in site_links()} | {u.rstrip("/") for _, _, u in recent_own_posts()}
    soup = BeautifulSoup(body_html, "html.parser")
    kept = 0
    for a in soup.find_all("a"):
        href = (a.get("href") or "").strip().rstrip("/")
        if href in allowed and kept < 4:
            a.attrs = {"href": href + "/"}
            kept += 1
        else:
            a.unwrap()
    return str(soup), kept


# Evergreen guides each topic should lead to (first ones first). Only pages that exist are used.
TOPIC_GUIDES = {
    "bitcoin": ["giati-epese-to-bitcoin", "kraken-ellada", "pos-agorazeis-bitcoin-ellada"],
    "ethereum": ["ti-einai-to-ethereum-odigos", "kraken-ellada"],
    "altcoins": ["poio-exchange-na-dialexo-ellada", "kraken-ellada"],
    "markets": ["giati-epese-to-bitcoin", "kraken-ellada"],
    "regulation": ["ti-einai-to-mica", "foros-kryptonomismaton-ellada-neos-nomos", "kraken-ellada"],
    "stablecoins": ["ti-einai-to-mica", "kraken-ellada"],
    "security": ["apates-crypto-ellada", "pos-dialego-wallet"],
    "defi": ["foros-kryptonomismaton-ellada-neos-nomos", "pos-dialego-wallet"],
    "tech": ["crypto-gia-arxarious", "pos-dialego-wallet"],
}


def add_guide_links(body_html, topic, want=2):
    """Make sure every article leads to at least `want` evergreen guides of the site."""
    guides = {u.rstrip("/"): t for t, u in site_links()}
    linked = {a.get("href", "").rstrip("/") for a in BeautifulSoup(body_html, "html.parser").find_all("a")}
    have = len(linked & set(guides))
    if have >= want:
        return body_html, 0
    extra = []
    for slug in TOPIC_GUIDES.get(topic, TOPIC_GUIDES["markets"]):
        url = next((u for u in guides if u.endswith("/" + slug)), None)
        if url and url not in linked:
            extra.append(url)
        if have + len(extra) >= want:
            break
    if not extra:
        return body_html, 0
    items = "".join(f'<li><a href="{html.escape(u, quote=True)}/">{html.escape(guides[u])}</a></li>' for u in extra)
    return body_html + f"\n<p><strong>Διάβασε επίσης:</strong></p>\n<ul>{items}</ul>", len(extra)


# ---------------- WordPress ----------------
WP_URL = os.environ.get("WP_URL", "").strip().rstrip("/")
WP_USER = os.environ.get("WP_USER", "").strip()
WP_APP_PASSWORD = os.environ.get("WP_APP_PASSWORD", "").strip().replace(" ", "")
WP_CATEGORY = os.environ.get("WP_CATEGORY", "").strip()      # category id
PUBLISH = os.environ.get("PUBLISH", "false").lower() == "true"
MAX_PER_DAY = int(os.environ.get("MAX_PER_DAY", "12"))
STATE_FILE = "state/published.json"

DISCLOSURE = (
    '<p class="ai-disclosure"><em>Το άρθρο γράφτηκε αυτόματα από τον <a href="{page}">{persona}</a>, '
    'τον AI δημοσιογράφο του cryptoagora.gr, με βάση δημοσιευμένες πηγές. Δεν αποτελεί επενδυτική συμβουλή.</em></p>'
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


AFFILIATE_URL = os.environ.get("AFFILIATE_URL", "").strip() or "https://proinvite.kraken.com/rrru/cryptobutcher"
AFFILIATE_MARK = "ca-affiliate"
AFFILIATE_BOX = (
    '<div class="ca-affiliate" style="border:1px solid #B8862F;border-radius:10px;padding:14px 16px;margin:22px 0;">'
    '<p style="margin:0 0 6px;"><strong>Θέλεις να αγοράσεις crypto με ασφάλεια;</strong></p>'
    '<p style="margin:0 0 10px;">Το Kraken είναι από τα παλαιότερα ανταλλακτήρια, με άδεια λειτουργίας στην Ευρωπαϊκή Ένωση.</p>'
    '<p style="margin:0;"><a href="{url}" target="_blank" rel="sponsored nofollow noopener"><strong>👉 Άνοιξε λογαριασμό στο Kraken</strong></a></p>'
    '<p style="margin:8px 0 0;font-size:12px;opacity:.75;">Affiliate σύνδεσμος: αν ανοίξεις λογαριασμό μέσω αυτού, το cryptoagora.gr μπορεί να λάβει προμήθεια, χωρίς επιπλέον κόστος για σένα.</p>'
    '</div>'
)


def affiliate_box():
    return AFFILIATE_BOX.format(url=html.escape(AFFILIATE_URL, quote=True)) if AFFILIATE_URL else ""


FORECAST_BOX = (
    '<div class="ca-forecast-note" style="border-left:4px solid #B8862F;background:#13263A;padding:10px 14px;margin:18px 0;">'
    '<p style="margin:0;color:#E8EEF5;"><strong style="color:#E8EEF5;">Προσοχή:</strong> το άρθρο μεταφέρει εκτιμήσεις τρίτων για την πορεία μιας τιμής. '
    'Δεν είναι πρόβλεψη του cryptoagora.gr ούτε επενδυτική συμβουλή. Τέτοιες εκτιμήσεις συχνά δεν επιβεβαιώνονται και '
    'τα crypto έχουν υψηλό ρίσκο: μπορείς να χάσεις όλα τα χρήματά σου.</p></div>'
)


def with_forecast_note(body):
    """The note goes right after the first paragraph, where it is seen before any price."""
    i = body.find("</p>")
    return body[:i + 4] + "\n" + FORECAST_BOX + body[i + 4:] if i >= 0 else FORECAST_BOX + "\n" + body


# ---------------- Books (one matching book under every article) ----------------
# (kindle ASIN, title, one Greek line, regex of words that point to it)
BOOKS = [
    ("B0HJ6NBQZV", "Security, Law & the Frontier", "Πώς φυλάς τα crypto σου, πώς δουλεύουν οι νόμοι (MiCA, φόροι) και τι έρχεται.",
     r"hack|exploit|theft|stolen|κλοπ|κλεμμ|χάκ|scam|fraud|απάτ|phishing|wallet|πορτοφόλ|seed|private key|ιδιωτικ\w* κλειδ|custody|φύλαξ|"
     r"\bsec\b|mica|νόμο|νομοθ|legislat|regulat|ρυθμισ|ρυθμιστ|κανονισμ|εποπτ|φορολ|φόρο|φπα|\btax|cbdc|\bban\b|απαγόρευ|ξέπλυμ|\baml\b|κυρώσ|δικαστ|congress|κογκρέσ|lobby"),
    ("B0HH8GCK96", "The Decentralized Economy", "Smart contracts, DeFi, stablecoins και πού σπάνε όλα αυτά.",
     r"defi|smart contract|έξυπν\w* συμβόλα|lending|δανεισ|aave|uniswap|morpho|staking|yield|απόδοσ|"
     r"stablecoin|usdt|usdc|tether|tokeniz|rwa|dex\b|liquidity pool"),
    ("B0HJ1WMXTS", "Markets, Risk & Psychology", "Πώς κινείται η αγορά crypto, πώς διαχειρίζεσαι το ρίσκο και τον φόβο.",
     r"etf|θεσμικ|institution|εισροή|εκροή|inflow|outflow|fed\b|επιτόκ|πληθωρισ|μακροοικον|"
     r"φόβ|απαισιοδοξ|αισιοδοξ|sentiment|μεταβλητότ|volatil|ρευστοποιήσ|liquidat|πτώσ|άνοδ|ράλι|rally|bear|bull"),
    ("B0HMP6WH5X", "Volume and Order Flow", "Πώς διαβάζεις όγκο, βιβλίο εντολών και ρευστότητα στο γράφημα.",
     r"order book|βιβλίο εντολών|ρευστότητ|liquidity|spread|όγκο|volume|φάλαιν|whale"),
    ("B0HNGR5673", "Risk Management and Position Sizing", "Stop loss, μέγεθος θέσης και μόχλευση χωρίς να καείς.",
     r"μόχλευσ|leverage|futures|παράγωγ|derivativ|\blong\b|\bshort\b|trader|θέσεις"),
    ("B0HGH1B2XT", "The Assets", "Τα σημαντικότερα coins και blockchains, τι κάνει το καθένα.",
     r"solana|xrp|ripple|cardano|dogecoin|memecoin|altcoin|ethereum|\beth\b|ether\b|bnb|avalanche|polkadot|tron|"
     r"layer 2|layer-2|token"),
    ("B0HFJJ89XV", "Foundations", "Πώς δουλεύει πραγματικά ένα blockchain, απλά εξηγημένο.",
     r"blockchain|εξόρυξ|miner|mining|hashrate|κβαντ|quantum|proof of|consensus|αναβάθμισ|upgrade|fork|κόμβ|node"),
    ("B0HK9YM551", "Support, Resistance & Chart Patterns", "Στηρίξεις, αντιστάσεις και σχηματισμοί στο γράφημα crypto.",
     r"στήριξ|αντίστασ|support|resistance|τεχνική ανάλυσ|σχηματισμ|γράφημα"),
    ("B0HL5DSHLK", "Momentum Indicators and Oscillators", "RSI, MACD και ταλαντωτές, βήμα βήμα.",
     r"\brsi\b|macd|ταλαντωτ|δείκτ\w* ορμής|momentum"),
    ("B0HJY9KT33", "Moving Averages & Fibonacci", "Κινητοί μέσοι όροι και Fibonacci στο γράφημα crypto.",
     r"κινητ\w* μέσ|moving average|fibonacci|\bema\b|\bsma\b"),
    ("B0HRSRFH6Q", "Trading Psychology and Discipline", "Φόβος, απληστία και η πειθαρχία που χρειάζεται το trading.",
     r"fomo|απληστ|πανικ|ψυχολογ|psycholog"),
    ("B0H9VBHHCW", "Read This First", "Τι πρέπει να ξέρεις πριν αγοράσεις οποιοδήποτε crypto.",
     r"bitcoin|\bbtc\b|crypto|κρυπτο"),
]
BOOK_MARK = "ca-book"
BOOK_BOX = (
    '<div class="ca-book ca-book-v2" style="border:1px solid #B8862F;border-radius:10px;padding:14px 16px;margin:22px 0;background:#13263A;">'
    '<p style="margin:0 0 6px;color:#E8EEF5;"><strong style="color:#E8EEF5;">📘 Θες να το καταλάβεις σε βάθος;</strong></p>'
    '<p style="margin:0 0 10px;color:#E8EEF5;">Στο βιβλίο <strong style="color:#E8EEF5;">{title}</strong>: {line} (στα αγγλικά, Kindle και έντυπο)</p>'
    '<p style="margin:0;"><a href="https://www.amazon.com/dp/{asin}" target="_blank" rel="noopener" style="color:#E0A84A;"><strong>👉 Δες το στο Amazon</strong></a></p>'
    '</div>'
)


def pick_book(title, text):
    """The book whose words appear most; words in the title count triple."""
    tl, bl = (title or "").lower(), (text or "").lower()
    best, best_score = BOOKS[-1], 0
    for b in BOOKS:
        score = 3 * len(re.findall(b[3], tl)) + len(re.findall(b[3], bl))
        if b is BOOKS[-1]:
            score = 0  # the beginners' book is only the fallback
        if score > best_score:
            best, best_score = b, score
    return best


def book_box(title, body_html):
    text = BeautifulSoup(body_html or "", "html.parser").get_text(" ")
    asin, name, line, _ = pick_book(title, text)
    return BOOK_BOX.format(asin=asin, title=html.escape(name), line=html.escape(line))


# ---------------- Today's video of the presenter ----------------
PODCAST_STATE = "state/podcast.json"


def latest_video(max_age_days=3):
    """YouTube link of the newest morning video, if it is recent."""
    try:
        with open(PODCAST_STATE, encoding="utf-8") as f:
            eps = json.load(f).get("episodes", [])
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    for ep in reversed(eps):
        yt = ep.get("youtube") or []
        if not yt:
            continue
        try:
            age = datetime.now(timezone.utc).date() - datetime.strptime(ep["date"], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            return None
        if age.days > max_age_days:
            return None
        m = re.search(r"(?:youtu\.be/|v=)([\w-]{11})", yt[0])
        return f"https://www.youtube.com/watch?v={m.group(1)}" if m else None
    return None


def video_block():
    url = latest_video()
    if not url:
        return ""
    # a bare URL on its own line becomes a YouTube player (WordPress auto embed)
    return f'\n<h2>Το πρωινό δελτίο του {PERSONA_GEN}</h2>\n\n{url}\n\n'


def build_content(a):
    opinion = html.escape(a["opinion"])
    src = html.escape(a["source_name"])
    url = html.escape(a["source_url"], quote=True)
    return (
        (with_forecast_note(a["body_html"]) if a.get("price_forecast") else a["body_html"])
        + f'\n<h2>Η γνώμη του {PERSONA_GEN}</h2>\n<p>{opinion}</p>\n'
        + book_box(a["title"], a["body_html"]) + "\n"
        + video_block()
        + f'<p>Πηγή: <a href="{url}" target="_blank" rel="nofollow noopener">{src}</a></p>\n'
        + DISCLOSURE.format(persona=PERSONA_ACC, page=PERSONA_PAGE)
    )


def shorten_title(title, excerpt="", keyword="", model=None):
    """Ask once for a shorter title when it is over TITLE_MAX. On any problem the original title stays."""
    if len(title) <= TITLE_MAX:
        return title
    try:
        reply = gemini(model or MODEL, SHORT_TITLE_PROMPT.format(n=len(title), keyword=keyword, title=title, excerpt=excerpt))
        known = set(re.findall(r"\d+", title + " " + excerpt))
        good = []
        for t in reply.get("titles") or []:
            t = clean(str(t)).strip()
            if 20 <= len(t) <= TITLE_MAX and "…" not in t and "..." not in t and set(re.findall(r"\d+", t)) <= known:
                good.append(t.rstrip("."))
        if good:
            kw = (keyword or "").lower().strip()
            best = next((t for t in good if kw and kw in t.lower()), good[0])
            log(f"[title] {len(title)} -> {len(best)}: {best}")
            return best
        log(f"[title] no usable short version, keeping {len(title)} characters")
    except Exception as e:
        log(f"[title] shortening failed, keeping {len(title)} characters: {type(e).__name__}")
    return title


def wp_publish(a):
    slug = make_slug(a["title"])
    payload = {
        "title": a["title"],
        "slug": slug,
        "content": build_content(a),
        "excerpt": a["excerpt"],
        "status": "publish",
    }
    topic = classify_topic(a["title"] + " " + a.get("excerpt", ""), a.get("topic"), a["title"])
    a["topic"] = topic
    try:
        payload["featured_media"] = wp_upload_cover(a["title"], slug, topic)
    except Exception as e:
        log(f"[wp] cover image failed, publishing without it: {str(e)[:200]}")
    if WP_CATEGORY:
        payload["categories"] = [int(c) for c in WP_CATEGORY.split(",") if c.strip()]
    r = requests.post(f"{WP_URL}/wp-json/wp/v2/posts", json=payload,
                      auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=60)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"WordPress HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    set_seo(data.get("id"), a.get("focus_keyword", ""), a.get("excerpt", ""))
    return data.get("id"), data.get("link")


def set_seo(post_id, keyword, description):
    """Fill Rank Math focus keyword and meta description."""
    meta = {}
    if keyword:
        meta["rank_math_focus_keyword"] = keyword.strip()[:80]
    if description:
        meta["rank_math_description"] = description.strip()[:160]
    if not (post_id and meta):
        return False
    try:
        r = requests.post(f"{WP_URL}/wp-json/rankmath/v1/updateMeta",
                          json={"objectType": "post", "objectID": int(post_id), "meta": meta},
                          auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=30)
        log(f"[seo] post #{post_id} rank math -> HTTP {r.status_code}")
        return r.status_code in (200, 201)
    except Exception as e:
        log(f"[seo] failed for #{post_id}: {e}")
        return False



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


TOPICS = {
    "bitcoin":     ((247, 147, 26), "BTC",  "BITCOIN"),
    "ethereum":    ((140, 140, 255), "Ξ",   "ETHEREUM"),
    "altcoins":    ((20, 241, 149), "◎",   "ALTCOINS"),
    "security":    ((255, 82, 82), "⚠",    "ΑΣΦΑΛΕΙΑ"),
    "regulation":  ((76, 155, 255), "⚖",   "ΡΥΘΜΙΣΕΙΣ"),
    "markets":     ((34, 197, 94), "▲",    "ΑΓΟΡΕΣ"),
    "defi":        ((34, 211, 238), "⬢",   "DEFI"),
    "stablecoins": ((212, 162, 76), "$",   "STABLECOINS"),
    "tech":        ((167, 139, 250), "⚙",  "ΤΕΧΝΟΛΟΓΙΑ"),
}
TOPIC_WORDS = [
    ("security", r"hack|exploit|drain|stolen|κλοπ|χάκ|χακ|επίθεσ|ευπάθει|scam|απάτ|phishing|breach"),
    ("regulation", r"sec\b|cftc|mica|ρυθμισ|νόμο|νομοσχ|κανονισ|δικαστ|court|lawsuit|regulat|esma|φορολ|tax"),
    ("stablecoins", r"stablecoin|usdt|usdc|tether|circle"),
    ("defi", r"defi|uniswap|aave|lending|liquidity|dex\b|yield"),
    ("ethereum", r"ethereum|\beth\b|vitalik|ether\b"),
    ("bitcoin", r"bitcoin|\bbtc\b|satoshi|lightning|taproot"),
    ("markets", r"etf|τιμή|price|αγορ|market|rally|πτώσ|άνοδ|inflow|εκροή|εισροή|θεσμικ"),
    ("tech", r"quantum|κβαντ|\bai\b|τεχνητή|upgrade|αναβάθμισ|protocol"),
    ("altcoins", r"solana|xrp|cardano|dogecoin|altcoin|memecoin|bnb|avalanche|polkadot"),
]


def classify_topic(text, hint=None, title=None):
    # a coin named in the title beats the model's hint (e.g. Bitcoin ETF story that mentions Ethereum)
    if title and hint in ("bitcoin", "ethereum", "altcoins", "markets", None):
        tl = title.lower()
        has_btc = re.search(r"bitcoin|\bbtc\b", tl)
        has_eth = re.search(r"ethereum|\beth\b", tl)
        if has_btc and not has_eth:
            return "bitcoin"
        if has_eth and not has_btc:
            return "ethereum"
    if hint in TOPICS:
        return hint
    t = (text or "").lower()
    for topic, pat in TOPIC_WORDS:
        if re.search(pat, t):
            return topic
    return "markets"


def _draw_btc(d, cx, cy, size, color):
    from PIL import ImageFont
    f = ImageFont.truetype(FONT_BOLD, size)
    w = d.textlength("B", font=f)
    x, y = cx - w / 2, cy - size * 0.62
    bar = max(6, size // 14)
    for dx in (w * 0.30, w * 0.58):
        d.rectangle([x + dx, y - size * 0.10, x + dx + bar, y + size * 1.25], fill=color)
    d.text((x, y), "B", font=f, fill=color)


def make_cover(title, topic="markets"):
    from PIL import Image, ImageDraw, ImageFont
    accent, glyph, label = TOPICS.get(topic, TOPICS["markets"])
    W, H = 1200, 630
    img = Image.new("RGB", (W, H), (10, 21, 36))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g = ImageDraw.Draw(layer)
    cx, cy = W - 210, 300
    for k, r in enumerate((330, 255, 180)):
        g.ellipse([cx - r, cy - r, cx + r, cy + r], outline=accent + (60 - k * 12,), width=3)
    g.ellipse([cx - 150, cy - 150, cx + 150, cy + 150], fill=accent + (28,))
    gcol = accent + (150,)
    if glyph == "BTC":
        _draw_btc(g, cx, cy, 230, gcol)
    else:
        gf = ImageFont.truetype(FONT_BOLD, 220)
        gw = g.textlength(glyph, font=gf)
        g.text((cx - gw / 2, cy - 140), glyph, font=gf, fill=gcol)
    img.paste(layer, (0, 0), layer)
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for x in range(0, 860, 4):  # left fade so the title stays readable over the symbol
        sd.line([(x, 0), (x, H)], fill=(10, 21, 36, 235 if x < 640 else int(235 * (860 - x) / 220)))
    img.paste(shade, (0, 0), shade)
    d = ImageDraw.Draw(img)
    d.rectangle([0, H - 10, W, H], fill=accent)
    tag = ImageFont.truetype(FONT_BOLD, 24)
    tw = d.textlength(label, font=tag)
    d.rounded_rectangle([70, 64, 70 + tw + 40, 110], radius=23, fill=accent)
    d.text((90, 72), label, font=tag, fill=(10, 21, 36))
    max_w = 780
    for size in range(62, 30, -4):
        f = ImageFont.truetype(FONT_BOLD, size)
        lines = _wrap_px(title, f, max_w)
        if len(lines) <= 5:
            break
    lines = lines[:5]
    step = int(size * 1.22)
    y = 150 + (5 * step - len(lines) * step) // 2
    for i, line in enumerate(lines):
        d.text((70, y), line, font=f, fill=(255, 255, 255) if i else tuple(min(255, c + 30) for c in accent))
        y += step
    small = ImageFont.truetype(FONT_REG, 26)
    d.text((70, H - 70), f"{PERSONA} AI  ·  cryptoagora.gr", font=small, fill=(170, 182, 200))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88, optimize=True)
    return buf.getvalue()


LAST_COVER = {}


def wp_upload_cover(title, slug, topic="markets"):
    data = make_cover(title, topic)
    LAST_COVER["bytes"] = data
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
    """Bring Kristi's recent posts up to date: topic cover image and Latin slug."""
    changed = False
    for entry in state.get("published", [])[-20:]:
        pid = entry.get("wp_id")
        if not pid:
            continue
        try:
            r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts/{pid}",
                             params={"context": "edit", "_fields": "id,title,slug,featured_media,excerpt,content"},
                             auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=30)
            if r.status_code != 200:
                log(f"[backfill] cannot read #{pid}: HTTP {r.status_code}")
                continue
            p = r.json()
        except Exception as e:
            log(f"[backfill] cannot read #{pid}: {e}")
            continue
        title = BeautifulSoup(p["title"].get("raw") or p["title"].get("rendered", ""), "html.parser").get_text()
        excerpt = BeautifulSoup((p.get("excerpt") or {}).get("raw", ""), "html.parser").get_text()
        upd = {}
        topic = classify_topic(title + " " + excerpt, entry.get("topic"), title)
        if not p.get("featured_media") or entry.get("cover_v", 1) < 2 or topic != entry.get("topic"):
            try:
                upd["featured_media"] = wp_upload_cover(title, make_slug(title), topic)
                entry["cover_v"], entry["topic"] = 2, topic
                changed = True
            except Exception as e:
                log(f"[backfill] cover failed for #{pid}: {e}")
        slug = p.get("slug", "")
        if "%" in slug or re.search(r"[^\x00-\x7f]", slug):
            upd["slug"] = make_slug(title)
        raw = (p.get("content") or {}).get("raw", "")
        if raw and AFFILIATE_MARK in raw:
            # the site already shows its own Kraken box under every post; remove the duplicate
            raw = re.sub(r'<div class="ca-affiliate".*?</div>\s*', "", raw, flags=re.S)
            upd["content"] = raw
        if raw and BOOK_MARK in raw and "ca-book-v2" not in raw:
            # first version of the box had no colors and was unreadable on the dark theme
            raw = re.sub(r'<div class="ca-book".*?</div>', lambda m: book_box(title, raw), raw, count=1, flags=re.S)
            upd["content"] = raw
        if raw and BOOK_MARK not in raw and 'class="ai-disclosure"' in raw:
            box = book_box(title, raw)
            src_i = raw.rfind("<p>Πηγή:")
            raw = (raw[:src_i] + box + "\n" + raw[src_i:]) if src_i >= 0 else raw + "\n" + box
            upd["content"] = raw
        if raw and ("Η γνώμη της Kristi" in raw or 'href="/kristi/"' in raw):
            # presenter renamed from Kristi to the current persona
            raw = raw.replace("Η γνώμη της Kristi", f"Η γνώμη του {PERSONA_GEN}")
            raw = raw.replace('από την <a href="/kristi/">Kristi</a>, την AI δημοσιογράφο',
                              f'από τον <a href="{PERSONA_PAGE}">{PERSONA_ACC}</a>, τον AI δημοσιογράφο')
            raw = raw.replace('href="/kristi/"', f'href="{PERSONA_PAGE}"')
            upd["content"] = raw
        if upd:
            r = requests.post(f"{WP_URL}/wp-json/wp/v2/posts/{pid}", json=upd,
                              auth=(WP_USER, WP_APP_PASSWORD), headers=UA, timeout=30)
            log(f"[backfill] post #{pid} {sorted(upd)} -> HTTP {r.status_code}")
    if changed:
        save_state(state)



# ---------------- Telegram ----------------
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def telegram_post(a, link, cover_bytes=None):
    """Announce a published article in the Telegram channel. Never fails the run."""
    if not (TG_TOKEN and TG_CHAT and link):
        return
    emoji = {"security": "⚠️", "regulation": "⚖️", "bitcoin": "🟠", "ethereum": "🔷", "markets": "📈",
             "defi": "🧩", "stablecoins": "💵", "altcoins": "🪙", "tech": "⚙️"}.get(a.get("topic"), "📰")
    caption = (f"{emoji} <b>{html.escape(a['title'])}</b>\n\n{html.escape(a.get('excerpt', ''))}\n\n"
               f"👉 <a href=\"{html.escape(link, quote=True)}\">Διάβασε το άρθρο</a>")[:880]
    if a.get("price_forecast"):
        caption += "\n\n<i>Εκτίμηση τρίτων, όχι δική μας πρόβλεψη. Δεν αποτελεί επενδυτική συμβουλή.</i>"
    if AFFILIATE_URL:
        caption += f"\n\n🟪 <a href=\"{html.escape(AFFILIATE_URL, quote=True)}\">Άνοιξε λογαριασμό στο Kraken</a> (affiliate link)"
    base = f"https://api.telegram.org/bot{TG_TOKEN}"
    try:
        if cover_bytes:
            r = requests.post(f"{base}/sendPhoto", data={"chat_id": TG_CHAT, "caption": caption, "parse_mode": "HTML"},
                              files={"photo": ("cover.jpg", cover_bytes, "image/jpeg")}, timeout=30)
        else:
            r = requests.post(f"{base}/sendMessage", data={"chat_id": TG_CHAT, "text": caption, "parse_mode": "HTML"},
                              timeout=30)
        ok = r.status_code == 200 and r.json().get("ok")
        log(f"[telegram] {'sent' if ok else 'failed: ' + r.text[:160].replace(TG_TOKEN, '***')}")
    except Exception as e:
        log(f"[telegram] failed: {type(e).__name__}")


def telegram_test():
    """Send the most recent published article to Telegram, to check the bot and channel."""
    state = load_state()
    last = next((p for p in reversed(state.get("published", [])) if p.get("wp_id")), None)
    if not last:
        log("[telegram] test: nothing published yet")
        return
    r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts/{last['wp_id']}",
                     params={"_fields": "title,excerpt,link"}, headers=UA, timeout=30)
    p = r.json()
    title = html.unescape(BeautifulSoup(p["title"]["rendered"], "html.parser").get_text())
    excerpt = html.unescape(BeautifulSoup(p["excerpt"]["rendered"], "html.parser").get_text()).strip()
    topic = last.get("topic") or classify_topic(title + " " + excerpt)
    telegram_post({"title": title, "excerpt": excerpt, "topic": topic}, p["link"], make_cover(title, topic))


# ---------------- main ----------------
def main():
    if os.environ.get("TELEGRAM_TEST", "").lower() == "true":
        log("[telegram] test mode")
        telegram_test()
        return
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
    chosen = pick(fresh, want + 14)  # many have too little text, and skipping those costs nothing
    if not chosen:
        log("[feed] nothing new to write about")
        return

    os.makedirs("output", exist_ok=True)
    results, drafts = [], 0
    for it in chosen:
        if len(results) >= want or drafts >= want + 4:  # Gemini is asked for at most want + 4 drafts
            break
        log(f"[story] {it['source']}: {it['title'][:80]}")
        page = page_text(it["link"])
        text = page if len(page) >= 600 else (it["summary"] + "\n" + page).strip()
        if len(text) < 350:
            log("[story] skipped: source text too short to write from")
            continue
        drafts += 1
        try:
            draft = gemini(model, PROMPT.format(persona=PERSONA, persona_gen=PERSONA_GEN, source=it["source"], title=it["title"],
                                                summary=it["summary"], text=text, links=links_block(),
                                                recent=recent_block()))
        except Exception as e:
            log(f"[story] skipped (writer): {type(e).__name__}: {str(e)[:200]}")
            continue
        if draft.get("already_covered") is True:
            log("[story] skipped: already covered in a recent article")
            state["skipped"].append(it["link"])
            if PUBLISH:
                save_state(state)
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
        art["title"] = shorten_title(art["title"], art["excerpt"], str(art.get("focus_keyword") or ""), model)
        art["body_html"], n_links = sanitize_links(art["body_html"])
        log(f"[links] {n_links} internal links kept")
        art["topic"] = classify_topic(art["title"] + " " + art.get("excerpt", ""), draft.get("topic"), art["title"])
        art["body_html"], n_extra = add_guide_links(art["body_html"], art["topic"])
        if n_extra:
            log(f"[links] {n_extra} guide links added under 'Διάβασε επίσης'")
        art["source_name"] = it["source"]
        art["source_url"] = it["link"]
        art["original_title"] = it["title"]
        art["price_forecast"] = is_forecast(draft, it["title"])
        if art["price_forecast"]:
            log("[forecast] price outlook article, disclaimer added")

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
                "wp_id": post_id, "wp_link": link, "cover_v": 2, "seo": True,
                "focus_keyword": art.get("focus_keyword", ""), "topic": art.get("topic"),
            })
            save_state(state)
            log(f"[wp] published #{post_id}: {link}")
            telegram_post(art, link, LAST_COVER.pop("bytes", None))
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
               f"**Η γνώμη του {PERSONA_GEN}:** {a['opinion']}", "",
               f"Πηγή: [{a['source_name']}]({a['source_url']}) ({html.escape(a['original_title'])})", ""]
    out = "\n".join(md)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(out)
    with open(f"output/articles-{stamp}.md", "w", encoding="utf-8") as f:
        f.write(out)


if __name__ == "__main__":
    try:
        main()
    finally:
        write_run_report()
