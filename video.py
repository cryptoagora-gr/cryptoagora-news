"""Kristi video: a YouTube episode (16:9) and vertical Shorts made from the daily podcast audio.

Slides (Kristi photo, headline), burned Greek subtitles and an audio waveform, rendered with ffmpeg.
Upload to YouTube when YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN are set.
"""
import json
import os
import re
import subprocess
import time

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

import news_engine as ne
from news_engine import log

NAVY = (10, 21, 36)
NAVY2 = (16, 33, 56)
GOLD = (184, 134, 47)
WHITE = (255, 255, 255)
GREY = (170, 185, 205)
AVATAR = os.environ.get("AVATAR_FILE", "docs/champos-avatar.jpg")
NAME = os.environ.get("PERSONA_NAME", "Χάμπος")
NAME_ACC = os.environ.get("PERSONA_ACC", "Χάμπο")
FONT_DIR = os.path.dirname(ne.FONT_BOLD)
WORK = "output/video"


# ---------------- drawing helpers ----------------
def font(size, bold=True):
    return ImageFont.truetype(ne.FONT_BOLD if bold else ne.FONT_REG, size)


def wrap(text, f, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if f.getlength(t) <= max_w:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_text(text, max_w, max_lines, start, minimum):
    size = start
    while size > minimum:
        f = font(size)
        lines = wrap(text, f, max_w)
        if len(lines) <= max_lines:
            return f, lines
        size -= 4
    f = font(minimum)
    return f, wrap(text, f, max_w)[:max_lines]


def round_photo(size):
    img = Image.open(AVATAR).convert("RGB")
    img = ImageOps.fit(img, (size, size), Image.LANCZOS, centering=(0.5, 0.4))
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size * 4, size * 4], fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size))
    out.paste(img, (0, 0), mask)
    return out


def background(w, h):
    img = Image.new("RGB", (w, h), NAVY)
    d = ImageDraw.Draw(img)
    for i in range(h):
        t = i / h
        d.line([(0, i), (w, i)], fill=tuple(int(NAVY[k] * (1 - t) + NAVY2[k] * t) for k in range(3)))
    return img


def slide_wide(path, headline, label, date_words, photo):
    W, H = 1920, 1080
    img = background(W, H)
    d = ImageDraw.Draw(img)
    # brand bar
    d.text((90, 70), NAME, font=font(54), fill=WHITE)
    d.text((90 + font(54).getlength(NAME) + 18, 86), "Τα νέα του crypto", font=font(34), fill=GOLD)
    d.text((90, 140), date_words, font=font(28, False), fill=GREY)
    # photo with gold ring
    px, py, ps = 1260, 170, 520
    d.ellipse([px - 10, py - 10, px + ps + 10, py + ps + 10], fill=GOLD)
    img.paste(photo, (px, py), photo)
    # label pill
    if label:
        lf = font(32)
        lw = lf.getlength(label)
        d.rounded_rectangle([90, 300, 90 + lw + 56, 362], radius=31, fill=GOLD)
        d.text((118, 310), label, font=lf, fill=NAVY)
    # headline
    y = 400
    if "|" in headline:  # market slide: name, price, change in green or red, and a caption at the end
        *rows, caption = headline.split("\n")
        for ln in rows:
            name, price, move = ln.split("|")
            d.text((90, y), name, font=font(58), fill=WHITE)
            d.text((840 - font(58).getlength(price), y), price, font=font(58), fill=WHITE)
            d.text((880, y + 8), move, font=font(46), fill={"+": "#4CC38A", "-": "#F2726F"}.get(move[0], GREY))
            y += 104
        d.text((90, y + 8), caption, font=font(30, False), fill=GREY)
    else:
        f, lines = fit_text(headline, 1050, 4, 78, 46)
        for ln in lines:
            d.text((90, y), ln, font=f, fill=WHITE)
            y += int(f.size * 1.22)
    d.text((90, 1000), "cryptoagora.gr", font=font(30), fill=GOLD)
    d.text((W - 90 - font(24, False).getlength("Δημιουργήθηκε με AI · Δεν αποτελεί επενδυτική συμβουλή"), 1006),
           "Δημιουργήθηκε με AI · Δεν αποτελεί επενδυτική συμβουλή", font=font(24, False), fill=GREY)
    img.save(path)


