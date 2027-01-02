#!/usr/bin/env python3
"""Tests paper betting rules on old prices. Needs numpy; no AI tokens.

  git fetch origin paper-data && for f in history.jsonl.xz history_meta.json fills.jsonl.xz; do git show FETCH_HEAD:$f > $f; done
  python3 paper_research.py            # main rule + the rules in paper_shortlist.json, older games and unseen games

How to test a new idea without fooling yourself: try ideas on OLDER games only, write the few best into paper_shortlist.json and
commit it, and only then look at the UNSEEN column, once. Move SPLIT forward when newer prices have been collected (paper-research workflow).
One result per game: the first hour (24 to 1 before the scheduled end) in which any market qualifies, averaged over those that do.
"""
import calendar, json, lzma, re
import numpy as np
import paper_lab as lab

SPLIT = calendar.timegm((2026, 12, 18, 0, 0, 0))
GROUPS = {"fight": r"^KX(BOXING|UFC|MMA)", "score": r"SCORE$"}


def load():
    with open("history_meta.json") as f:
        meta = json.load(f)["series"]
    fills = {}
    with lzma.open("fills.jsonl.xz", "rt") as f:
        for line in f:
            t, lo, hi = json.loads(line)
            fills[t] = lo, hi
    M, P, games, none = [], [], {}, ([-2] * 24, [-2] * 24)
    with lzma.open("history.jsonl.xz", "rt") as f:
        for line in f:
            t, cat, end, _, _, _, won, bid, ask, vol = json.loads(line)
            if cat == "Sports":
                s = lab.series(t)
                M.append((games.setdefault(lab.game(t), len(games)), end, won, meta.get(s, [0, ""])[1] == "quadratic_with_maker_fees", s))
                P.append((bid, ask, vol, *fills.get(t, none)))
    g, end, won, mf, s = zip(*M)
    return dict(g=np.array(g), end=np.array(end), won=np.array(won), mf=np.array(mf), s=np.array(s)), np.array(P, np.int32)


def score(D, P, r, late):
    """Return per dollar after fees for one rule on one half of the games. how: take = pay the ask; join = wait at the best bid
    (filled only if the price later trades through it); step = bid one cent more (filled if a seller later takes the old best bid)."""
    bid, ask, vol, lo, hi = (P[:, i] for i in range(5))
    gap, hours, out = ask - bid, np.arange(24, 0, -1), []
    ok = (D["end"] >= SPLIT) if late else (D["end"] < SPLIT)
    if r.get("group"):
        ok = ok & np.array([bool(re.search(GROUPS[r["group"]], s)) for s in D["s"]])
    for side in r["side"]:
        yes = side == "yes"
        own = (ask if yes else 1000 - bid) if r["how"] == "take" else (bid if yes else 1000 - ask)
        q = ok[:, None] & (bid >= 0) & (ask > 0) & (vol >= 500) & (own >= r["p"][0]) & (own <= r["p"][1]) & (gap >= r["gap"][0]) & (gap <= r["gap"][1])
        q &= (hours >= r["k"][0]) & (hours <= r["k"][1])
        if r["how"] != "take":
            q &= (lo[:, :1] != -2) & (bid > 0)
        m, j = np.nonzero(q)
        price, filled = own[m, j] / 1000, np.ones(len(m))
        if r["how"] == "take":
            cost = price + np.ceil(np.round(7 * price * (1 - price), 6)) / 100
        else:
            best = np.full(len(m), 9999)   # best price sellers reached while we waited; orders end about when the game starts
            for d in range(r["wait"]):
                z = np.flatnonzero(j + d < 21)
                raw = (lo if yes else hi)[m[z], j[z] + d]
                best[z] = np.minimum(best[z], np.where(raw < 0, 9999, raw if yes else 1000 - raw))
            filled = (best <= own[m, j] if r["how"] == "step" else best < own[m, j]).astype(float)
            price = price + (0.01 if r["how"] == "step" else 0)
            cost = price + np.where(D["mf"][m], np.ceil(np.round(1.75 * price * (1 - price), 6)) / 100, 0)
        out.append(np.stack([D["g"][m], -hours[j], filled * (D["won"][m] == yes), filled * cost, filled, D["end"][m] // 86400], 1))
    T = np.concatenate(out)
    T = T[np.lexsort((T[:, 1], T[:, 0]))]
    first = np.flatnonzero(np.r_[True, T[1:, 0] != T[:-1, 0]])
    T = T[T[:, 1] == np.repeat(T[first, 1], np.diff(np.r_[first, len(T)]))]   # keep each game's first qualifying hour
    first = np.flatnonzero(np.r_[True, T[1:, 0] != T[:-1, 0]])
    n = np.diff(np.r_[first, len(T)])
    win, cost, fill = (np.add.reduceat(T[:, c], first) / n for c in (2, 3, 4))
    roi = (win.sum() - cost.sum()) / cost.sum()
    e = win - cost - roi * cost
    days = np.bincount(np.unique(T[first, 5], return_inverse=True)[1], e)   # results on one day can move together
    se = max((e ** 2).sum(), (days ** 2).sum() * len(days) / max(len(days) - 1, 1)) ** .5 / cost.sum()
    return dict(bets=int((fill > 0).sum()), filled=fill.mean(), roi=roi, range=1.96 * se, t=roi / se)


def main():
    D, P = load()
    with open("paper_shortlist.json") as f:
        rules = [dict(id="MAIN TEST (pay the ask)", how="take", side=["yes", "no"], p=[800, 950], k=[1, 24], gap=[1, 30])] + json.load(f)
    for r in rules:
        for late in (False, True):
            x = score(D, P, r, late)
            print(f"{r['id']:<26}{'UNSEEN' if late else 'older':<8}{x['bets']:>6} bets, {x['filled']:>4.0%} filled, return {x['roi']:+.2%} ± {x['range']:.2%} (t {x['t']:+.1f})")


if __name__ == "__main__":
    main()
