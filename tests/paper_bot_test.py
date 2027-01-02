"""Offline tests for the paper sports bot and its supervisor: python3 tests/paper_bot_test.py"""
import os, random, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import paper_lab as lab, paper_supervisor as sup
goal = lab.load(ROOT + "/paper_goal.json", None)
R, V, now = goal["rules"], goal["version"], time.time()
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def mk(t, ya, na, end=3 * 3600, vol="9000"):
    return dict(ticker=t, title=t, close_time=iso(now + 14 * 86400), expected_expiration_time=iso(now + end),
                yes_ask_dollars=str(ya), no_ask_dollars=str(na), volume_fp=vol)


def state(**k):
    return lab.migrate({"bank": R["start_bank"], "bets": [], **k})


def hist(n, rate, days, price=.9, kind="bets"):
    st, c = state(), round(price + lab.fee(price), 2)
    for i in range(n):
        t, won = now - days * 86400 * (1 - i / n), random.random() < rate
        st[kind].append(dict(ts=t - 7200, ticker=f"KX{'NBA' if i % 3 else 'NFL'}GAME-G{i}-A", title="t", side="yes", price=price, cost=c,
                             close_ts=t, result="yes" if won else "no", pnl=round(won - c, 4), rule=V))
    st["bank"] = R["start_bank"] + sum(b["pnl"] for b in st["bets"])
    st["runs"] = [dict(ts=now - 600, goal_version=V, placed=1, qualifying=5, cash=5, skipped={}, blocked=None)]
    return st


chk = lambda st, ctl={}, **k: sup.check(goal, st, ctl, now, restart=k.pop("restart", lambda: True), feed=now, **k)

# trader rules
sports = {"KXNBAGAME", "KXNBATOTAL", "KXNFLGAME"}
live = [mk("KXNBAGAME-27JAN02MIANOP-MIA", .85, .16), mk("KXNBATOTAL-27JAN02MIANOP-209", .90, .11), mk("KXNFLGAME-27JAN02DALNYG-DAL", .88, .13, end=300),
        mk("KXNFLGAME-27JAN03AAABBB-AAA", .88, .20), mk("KXNFLGAME-27JAN03CCCDDD-CCC", .88, .13, vol="10"), mk("KXBTCD-27JAN02-T1", .9, .11),
        mk("KXNFLGAME-27JAN03EEEFFF-EEE", .55, .46)]
lab.open_markets = lambda n, h: live
st = state(); r = lab.trade(st, R, V, sports, now, True)
assert r["placed"] == 1 and r["practice"] == 0, r
assert r["skipped"] == {"same game": 1, "too late": 1, "wide price gap": 1, "too thin": 1}, r
st = state(); r = lab.trade(st, R, V, sports, now, False); assert r["placed"] == 0 and r["practice"] == 1, r
live = [mk(f"KXNBAGAME-27JAN02AA{chr(65 + i)}BBB-X", .9, .11) for i in range(20)]
st = state(); r = lab.trade(st, R, V, sports, now, True); assert r["placed"] == R["max_open_per_series"] and r["practice"] == 17, r
assert lab.fee(.9) == .01 and lab.fee(.5) == .02 and lab.game("KXATPSETWINNER-27JAN02SHESHE2-1-SHE2") == "27JAN02SHESHE2"
lab.get = lambda p, **q: {"markets": [dict(ticker=t, result="yes", status="finalized") for t in q["tickers"].split(",")]}
assert lab.settle(st["bets"], now + 4 * 3600, st) == 3 and abs(lab.equity(st) - (10 + 3 * .09)) < .001

