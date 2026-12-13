"""Generate realistic avatar options for Kristi (fictional AI presenter) with a Gemini image model.

Saves docs/avatar/kristi-option-N.jpg (committed by the workflow) and reports in the job summary.
"""
import base64
import io
import os
import sys

import requests
from PIL import Image

KEY = os.environ["GEMINI_API_KEY"].strip()
API = "https://generativelanguage.googleapis.com/v1beta"
PREFER = ["gemini-3-pro-image", "gemini-3.1-flash-image", "gemini-3-flash-image", "gemini-2.5-flash-image"]

BASE = ("Photorealistic head and shoulders portrait of Kristi, a fictional AI news presenter for a Greek crypto news "
        "website. She is an invented person and must not resemble any real celebrity or public figure. "
        "Mediterranean woman around 30 years old, warm confident friendly expression, looking at the camera, "
        "professional but modern style. Soft studio lighting. Background: dark navy blue with subtle warm gold "
        "bokeh lights, matching a navy and gold brand. Square 1:1 framing, face centered with headroom, "
        "sharp focus, natural skin texture, no text, no logos, no watermark.")
MALE = os.environ.get("AVATAR_GENDER", "") == "male"
if MALE:
    BASE = ("Photorealistic head and shoulders portrait of Champos, a fictional AI news presenter for a Greek crypto "
            "news website. He is an invented person and must not resemble any real celebrity or public figure. "
            "Greek man around 35 years old, warm confident friendly expression, looking at the camera, "
            "professional but modern style. Soft studio lighting. Background: dark navy blue with subtle warm gold "
            "bokeh lights, matching a navy and gold brand. Square 1:1 framing, face centered with headroom, "
            "sharp focus, natural skin texture, no text, no logos, no watermark.")
LOOKS_M = [
    "Short dark brown hair, neat short beard, navy blazer over a white open collar shirt.",
    "Short black hair, clean shaven, charcoal suit with no tie, subtle smile.",
    "Wavy dark hair, light stubble, black crew neck sweater under a navy jacket, approachable.",
    "Short salt and pepper hair, trimmed beard, light blue shirt and navy blazer, experienced anchor look.",
]
LOOKS = [
    "Shoulder length dark brown hair, navy blazer over a white top, small gold earrings.",
    "Long wavy black hair, charcoal turtleneck, subtle smile, slightly modern editorial look.",
    "Light brown hair in a neat low ponytail, cream silk blouse, minimal makeup, approachable.",
    "Short sleek dark bob, black blazer, thin gold necklace, confident news anchor look.",
]


def pick_model():
    r = requests.get(f"{API}/models", params={"pageSize": 300}, headers={"x-goog-api-key": KEY}, timeout=30)
    r.raise_for_status()
    names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    imgs = [n for n in names if "image" in n and "tts" not in n]
    for p in PREFER:
        for n in imgs:
            if n == p or n.startswith(p + "-"):
                return n, imgs
    return (sorted(imgs, reverse=True)[0] if imgs else None), imgs


def generate(model, prompt):
    last = ""
    for modalities in (["IMAGE"], ["TEXT", "IMAGE"]):
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": modalities, "imageConfig": {"aspectRatio": "1:1"}}}
        r = requests.post(f"{API}/models/{model}:generateContent", headers={"x-goog-api-key": KEY},
                          json=body, timeout=240)
        if r.status_code == 400 and "imageConfig" in r.text:
            body["generationConfig"].pop("imageConfig")
            r = requests.post(f"{API}/models/{model}:generateContent", headers={"x-goog-api-key": KEY},
                              json=body, timeout=240)
        if r.status_code != 200:
            last = f"HTTP {r.status_code} {r.text[:200]}"
            continue
        for part in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), None
        last = "no image in response"
    return None, last


model, available = pick_model()
lines = ["## Avatar Kristi", "", f"Μοντέλο: `{model}`", ""]
if not model:
    lines.append(f"Κανένα μοντέλο εικόνας διαθέσιμο. Βρέθηκαν: {available}")
    ok = 0
else:
    os.makedirs("docs/avatar", exist_ok=True)
    ok = 0
    for i, look in enumerate(LOOKS_M if MALE else LOOKS, 1):
        data, err = generate(model, BASE + " " + look)
        if not data:
            lines.append(f"- Επιλογή {i}: αποτυχία ({err})")
            continue
        img = Image.open(io.BytesIO(data)).convert("RGB")
        side = min(img.size)
        img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                        (img.width + side) // 2, (img.height + side) // 2)).resize((1024, 1024))
        path = f"docs/avatar/{'champos' if MALE else 'kristi'}-option-{i}.jpg"
        img.save(path, "JPEG", quality=90)
        lines.append(f"- Επιλογή {i}: {path}")
        ok += 1

out = "\n".join(lines) + "\n"
print(out)
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(out)
sys.exit(0 if ok else 1)
