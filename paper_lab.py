#!/usr/bin/env python3
"""Paper sports bot: trader + practice tester. Paper only, no AI tokens, stdlib only.

Reads its goal and rules from paper_goal.json (shared with paper_supervisor.py), obeys a
pause written by the supervisor, and writes paper_state.json + scorecard.md.

TRADER   : buys 1 contract at the ask, pays Kalshi's fee, from a pretend $10 that is never topped up.
PRACTICE : logs more qualifying games at the same rule, outside the $10, as extra evidence.
One bet per GAME (totals, spreads and winners of one game are one story, not three bets).
"""
import calendar, collections, json, math, os, random, re, time, urllib.error, urllib.parse, urllib.request

API = "https://api.elections.kalshi.com/trade-api/v2"
GOAL, STATE, CONTROL, SCORE = "paper_goal.json", "paper_state.json", "supervisor.json", "scorecard.md"
SCAN = []  # the last scan, shared with paper_tests.py so Kalshi is only asked once


def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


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


def open_markets(now, hours):
    out, cursor = [], None
    for _ in range(100):
        q = dict(limit=1000, mve_filter="exclude", status="open", min_close_ts=int(now),
                 max_close_ts=int(now + hours * 3600 + 16 * 86400))
        if cursor:
            q["cursor"] = cursor
        d = get("/markets", **q)
        out += d.get("markets", [])
        cursor = d.get("cursor")
        if not cursor:
            break
    SCAN[:] = out
    return out


def num(m, k):
    v = m.get(k + "_dollars")
    return float(v) if v not in (None, "") else None


def volume(m):
    return float(m.get("volume_fp") or m.get("volume") or 0)


def series(ticker):
    return ticker.split("-")[0]


def game(ticker):
    """Same game across markets: KXNBATOTAL-27JAN02MIANOP-209 and KXNBASPREAD-27JAN02MIANOP-MIA4 match."""
    p = ticker.split("-")
    if len(p) > 1 and re.match(r"^\d\d[A-Z]{3}\d\d\w*[A-Z]{3,}", p[1]):
        return p[1]
    return ticker.rsplit("-", 1)[0]


def ends(m):
    """Sports close_time is ~14 days after the game, so use the expected end when it is earlier."""
    t = [m[k] for k in ("close_time", "expected_expiration_time") if m.get(k)]
    return min(calendar.timegm(time.strptime(x[:19], "%Y-%m-%dT%H:%M:%S")) for x in t)


def fee(p):  # Kalshi taker fee on one contract, rounded up to the cent
    return math.ceil(round(7 * p * (1 - p), 6)) / 100


def equity(st):
    return st["bank"] + sum(b["cost"] for b in st["bets"] if b["result"] is None)


def settle(rows, now, st=None):
    """Settle open rows from official results. Returns how many settled."""
    todo = [r for r in rows if r["result"] is None and now > r["close_ts"] - 3 * 3600]
    found, n = {}, 0
    for i in range(0, len(todo), 100):
        for m in get("/markets", limit=1000, tickers=",".join(r["ticker"] for r in todo[i:i + 100])).get("markets", []):
            found[m["ticker"]] = m
    for r in todo:
        m = found.get(r["ticker"]) or {}
        if m.get("result") in ("yes", "no"):
            payout, result = (1.0 if m["result"] == r["side"] else 0.0), m["result"]
        elif m.get("status") in ("finalized", "settled") and num(m, "settlement_value") is not None:
            v = num(m, "settlement_value")  # cancelled or split market: paid at a set value
            payout, result = (v if r["side"] == "yes" else 1 - v), "void"
        else:
            continue
        r.update(result=result, pnl=round(payout - r["cost"], 4), settled_ts=int(now))
        n += 1
        if st is not None:
            st["bank"] = round(st["bank"] + payout, 4)
    return n


def candidates(live, rules, sports, now):
    """Every qualifying pick, plus a count of why the others were skipped."""
    why, out = collections.Counter(), []
    for m in live:
        if series(m["ticker"]) not in sports:
            continue
        end = ends(m)
        if not now < end <= now + rules["hours_ahead"] * 3600:
            continue
        ya, na = num(m, "yes_ask"), num(m, "no_ask")
        for side, price in (("yes", ya), ("no", na)):
            if not price or not rules["price_min"] <= price <= rules["price_max"]:
                continue
            if end < now + rules["min_minutes_left"] * 60:
                why["too late"] += 1
            elif volume(m) < rules["min_volume"]:
                why["too thin"] += 1
            elif not ya or not na or round((ya + na - 1) * 100, 6) > rules["max_gap_cents"]:
                why["wide price gap"] += 1
            else:
                out.append((m, side, price, end))
    return out, why


def trade(st, rules, goal_version, sports, now, allowed):
    live = open_markets(now, rules["hours_ahead"])
    picks, why = candidates(live, rules, sports, now)
    random.shuffle(picks)  # no hidden preference between qualifying games
    bet_on, practiced_on = ({game(r["ticker"]) for r in st[k]} for k in ("bets", "practice"))
    per = collections.Counter(series(b["ticker"]) for b in st["bets"] if b["result"] is None)
    placed = practiced = 0
    qualifying = len({game(p[0]["ticker"]) for p in picks})
    for m, side, price, end in picks:
        t = m["ticker"]
        g = game(t)
        if g in bet_on:
            why["same game"] += 1
            continue
        cost = round(price + fee(price), 2)
        row = {"ts": int(now), "ticker": t, "title": m.get("title", "")[:80], "side": side, "price": price,
               "cost": cost, "close_ts": end, "result": None, "pnl": None, "rule": goal_version}
        if allowed and placed < rules["max_bets_per_run"] and cost <= st["bank"] and per[series(t)] < rules["max_open_per_series"]:
            st["bank"] = round(st["bank"] - cost, 4)
            st["bets"].append(row)
            per[series(t)] += 1
            placed += 1
            bet_on.add(g)
        elif g not in practiced_on and practiced < rules["max_practice_per_run"]:
            row.pop("title")
            st["practice"].append(row)
            practiced += 1
            practiced_on.add(g)
    return dict(scanned=len(live), qualifying=qualifying, placed=placed, practice=practiced, skipped=dict(why))


