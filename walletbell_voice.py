"""One-off: voice for the WalletBell how-to video. Does not touch the news, the podcast or the site.

Writes voice/<lang><n>.wav and voice/report.json, which the workflow saves on the branch walletbell-voice.
"""
import base64, io, json, os, re, sys, time, wave
import requests

KEY = os.environ["GEMINI_API_KEY"].strip()
API = "https://generativelanguage.googleapis.com/v1beta"
TTS = ["gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]
VOICE = "Orus"
TEXT = {
    "el": [
        "Θέλεις να ξέρεις πότε ένα πορτοφόλι στη Solana αγοράζει ή πουλάει; Φτιάξαμε το WalletBell, ένα δωρεάν bot στο Telegram που σου το λέει. Δες πώς δουλεύει.",
        "Βήμα πρώτο. Μπες στη σελίδα του WalletBell και πάτα το κουμπί. Σε πάει στο Telegram.",
        "Βήμα δεύτερο. Πάτα Start. Δεν θέλει εγγραφή, ούτε email, ούτε σύνδεση πορτοφολιού.",
        "Βήμα τρίτο. Αντίγραψε τη διεύθυνση του πορτοφολιού που σε ενδιαφέρει. Επικόλλησέ την στη συνομιλία, γράψε δίπλα ένα όνομα και πάτα αποστολή. Αυτό ήταν, το παρακολουθείς.",
        "Βήμα τέταρτο. Όταν αυτό το πορτοφόλι κάνει μια πράξη, σου έρχεται μήνυμα. Βλέπεις τι αγόρασε, πόσα έδωσε και πόση κεφαλαιοποίηση έχει το νόμισμα. Με ένα κουμπί ανοίγεις το γράφημα.",
        "Έχεις πολλά πορτοφόλια; Στείλε όλη τη λίστα μαζί. Τα πρώτα είκοσι πέντε είναι δωρεάν. Και αν σε κουράζουν οι μικρές πράξεις, τις κρύβεις με μία εντολή.",
        "Το WalletBell διαβάζει μόνο δημόσια στοιχεία. Δεν θα σου ζητήσει ποτέ ιδιωτικό κλειδί. Οι ειδοποιήσεις είναι ενημέρωση, όχι επενδυτική συμβουλή. Ο σύνδεσμος είναι στην περιγραφή. Δοκίμασέ το.",
    ],
    "en": [
        "Want to know when a Solana wallet buys or sells? We built WalletBell, a free Telegram bot that tells you. Here is how it works.",
        "Step one. Open the WalletBell page and tap the button. It takes you to Telegram.",
        "Step two. Press Start. No sign up, no email, no wallet connection.",
        "Step three. Copy the address of the wallet you want to follow. Paste it in the chat, add a name next to it, and send. That's it, you are following it.",
        "Step four. When that wallet makes a trade, you get a message. You see what it bought, how much it paid, and the market cap of the coin. One button opens the chart.",
        "Got a lot of wallets? Send the whole list at once. The first twenty five are free. And if small trades bother you, hide them with one command.",
        "WalletBell reads only public data. It will never ask for your private key. Alerts are information, not financial advice. The link is below. Try it.",
    ],
}


def post(model, body, timeout=240):
    return requests.post(f"{API}/models/{model}:generateContent", headers={"x-goog-api-key": KEY}, json=body, timeout=timeout)


def text_model():
    r = requests.get(f"{API}/models?pageSize=200", headers={"x-goog-api-key": KEY}, timeout=60)
    names = [m["name"].split("/")[-1] for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    good = [n for n in names if re.fullmatch(r"gemini-[\d.]+-flash", n)]
    return sorted(good, key=lambda n: float(n.split("-")[1]))[-1] if good else "gemini-flash-latest"


def tts(text):
    last = ""
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}}}}
    for model in TTS:
        for attempt in range(3):
            r = post(model, body)
            if r.status_code == 200:
                for part in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []):
                    d = part.get("inlineData") or {}
                    if d.get("data"):
                        raw = base64.b64decode(d["data"])
                        if raw.startswith(b"RIFF"):
                            with wave.open(io.BytesIO(raw)) as w:
                                return w.readframes(w.getnframes()), w.getframerate(), model
                        m = re.search(r"rate=(\d+)", d.get("mimeType", ""))
                        return raw, int(m.group(1)) if m else 24000, model
                last = f"{model}: no audio"
            else:
                last = f"{model}: HTTP {r.status_code}"
                if r.status_code in (429, 500, 503):
                    time.sleep(12 * (attempt + 1))
                    continue
            break
    raise RuntimeError(last)


def wav(pcm, rate):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm)
    return b.getvalue()


def hear(data, model):
    body = {"contents": [{"parts": [{"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(data).decode()}},
                                    {"text": "Transcribe exactly every word you hear, in the language spoken. Only the words, no comments."}]}]}
    for _ in range(3):
        r = post(model, body, 120)
        if r.status_code == 200:
            return "".join(p.get("text", "") for p in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []) if not p.get("thought")).strip()
        time.sleep(8)
    return ""


def words(s):
    s = re.sub(r"[^\w\s]", " ", s.lower())
    for a, b in zip("άέήίόύώϊϋΐΰς", "αεηιουωιυιυσ"):
        s = s.replace(a, b)
    return s.split()


def score(want, got):
    a, b = words(want), words(got)
    if not b:
        return 0.0
    hit = sum(1 for w in a if any(w[:4] == g[:4] for g in b))
    return hit / len(a) - 0.05 * max(0, len(b) - len(a) - 2)


os.makedirs("voice", exist_ok=True)
tm, rep = text_model(), []
only = [x for x in os.environ.get("ONLY", "").replace(" ", "").split(",") if x]
for lang, parts in TEXT.items():
    for i, t in enumerate(parts):
        if only and f"{lang}{i}" not in only:
            continue
        best = None
        for _ in range(3):
            pcm, rate, model = tts(t)
            data = wav(pcm, rate)
            heard = hear(data, tm)
            s = score(t, heard)
            if best is None or s > best[0]:
                best = (s, data, heard, model, len(pcm) / 2 / rate)
            if s >= 0.85:
                break
        open(f"voice/{lang}{i}.wav", "wb").write(best[1])
        rep.append({"id": f"{lang}{i}", "score": round(best[0], 2), "dur": round(best[4], 2), "model": best[3], "text": t, "heard": best[2]})
        print(rep[-1]["id"], rep[-1]["score"], rep[-1]["dur"], best[3], "|", best[2], flush=True)
json.dump(rep, open("voice/report.json", "w"), ensure_ascii=False, indent=1)