# supervisor: each problem gives the right flag, status and fix
d, c = chk(state()); assert d["status"] == "NOT MOVING" and "restarted the trader" in d["fixes"]
d, c = chk(state(), restart=lambda: False); assert d["flags"][0]["level"] == "RED"
d, c = chk(hist(40, 1, 6)); assert d["status"] == "ON TRACK" and not c["pause"] and d["eta"] > 20, d
d, c = chk(hist(120, .6, 10)); assert c["pause"] and d["status"] == "PAUSED"
d, c = chk(hist(120, .6, 10, kind="practice")); assert c["pause"]
d, c = chk(hist(320, .9, 35)); assert d["status"].startswith("TEST FINISHED") and c["pause"], d["status"]
d, c = chk(hist(320, 1, 35)); assert d["status"].startswith("TEST PASSED") and c["pause"]
d, c = chk(hist(40, 1, 6), {"pause": True, "why": "x"}); assert not c["pause"] and any("lifted" in f for f in d["fixes"])
s = hist(40, 1, 6); s["bank"] += 5; d, c = chk(s); assert c["pause"] and "add up" in c["why"]
s = hist(40, 1, 6); s["bets"].append(dict(s["bets"][0])); s["bank"] += s["bets"][0]["pnl"]; d, c = chk(s); assert "rule broken" in c["why"]
d, c = chk(hist(40, 1, 6), trader_failed=True); assert d["flags"][0]["level"] == "RED"
s = hist(40, 1, 6); s["stopped"] = "equity hit stop"; d, c = chk(s); assert d["status"] == "PAUSED"
with tempfile.TemporaryDirectory() as tmp:
    os.chdir(tmp); sup.write(goal, chk(hist(40, .9, 6))[0], state(), now); assert "## The goal" in open("supervisor.md").read()
# practice tests: scored alone, one order per game, filled only by later trades, and they can never change the main test
import copy, json
import paper_tests as pt
cfg, cats = lab.load(ROOT + "/paper_tests.json", None), lab.load(ROOT + "/data/series.json", None)["map"]
assert len({t["id"] for t in cfg["tests"]}) == len(cfg["tests"]) and all(set(t["rules"]["categories"]) <= set(cats.values()) for t in cfg["tests"])
fights = [t["rules"]["only"] for t in cfg["tests"] if "only" in t["rules"]][0]
assert all(bool(pt.re.search(fights, s)) == y for s, y in (("KXUFCFIGHT", 1), ("KXBOXINGMOV", 1), ("KXPREMMATCH", 0), ("KXWTTTEAMMATCH", 0)))
base = dict(categories=["Sports"], sides=["no"], price_min=.8, price_max=.95, hours_min=4, hours_max=24, volume_min=500, gap_min_cents=1, gap_max_cents=6, wait_hours=6)
one = lambda i, **k: dict(id=i, name=i, since="x", rule="x", old_data="x", bets=300, days=30, early_fail_bets=100, rules=dict(base, **k))
demo = dict(z=2.24, max_new_per_run=5, maker_fee_series=["KXNFLGAME"], dropped=["x"], main_rule_on_old_games="x",
            tests=[one("join", better_by_cents=0), one("step", better_by_cents=1, gap_min_cents=2)])
cat = {"KXNBAGAME": "Sports", "KXNBASPREAD": "Sports", "KXNFLGAME": "Sports", "KXBTCD": "Crypto"}
far = 10 * 3600
scan = [mk("KXNBAGAME-27JAN02MIANOP-MIA", .10, .92, end=far), mk("KXNBASPREAD-27JAN02MIANOP-MIA4", .10, .92, end=far), mk("KXNFLGAME-27JAN02LALBOS-LAL", .10, .91, end=far),
        mk("KXNBAGAME-27JAN02CHINYK-CHI", .10, .92, end=3600), mk("KXBTCD-27JAN02-T1", .10, .92, end=far), mk("KXNBAGAME-27JAN02AAABBB-AAA", .40, .62, end=far)]
trades = {}   # ticker -> [(minutes after now, yes price)]


