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
# false alarms: a rule that exactly breaks even should rarely be called a winner or a loser
pas = los = 0
for _ in range(400):
    f = lab.summary(hist(300, .91, 35)["bets"], V); pas += f["lo"] > 0
    los += any(lab.summary(h[:k], V, z=3.0)["hi"] < 0 for h in [hist(300, .91, 35)["bets"]] for k in range(100, 301, 20))
print(f"all tests passed | fair rule wrongly passed {pas / 400:.1%}, wrongly failed {los / 400:.1%}")