def summary(rows, version, z=1.96):
    """Results for one rule version. Each row is a different game; cost includes the fee."""
    done = [r for r in rows if r["rule"] == version and r["result"] in ("yes", "no")]
    n = len(done)
    if not n:
        return dict(n=0, days=0, wins=0, need=0.0, pnl=0.0, roi=None, lo=None, hi=None)
    wins = sum(r["result"] == r["side"] for r in done)
    cost, pnl = sum(r["cost"] for r in done), sum(r["pnl"] for r in done)
    # luck range for a win rate (Wilson, 95% by default), so a lucky streak with zero losses is not called certain
    p = wins / n
    mid, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    avg = cost / n
    return dict(n=n, days=len({time.strftime("%Y-%m-%d", time.gmtime(r["close_ts"])) for r in done}), wins=wins,
                need=round(cost, 1), pnl=round(pnl, 2), roi=pnl / cost, lo=(mid - half) / avg - 1, hi=(mid + half) / avg - 1)


def report(st, goal):
    v, pct = goal["version"], lambda x: "-" if x is None else f"{x:+.1%}"
    open_b = [b for b in st["bets"] if b["result"] is None]
    L = [f"# Paper sports bot scorecard\nUpdated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(st['runs'][-1]['ts']))}"
         " · pretend money only · see [supervisor.md](supervisor.md) for what it means\n",
         f"Equity **${equity(st):.2f}** (started ${goal['rules']['start_bank']:.2f}, never topped up) · cash ${st['bank']:.2f} · {len(open_b)} open bets\n",
         "| | Settled | Won | Wins needed to break even | Profit | Return | Likely range |\n|---|---|---|---|---|---|---|"]
    for name, rows in (("Paper bets", st["bets"]), ("Practice (outside the $10)", st["practice"])):
        s = summary(rows, v)
        L.append(f"| {name} | {s['n']} | {s['wins']} | {s['need']} | ${s['pnl']:+.2f} | {pct(s['roi'])} | {pct(s['lo'])} to {pct(s['hi'])} |")
    L.append("\n## Open bets\n| Bet | Side | Cost |\n|---|---|---|")
    L += [f"| {b['title'].replace('|', '/')} | {b['side'].upper()} | ${b['cost']:.2f} |" for b in open_b]
    L.append("\n## Last 15 settled\n| Bet | Side | Cost | Result | Profit |\n|---|---|---|---|---|")
    done = sorted((b for b in st["bets"] if b["result"]), key=lambda b: -b.get("settled_ts", 0))[:15]
    L += [f"| {b['title'].replace('|', '/')} | {b['side'].upper()} | ${b['cost']:.2f} | {b['result'].upper()} | ${b['pnl']:+.2f} |" for b in done]
    with open(SCORE, "w") as f:
        f.write("\n".join(L) + "\n")


def migrate(st):
    """Version 1 (the first 8 bets) kept a big price log; drop it and keep the bets."""
    for k in ("watch", "easy", "stats"):
        st.pop(k, None)
    for b in st["bets"]:
        b.setdefault("rule", 1)
    st.setdefault("practice", [])
    st.setdefault("runs", [])
    return st


def main():
    goal = load(GOAL, None)
    if not goal:
        raise SystemExit("paper_goal.json is missing: the bot will not trade without its goal and rules")
    rules, now = goal["rules"], time.time()
    st = migrate(load(STATE, {"bank": rules["start_bank"], "bets": []}))
    if st["runs"] and now - st["runs"][-1]["ts"] < 20 * 60 and not os.getenv("FORCE"):
        print("ran less than 20 minutes ago, skipping")
        return
    settled = settle(st["bets"], now, st) + settle(st["practice"], now)
    floor = rules["start_bank"] * rules["stop_at_fraction"]
    if equity(st) <= floor and not st.get("stopped"):
        st["stopped"] = f"equity ${equity(st):.2f} reached the ${floor:.2f} stop"
    ctl = load(CONTROL, {})
    blocked = st.get("stopped") or (ctl.get("pause") and ctl.get("why"))
    with open("data/series.json") as f:
        cats = json.load(f)["map"]
    sports = {k for k, v in cats.items() if v == rules["category"]}
    run = trade(st, rules, goal["version"], sports, now, not blocked)
    run.update(ts=int(now), settled=settled, blocked=blocked or None, goal_version=goal["version"], cash=st["bank"])
    st["runs"] = (st["runs"] + [run])[-60:]
    with open(STATE, "w") as f:
        json.dump(st, f, separators=(",", ":"))
    report(st, goal)
    print(json.dumps(run))
    try:  # separate practice tests: everything above is already saved, and a crash here must never touch the main test
        import paper_tests
        print("practice tests:", json.dumps(paper_tests.run(SCAN, cats, st, time.time())))
    except Exception as e:
        print("practice tests crashed (main test is fine):", repr(e))


if __name__ == "__main__":
    main()
