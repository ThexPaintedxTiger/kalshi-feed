#!/usr/bin/env python3
"""Kalshi Paper Lab - two agents, zero AI tokens, stdlib only.

TRADER  : runs simple algorithms on live Kalshi markets and places PAPER bets
          (fills at the ask, pays Kalshi's fee) sized by fractional Kelly.
SCOREKEEPER: settles bets from real results, tracks profit/loss per algorithm and
          per market series, and learns (Thompson sampling) which trades have a real
          edge. It also measures which series are easiest to predict from open data
          (lowest Brier score of the market price).

Run every 30 min (GitHub Actions). State lives in paper_state.json, report in scorecard.md.
"""
import calendar, json, math, os, random, time, urllib.error, urllib.parse, urllib.request

API = "https://api.elections.kalshi.com/trade-api/v2"
STATE, SCORE = "paper_state.json", "scorecard.md"
START_BANK = float(os.getenv("START_BANK", "10"))
HOURS_AHEAD = float(os.getenv("HOURS_AHEAD", "24"))   # only short-duration markets
MAX_BETS = int(os.getenv("MAX_BETS_PER_RUN", "8"))
MAX_STAKE = float(os.getenv("MAX_STAKE_FRAC", "0.05"))  # max 5% of bankroll per bet
MIN_VOL = int(os.getenv("MIN_VOLUME", "100"))
CATEGORY = os.getenv("CATEGORY", "Sports")
STRATEGIES = os.getenv("STRATEGIES", "favorite").split(",")


def volume(m):
    return float(m.get("volume_fp") or m.get("volume") or 0)


def ends(m):
    """Sports close_time is ~14 days after the game, so use the expected end when it is earlier."""
    t = [m[k] for k in ("close_time", "expected_expiration_time") if m.get(k)]
    return min(calendar.timegm(time.strptime(x[:19], "%Y-%m-%dT%H:%M:%S")) for x in t)


def allowed_series():
    with open("data/series.json") as f:
        return {k for k, v in json.load(f)["map"].items() if v == CATEGORY}


def get(path, **q):
    url = API + path + ("?" + urllib.parse.urlencode(q) if q else "")
    req = urllib.request.Request(url, headers={"User-Agent": "kalshi-paper-lab"})
    for wait in (2, 5, 10, 20, None):  # be polite: pause between calls, back off on 429/5xx
        time.sleep(0.3)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if wait is None or (e.code != 429 and e.code < 500):
                raise
            time.sleep(wait)


def markets(pages=5, **q):
    out, cursor = [], None
    for _ in range(pages):
        d = get("/markets", limit=1000, mve_filter="exclude", **q, **({"cursor": cursor} if cursor else {}))
        out += d.get("markets", [])
        cursor = d.get("cursor")
        if not cursor:
            break
    return out


def px(m, k):  # price in dollars; handles new *_dollars fields and old cent fields
    v = m.get(k + "_dollars")
    if v not in (None, ""):
        return float(v)
    v = m.get(k)
    return v / 100 if isinstance(v, (int, float)) and v else None


def fee(contracts, p):  # Kalshi taker fee, rounded up to the cent
    return math.ceil(0.07 * contracts * p * (1 - p) * 100) / 100


def series(m):
    return (m.get("event_ticker") or m["ticker"]).split("-")[0]


# ---------- TRADER: the algorithms (opposite pairs, so the learner finds which side wins)
def signals(m):
    ya, na = px(m, "yes_ask"), px(m, "no_ask")
    last, prev = px(m, "last_price"), px(m, "previous_price")
    out = []
    for side, a in (("yes", ya), ("no", na)):
        if a and 0.80 <= a <= 0.95:
            out.append(("favorite", side, a))
        if a and 0.03 <= a <= 0.15:
            out.append(("longshot", side, a))
    if last and prev and abs(last - prev) >= 0.05:
        up = last > prev
        mom, rev = ("yes", "no") if up else ("no", "yes")
        for strat, side in (("momentum", mom), ("reversion", rev)):
            a = ya if side == "yes" else na
            if a and 0.20 <= a <= 0.80:
                out.append((strat, side, a))
    return out


