"""Bitcoin and Ethereum prices for the morning episode, written as Greek speech. No AI here: the numbers come
straight from Kraken and are checked against Coinbase, so nothing can be invented."""
import requests

UA = {"User-Agent": "cryptoagora-news/1.0"}
UNITS_N = ["", "ένα", "δύο", "τρία", "τέσσερα", "πέντε", "έξι", "επτά", "οκτώ", "εννέα", "δέκα", "έντεκα", "δώδεκα",
           "δεκατρία", "δεκατέσσερα", "δεκαπέντε", "δεκαέξι", "δεκαεπτά", "δεκαοκτώ", "δεκαεννέα"]
UNITS_F = dict(enumerate(UNITS_N)) | {1: "μία", 3: "τρεις", 4: "τέσσερις", 13: "δεκατρείς", 14: "δεκατέσσερις"}
TENS = ["", "", "είκοσι", "τριάντα", "σαράντα", "πενήντα", "εξήντα", "εβδομήντα", "ογδόντα", "ενενήντα"]
HUNDREDS = ["", "εκατό", "διακόσι", "τριακόσι", "τετρακόσι", "πεντακόσι", "εξακόσι", "επτακόσι", "οκτακόσι", "εννιακόσι"]


def _below_1000(n, fem=False):
    units, out = (UNITS_F if fem else UNITS_N), []
    h, r = divmod(n, 100)
    if h == 1:
        out.append("εκατόν" if r else "εκατό")
    elif h:
        out.append(HUNDREDS[h] + ("ες" if fem else "α"))
    if r < 20:
        out.append(units[r])
    else:
        out += [TENS[r // 10], units[r % 10]]
    return " ".join(x for x in out if x)


def words(n):
    """Whole number in Greek words, neuter (for dollars). Up to 999.999."""
    n = int(n)
    if n == 0:
        return "μηδέν"
    if not 0 < n < 1_000_000:
        raise ValueError(n)
    th, r = divmod(n, 1000)
    out = []
    if th == 1:
        out.append("χίλια")
    elif th:
        out.append(_below_1000(th, fem=True) + " χιλιάδες")
    if r:
        out.append(_below_1000(r))
    return " ".join(out)


def percent_words(p):
    tenths = round(abs(p) * 10)
    whole, dec = divmod(tenths, 10)
    return words(whole) + (f" κόμμα {words(dec)}" if dec else "") + " τοις εκατό"


def _kraken(pair):
    r = requests.get("https://api.kraken.com/0/public/OHLC", params={"pair": pair, "interval": 60}, headers=UA, timeout=20)
    r.raise_for_status()
    j = r.json()
    if j.get("error"):
        raise RuntimeError(str(j["error"])[:80])
    rows = next(v for k, v in j["result"].items() if k != "last")[-25:]
    if len(rows) < 25:
        raise RuntimeError("not enough hours")
    return {"last": float(rows[-1][4]), "open": float(rows[0][1]),
            "high": max(float(x[2]) for x in rows), "low": min(float(x[3]) for x in rows)}


def _coinbase(product):
    r = requests.get(f"https://api.exchange.coinbase.com/products/{product}/stats", headers=UA, timeout=20)
    r.raise_for_status()
    return {k: float(r.json()[k]) for k in ("last", "open", "high", "low")}


def quote(kraken_pair, coinbase_product):
    """Price now, 24h change, high and low. Both exchanges must answer and agree within 1.5%."""
    a, b = _kraken(kraken_pair), _coinbase(coinbase_product)
    if min(a.values()) <= 0 or min(b.values()) <= 0 or abs(a["last"] / b["last"] - 1) > 0.015:
        raise RuntimeError("exchanges disagree")
    a["change"] = (a["last"] / a["open"] - 1) * 100
    if abs(a["change"]) > 40 or abs(a["change"] - (b["last"] / b["open"] - 1) * 100) > 2:
        raise RuntimeError("24h change does not match")
    return a


def _round(x):
    step = 100 if x >= 10000 else 10 if x >= 1000 else 1
    return int(round(x / step) * step)


def _move(p):
    if abs(p) < 0.1:
        return "σχεδόν στην ίδια τιμή με χθες τέτοια ώρα"
    return f"{'ανεβασμένο' if p > 0 else 'πεσμένο'} κατά {percent_words(p)} από χθες τέτοια ώρα"


def _num(x):
    return f"{_round(x):,}".replace(",", ".")


def _pct(p):
    return f"{p:+.1f}%".replace(".", ",") if abs(p) >= 0.1 else "0%"


def section():
    """(headline for the slide, text for the voice)."""
    btc, eth = quote("XBTUSD", "BTC-USD"), quote("ETHUSD", "ETH-USD")
    text = (f"Πρώτα, η αγορά. Την ώρα που ηχογραφώ, το Bitcoin βρίσκεται περίπου στα {words(_round(btc['last']))} δολάρια, "
            f"{_move(btc['change'])}. Μέσα στο τελευταίο εικοσιτετράωρο κινήθηκε από τα {words(_round(btc['low']))} "
            f"έως τα {words(_round(btc['high']))} δολάρια. "
            f"Το Ethereum είναι περίπου στα {words(_round(eth['last']))} δολάρια, {_move(eth['change'])}. "
            f"Πάμε τώρα στα νέα.")
    head = (f"Bitcoin {_num(btc['last'])} $\n{_pct(btc['change'])} σε 24 ώρες\n"
            f"Ethereum {_num(eth['last'])} $\n{_pct(eth['change'])} σε 24 ώρες")
    return head, text
