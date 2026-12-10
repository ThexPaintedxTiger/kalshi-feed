# Backtest the 4 paper-lab algorithms on kalshi-feed history (first price seen per market, 1 contract, Kalshi fee).
import json,glob,math,csv,collections,os
D=os.environ.get("KF_DATA","data")
first={}
for f in sorted(glob.glob(D+"/predictions/*.jsonl")):
    for l in open(f):
        try:r=json.loads(l)
        except:continue
        t=r.get("ticker")
        if t and r.get("mid") is not None and (t not in first or r["ts"]<first[t]["ts"]): first[t]=r
out={}
for l in open(D+"/outcomes.jsonl"):
    try:o=json.loads(l)
    except:continue
    if o.get("result") in("yes","no"): out[o["ticker"]]=o
fee=lambda p:math.ceil(0.07*p*(1-p)*100)/100
def sig(r):
    ya,yb=r.get("ask"),r.get("bid"); s=[]
    if ya is None or yb is None:return s
    na=round(1-yb,2)
    for side,a in(("yes",ya),("no",na)):
        if .80<=a<=.95:s.append(("favorite",side,a))
        if .03<=a<=.15:s.append(("longshot",side,a))
    c=r.get("chg30")
    if c and abs(c)>=.05:
        up=c>0
        for st,side in(("momentum","yes" if up else "no"),("reversion","no" if up else "yes")):
            a=ya if side=="yes" else na
            if .2<=a<=.8:s.append((st,side,a))
    return s
cat=collections.defaultdict(lambda:collections.defaultdict(float));ser=collections.defaultdict(lambda:collections.defaultdict(float))
algo=collections.defaultdict(lambda:collections.defaultdict(float));daily=collections.defaultdict(lambda:collections.defaultdict(float))
for t,r in first.items():
    o=out.get(t)
    if not o:continue
    y=1.0 if o["result"]=="yes" else 0.0
    for g in(cat[(r.get("cat") or "Uncategorized")],ser[(r.get("series","?"),(r.get("cat") or "Uncategorized"))]):
        g["n"]+=1;g["b"]+=(r["mid"]-y)**2;g["fw"]+=(r["mid"]>=.5)==(y==1)
    for st,side,a in sig(r):
        won=(o["result"]==side);cost=a+fee(a);pnl=(1 if won else 0)-cost
        for g in(algo[st],cat[(r.get("cat") or "Uncategorized")],ser[(r.get("series","?"),(r.get("cat") or "Uncategorized"))]):
            k=st if g is not algo[st] else ""
            g[k+"bets"]+=1;g[k+"wins"]+=won;g[k+"cost"]+=cost;g[k+"pnl"]+=pnl
        daily[(o.get("settledAt") or o.get("closedAt") or r["resolvesAt"])[:10]][st]+=pnl
R=lambda x,y:round(100*x/y,1) if y else ""
A=["favorite","longshot","momentum","reversion"]
with open("algos.csv","w",newline="") as f:
    w=csv.writer(f);w.writerow(["algorithm","bets","win_pct","pnl_usd","roi_pct"])
    for a in A:g=algo[a];w.writerow([a,int(g["bets"]),R(g["wins"],g["bets"]),round(g["pnl"],2),R(g["pnl"],g["cost"])])
with open("categories.csv","w",newline="") as f:
    w=csv.writer(f);w.writerow(["category","markets","market_brier","favorite_right_pct"]+[a+"_"+x for a in A for x in("bets","roi_pct")])
    for k,g in sorted(cat.items(),key=lambda kv:kv[1]["b"]/kv[1]["n"]):
        w.writerow([k,int(g["n"]),round(g["b"]/g["n"],4),R(g["fw"],g["n"])]+[v for a in A for v in(int(g[a+"bets"]),R(g[a+"pnl"],g[a+"cost"]))])
with open("series.csv","w",newline="") as f:
    w=csv.writer(f);w.writerow(["series","category","markets","market_brier","favorite_bets","favorite_roi_pct","longshot_bets","longshot_roi_pct"])
    for (s,c),g in sorted(ser.items(),key=lambda kv:kv[1]["b"]/kv[1]["n"]):
        if g["n"]>=20:w.writerow([s,c,int(g["n"]),round(g["b"]/g["n"],4),int(g["favoritebets"]),R(g["favoritepnl"],g["favoritecost"]),int(g["longshotbets"]),R(g["longshotpnl"],g["longshotcost"])])
with open("daily.csv","w",newline="") as f:
    w=csv.writer(f);w.writerow(["date"]+[a+"_cum_pnl" for a in A]);cum=dict.fromkeys(A,0.0)
    for d in sorted(daily):
        for a in A:cum[a]+=daily[d][a]
        w.writerow([d]+[round(cum[a],2) for a in A])
print(len(first),"markets seen,",sum(1 for t in first if t in out),"settled")