# ---------- SCOREKEEPER helpers
def stat(st, key):
    return st["stats"].setdefault(key, {"n": 0, "wins": 0, "cost": 0.0, "pnl": 0.0, "edge": 0.0})


def sampled_edge(st, strat, ser):
    """Thompson sample of edge per contract (win rate minus price), shrunk toward 0."""
    s = stat(st, f"{strat}|{ser}")
    if s["n"] < 5:
        s = stat(st, f"{strat}|*")
    n = s["n"]
    return random.gauss(s["edge"] / (n + 5), 0.5 / math.sqrt(n + 5))


def settle(st, now):
    open_bets = [b for b in st["bets"] if b["result"] is None]
    watch = st["watch"]
    if not open_bets and not watch:
        return
    want = list(dict.fromkeys([b["ticker"] for b in open_bets] + [t for t, w in watch.items() if w["close_ts"] < now]))
    done = {}
    for i in range(0, len(want), 100):
        for m in get("/markets", limit=1000, tickers=",".join(want[i:i + 100])).get("markets", []):
            done[m["ticker"]] = m
    for b in open_bets:  # fallback lookup for bets long past close
        if b["ticker"] not in done and now > b["close_ts"] + 12 * 3600:
            try:
                m = get(f"/markets/{b['ticker']}")["market"]
                if m.get("result") in ("yes", "no"):
                    done[m["ticker"]] = m
            except Exception:
                pass
    for b in open_bets:
        m = done.get(b["ticker"])
        if not m or m.get("result") not in ("yes", "no"):
            continue
        won = m["result"] == b["side"]
        payout = b["contracts"] * 1.0 if won else 0.0
        pnl = payout - b["cost"]
        b.update(result=m["result"], pnl=round(pnl, 2))
        st["bank"] += payout
        for key in (f"{b['strategy']}|{b['series']}", f"{b['strategy']}|*"):
            s = stat(st, key)
            s["n"] += 1; s["wins"] += won; s["cost"] += b["cost"]; s["pnl"] += pnl
            s["edge"] += (1.0 if won else 0.0) - b["price"]
    for t in list(watch):  # predictability: Brier score of the market's own price
        m = done.get(t)
        if m and m.get("result") in ("yes", "no"):
            w = watch.pop(t)
            y = 1.0 if m["result"] == "yes" else 0.0
            e = st["easy"].setdefault(w["series"], {"n": 0, "brier": 0.0})
            e["n"] += 1; e["brier"] += (w["p"] - y) ** 2
        elif now > watch[t]["close_ts"] + 48 * 3600:
            watch.pop(t)


def trade(st, now):
    ok = allowed_series()
    live = markets(pages=100, status="open", min_close_ts=int(now), max_close_ts=int(now + HOURS_AHEAD * 3600 + 16 * 86400))
    live = [m for m in live if series(m) in ok and now < ends(m) <= now + HOURS_AHEAD * 3600]
    held = {b["ticker"] for b in st["bets"] if b["result"] is None}
    events = {b["ticker"].rsplit("-", 1)[0] for b in st["bets"] if b["result"] is None}  # one bet per event
    cands = []
    for m in live:
        if volume(m) < MIN_VOL or series(m) not in ok:
            continue
        ser = series(m)
        close_ts = ends(m)
        yb, ya = px(m, "yes_bid"), px(m, "yes_ask")
        if yb and ya and len(st["watch"]) < 3000:
            st["watch"].setdefault(m["ticker"], {"series": ser, "p": round((yb + ya) / 2, 4), "close_ts": close_ts})
        if m["ticker"] in held:
            continue
        for strat, side, price in signals(m):
            if strat not in STRATEGIES:
                continue
            e = random.random()  # fixed-rule test: take qualifying games in random order
            cands.append((e, m, ser, close_ts, strat, side, price))
    cands.sort(key=lambda c: -c[0])
    placed = 0
    for e, m, ser, close_ts, strat, side, price in cands:
        ev = m["ticker"].rsplit("-", 1)[0]
        if placed >= MAX_BETS or m["ticker"] in held or ev in events:
            continue
        c = 1  # flat size so the rule, not the sizing, is tested
        cost = round(price + fee(1, price), 2)
        if cost > st["bank"]:
            continue
        st["bank"] -= cost
        held.add(m["ticker"]); events.add(ev)
        st["bets"].append({"ts": int(now), "ticker": m["ticker"], "series": ser, "title": m.get("title", "")[:80],
                           "strategy": strat, "side": side, "price": price, "contracts": c, "cost": cost,
                           "close_ts": close_ts, "result": None, "pnl": None})
        placed += 1
    return len(live), placed


