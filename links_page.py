"""Create or update the cryptoagora.gr/links/ page: every place to find Χάμπος και Φώτης / CryptoAgora."""
import requests

import news_engine as ne
from news_engine import log

LINKS = [
    ("🌐", "cryptoagora.gr", "Ειδήσεις, οδηγοί και δωρεάν εργαλεία για crypto", "https://cryptoagora.gr"),
    ("📚", "Τα βιβλία μας στο Amazon", "Crypto Codex και Trading Codex", "https://www.amazon.com/stores/CryptoAgora/author/B0HC56KVX1"),
    ("🎙️", "Podcast στο Spotify", "Τα νέα του crypto κάθε πρωί με τον Χάμπο", "https://open.spotify.com/show/2ewvFSPZ4pYPJkkzvBeAGZ"),
    ("▶️", "YouTube", "Live κάθε Σάββατο στις 22:00", "https://www.youtube.com/@cryptobutcher"),
    ("📢", "Κανάλι Telegram", "Όλα τα νέα μόλις βγαίνουν", "https://t.me/AlphaReaperCrypto"),
    ("💬", "Επικοινωνία στο Telegram", "Γράψε μας για ό,τι θες", "https://t.me/CryptoButche"),
    ("📸", "Instagram", "@champos.kai.fotis", "https://www.instagram.com/champos.kai.fotis/"),
    ("🎵", "TikTok", "@champos.kai.fotis", "https://www.tiktok.com/@champos.kai.fotis"),
    ("👍", "Facebook", "Χάμπος και Φώτης", "https://www.facebook.com/champos.kai.fotis"),
    ("🟪", "Άνοιξε λογαριασμό στο Kraken", "Affiliate link", "https://proinvite.kraken.com/rrru/cryptobutcher"),
]


def html():
    items = "\n".join(
        f'<a class="ca-l" href="{u}" target="_blank" rel="noopener{" sponsored" if "kraken" in u else ""}">'
        f'<span class="ca-i">{i}</span><span><b>{t}</b><small>{d}</small></span></a>'
        for i, t, d, u in LINKS)
    return f"""<!-- wp:html -->
<style>
.ca-wrap{{max-width:520px;margin:0 auto;text-align:center}}
.ca-wrap img{{width:120px;height:120px;border-radius:50%;object-fit:cover;margin:8px auto 10px;display:block}}
.ca-l{{display:flex;gap:14px;align-items:center;text-align:left;padding:14px 16px;margin:10px 0;border-radius:14px;
border:1px solid rgba(128,128,128,.35);text-decoration:none!important;color:inherit!important}}
.ca-l:hover{{border-color:#b8862f}}
.ca-i{{font-size:24px;width:32px;text-align:center}}
.ca-l b{{display:block;font-size:16px}}
.ca-l small{{display:block;opacity:.75;font-size:13px}}
</style>
<div class="ca-wrap">
<img src="https://cryptoagora.gr/wp-content/uploads/2026/12/champos-avatar.jpg" alt="Χάμπος">
<p><b>Χάμπος και Φώτης</b><br>Τα νέα του crypto στα ελληνικά, κάθε μέρα.</p>
{items}
<p style="opacity:.6;font-size:12px;margin-top:18px">Τίποτα από όσα δημοσιεύουμε δεν αποτελεί επενδυτική συμβουλή.</p>
</div>
<!-- /wp:html -->"""


def main():
    auth = (ne.WP_USER, ne.WP_APP_PASSWORD)
    base = f"{ne.WP_URL}/wp-json/wp/v2/pages"
    r = requests.get(base, params={"slug": "links", "status": "publish,draft"}, auth=auth, headers=ne.UA, timeout=30)
    r.raise_for_status()
    body = {"title": "Όλα τα λινκ μας", "slug": "links", "status": "publish", "content": html()}
    if r.json():
        pid = r.json()[0]["id"]
        u = requests.post(f"{base}/{pid}", json=body, auth=auth, headers=ne.UA, timeout=30)
    else:
        u = requests.post(base, json=body, auth=auth, headers=ne.UA, timeout=30)
    log(f"[links] HTTP {u.status_code} {u.json().get('link', u.text[:200])}")
    u.raise_for_status()


if __name__ == "__main__":
    main()
