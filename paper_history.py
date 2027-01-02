#!/usr/bin/env python3
"""Collects finished Kalshi markets and their hour-by-hour prices before the end, for testing paper rules on old data.
Public data only, no key, no AI tokens, stdlib only. Runs on GitHub (workflow paper-research); writes history.jsonl.xz + history_meta.json.

No look-ahead by construction: each quote is the last one at or before "k hours before the scheduled end", volume is what had
traded by then, and sports use the scheduled end (the real end can depend on who won).
Row: [ticker, category, end, open, close, can_close_early, yes_won, [bid], [ask], [volume so far]]; lists are 24..1 hours before the
end, prices in tenths of a cent, -1 = no price.
"""
import calendar, collections, concurrent.futures as cf, gzip, http.client, json, lzma, os, random, threading, time
import urllib.error, urllib.parse, urllib.request, zlib
import paper_lab as lab

DAYS, LIST_MIN, MINUTES, MINVOL = int(os.getenv("DAYS", "60")), 50, float(os.getenv("MINUTES", "125")), 500
CATS = ["Sports", "Climate and Weather", "Commodities"]   # crypto is left out: 2.5 million rows a month, and data/backtest already covers it
PER_SERIES, HOURS = 6, range(24, 0, -1)   # at most 6 markets per game and series, chosen by a fixed hash, never by result
lock, slot, gap, calls = threading.Lock(), [0.0], [0.3], collections.Counter()   # gap = seconds between calls, adapts to Kalshi's limit


def get(path, **q):
    req = urllib.request.Request(lab.API + path + ("?" + urllib.parse.urlencode(q) if q else ""),
                                 headers={"User-Agent": "kalshi-paper-lab", "Accept-Encoding": "gzip"})
    for wait in (2, 5, 10, 20, 40, None):
        with lock:
            slot[0] = t = max(time.time(), slot[0] + gap[0])
            calls["all"] += 1
        time.sleep(max(0, t - time.time()))
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                gap[0] = max(0.15, gap[0] * 0.997)
                return json.loads(gzip.decompress(b) if r.headers.get("Content-Encoding") == "gzip" else b)
        except urllib.error.HTTPError as e:
            calls[e.code] += 1
            if e.code == 429:
                gap[0] = min(1.0, gap[0] * 1.15)
            if wait is None or (e.code != 429 and e.code < 500):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            calls["net"] += 1
            if wait is None:
                raise
        time.sleep(wait)


def ts(x):
    return calendar.timegm(time.strptime(x[:19], "%Y-%m-%dT%H:%M:%S"))


def pick_markets(ms, cat, seen, odd):
    """Keep what the test needs from one page of finished markets."""
    out = []
    for m in ms:
        seen[f"{cat}|{m.get('status')}|{m.get('result')}"] += 1
        if m.get("result") not in ("yes", "no"):
            if len(odd) < 12:
                odd.append({k: m.get(k) for k in ("ticker", "status", "result", "settlement_value_dollars", "expiration_value", "volume_fp")})
            continue
        vol = lab.volume(m)
        if vol < MINVOL or not m.get("expected_expiration_time"):
            continue
        o, c, e = ts(m["open_time"]), ts(m["close_time"]), ts(m["expected_expiration_time"])
        end = e if cat == "Sports" else min(c, e)
        if cat == "Sports" and abs(c - e) > 86400:
            seen[f"{cat}|ended over a day off schedule"] += 1
        elif min(c, end) - o >= 7200:
            out.append([m["ticker"], cat, end, o, c, int(bool(m.get("can_close_early"))), int(m["result"] == "yes"), vol])
    return out


