"""Kristi avatar from a reference face (kept in a GitHub secret, never committed).

Env: GEMINI_API_KEY, REF_PHOTO_B64 (base64 jpeg). Writes docs/avatar/kristi-young-N.jpg.
"""
import base64
import io
import os
import sys

import requests
from PIL import Image

KEY = os.environ["GEMINI_API_KEY"].strip()
REF = os.environ.get("REF_PHOTO_B64", "").strip()
REF_FILE = os.environ.get("REF_FILE", "").strip()
if REF_FILE and os.path.exists(REF_FILE):
    REF = base64.b64encode(open(REF_FILE, "rb").read()).decode()
OUT = os.environ.get("OUT_PREFIX", "kristi-25")
EXTRA_REFS = [f for f in os.environ.get("REF_FILES", "").split(",") if f.strip() and os.path.exists(f.strip())]
SAME = os.environ.get("REF_MODE", "") == "same"
API = "https://generativelanguage.googleapis.com/v1beta"
MODEL = os.environ.get("IMAGE_MODEL", "gemini-3-pro-image-preview")

BASE = ("Reverse age transformation. The reference photo shows an older woman. Create a photorealistic "
        "head and shoulders portrait of HER AS A 25 YEAR OLD YOUNG WOMAN, as if photographed many years earlier. "
        "She must clearly look like a woman in her mid twenties: smooth youthful skin with no wrinkles, no "
        "fine lines, no crow's feet, no nasolabial folds, firm jawline, fuller youthful cheeks, bright eyes, "
        "youthful lips. Keep her recognizable family resemblance: same eye shape, nose, face shape and smile. "
        "She is the presenter of a Greek crypto news website. Warm friendly expression, looking at the camera. "
        "Soft studio lighting. Background: dark navy blue with subtle warm gold bokeh lights. Square 1:1, face "
        "centered with headroom, sharp focus, natural skin texture, no text, no logos, no watermark.")
if SAME:
    BASE = ("Using the man in the reference photos, create a photorealistic head and shoulders portrait of the SAME "
            "man. Keep his identity exactly: same face, hairstyle, beard, eyes, nose and smile. He is the presenter "
            "of a Greek crypto news website, looking straight at the camera with a warm confident smile. Soft "
            "studio lighting. Background: dark navy blue with subtle warm gold bokeh lights. Square 1:1, face "
            "centered with headroom, sharp focus, natural skin texture, no text, no logos, no watermark.")
    LOOKS = [
        "Black short sleeve shirt with a gold chain, like in the reference.",
        "Navy blazer over a black shirt, small gold chain, news anchor look.",
        "Black shirt, slightly turned shoulders, studio presenter pose.",
    ]
if os.environ.get("REF_MODE", "") == "fotis":
    SAME = True
    BASE = ("Using the young man in the reference photos, create a photorealistic head and shoulders portrait of the "
            "SAME young man, fully dressed. Keep his identity exactly: same face, eyes, nose, ears and smile, about 20 years "
            "old. HAIR: dark brown hair with a long textured fringe that falls forward over the forehead, so the "
            "bangs reach down to the eyebrows and just touch the top of the eyes, eyes still clearly visible. No swimming goggles. He is the co-presenter of a Greek crypto news website, "
            "looking straight at the camera with a friendly confident smile. Soft studio lighting. Background: dark "
            "navy blue with subtle warm gold bokeh lights. Square 1:1, face centered with headroom, sharp focus, "
            "natural skin texture, no text, no logos, no watermark.")
    LOOKS = [
        "Plain black hoodie.",
        "Black crew neck t-shirt under an open dark grey overshirt.",
        "Navy bomber jacket over a white t-shirt.",
    ]
LOOKS_F = [
    "Blonde wavy hair to the shoulders, navy blazer over a white top, small gold earrings.",
    "Blonde hair in a soft elegant updo with a few loose curls, navy satin top, delicate earrings.",
    "Long blonde wavy hair worn down, black blazer, thin gold necklace, modern news anchor look.",
]


def generate(prompt):
    last = ""
    parts = [{"inlineData": {"mimeType": "image/jpeg", "data": REF}}] if REF else []
    for f in EXTRA_REFS:
        mime = "image/png" if f.strip().endswith(".png") else "image/jpeg"
        parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(open(f.strip(), "rb").read()).decode()}})
    parts.append({"text": prompt})
    for modalities in (["IMAGE"], ["TEXT", "IMAGE"]):
        body = {"contents": [{"parts": parts}],
                "generationConfig": {"responseModalities": modalities, "imageConfig": {"aspectRatio": "1:1"}}}
        r = requests.post(f"{API}/models/{MODEL}:generateContent", headers={"x-goog-api-key": KEY},
                          json=body, timeout=240)
        if r.status_code != 200:
            last = f"HTTP {r.status_code} {r.text[:200]}"
            continue
        cand = r.json().get("candidates", [{}])[0]
        for part in cand.get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), None
        last = f"no image (finishReason {cand.get('finishReason')})"
    return None, last


lines = ["## Avatar Kristi (από φωτογραφία αναφοράς)", "", f"Μοντέλο: `{MODEL}`", ""]
ok = 0
if not REF and not EXTRA_REFS:
    lines.append("Λείπει το secret REF_PHOTO_B64")
else:
    os.makedirs("docs/avatar", exist_ok=True)
    for i, look in enumerate(LOOKS if SAME else LOOKS_F, 1):
        data, err = generate(BASE + " " + look)
        if not data:
            lines.append(f"- Επιλογή {i}: αποτυχία ({err})")
            continue
        img = Image.open(io.BytesIO(data)).convert("RGB")
        side = min(img.size)
        img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                        (img.width + side) // 2, (img.height + side) // 2)).resize((1024, 1024))
        img.save(f"docs/avatar/{OUT}-{i}.jpg", "JPEG", quality=90)
        lines.append(f"- Επιλογή {i}: docs/avatar/{OUT}-{i}.jpg")
        ok += 1

out = "\n".join(lines) + "\n"
print(out)
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(out)
sys.exit(0 if ok else 1)