def fake(p, **q):
    t = q.get("tickers", q.get("market_tickers", "")).split(",")
    if p == "/markets":
        return {"markets": [dict(ticker=x, result="no", status="finalized") for x in t] if fake.over else []}
    return {"markets": [dict(market_ticker=x, candlesticks=[dict(end_period_ts=(int(now) // 60 + 1 + m) * 60, price=dict(low_dollars=str(y), high_dollars=str(y)))
                                                            for m, y in trades.get(x, [])]) for x in t]}


with tempfile.TemporaryDirectory() as tmp:
    os.chdir(tmp)
    json.dump(demo, open(pt.TESTS, "w"))
    main_st = hist(20, .9, 6); before = copy.deepcopy(main_st)
    lab.get, fake.over = fake, False
    r = pt.run(scan, cat, main_st, now); assert r["new"] == {"join": 2, "step": 1}, r   # two games each at most; the 1-cent gap is no use to "step"
    o = {(x["rule"], lab.game(x["ticker"])): x for x in lab.load(pt.STATE, None)["orders"]}
    a, b, c = o["join", "27JAN02MIANOP"], o["step", "27JAN02MIANOP"], o["join", "27JAN02LALBOS"]
    assert (a["price"], b["price"]) == (.90, .91) and a["until"] <= now + 6 * 3600 and b["until"] <= b["close_ts"] - 3 * 3600, (a, b)
    r = pt.run(scan, cat, main_st, now + 60); assert r["new"] == {}, r                  # never the same game twice
    # a trade before the order, and one exactly at our price, fill nothing at the back of the line but do fill "step" at the front
    trades = {t["ticker"]: [(-3, .30), (5, .10)] for t in scan}
    r = pt.run(scan, cat, main_st, now + 1800); assert (r["waiting"], r["open"]) == (2, 1), r
    trades = {t["ticker"]: [(40, .11)] if "MIANOP" in t["ticker"] else [] for t in scan}   # price trades through ours: filled; the other game never does
    r = pt.run(scan, cat, main_st, now + 7 * 3600); assert (r["waiting"], r["open"], r["finished"]) == (0, 2, 1), r
    fake.over = True
    r = pt.run([], cat, main_st, now + 9 * 3600); rows = pt.log_rows()
    assert main_st == before and sorted((x["rule"], x["result"], x["pnl"]) for x in rows) == [("join", "no", .1), ("join", "unfilled", 0), ("step", "no", .09)], rows
    assert "| join | 0 | 0 | 1 | 1 |" in open(pt.REPORT).read() and "1 of 2" in open(pt.REPORT).read()
    assert pt.maker_fee("KXNFLGAME-X", .9, demo) == .01 and pt.maker_fee("KXNBAGAME-X", .9, demo) == 0
    # second look: agrees when Kalshi still says the same, shouts when the result or the fee is off, also for the main test's bets
    good = dict(ts=now, ticker="KXNBAGAME-G-A", side="no", price=.9, cost=.91, close_ts=now, result="no", pnl=.09, settled_ts=int(now), rule=V)
    late = now + 23 * 3600
    a = pt.audit(dict(bets=[good, dict(good, result="yes", pnl=-.91), dict(good, cost=.95, pnl=.05)], practice=[]), rows, {}, late, demo)
    assert a["ok"] == 3 and len(a["bad"]) == 2, a
    d, c = chk(hist(40, 1, 6), extra=dict(ts=now, audit=a)); assert d["flags"][0]["level"] == "RED" and not c["pause"], d["flags"]
    # a losing practice test stops itself and nothing else
    bad = [dict(x, rule="join") for x in hist(120, .6, 10)["bets"]]
    assert pt.status(demo["tests"][0], bad, 2.24)[1].startswith("FAILED") and pt.status(demo["tests"][1], bad, 2.24)[0]
    sup.write(goal, chk(hist(40, .9, 6))[0], state(), now, lab.load(pt.STATE, None)); assert "## Practice tests" in open("supervisor.md").read()
    # a broken practice file must not stop the main test from saving
    os.mkdir("data"); json.dump({"map": cat}, open("data/series.json", "w")); json.dump(goal, open(lab.GOAL, "w")); open(pt.TESTS, "w").write("{broken")
    lab.open_markets = lambda n, h: scan
    lab.main(); saved = lab.load(lab.STATE, None); assert saved["runs"] and saved["practice"] + saved["bets"], saved
os.chdir(ROOT)
# false alarms: a rule that exactly breaks even should rarely be called a winner or a loser
pas = los = 0
for _ in range(400):
    f = lab.summary(hist(300, .91, 35)["bets"], V); pas += f["lo"] > 0
    los += any(lab.summary(h[:k], V, z=3.0)["hi"] < 0 for h in [hist(300, .91, 35)["bets"]] for k in range(100, 301, 20))
print(f"all tests passed | fair rule wrongly passed {pas / 400:.1%}, wrongly failed {los / 400:.1%}")