def add_prices(rows, by):
    """Quotes and volume so far at 24..1 hours before the end. Returns finished rows that had a usable price."""
    out = []
    for r in rows:
        end, close, vol = r[2], r[4], r[7]
        cs = sorted(by.get(r[0], []), key=lambda x: x["end_period_ts"])
        left, cum = vol, [0] * len(cs)
        for j in range(len(cs) - 1, -1, -1):
            cum[j] = max(left, 0)
            left -= float(cs[j].get("volume_fp") or cs[j].get("volume") or 0)
        j, B, A, V, use = -1, [], [], [], False
        for k in HOURS:
            T, b, a = end - k * 3600, None, None
            while j + 1 < len(cs) and cs[j + 1]["end_period_ts"] <= T:
                j += 1
            if j >= 0 and T <= close and T - cs[j]["end_period_ts"] < 3 * 3600:
                b, a = ((cs[j].get(s) or {}).get("close_dollars") for s in ("yes_bid", "yes_ask"))
            if b is None or a is None:
                B.append(-1), A.append(-1), V.append(0)
                continue
            b, a, v = round(float(b) * 1000), round(float(a) * 1000), int(float(f"{cum[j]:.2g}"))
            B.append(b), A.append(a), V.append(v)
            use |= 0 < a - b <= 60 and 550 <= max(a, 1000 - b) <= 990 and v >= 300
        if use:
            out.append(r[:7] + [B, A, V])
    return out


def main():
    t0, now = time.time(), int(time.time())
    start = now - DAYS * 86400
    try:
        print("history cutoff:", get("/historical/cutoff"))
    except Exception as e:
        print("no cutoff info:", e)
    with open("data/series.json") as f:   # the same list the paper bot uses
        known = json.load(f)["map"]
    info = {}
    for c in CATS:
        for s in get("/series", category=c).get("series") or []:
            if known.get(s["ticker"]) == c and "15M" not in s["ticker"]:
                info[s["ticker"]] = [c, s.get("fee_type"), s.get("fee_multiplier")]
    print("series:", collections.Counter(v[0] for v in info.values()))
    seen, odd, unlisted = collections.Counter(), [], []

    def listing(s):
        out, cur = [], None
        if time.time() - t0 > LIST_MIN * 60:
            unlisted.append(s)
            return out
        while True:
            q = dict(limit=1000, status="settled", series_ticker=s, min_close_ts=start, max_close_ts=now, mve_filter="exclude")
            d = get("/markets", **q, **({"cursor": cur} if cur else {}))
            out += pick_markets(d.get("markets") or [], info[s][0], seen, odd)
            cur = d.get("cursor")
            if not cur:
                return out

    first = listing("KXNBAGAME")
    print("probe KXNBAGAME:", len(first), first[:1])
    assert first, "no finished NBA games came back: check the listing call"
    seen.clear(), odd.clear()
    rows, failed = [], []
    with cf.ThreadPoolExecutor(4) as ex:
        jobs = {ex.submit(listing, s): s for s in random.Random(1).sample(sorted(info), len(info))}
        for f in cf.as_completed(jobs):
            try:
                rows += f.result()
            except Exception as e:
                failed.append(f"{jobs[f]}: {e}")
    print(f"listed {sum(seen.values())} finished markets, kept {len(rows)} | {time.time() - t0:.0f}s | calls {dict(calls)} | failed {failed[:5]} ({len(failed)})")
    print("status|result:", dict(seen.most_common(40)))
    print("odd results:", json.dumps(odd))
    print("series not reached in time:", len(unlisted), unlisted[:20])
    groups = collections.defaultdict(list)
    for r in rows:
        groups[lab.series(r[0]), lab.game(r[0])].append(r)
    full, rows = len(rows), [r for g in groups.values() for r in sorted(g, key=lambda r: zlib.crc32(r[0].encode()))[:PER_SERIES]]
    print(f"at most {PER_SERIES} per game and series: {full} -> {len(rows)} markets")
    rows.sort(key=lambda r: -r[2])
    batches, cur = [], []
    for r in rows:
        if cur and (len(cur) == 100 or cur[0][2] - r[2] > 6 * 3600):
            batches.append(cur)
            cur = []
        cur.append(r)
    batches += [cur] if cur else []

    def priced(b):
        if time.time() - t0 > MINUTES * 60:
            return None
        d = get("/markets/candlesticks", market_tickers=",".join(r[0] for r in b), period_interval=60,
                start_ts=min(r[2] for r in b) - 27 * 3600, end_ts=max(max(r[2], r[4]) for r in b) + 3600)
        return add_prices(b, {m["market_ticker"]: m.get("candlesticks") or [] for m in d.get("markets") or []})

    random.Random(1).shuffle(batches)   # if time runs out, what is missing is spread evenly
    probe = priced(batches[0]) + priced(batches[1])
    print("probe prices:", len(probe), json.dumps(probe[:2]))
    assert probe, "no usable prices came back: check the candle call"
    done, late, bad, days = 0, 0, [], collections.Counter()
    with lzma.open("history.jsonl.xz", "wt", preset=6) as out, cf.ThreadPoolExecutor(4) as ex:
        for i in range(0, len(batches), 60):   # small groups keep memory flat
            for f in [ex.submit(priced, b) for b in batches[i:i + 60]]:
                try:
                    got = f.result()
                except Exception as e:
                    bad.append(str(e)[:80])
                    continue
                late += got is None
                for r in got or []:
                    out.write(json.dumps(r, separators=(",", ":")) + "\n")
                    days[f"{time.strftime('%m-%d', time.gmtime(r[2]))} {r[1]}"] += 1
                    done += 1
    used = {lab.series(r[0]) for r in rows}
    with open("history_meta.json", "w") as f:
        json.dump(dict(made=now, days=DAYS, rows=done, batches=len(batches), skipped_for_time=late, errors=bad[:10], seen=seen, odd=odd,
                       per_day=days, unlisted=unlisted, series={k: v for k, v in info.items() if k in used}), f, indent=0)
    print(f"wrote {done} markets, {os.path.getsize('history.jsonl.xz') / 1e6:.1f} MB | batches {len(batches)}, out of time {late}, errors {len(bad)} {bad[:3]}"
          f" | {time.time() - t0:.0f}s | calls {dict(calls)}")


