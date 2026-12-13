"""Generate Greek voice samples for Kristi's podcast and upload them to WordPress media.

Runs on GitHub Actions (needs GEMINI_API_KEY, WP_URL, WP_USER, WP_APP_PASSWORD).
Writes the result (sample URLs or errors) to the job summary.
"""
import base64
import io
import json
import os
import subprocess
import sys
import wave

import requests

KEY = os.environ["GEMINI_API_KEY"].strip()
WP_URL = os.environ.get("WP_URL", "https://cryptoagora.gr").rstrip("/")
WP_USER = os.environ["WP_USER"].strip()
WP_PASS = os.environ["WP_APP_PASSWORD"].strip()
UA = {"User-Agent": "cryptoagora-news/1.0"}
API = "https://generativelanguage.googleapis.com/v1beta"
MODELS = ["gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]
VOICES = [s.strip() for s in os.environ.get("VOICES", "Kore,Aoede,Despina,Sulafat").split(",") if s.strip()]

PREFIX = os.environ.get("PREFIX", "kristi").strip() or "kristi"
if PREFIX == "champos" and not os.environ.get("SAMPLE_TEXT", "").strip():
    os.environ["SAMPLE_STYLE"] = ("Διάβασε το παρακάτω σαν έμπειρος παρουσιαστής ειδήσεων σε ελληνικό podcast. "
                                  "Ζεστός, καθαρός και φυσικός τόνος, σταθερός ρυθμός, όχι βιαστικά.")
    os.environ["SAMPLE_TEXT"] = ("Καλησπέρα, είμαι ο Χάμπος και αυτά είναι τα σημαντικότερα νέα του crypto για σήμερα. "
        "Τα spot Bitcoin ETFs έκλεισαν την εβδομάδα με καθαρές εισροές πάνω από πεντακόσια εβδομήντα "
        "εκατομμύρια δολάρια, μετά από έναν δύσκολο Νοέμβριο. Αντίθετα, τα αντίστοιχα κεφάλαια του Ethereum "
        "συμπλήρωσαν έντεκα εβδομάδες με εκροές. Στο δεύτερο θέμα μας, μια διεύθυνση Bitcoin από το 2011 "
        "ξύπνησε ξανά και μετέφερε πεντακόσια εξήντα οκτώ BTC. Όλα αυτά και περισσότερα, στο cryptoagora τελεία gr.")
STYLE = os.environ.get("SAMPLE_STYLE", "").strip() or ("Διάβασε το παρακάτω σαν έμπειρη παρουσιάστρια ειδήσεων σε ελληνικό podcast. "
         "Ζεστός, καθαρός και φυσικός τόνος, σταθερός ρυθμός, όχι βιαστικά.")
TEXT = os.environ.get("SAMPLE_TEXT", "").strip() or ("Καλησπέρα, είμαι η Kristi και αυτά είναι τα σημαντικότερα νέα του crypto για σήμερα. "
        "Τα spot Bitcoin ETFs έκλεισαν την εβδομάδα με καθαρές εισροές πάνω από πεντακόσια εβδομήντα "
        "εκατομμύρια δολάρια, μετά από έναν δύσκολο Νοέμβριο. Αντίθετα, τα αντίστοιχα κεφάλαια του Ethereum "
        "συμπλήρωσαν έντεκα εβδομάδες με εκροές. Στο δεύτερο θέμα μας, μια διεύθυνση Bitcoin από το 2011 "
        "ξύπνησε ξανά και μετέφερε πεντακόσια εξήντα οκτώ BTC. Όλα αυτά και περισσότερα, στο cryptoagora.gr.")

report = ["## Δείγματα φωνής", ""]


def pcm_to_wav(pcm, rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def find_audio(obj):
    """Return (bytes, mime) of the first base64 audio blob found anywhere in a JSON response."""
    if isinstance(obj, dict):
        mime = obj.get("mimeType") or obj.get("mime_type") or ""
        data = obj.get("data")
        if isinstance(data, str) and len(data) > 1000 and ("audio" in mime or not mime):
            return base64.b64decode(data), mime
        for v in obj.values():
            r = find_audio(v)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_audio(v)
            if r:
                return r
    return None


def via_generate_content(model, voice):
    body = {
        "contents": [{"parts": [{"text": STYLE + "\n\n" + TEXT}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    r = requests.post(f"{API}/models/{model}:generateContent", headers={"x-goog-api-key": KEY},
                      json=body, timeout=240)
    return r


def via_interactions(model, voice):
    body = {
        "model": model,
        "input": [{"type": "user_input", "content": [
            {"type": "text", "text": TEXT, "speech_metadata": {"style": STYLE}}]}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }
    r = requests.post(f"{API}/interactions", headers={"x-goog-api-key": KEY}, json=body, timeout=240)
    return r


def synth(voice):
    errors = []
    for model in MODELS:
        for fn in (via_generate_content, via_interactions):
            try:
                r = fn(model, voice)
            except Exception as e:
                errors.append(f"{model}/{fn.__name__}: {e}")
                continue
            if r.status_code != 200:
                errors.append(f"{model}/{fn.__name__}: HTTP {r.status_code} {r.text[:150]}")
                continue
            found = find_audio(r.json())
            if not found:
                errors.append(f"{model}/{fn.__name__}: no audio in response")
                continue
            audio, mime = found
            if not audio.startswith(b"RIFF"):
                rate = 24000
                if "rate=" in mime:
                    try:
                        rate = int(mime.split("rate=")[1].split(";")[0])
                    except ValueError:
                        pass
                audio = pcm_to_wav(audio, rate)
            return audio, f"{model} ({fn.__name__.replace('via_', '')})", errors
    return None, None, errors


def to_mp3(wav_bytes, name):
    with open(f"{name}.wav", "wb") as f:
        f.write(wav_bytes)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", f"{name}.wav", "-ac", "1", "-b:a", "96k",
                    f"{name}.mp3"], check=True)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                          f"{name}.mp3"], capture_output=True, text=True).stdout.strip()
    with open(f"{name}.mp3", "rb") as f:
        return f.read(), out


def upload(mp3, filename):
    r = requests.post(f"{WP_URL}/wp-json/wp/v2/media", data=mp3, auth=(WP_USER, WP_PASS),
                      headers={**UA, "Content-Type": "audio/mpeg",
                               "Content-Disposition": f'attachment; filename="{filename}"'}, timeout=120)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"WP upload HTTP {r.status_code} {r.text[:150]}")
    return r.json().get("source_url")


ok = 0
for v in VOICES:
    audio, used, errs = synth(v)
    if not audio:
        report.append(f"- **{v}**: αποτυχία")
        report += [f"  - {e}" for e in errs[-4:]]
        continue
    try:
        mp3, dur = to_mp3(audio, f"{PREFIX}-voice-{v.lower()}")
        url = upload(mp3, f"{PREFIX}-voice-{v.lower()}.mp3")
        report.append(f"- **{v}**: {url}  (διάρκεια {float(dur):.1f}s, μοντέλο {used})")
        ok += 1
    except Exception as e:
        report.append(f"- **{v}**: παράχθηκε ήχος αλλά απέτυχε το ανέβασμα: {e}")

summary = "\n".join(report) + "\n"
print(summary)
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(summary)
sys.exit(0 if ok else 1)
