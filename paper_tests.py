#!/usr/bin/env python3
"""Practice tests: new betting rules, each scored alone, outside the $10 and outside the main 300-bet test.

Rules: paper_tests.json. Paper only, no AI tokens, stdlib only. paper_lab.py calls run() after the main test is saved and ignores
any crash here, so nothing in this file can change, pause or spend from the main test.
These rules do not pay the asking price: they leave a pretend order at our own price and wait. An order counts as filled only if
later real trades prove it (check_fills), which works the same however late GitHub starts the job.
Finished orders go to paper_tests_log.jsonl (append-only). audit() looks up every settled bet again, the main test's too.
"""
import collections, json, math, os, random, re, time, zlib
import paper_lab as lab

TESTS, STATE, LOG, REPORT = "paper_tests.json", "paper_tests_state.json", "paper_tests_log.jsonl", "paper_tests.md"
H, AUDIT_AFTER, START_BEFORE_END = 3600, 12 * 3600, 3 * 3600   # a game starts about 3 hours before its scheduled end


def log_rows():
    if not os.path.exists(LOG):
        return []
    with open(LOG) as f:
        return [json.loads(x) for x in f if x.strip()]


def maker_fee(ticker, p, cfg):
    """Waiting orders are free, except in the few big-league series where Kalshi charges them a small fee (1 cent on one contract)."""
    return math.ceil(round(1.75 * p * (1 - p), 6)) / 100 if lab.series(ticker) in cfg["maker_fee_series"] else 0.0


def wanted(live, r, cats, now):
    """(market, side, best bid now, end) for every order one test could place. Same checks and same fixed sample as the old-data test."""
    only, groups = re.compile(r.get("only", "")), collections.defaultdict(list)
    for m in live:
        s = lab.series(m["ticker"])
        if cats.get(s) in r["categories"] and only.search(s) and lab.volume(m) >= r["volume_min"]:
            end = lab.ends(m)
            if r["hours_min"] * H <= end - now <= r["hours_max"] * H:
                groups[s, lab.game(m["ticker"])].append((zlib.crc32(m["ticker"].encode()), m["ticker"], m, end))
    for g in groups.values():
        for _, _, m, end in sorted(g, key=lambda x: x[:2])[:6]:
            ya, na = lab.num(m, "yes_ask"), lab.num(m, "no_ask")
            if not ya or not na or not r["gap_min_cents"] <= round((ya + na - 1) * 100, 6) <= r["gap_max_cents"]:
                continue
            for side, best in (("yes", round(1 - na, 4)), ("no", round(1 - ya, 4))):
                if side in r["sides"] and r["price_min"] <= best <= r["price_max"]:
                    yield m, side, best, end


def check_fills(orders, now):
    """Mark orders that real trades would have filled. At the best bid we are last in line, so the price must trade THROUGH ours;
    one cent better we are first, so a seller taking the old best bid is enough. Only minutes after the order was placed count."""
    upto = int(now - 120) // 60 * 60
    todo = sorted((o for o in orders if o["seen"] < min(o["until"], upto)), key=lambda o: o["seen"])
    while todo:
        n = max(1, min(100, int(9000 / ((upto - todo[0]["seen"]) / 60 + 2))))   # Kalshi returns at most 10,000 minutes per call
        batch, todo = todo[:n], todo[n:]
        d = lab.get("/markets/candlesticks", market_tickers=",".join(sorted({o["ticker"] for o in batch})),
                    start_ts=batch[0]["seen"], end_ts=upto, period_interval=1)
        by = {m["market_ticker"]: m.get("candlesticks") or [] for m in d.get("markets") or []}
        for o in batch:
            for c in sorted(by.get(o["ticker"], []), key=lambda c: c["end_period_ts"]):
                v = (c.get("price") or {}).get("low_dollars" if o["side"] == "yes" else "high_dollars")
                if v in (None, "") or c["end_period_ts"] - 60 < o["seen"] or c["end_period_ts"] > o["until"]:
                    continue
                if (float(v) if o["side"] == "yes" else 1 - float(v)) <= o["need"] + 1e-9:
                    o["filled"] = c["end_period_ts"]
                    break
            o["seen"] = min(o["until"], upto)


def status(t, rows, z):
    """(running?, plain-English status, score) for one test."""
    s, strict = lab.summary(rows, t["id"], z), lab.summary(rows, t["id"], z=3.0)   # strict, because it is checked many times a day
    if not t.get("on", True):
        return False, "switched off", s
    if s["n"] >= t["early_fail_bets"] and strict["hi"] < 0:
        return False, "FAILED: losing beyond bad luck", s
    if s["n"] >= t["bets"] and s["days"] >= t["days"]:
        return False, "PASSED on new games" if s["lo"] > 0 else "FINISHED: no proven profit", s
    return True, f"collecting ({s['n']} of {t['bets']})" if s["n"] >= 30 else "just started (mostly luck)", s


def audit(main, done, st, now, cfg):
    """Second look at settled bets 12+ hours later: same official result, right fee, right profit?"""
    a = st.setdefault("audit", {"upto": 0, "ok": 0, "bad": []})
    rows = [r for r in main["bets"] + main["practice"] + done
            if r["result"] in ("yes", "no", "void") and a["upto"] < r.get("settled_ts", 0) <= now - AUDIT_AFTER]
    again = [dict(r, result=None, pnl=None) for r in rows]
    if rows:
        lab.settle(again, now)   # asks Kalshi again and recomputes from scratch
        a["upto"] = max(r["settled_ts"] for r in rows)
    for r, x in zip(rows, again):
        cost = r["price"] + maker_fee(r["ticker"], r["price"], cfg) if "filled" in r else round(r["price"] + lab.fee(r["price"]), 2)
        if x["result"] == r["result"] and abs(x["pnl"] - r["pnl"]) < 0.001 and abs(cost - r["cost"]) < 0.001:
            a["ok"] += 1
        else:
            a["bad"].append(dict(ticker=r["ticker"], had=[r["result"], r["pnl"], r["cost"]], now=[x["result"], x["pnl"], round(cost, 4)]))
    return a