def fills():
    """Second pass: lowest and highest trade price in each hour of the same markets, to test resting (waiting) orders.
    Row: [ticker, [low], [high]]; item i covers the time from the quote at HOURS[i] to the next one (the last: until the close)."""
    t0, todo = time.time(), []
    with lzma.open("history.jsonl.xz", "rt") as f:
        for line in f:
            r = json.loads(line)
            if any(b > 0 and 10 <= a - b <= 60 and v >= 300 and 500 <= max(b, 1000 - a) <= 980 for b, a, v in zip(r[7], r[8], r[9])):
                todo.append(r)
    todo.sort(key=lambda r: -r[2])
    batches, cur = [], []
    for r in todo:
        if cur and (len(cur) == 100 or cur[0][2] - r[2] > 6 * 3600):
            batches.append(cur)
            cur = []
        cur.append(r)
    batches += [cur] if cur else []
    print("markets", len(todo), "batches", len(batches))

    def one(b):
        d = get("/markets/candlesticks", market_tickers=",".join(r[0] for r in b), period_interval=60,
                start_ts=min(r[2] for r in b) - 27 * 3600, end_ts=max(max(r[2], r[4]) for r in b) + 3600)
        by, out = {m["market_ticker"]: m.get("candlesticks") or [] for m in d.get("markets") or []}, []
        for r in b:
            cs = sorted(by.get(r[0], []), key=lambda x: x["end_period_ts"])
            at = [sum(c["end_period_ts"] <= r[2] - k * 3600 for c in cs) for k in HOURS] + [len(cs)]
            lo, hi = [], []
            for i in range(len(at) - 1):
                p = [c.get("price") or {} for c in cs[at[i]:at[i + 1]]]
                l, h = ([float(x[k]) for x in p if x.get(k) not in (None, "")] for k in ("low_dollars", "high_dollars"))
                lo.append(round(min(l) * 1000) if l else -1), hi.append(round(max(h) * 1000) if h else -1)
            out.append([r[0], lo, hi])
        return out

    probe = one(batches[0])
    print("probe:", json.dumps(probe[:2]))
    assert any(max(x[1]) > 0 for x in probe), "no trade prices came back: check the candle fields"
    n = bad = 0
    with lzma.open("fills.jsonl.xz", "wt", preset=6) as out, cf.ThreadPoolExecutor(4) as ex:
        for i in range(0, len(batches), 60):
            for f in [ex.submit(one, b) for b in batches[i:i + 60]]:
                try:
                    got = f.result()
                except Exception as e:
                    bad += 1
                    print("batch failed:", str(e)[:80])
                    continue
                n += len(got)
                out.writelines(json.dumps(x, separators=(",", ":")) + "\n" for x in got)
    print(f"wrote {n} markets, {os.path.getsize('fills.jsonl.xz') / 1e6:.1f} MB, failed batches {bad} | {time.time() - t0:.0f}s | calls {dict(calls)}")


if __name__ == "__main__":
    fills() if os.getenv("MODE") == "fills" else main()
