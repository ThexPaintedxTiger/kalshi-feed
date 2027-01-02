#!/usr/bin/env python3
"""Supervisor for the paper bots. No AI tokens, stdlib only, never touches real money.

Each run it checks that every bot follows the same goal (paper_goal.json), measures progress,
explains why progress is slow or stopped, raises flags, and applies SAFE fixes only:
restart a late trader, pause betting, lift its own pause once the cause is gone.
It never loosens a rule, tops up money or changes the goal: those need the owner.
Writes supervisor.md (plain English), supervisor.json (pause switch) and supervisor_log.jsonl.
"""
import collections, glob, json, os, time, urllib.request
import paper_lab as lab
import paper_tests as tests

LOG, REPORT = "supervisor_log.jsonl", "supervisor.md"
H = 3600


def ago(ts, now):
    if not ts:
        return "never"
    h = (now - ts) / H
    return f"{h * 60:.0f} min ago" if h < 2 else f"{h:.0f} h ago" if h < 48 else f"{h / 24:.0f} days ago"


def feed_ts():
    best = 0
    for p in sorted(glob.glob("data/predictions/*.jsonl"))[-2:]:
        with open(p) as f:
            lines = [x for x in f if x.strip()]
        if lines:
            t = json.loads(lines[-1]).get("loggedAt") or json.loads(lines[-1])["ts"]
            best = max(best, lab.calendar.timegm(time.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")))
    return best


def restart_trader():
    """Ask GitHub to run the trader now. Only works inside the supervisor workflow (it has the token)."""
    tok, repo = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_REPOSITORY")
    if not tok or not repo:
        return False
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/paper_lab.yml/dispatches",
                                 data=b'{"ref":"main"}', method="POST",
                                 headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 204
    except Exception as e:
        print("restart failed:", e)
        return False


def check(goal, st, ctl, now, trader_failed=False, restart=restart_trader, feed=None, extra=None):
    """Pure decision step. Returns (report data, new control file)."""
    rules, tgt, v = goal["rules"], goal["targets"], goal["version"]
    flags, fixes, pause = [], [], []
    flag = lambda level, what, why, fix: flags.append(dict(level=level, what=what, why=why, fix=fix))
    runs = st.get("runs", [])
    last = runs[-1] if runs else None
    bets, practice = lab.summary(st["bets"], v), lab.summary(st["practice"], v)
    open_b = [b for b in st["bets"] if b["result"] is None]
    eq = lab.equity(st)

    # 1. Is everybody working, and on the same goal?
    late = not last or now - last["ts"] > 3 * H
    if trader_failed:
        flag("RED", "The trader crashed on its last run", "usually Kalshi being down or changing its data", "it retries next run; if this stays red twice, ask Claude to look")
    elif late:
        ok = restart()
        flag("YELLOW" if ok else "RED", f"The trader last ran {ago(last and last['ts'], now)}", "GitHub often starts timed jobs hours late",
             "restarted it automatically" if ok else "will restart it on the next supervisor run")
        if ok:
            fixes.append("restarted the trader")
    if last and last.get("goal_version") != v:
        flag("YELLOW", "The trader is still on an old version of the goal", f"it last saw v{last.get('goal_version')}, the goal is v{v}", "it picks up the new goal on its next run")
    fts = feed_ts() if feed is None else feed
    if now - fts > 12 * H:
        flag("YELLOW", f"The Kalshi data feed last updated {ago(fts, now)}", "the cloud timer is late and the computer's daemon looks off",
             "the paper bot gets its own prices, so it keeps working; run start.cmd on the computer for fresh feed data")

    if extra and last and last["ts"] - extra.get("ts", 0) > H:   # information only: practice tests never pause the main test
        flag("YELLOW", "The practice tests did not update on the last run", "they crashed or were skipped", "the main test is not affected; they retry next run")
    if extra and extra.get("audit", {}).get("bad"):
        flag("RED", "A settled bet did not match on its second look", ", ".join(b["ticker"] for b in extra["audit"]["bad"][:5]), "ask Claude to look before trusting the results")

    # 2. Is it obeying the rules?
    mine = [b for b in st["bets"] if b["rule"] == v]
    dup = [g for rows in (st["bets"], st["practice"]) for g, n in
           collections.Counter(lab.game(b["ticker"]) for b in rows if b["rule"] == v).items() if n > 1]
    bad = [b for b in mine if not rules["price_min"] <= b["price"] <= rules["price_max"] or b["close_ts"] - b["ts"] < rules["min_minutes_left"] * 60]
    if dup or bad:
        pause.append("rule broken")
        flag("RED", "A rule was broken", f"{len(dup)} repeated games, {len(bad)} bets outside price or time limits", "paused new bets; ask Claude to look")
    if abs(rules["start_bank"] + sum(b["pnl"] or 0 for b in st["bets"]) - eq) > 0.02:
        pause.append("money does not add up")
        flag("RED", "The pretend money doesn't add up", "starting cash plus profit should equal equity", "paused new bets; ask Claude to look")
    overdue = [b for b in open_b if now > b["close_ts"] + 24 * H]
    if overdue:
        flag("YELLOW", f"{len(overdue)} bets are over a day late settling", "a postponed game or a slow official result",
             "the trader rechecks them every run" + ("; over a week late, ask Claude to look" if any(now > b["close_ts"] + 168 * H for b in overdue) else ""))

    # 3. Is the idea working?
    if st.get("stopped"):
        flag("RED", "The bot stopped betting for good", st["stopped"], "no top-ups: review the results before starting a new test")
    for name, rows in (("paper bets", st["bets"]), ("practice bets", st["practice"])):
        s = lab.summary(rows, v, z=3.0)  # strict, because this is checked many times a day
        if s["n"] >= tgt["early_fail_bets"] and s["hi"] < 0:
            pause.append(f"{name} are losing beyond bad luck")
            flag("RED", f"The {name} are losing beyond bad luck", f"{s['wins']} wins, but {s['need']} were needed to break even", "paused new bets; this rule should be retired")
    finished = bets["n"] >= tgt["bets"] and bets["days"] >= tgt["days"]
    if finished:
        pause.append("test finished")
    if bets["n"] >= 30 and not finished:
        by = collections.Counter(lab.series(b["ticker"]) for b in mine if b["result"] in ("yes", "no"))
        s, n = by.most_common(1)[0]
        if n > 0.5 * bets["n"]:
            flag("YELLOW", f"Over half the results come from {s}", "one league could be driving everything", "read the result as being about that league only")

    # 4. Is it making progress, and if not, why not?
    first = min((b["ts"] for b in mine), default=None)
    age = (now - first) / 86400 if first else 0
    pace = bets["n"] / age if age >= 2 else None
    need = max(tgt["bets"] - bets["n"], 0)
    eta = max(need / pace, tgt["days"] - age) if pace else None
    recent = [r for r in runs if r["ts"] > now - 24 * H and r.get("goal_version") == v]
    why = []
    if last and last.get("blocked"):
        why.append(f"betting is blocked: {last['blocked']}")
    elif recent and sum(r["placed"] for r in recent) == 0:
        if min(r["cash"] for r in recent) < rules["price_max"]:
            why.append("nearly all the pretend cash is tied up in open bets, so it is waiting for games to finish")
        elif sum(r["qualifying"] for r in recent) == 0:
            sk = collections.Counter()
            for r in recent:
                sk.update(r["skipped"])
            why.append("no game passed the rules in the last day" + (f" (mostly {sk.most_common(1)[0][0]})" if sk else ""))
            flag("YELLOW", "No game passed the rules for a day", why[-1], "none automatically: the supervisor never loosens rules just to bet more")
    if late and not trader_failed:
        why.append("the trader has not been running often enough")
    if eta and eta > 90:
        flag("YELLOW", f"At this pace the test needs about {eta:.0f} more days", "too few bets are settling", "practice results are still building evidence; ask Claude before changing rules")

    if finished:
        passed = bets["lo"] > 0
        status = "TEST PASSED - needs the owner's review" if passed else "TEST FINISHED - no proven profit"
        say = ("Profit held up after allowing for luck. Next step: check it with the repo's referee. Still no real money without your yes."
               if passed else "300 bets are in and the profit is not clearly above zero. Retire this rule or test a different one.")
    elif pause or st.get("stopped"):
        status, say = "PAUSED", "New bets are off. " + "; ".join(pause or [st["stopped"]]) + "."
    elif not last or trader_failed or not (bets["n"] or open_b):
        status, say = "NOT MOVING", "No results yet and nothing is in progress."
    elif why:
        status, say = "SLOW", "It is working, but " + "; ".join(why) + "."
    elif bets["n"] < 30:
        status, say = "STARTING", "It is running. Results this small are mostly luck, good or bad."
    else:
        status, say = "ON TRACK", "Bets are settling normally. It is too early to call the idea good or bad."

    new = {"pause": bool(pause), "why": "; ".join(pause) or None, "status": status, "checked": int(now), "goal_version": v}
    if ctl.get("pause") and not pause:
        fixes.append("lifted the pause because the cause is gone")
    if pause and not ctl.get("pause"):
        fixes.append("paused new bets: " + new["why"])
    return dict(status=status, say=say, flags=flags, fixes=fixes, bets=bets, practice=practice, eq=eq, open=len(open_b),
                eta=eta, last=last, feed=fts, need=need, age=age), new


def write(goal, d, st, now, extra=None):
    t, pct = goal["targets"], lambda x: "-" if x is None else f"{x:+.1%}"
    b, p = d["bets"], d["practice"]
    bar = lambda x, n: "█" * round(10 * min(x / n, 1)) + "░" * (10 - round(10 * min(x / n, 1)))
    v, cfg = goal["version"], lab.load(tests.TESTS, None)
    saw = d["last"] and d["last"].get("goal_version") == v
    L = [f"# Supervisor report\nChecked {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(now))} · pretend money only\n",
         f"## {d['status']}\n{d['say']}\n",
         f"## The goal (v{v})\n**{goal['goal']}**\n\n- **Done when:** {goal['success']}\n- **Not the goal:** {goal['not_the_goal']}\n",
         "## Progress\n| | Now | Target | |\n|---|---|---|---|",
         f"| Settled bets | {b['n']} | {t['bets']} | {bar(b['n'], t['bets'])} |",
         f"| Days with results | {b['days']} | {t['days']} | {bar(b['days'], t['days'])} |",
         f"| Wins | {b['wins']} | {b['need']} to break even so far | |",
         f"| Return after fees | {pct(b['roi'])} | likely range above 0% | {pct(b['lo'])} to {pct(b['hi'])} |",
         f"| Pretend money | ${d['eq']:.2f} | stops at ${goal['rules']['start_bank'] * goal['rules']['stop_at_fraction']:.2f} | {d['open']} bets open |",
         "\n" + (f"At this pace: about **{d['eta']:.0f} more days**.\n" if d["eta"] is not None else "Too early to estimate a finish date.\n"),
         *([f"What old games say: {cfg['main_rule_on_old_games']}\n"] if cfg else []),
         "## The team\n| Bot | Job | On the same goal? | Last seen |\n|---|---|---|---|",
         f"| Trader | places paper bets from the $10 | {'yes' if saw else 'not yet'} | {ago(d['last'] and d['last']['ts'], now)} |",
         f"| Practice tester | same rule, outside the $10: {p['n']} settled, {pct(p['roi'])} | {'yes' if saw else 'not yet'} | {ago(d['last'] and d['last']['ts'], now)} |",
         "| Supervisor | checks, flags, pauses, restarts | yes | now |",
         f"| Kalshi data feed | separate research, supplies the sports list | separate goal | {ago(d['feed'], now)} |",
         "| Old Paper Desk (crypto) | retired: it lost $24.43 in pretend money | no | off |",
         "\n## Flags"]
    L += [f"- **{f['level']}: {f['what']}.** Why: {f['why']}. Fix: {f['fix']}." for f in d["flags"]] or ["- None."]
    if cfg and extra:
        L += ["\n## Practice tests (separate, never touch the $10)"] + tests.table(cfg, extra, tests.log_rows()) + ["\nDetails: [paper_tests.md](paper_tests.md)"]
    if extra and "audit" in extra:
        L += ["\n## Were bets settled correctly?", tests.audit_line(extra["audit"])]
    L += ["\n## Fixed this check"] + ([f"- {x}" for x in d["fixes"]] or ["- Nothing needed fixing."])
    if d["last"] and d["last"]["skipped"]:
        L += ["\n## Why the last run skipped bets", ", ".join(f"{k}: {n}" for k, n in sorted(d["last"]["skipped"].items(), key=lambda x: -x[1])) + "."]
    with open(REPORT, "w") as f:
        f.write("\n".join(L) + "\n")


def main():
    now, goal = time.time(), lab.load(lab.GOAL, None)
    if not goal:
        raise SystemExit("paper_goal.json is missing")
    st, ctl = lab.migrate(lab.load(lab.STATE, {"bank": goal["rules"]["start_bank"], "bets": []})), lab.load(lab.CONTROL, {})
    extra = lab.load(tests.STATE, None)
    d, new = check(goal, st, ctl, now, trader_failed=os.getenv("TRADER_FAILED") == "1", extra=extra)
    write(goal, d, st, now, extra)
    with open(lab.CONTROL, "w") as f:
        json.dump(new, f, indent=1)
    names = [f["what"] for f in d["flags"]]
    if d["fixes"] or new["status"] != ctl.get("status"):  # append-only history of changes
        with open(LOG, "a") as f:
            f.write(json.dumps(dict(ts=int(now), status=d["status"], fixes=d["fixes"], flags=names)) + "\n")
    print(d["status"], "|", d["say"], "| flags:", names, "| fixes:", d["fixes"])


if __name__ == "__main__":
    main()
