"""Prices for the morning episode, written as Greek speech. No AI here: nothing can be invented.
Bitcoin, Ethereum: Kraken, checked against Coinbase. Gold, Brent oil: CNBC, checked against Yahoo Finance."""
import time

import requests

UA = {"User-Agent": "cryptoagora-news/1.0"}
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36",
           "Accept": "application/json"}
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


def _yahoo(symbol):
    """Hourly bars of the last days: price now, change in 24 hours, and whether the market is open."""
    err = None
    for host in ("query1", "query2"):
        try:
            r = requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}",
                             params={"interval": "60m", "range": "5d"}, headers=BROWSER, timeout=20)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            break
        except Exception as e:
            err = e
    else:
        raise RuntimeError(f"yahoo: {type(err).__name__}")
    bars = [(ts, c) for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]) if c]
    last, at, now = float(res["meta"]["regularMarketPrice"]), res["meta"]["regularMarketTime"], time.time()
    # a bar is stamped with its start, so the price 24 hours ago is the close of the bar that began 25 hours ago
    old = [b for b in bars if b[0] <= now - 25 * 3600]
    if not old or last <= 0:
        raise RuntimeError("yahoo: not enough hours")
    return {"last": last, "change": (last / old[-1][1] - 1) * 100, "open": now - at < 4 * 3600,
            "gap": now - old[-1][0] > 31 * 3600, "day": float(res["meta"]["regularMarketChangePercent"])}


def _cnbc(symbol):
    r = requests.get("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol",
                     params={"symbols": symbol, "requestMethod": "itv", "noform": 1, "partnerId": 2, "fund": 1,
                             "exthrs": 1, "output": "json"}, headers=BROWSER, timeout=20)
    r.raise_for_status()
    q = r.json()["FormattedQuoteResult"]["FormattedQuote"][0]
    pct = q["change_pct"].replace("%", "").replace(",", "")
    return float(q["last"].replace(",", "")), 0.0 if pct.upper().startswith("UNCH") else float(pct)


def commodity(cnbc_symbol, yahoo_symbol, tolerance):
    """Price from CNBC. Yahoo follows a neighbouring contract, so the level may differ a little, the move may not."""
    (price, day), y = _cnbc(cnbc_symbol), _yahoo(yahoo_symbol)
    if price <= 0 or abs(price / y["last"] - 1) > tolerance:
        raise RuntimeError("sources disagree on the price")
    if y["open"] and abs(day - y["day"]) > 1.5:
        raise RuntimeError("sources disagree on the move")
    if abs(y["change"]) > 20:
        raise RuntimeError("change too large to trust")
    return {"last": price, "change": y["change"], "open": y["open"], "gap": y["gap"]}


def _round(x):
    step = 100 if x >= 10000 else 10 if x >= 1000 else 1
    return int(round(x / step) * step)


def _move(p, end="ο", since="από χθες τέτοια ώρα"):
    if abs(p) < 0.1:
        return "σχεδόν χωρίς αλλαγή " + since
    return f"{'ανεβασμέν' if p > 0 else 'πεσμέν'}{end} κατά {percent_words(p)} {since}"


def _num(x):
    return f"{_round(x):,}".replace(",", ".") if x >= 1000 else f"{x:.1f}".replace(".", ",")


def _say(x):
    """86.56 -> ογδόντα έξι κόμμα έξι. Four digit prices are rounded and said whole."""
    if x >= 1000:
        return words(_round(x))
    whole, dec = divmod(round(x * 10), 10)
    return words(whole) + (f" κόμμα {words(dec)}" if dec else "")


def _pct(p):
    return f"{p:+.1f}%".replace(".", ",") if abs(p) >= 0.1 else "0%"


def section(log=print):
    """(headline for the slide, text for the voice). Slide rows are name|price|change, the last line is a caption.
    Gold or oil is left out if its numbers cannot be confirmed. Without Bitcoin and Ethereum there is no section."""
    btc, eth = quote("XBTUSD", "BTC-USD"), quote("ETHUSD", "ETH-USD")
    other = {}
    for name, args in (("gold", ("XAU=", "GC=F", 0.02)), ("oil", ("@LCO.1", "BZ=F", 0.04))):
        try:
            other[name] = commodity(*args)
        except Exception as e:
            log(f"[market] {name} failed, left out: {type(e).__name__}: {str(e)[:80]}")
    text = (f"Πρώτα, η αγορά. Την ώρα που ηχογραφώ, το Bitcoin βρίσκεται περίπου στα {words(_round(btc['last']))} δολάρια, "
            f"{_move(btc['change'])}. Μέσα στο τελευταίο εικοσιτετράωρο κινήθηκε από τα {words(_round(btc['low']))} "
            f"έως τα {words(_round(btc['high']))} δολάρια. "
            f"Το Ethereum είναι περίπου στα {words(_round(eth['last']))} δολάρια, {_move(eth['change'])}. ")
    rows = [f"Bitcoin|{_num(btc['last'])} $|{_pct(btc['change'])}", f"Ethereum|{_num(eth['last'])} $|{_pct(eth['change'])}"]
    caption, opening = "Μεταβολή σε 24 ώρες", "Έξω από τα crypto, "
    for key, name, start, unit, end in (("gold", "Χρυσός", "ο χρυσός", "η ουγγιά", "ος"),
                                        ("oil", "Πετρέλαιο", "το πετρέλαιο Brent", "το βαρέλι", "ο")):
        q = other.get(key)
        if not q:
            continue
        first = opening + start if opening else start[0].upper() + start[1:]
        opening = ""
        if not q["open"]:  # weekend or holiday
            text += f"{first} έκλεισε στα {_say(q['last'])} δολάρια {unit} και η αγορά του είναι τώρα κλειστή. "
            rows.append(f"{name}|{_num(q['last'])} $|κλειστό")
            continue
        since = "από το προηγούμενο κλείσιμο" if q["gap"] else "από χθες τέτοια ώρα"
        if q["gap"]:
            caption = "Μεταβολή σε 24 ώρες. Χρυσός, πετρέλαιο: από το κλείσιμο"
        text += f"{first} είναι περίπου στα {_say(q['last'])} δολάρια {unit}, {_move(q['change'], end, since)}. "
        rows.append(f"{name}|{_num(q['last'])} $|{_pct(q['change'])}")
    return "\n".join(rows + [caption]), text + "Πάμε τώρα στα νέα."