def report(st):
    open_b = [b for b in st["bets"] if b["result"] is None]
    done = [b for b in st["bets"] if b["result"] is not None]
    at_risk = sum(b["cost"] for b in open_b)
    pnl = sum(b["pnl"] for b in done)
    L = [f"# Kalshi Paper Lab scorecard\nUpdated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n",
         f"Cash **${st['bank']:.2f}** · open bets {len(open_b)} (${at_risk:.2f} at risk) · "
         f"equity ${st['bank'] + at_risk:.2f} · start ${START_BANK:.2f} · settled {len(done)} · realized P/L **${pnl:+.2f}**\n",
         "## Algorithms (all series)\n| algo | bets | win % | ROI | edge/contract |\n|---|---|---|---|---|"]
    rows = [(k.split("|")[0], s) for k, s in st["stats"].items() if k.endswith("|*") and s["n"]]
    for k, s in sorted(rows, key=lambda r: -r[1]["pnl"]):
        L.append(f"| {k} | {s['n']} | {100*s['wins']/s['n']:.0f}% | {100*s['pnl']/s['cost']:+.0f}% | {s['edge']/s['n']:+.3f} |")
    L.append("\n## Best trades found (algo + series, 10+ bets, by ROI)\n| algo | series | bets | ROI |\n|---|---|---|---|")
    best = [(k, s) for k, s in st["stats"].items() if not k.endswith("|*") and s["n"] >= 10]
    for k, s in sorted(best, key=lambda r: -r[1]["pnl"] / r[1]["cost"])[:15]:
        a, ser = k.split("|")
        L.append(f"| {a} | {ser} | {s['n']} | {100*s['pnl']/s['cost']:+.0f}% |")
    L.append("\n## Easiest series to predict (market Brier, lower = easier, 20+ settled)\n| series | markets | Brier |\n|---|---|---|")
    easy = [(k, e) for k, e in st["easy"].items() if e["n"] >= 20]
    for k, e in sorted(easy, key=lambda r: r[1]["brier"] / r[1]["n"])[:15]:
        L.append(f"| {k} | {e['n']} | {e['brier']/e['n']:.3f} |")
    L.append("\nPaper trading only. A result counts only after enough settled bets; early numbers are noise.")
    open(SCORE, "w").write("\n".join(L) + "\n")


def main():
    st = json.load(open(STATE)) if os.path.exists(STATE) else {"bank": START_BANK, "bets": [], "stats": {}, "watch": {}, "easy": {}}
    now = time.time()
    settle(st, now)
    n_live, placed = trade(st, now)
    st["bets"] = [b for b in st["bets"] if b["result"] is None or now - b["ts"] < 30 * 86400]  # keep 30 days of detail
    json.dump(st, open(STATE, "w"), separators=(",", ":"))
    report(st)
    print(f"markets scanned {n_live}, bets placed {placed}, cash ${st['bank']:.2f}")


if __name__ == "__main__":
    main()