def run(live, cats, main, now):
    cfg = lab.load(TESTS, None)
    if not cfg:
        return None
    st, done, new = lab.load(STATE, {"orders": [], "open": []}), log_rows(), collections.Counter()
    lab.settle(st["open"], now)
    check_fills(st["orders"], now)
    fresh = [r for r in st["open"] if r["result"]]
    fresh += [dict(ts=o["ts"], ticker=o["ticker"], side=o["side"], price=o["price"], cost=0, close_ts=o["close_ts"], result="unfilled", pnl=0, rule=o["rule"])
              for o in st["orders"] if "filled" not in o and o["seen"] >= o["until"]]
    st["open"] = [r for r in st["open"] if not r["result"]]
    st["open"] += [dict(ts=o["ts"], filled=o["filled"], ticker=o["ticker"], side=o["side"], price=o["price"], close_ts=o["close_ts"], result=None, pnl=None,
                        cost=round(o["price"] + maker_fee(o["ticker"], o["price"], cfg), 4), rule=o["rule"]) for o in st["orders"] if "filled" in o]
    st["orders"] = [o for o in st["orders"] if "filled" not in o and o["seen"] < o["until"]]
    done += fresh
    for t in cfg["tests"]:
        r = t["rules"]
        if not status(t, done, cfg["z"])[0]:
            continue
        seen = {lab.game(x["ticker"]) for x in st["orders"] + st["open"] + done if x["rule"] == t["id"]}   # one order per game, no second try
        found = list(wanted(live, r, cats, now))
        random.shuffle(found)   # no hidden preference between qualifying games
        for m, side, best, end in found:
            g = lab.game(m["ticker"])
            if g in seen or new[t["id"]] >= cfg["max_new_per_run"]:
                continue
            seen.add(g)
            new[t["id"]] += 1
            st["orders"].append(dict(ts=int(now), ticker=m["ticker"], side=side, price=round(best + r["better_by_cents"] / 100, 4),
                                     need=best if r["better_by_cents"] else round(best - 0.0005, 4), seen=math.ceil(now / 60) * 60,
                                     until=int(min(now + r["wait_hours"] * H, end - START_BEFORE_END)) // 60 * 60, close_ts=end, rule=t["id"]))
    audit(main, done, st, now, cfg)
    st["ts"] = int(now)
    if fresh:   # everything that needs the internet is done: a crash above changes nothing and the next run repeats it
        with open(LOG, "a") as f:
            f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in fresh)
    with open(STATE, "w") as f:
        json.dump(st, f, separators=(",", ":"))
    report(cfg, st, done)
    return dict(new=dict(new), waiting=len(st["orders"]), open=len(st["open"]), finished=len(fresh), audit_ok=st["audit"]["ok"], audit_bad=len(st["audit"]["bad"]))


def table(cfg, st, done):
    pct = lambda x: "-" if x is None else f"{x:+.1%}"
    L = ["| Practice test | Orders waiting | Bets open | Settled | Won | Needed to break even | Return after fees | Likely range | Status |", "|---|---|---|---|---|---|---|---|---|"]
    for t in cfg["tests"]:
        _, say, s = status(t, done, cfg["z"])
        n = [sum(x["rule"] == t["id"] for x in st[k]) for k in ("orders", "open")]
        L.append(f"| {t['name']} | {n[0]} | {n[1]} | {s['n']} | {s['wins']} | {s['need']} | {pct(s['roi'])} | {pct(s['lo'])} to {pct(s['hi'])} | {say} |")
    return L


def audit_line(a):
    if a["bad"]:
        return f"**{len(a['bad'])} settled bets did not match on the second look** ({a['ok']} did): " + ", ".join(b["ticker"] for b in a["bad"][:5])
    return f"{a['ok']} settled bets were looked up again 12+ hours later, all correct." if a["ok"] else "No settled bet is 12 hours old yet, so none has had its second look."


def report(cfg, st, done):
    L = [f"# Practice tests\nUpdated {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(st['ts']))} · pretend money only · separate from the $10 and the main 300-bet test\n"]
    L += table(cfg, st, done)
    L.append("\n## What each test is and why it was picked")
    for t in cfg["tests"]:
        got, no = sum(x["rule"] == t["id"] and "filled" in x for x in st["open"] + done), sum(x["rule"] == t["id"] and x["result"] == "unfilled" for x in done)
        L.append(f"- **{t['name']}** (`{t['id']}`, since {t['since']}). {t['rule']} *Old data:* {t['old_data']} *Ends* after {t['bets']} settled bets over"
                 f" {t['days']} days, or earlier if it loses beyond bad luck. *Orders filled so far:* {got} of {got + no}.")
    L += ["\n## Tested on old data and dropped"] + [f"- {x}" for x in cfg["dropped"]]
    L += ["\n## Were bets settled correctly?", audit_line(st["audit"])]
    with open(REPORT, "w") as f:
        f.write("\n".join(L) + "\n")