def slide_tall(path, headline, photo):
    W, H = 1080, 1920
    img = background(W, H)
    d = ImageDraw.Draw(img)
    ps = 560
    px, py = (W - ps) // 2, 170
    d.ellipse([px - 10, py - 10, px + ps + 10, py + ps + 10], fill=GOLD)
    img.paste(photo, (px, py), photo)
    name = NAME
    d.text(((W - font(64).getlength(name)) / 2, 770), name, font=font(64), fill=WHITE)
    sub = "Τα νέα του crypto"
    d.text(((W - font(38).getlength(sub)) / 2, 850), sub, font=font(38), fill=GOLD)
    f, lines = fit_text(headline, 940, 4, 70, 44)
    y = 960
    for ln in lines:
        d.text(((W - f.getlength(ln)) / 2, y), ln, font=f, fill=WHITE)
        y += int(f.size * 1.22)
    foot = "Όλα τα νέα στο cryptoagora.gr"
    d.text(((W - font(36).getlength(foot)) / 2, 1790), foot, font=font(36), fill=GOLD)
    img.save(path)


def slide_tall_main(path, headline, label, date_words, photo):
    """Vertical slide of the full episode for Instagram and Facebook.
    Everything that matters sits between y=240 and y=1680, the part the Instagram profile grid shows."""
    W, H = 1080, 1920
    img = background(W, H)
    d = ImageDraw.Draw(img)

    def center(y, text, f, fill):
        d.text(((W - f.getlength(text)) / 2, y), text, font=f, fill=fill)

    ps = photo.width
    px, py = (W - ps) // 2, 260
    d.ellipse([px - 10, py - 10, px + ps + 10, py + ps + 10], fill=GOLD)
    img.paste(photo, (px, py), photo)
    center(705, NAME, font(60), WHITE)
    center(782, "Τα νέα του crypto", font(36), GOLD)
    center(834, date_words, font(30, False), GREY)
    if label:
        lf = font(34)
        lw = lf.getlength(label)
        x = (W - lw - 56) / 2
        d.rounded_rectangle([x, 900, x + lw + 56, 964], radius=32, fill=GOLD)
        d.text((x + 28, 911), label, font=lf, fill=NAVY)
    y = 1000
    if "|" in headline:  # market slide
        *rows, caption = headline.split("\n")
        size = 48
        cells = [r.split("|") for r in rows]
        while size > 30 and (max(font(size).getlength(c[0]) for c in cells) + max(font(size).getlength(c[1]) for c in cells)
                             + max(font(size - 8).getlength(c[2]) for c in cells) + 70) > 940:
            size -= 2
        move_w = max(font(size - 8).getlength(c[2]) for c in cells)
        for name, price, move in cells:
            d.text((70, y), name, font=font(size), fill=WHITE)
            d.text((1010 - move_w - 30 - font(size).getlength(price), y), price, font=font(size), fill=WHITE)
            d.text((1010 - font(size - 8).getlength(move), y + 6), move, font=font(size - 8),
                   fill={"+": "#4CC38A", "-": "#F2726F"}.get(move[0], GREY))
            y += 78
        cf, clines = fit_text(caption, 940, 1, 28, 20)
        for ln in clines:
            center(y + 4, ln, cf, GREY)
            y += 34
    else:
        f, lines = fit_text(headline, 940, 4, 68, 42)
        for ln in lines:
            center(y, ln, f, WHITE)
            y += int(f.size * 1.2)
    center(1690, "Δημιουργήθηκε με AI · Δεν αποτελεί επενδυτική συμβουλή", font(26, False), GREY)
    center(1790, "Όλα τα νέα στο cryptoagora.gr", font(36), GOLD)
    img.save(path)


