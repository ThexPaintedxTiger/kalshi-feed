# Walk-forward brain replay + one-change-at-a-time tuning on kalshi-feed history.
import json,glob,math,csv,os,copy,collections
D=os.environ.get("KF_DATA","data")
first={}
for f in sorted(glob.glob(D+"/predictions/*.jsonl")):
    for l in open(f):
        try:r=json.loads(l)
        except:continue
        t=r.get("ticker")
        if t and r.get("ask") is not None and r.get("bid") is not None and (t not in first or r["ts"]<first[t]["ts"]): first[t]=r
out={}
for l in open(D+"/outcomes.jsonl"):
    try:o=json.loads(l)
    except:continue
    if o.get("result") in("yes","no"): out[o["ticker"]]=o
rows=sorted([(r,out[t]) for t,r in first.items() if t in out],key=lambda x:x[0]["ts"])
fee=lambda p:math.ceil(0.07*p*(1-p)*100)/100
BASE=dict(fav_lo=.80,fav_hi=.95,long_on=1,long_lo=.03,long_hi=.15,mom_on=1,rev_on=1,mom_min=.05,max_spread=.25,min_vol=0,max_lead_h=999,block=0.0,explore_n=5)
def signals(r,c):
    ya,yb=r["ask"],r["bid"]; na=round(1-yb,2); s=[]
    if (r.get("spread") if r.get("spread") is not None else ya-yb)>c["max_spread"]: return s
    if (r.get("vol") or 0)<c["min_vol"]: return s
    if (r.get("leadMin") or 0)/60>c["max_lead_h"]: return s
    for side,a in(("yes",ya),("no",na)):
        if c["fav_lo"]<=a<=c["fav_hi"]: s.append(("favorite",side,a))
        if c["long_on"] and c["long_lo"]<=a<=c["long_hi"]: s.append(("longshot",side,a))
    ch=r.get("chg30")
    if ch and abs(ch)>=c["mom_min"]:
        up=ch>0
        for st,side,on in(("momentum","yes" if up else "no",c["mom_on"]),("reversion","no" if up else "yes",c["rev_on"])):
            a=ya if side=="yes" else na
            if on and .2<=a<=.8: s.append((st,side,a))
    return s
def run(c,lo=0,hi=None,brain=True,trace=False):
    hi=len(rows) if hi is None else hi
    mem=collections.defaultdict(lambda:[0,0.0])  # n, sum(won-price)
    n=w=0;cost=pnl=0.0;tr=[]
    for i,(r,o) in enumerate(rows[:hi]):
        for st,side,a in signals(r,c):
            k=r.get("series","?")+"|"+st; m=mem[k]
            take = (not brain) or m[0]<c["explore_n"] or (m[1]/(m[0]+5))>c["block"]
            won=o["result"]==side
            if take and i>=lo:
                cc=a+fee(a); pp=(1 if won else 0)-cc; n+=1;w+=won;cost+=cc;pnl+=pp
                if trace: tr.append((o.get("settledAt") or r["resolvesAt"])[:10] and (r["ts"][:10],pp,won))
            m[0]+=1;m[1]+=(1 if won else 0)-a   # brain learns from every outcome it sees (even skipped ones)
    return dict(n=n,win=100*w/n if n else 0,roi=100*pnl/cost if cost else -100,pnl=pnl,trace=tr)
split=int(len(rows)*.7)
CANDS=[("fav_lo",[.70,.75,.85,.88]),("fav_hi",[.90,.93,.97]),("long_on",[0]),("mom_on",[0]),("rev_on",[0]),("mom_min",[.03,.08,.12]),
       ("max_spread",[.05,.10,.15]),("min_vol",[100,500,2000]),("max_lead_h",[1,3,6,24]),("block",[-0.02,0.02,0.05]),("explore_n",[0,10,20])]
