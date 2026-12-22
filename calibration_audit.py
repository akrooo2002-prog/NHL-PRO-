#!/usr/bin/env python3
"""Audit de calibration chronologique, sans dépendance externe.
Ajuste une régression isotone sur le passé et évalue uniquement sur le futur.
Usage: python calibration_audit.py --input data/backtest_engine.json
"""
import argparse, bisect, json, math, os, statistics
MARKETS = (("goal","goal"),("assist","assist"),("point","point"))

def fit_isotonic(xs, ys):
    rows=sorted(zip(xs,ys), key=lambda z:z[0])
    # Pool Adjacent Violators; each row is one observation.
    blocks=[]
    for x,y in rows:
        blocks.append([x,x,float(y),1])
        while len(blocks)>1 and blocks[-2][2] > blocks[-1][2]:
            a,b=blocks[-2],blocks[-1]
            n=a[3]+b[3]
            blocks[-2:]=[[a[0],b[1],(a[2]*a[3]+b[2]*b[3])/n,n]]
    return blocks

def predict(blocks,x):
    ends=[b[1] for b in blocks]
    i=min(len(blocks)-1,bisect.bisect_left(ends,x))
    return blocks[i][2]

def metrics(pairs):
    n=len(pairs)
    if not n:return {}
    eps=1e-8
    b=sum((p-y)**2 for p,y in pairs)/n
    ll=-sum(y*math.log(max(eps,p))+(1-y)*math.log(max(eps,1-p)) for p,y in pairs)/n
    ece=0.0
    for k in range(10):
        lo=k/10; hi=(k+1)/10
        z=[(p,y) for p,y in pairs if lo<=p<(hi if k<9 else 1.000001)]
        if z: ece += len(z)/n*abs(sum(p for p,y in z)/len(z)-sum(y for p,y in z)/len(z))
    return {"n":n,"brier":round(b,6),"logloss":round(ll,6),"ece10":round(ece,6),
            "mean_probability":round(sum(p for p,y in pairs)/n,6),
            "observed_rate":round(sum(y for p,y in pairs)/n,6)}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--input",default="data/backtest_engine.json")
    ap.add_argument("--out",default="data/calibration_audit.json")
    a=ap.parse_args()
    d=json.load(open(a.input,encoding="utf-8"))
    rows=[(g["date"],p) for g in d["games"] for p in g["players"]]
    dates=sorted({x[0] for x in rows})
    result={"method":"expanding_window_isotonic_oof","source":os.path.basename(a.input),
            "games":d.get("games_evaluated"),"date_range":[dates[0],dates[-1]],
            "folds":[],"markets":{}}
    # Train on first 40%, then expand training window by 20% each fold.
    oof={m:[] for m,_ in MARKETS}
    for f in range(1,4):
        start=int(len(dates)*(0.4+0.2*(f-1)))
        end=int(len(dates)*(0.4+0.2*f)) if f<3 else len(dates)
        train_end=dates[start]; test_end=dates[end] if end<len(dates) else None
        tr=[p for day,p in rows if day<train_end]
        te=[p for day,p in rows if day>=train_end and (test_end is None or day<test_end)]
        fold={"fold":f,"train_through":dates[start-1],"test_from":train_end,
              "test_through":(test_end and dates[end-1]) or dates[-1],"train_rows":len(tr),"test_rows":len(te),"markets":{}}
        for m,y in MARKETS:
            xs=[float(p["p_"+m]) for p in tr]; ys=[int(p[y]) for p in tr]
            blocks=fit_isotonic(xs,ys)
            raw=[(float(p["p_"+m]),int(p[y])) for p in te]
            cal=[(predict(blocks,p),int(yv)) for p,yv in raw]
            fold["markets"][m]={"raw":metrics(raw),"isotonic":metrics(cal)}
            oof[m].extend(zip(raw,cal))
        result["folds"].append(fold)
    for m,_ in MARKETS:
        raw=[x[0] for x,c in oof[m]]
        cal=[c for x,c in oof[m]]
        result["markets"][m]={"out_of_fold_raw":metrics(raw),
            "out_of_fold_isotonic":metrics(cal),
            "brier_improvement":round(metrics(raw)["brier"]-metrics(cal)["brier"],6),
            "logloss_improvement":round(metrics(raw)["logloss"]-metrics(cal)["logloss"],6)}
    os.makedirs(os.path.dirname(a.out) or ".",exist_ok=True)
    with open(a.out,"w",encoding="utf-8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
if __name__=="__main__":main()