# ---------------- subtitles ----------------
def ass_time(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def cues(text, start, dur, max_chars):
    parts = []
    for sent in re.split(r"(?<=[.;!?·])\s+", text.strip()):
        words, cur = sent.split(), ""
        for w in words:
            if len(cur) + len(w) + 1 > max_chars and cur:
                parts.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        if cur:
            parts.append(cur)
    total = sum(len(p) for p in parts) or 1
    t, out = start, []
    for p in parts:
        d = dur * len(p) / total
        out.append((t, t + d, p))
        t += d
    return out


def write_ass(path, items, w, h, size, margin_v, max_chars):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,DejaVu Sans,{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&HA0000000,1,0,0,0,100,100,0,0,3,2,0,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for text, start, dur in items:
        for a, b, p in cues(text, start, dur, max_chars):
            p = p.replace("{", "(").replace("}", ")").replace("\n", " ")
            lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Sub,,0,0,0,,{p}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


# ---------------- render ----------------
def ffmpeg(args, timeout=600):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + args, capture_output=True, text=True,
                       timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + r.stderr[-600:])


def concat_list(path, slides):
    with open(path, "w") as f:
        for p, d in slides:
            f.write(f"file '{os.path.abspath(p)}'\nduration {d:.3f}\n")
        f.write(f"file '{os.path.abspath(slides[-1][0])}'\n")


def render(slides, audio, ass, out, size, wave_box, extra_audio_args=()):
    """Two passes keep memory flat: 1) slideshow at 25 fps, 2) waveform + subtitles + audio."""
    lst = out + ".txt"
    concat_list(lst, slides)
    W, H = size
    wx, wy, ww, wh = wave_box
    base = out + ".base.mp4"
    ffmpeg(["-f", "concat", "-safe", "0", "-i", lst, "-vf", f"fps=25,scale={W}:{H},format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "24", "-threads", "2", "-an", base], timeout=1200)
    fc = (f"[1:a]aformat=channel_layouts=mono,showwaves=s={ww}x{wh}:mode=cline:colors=0xB8862F:rate=25,"
          f"format=yuva420p[wv];"
          f"[0:v][wv]overlay={wx}:{wy}:shortest=1,subtitles={ass}:fontsdir={FONT_DIR}[v]")
    ffmpeg(["-i", base, "-i", audio, "-filter_complex", fc, "-map", "[v]", "-map", "1:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-threads", "2",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-shortest", "-movflags", "+faststart", out],
           timeout=1800)
    os.remove(base)


def make_main(segments, mp3, title, date_words, tall=False):
    """The full episode: 16:9 for YouTube, or 9:16 (tall) for Instagram and Facebook."""
    os.makedirs(WORK, exist_ok=True)
    photo = round_photo(420 if tall else 520)
    slides, items, n = [], [], 0
    for i, s in enumerate(segments):
        if i == 0:
            head, label = title, "ΣΗΜΕΡΑ"
        elif i == len(segments) - 1:
            head, label = "Τα πλήρη άρθρα με τις πηγές τους στο cryptoagora.gr", ""
        elif s.get("market"):
            head, label = s["headline"], "Η ΑΓΟΡΑ ΤΩΡΑ"
        else:
            n += 1
            head, label = s.get("headline") or title, f"ΘΕΜΑ {n}"
        p = f"{WORK}/{'t' if tall else 'w'}{i:02d}.png"
        (slide_tall_main if tall else slide_wide)(p, head, label, date_words, photo)
        slides.append((p, s["slot"]))
        items.append((s["text"], s["start"], s["dur"]))
    if tall:
        write_ass(f"{WORK}/main-tall.ass", items, 1080, 1920, 60, 400, 28)
        out = f"{WORK}/kristi-video-tall.mp4"
        render(slides, mp3, f"{WORK}/main-tall.ass", out, (1080, 1920), (290, 1560, 500, 110))
        return out
    write_ass(f"{WORK}/main.ass", items, 1920, 1080, 46, 112, 60)
    out = f"{WORK}/kristi-video.mp4"
    render(slides, mp3, f"{WORK}/main.ass", out, (1920, 1080), (1290, 720, 460, 100))
    return out


def make_short(seg, mp3, idx):
    os.makedirs(WORK, exist_ok=True)
    photo = round_photo(560)
    p = f"{WORK}/s{idx}.png"
    slide_tall(p, seg.get("headline") or "", photo)
    a = f"{WORK}/s{idx}.m4a"
    ffmpeg(["-ss", f"{seg['start']:.2f}", "-t", f"{seg['dur'] + 0.4:.2f}", "-i", mp3, "-c:a", "aac", "-b:a", "128k", a])
    write_ass(f"{WORK}/s{idx}.ass", [(seg["text"], 0, seg["dur"])], 1080, 1920, 70, 420, 26)
    out = f"{WORK}/kristi-short-{idx}.mp4"
    render([(p, seg["dur"] + 0.4)], a, f"{WORK}/s{idx}.ass", out, (1080, 1920), (290, 1560, 500, 110))
    return out


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


# ---------------- YouTube ----------------
YT_ID = os.environ.get("YT_CLIENT_ID", "").strip()
YT_SECRET = os.environ.get("YT_CLIENT_SECRET", "").strip()
YT_REFRESH = os.environ.get("YT_REFRESH_TOKEN", "").strip()
YT_PRIVACY = os.environ.get("YT_PRIVACY", "public").strip() or "public"


def yt_ready():
    return bool(YT_ID and YT_SECRET and YT_REFRESH)


def yt_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": YT_ID, "client_secret": YT_SECRET, "refresh_token": YT_REFRESH,
        "grant_type": "refresh_token"}, timeout=30)
    if r.status_code != 200:
        j = r.json()
        kind = "refresh token" if YT_REFRESH.startswith("1//") else ("ACCESS token, wrong value" if YT_REFRESH.startswith("ya29") else "unknown format")
        raise RuntimeError(f"YouTube token HTTP {r.status_code}: {j.get('error', '')} ({j.get('error_description', '')}); "
                           f"stored value looks like: {kind}, length {len(YT_REFRESH)}")
    return r.json()["access_token"]


def yt_upload(path, title, description, tags, privacy="public"):
    token = yt_token()
    meta = {
        "snippet": {"title": title[:100], "description": description[:4900], "tags": tags[:15],
                    "categoryId": "25", "defaultLanguage": "el", "defaultAudioLanguage": "el"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True},
    }
    size = os.path.getsize(path)
    r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                      params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                               "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                      data=json.dumps(meta), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"YouTube init HTTP {r.status_code}: {r.text[:200]}")
    url = r.headers["Location"]
    with open(path, "rb") as f:
        r = requests.put(url, data=f, headers={"Authorization": f"Bearer {token}", "Content-Type": "video/mp4"},
                         timeout=900)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"YouTube upload HTTP {r.status_code}: {r.text[:200]}")
    vid = r.json()["id"]
    return f"https://youtu.be/{vid}"


SPOTIFY = "https://open.spotify.com/show/2ewvFSPZ4pYPJkkzvBeAGZ"
TELEGRAM = "https://t.me/AlphaReaperCrypto"
KRAKEN = "https://proinvite.kraken.com/rrru/cryptobutcher"


def description(desc, segments, arts):
    lines = [desc, "", "Σε αυτό το επεισόδιο:"]
    for s in segments[1:-1]:
        if s.get("headline") and not s.get("market"):
            lines.append(f"• {s['headline']}")
    if arts:
        lines += ["", "Τα άρθρα της ημέρας στο cryptoagora.gr:"]
        lines += [f"{a['title']}: {a['link']}" for a in arts[:8]]
    lines += ["", f"🎙️ Το podcast στο Spotify: {SPOTIFY}", f"📲 Telegram: {TELEGRAM}",
              f"🟪 Άνοιξε λογαριασμό στο Kraken (affiliate link): {KRAKEN}", "",
              f"Ο {NAME} είναι AI δημοσιογράφος. Η φωνή, το πρόσωπο και τα κείμενα δημιουργούνται με τεχνητή "
              "νοημοσύνη από δημοσιευμένες πηγές. Τίποτα δεν αποτελεί επενδυτική συμβουλή.",
              "", "#crypto #bitcoin #ειδήσεις"]
    return "\n".join(lines)


SOCIAL_HOOK = os.environ.get("MAKE_WEBHOOK_URL", "").strip()


def social_post(kind, path, title, caption, upload):
    """Put the mp4 on WordPress (Instagram needs a public URL) and hand it to Make, which posts to FB + IG."""
    name = f"champos-{time.strftime('%Y-%m-%d')}-{os.path.basename(path)}"
    url = upload(open(path, "rb").read(), name, "video/mp4")
    r = requests.post(SOCIAL_HOOK, json={"kind": kind, "title": title, "caption": caption[:2150],
                                         "video_url": url}, timeout=60)
    log(f"[social] {kind} sent to Make: HTTP {r.status_code} {url}")


def publish_all(segments, mp3, title, desc, date_words, arts, preview_upload=None, social_upload=None,
                only_short=False):
    """Render main video + up to 2 Shorts, then upload. only_short: a single Short, no main video."""
    results = []
    t0 = time.time()
    main = None
    if not only_short:
        main = make_main(segments, mp3, title, date_words)
        log(f"[video] main {duration(main) / 60:.1f} min, {os.path.getsize(main) / 1e6:.1f} MB in {time.time() - t0:.0f}s")
    social_main = main
    if main and (preview_upload or (SOCIAL_HOOK and social_upload)):
        t1 = time.time()
        try:  # Instagram crops the 16:9 video, so it gets a vertical one; if this fails, send the 16:9 as before
            social_main = make_main(segments, mp3, title, date_words, tall=True)
            log(f"[video] vertical main {duration(social_main) / 60:.1f} min, "
                f"{os.path.getsize(social_main) / 1e6:.1f} MB in {time.time() - t1:.0f}s")
        except Exception as e:
            social_main = main
            log(f"[video] vertical main failed, using 16:9: {e}")
    shorts = []
    stories = [s for s in segments[1:-1] if s.get("headline") and not s.get("market") and 12 <= s["dur"] <= 175]
    stories.sort(key=lambda s: s["dur"] > 90)  # short ones first, otherwise in order of importance
    for i, s in enumerate(stories[:1 if only_short else 2], 1):
        t1 = time.time()
        sp = make_short(s, mp3, i)
        log(f"[video] short {i}: {duration(sp):.0f}s in {time.time() - t1:.0f}s")
        shorts.append((s, sp))

    full_desc = description(desc, segments, arts)
    tags = ["crypto", "bitcoin", "ειδήσεις crypto", "Χάμπος", "Φώτης", "cryptoagora", "κρυπτονομίσματα"]
    if yt_ready():
        try:
            url = "https://cryptoagora.gr"
            if main:
                url = yt_upload(main, f"{title} | Τα νέα του crypto με τον {NAME_ACC}", full_desc, tags, YT_PRIVACY)
                log(f"[youtube] main uploaded {url}")
                results.append(("main", main, url))
            for i, (s, sp) in enumerate(shorts, 1):
                d = (s["headline"] + "\n\nΌλα τα νέα της ημέρας: " + url + "\n\n" + full_desc.split("\n\nΣε αυτό")[0]
                     + f"\n\nTelegram: {TELEGRAM}\nKraken (affiliate link): {KRAKEN}\n\n"
                     "Δημιουργήθηκε με AI. Δεν αποτελεί επενδυτική συμβουλή.\n#shorts #crypto")
                u = yt_upload(sp, f"{s['headline'][:85]} #shorts", d, tags + ["shorts"], YT_PRIVACY)
                log(f"[youtube] short {i} uploaded {u}")
                results.append(("short", sp, u))
        except Exception as e:
            log(f"[youtube] failed: {e}")
    else:
        log("[youtube] not connected yet, skipping upload")
    if SOCIAL_HOOK and social_upload:
        tail = ("\n\nΌλα τα άρθρα με τις πηγές στο cryptoagora.gr\n"
                "Δημιουργήθηκε με AI. Δεν αποτελεί επενδυτική συμβουλή.\n#crypto #bitcoin #κρυπτονομίσματα #ειδήσεις")
        jobs = [("main", social_main, f"{title} | Τα νέα του crypto με τον {NAME_ACC}", f"{title}\n\n{desc}" + tail)] if main else []
        jobs += [("short", sp, s["headline"], s["headline"] + f"\n\nΤα νέα της ημέρας με τον {NAME_ACC}." + tail)
                 for s, sp in shorts]
        for kind, p, t, cap in jobs:
            try:
                social_post(kind, p, t, cap, social_upload)
            except Exception as e:
                log(f"[social] {kind} failed: {e}")
    elif not SOCIAL_HOOK:
        log("[social] Facebook/Instagram not connected, skipping")
    if preview_upload:
        for kind, p in ([("main", main)] if main else []) + ([("main-tall", social_main)] if social_main != main else []) + [("short", sp) for _, sp in shorts]:
            try:
                u = preview_upload(open(p, "rb").read(), os.path.basename(p).replace(".mp4", "-preview.mp4"),
                                   "video/mp4")
                log(f"[video] preview {kind}: {u}")
                results.append((kind + "-preview", p, u))
            except Exception as e:
                log(f"[video] preview upload failed: {e}")
    return results