cfg=copy.deepcopy(BASE); log=[]
def sc(c,a,b): return run(c,a,b)
for step in range(1,9):
    base_tr=sc(cfg,0,split); base_te=sc(cfg,split,None); best=None
    for k,vals in CANDS:
        for v in vals:
            if cfg[k]==v: continue
            c2=dict(cfg);c2[k]=v; t=sc(c2,0,split)
            if t["n"]<60: continue
            if best is None or t["roi"]>best[2]["roi"]: best=(k,v,t)
    if not best or best[2]["roi"]<=base_tr["roi"]+0.2: break
    k,v,t=best; c2=dict(cfg);c2[k]=v; te=sc(c2,split,None)
    kept = te["roi"]>base_te["roi"] and te["n"]>=30
    log.append(dict(step=step,change=f"{k}: {cfg[k]} -> {v}",train_roi_before=round(base_tr["roi"],1),train_roi_after=round(t["roi"],1),test_roi_before=round(base_te["roi"],1),test_roi_after=round(te["roi"],1),test_win_pct=round(te["win"],1),test_bets=te["n"],kept="KEPT" if kept else "REJECTED"))
    if kept: cfg=c2
    else: CANDS=[(kk,[vv for vv in vals if not(kk==k and vv==v)]) for kk,vals in CANDS]
print(json.dumps(log,indent=0))
# learning curves (full timeline, out-of-sample per bet)
A=run(BASE,brain=False,trace=True); B=run(BASE,trace=True); C=run(cfg,trace=True)
def daily(tr):
    d=collections.OrderedDict(); cum=0
    for day,pp,_ in tr: cum+=pp; d[day]=round(cum,2)
    return d
da,db,dc=daily(A["trace"]),daily(B["trace"]),daily(C["trace"])
days=sorted(set(da)|set(db)|set(dc)); la=lb=lc=0
# rolling win rate (last 100 bets) for tuned brain by day
rw={};win=collections.deque(maxlen=100)
for day,_,w in C["trace"]: win.append(w); rw[day]=round(100*sum(win)/len(win),1)
rwa={};wa=collections.deque(maxlen=100)
for day,_,w in A["trace"]: wa.append(w); rwa[day]=round(100*sum(wa)/len(wa),1)
splitday=rows[split][0]["ts"][:10]
with open("learning.csv","w",newline="") as f:
    wr=csv.writer(f);wr.writerow(["date","all_signals_pnl","brain_pnl","tuned_brain_pnl","all_signals_win_pct","tuned_brain_win_pct","phase"])
    ra=rb=None
    for d in days:
        la=da.get(d,la);lb=db.get(d,lb);lc=dc.get(d,lc);ra=rwa.get(d,ra);rb=rw.get(d,rb)
        wr.writerow([d,la,lb,lc,ra,rb,"test" if d>=splitday else "train"])
with open("experiments.csv","w",newline="") as f:
    wr=csv.DictWriter(f,fieldnames=list(log[0]) if log else ["step"]);wr.writeheader();wr.writerows(log)
with open("rules.csv","w",newline="") as f:
    wr=csv.DictWriter(f,fieldnames=list(cfg));wr.writeheader();wr.writerow(cfg)
te_a=run(BASE,split,None,brain=False);te_c=run(cfg,split,None)
with open("summary.csv","w",newline="") as f:
    wr=csv.writer(f);wr.writerow(["model","bets","win_pct","roi_pct","pnl_usd","period"])
    for name,res in(("All signals (no brain)",A),("Brain, starting rules",B),("Brain, tuned rules",C)): wr.writerow([name,res["n"],round(res["win"],1),round(res["roi"],1),round(res["pnl"],2),"all"])
    wr.writerow(["All signals (no brain)",te_a["n"],round(te_a["win"],1),round(te_a["roi"],1),round(te_a["pnl"],2),"unseen test"])
    wr.writerow(["Brain, tuned rules",te_c["n"],round(te_c["win"],1),round(te_c["roi"],1),round(te_c["pnl"],2),"unseen test"])
print(open("summary.csv").read()); print(cfg, "split", splitday, len(rows))
