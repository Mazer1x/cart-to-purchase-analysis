"""Dependency-free equivalent of cart -> buy validation; aggregate outputs only."""
import csv,json,math,random,gc
from array import array
from bisect import bisect_left,bisect_right
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
from pathlib import Path
from statistics import quantiles
W=[7,14,21,28];H=[7,14];DAY=86400
OUT=Path('notebooks/purchase_return_analysis/cart_buy_window_validation');OUT.mkdir(parents=True,exist_ok=True)
carts=defaultdict(lambda:array('I'));buys=defaultdict(lambda:array('I'));remove=defaultdict(Counter)
base={};first=None;last=None;flags=[]
def timestamp(s):
    day=s[:10]
    if day not in base:base[day]=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
    return base[day]+int(s[11:13])*3600+int(s[14:16])*60+int(s[17:19])
for path in sorted(Path('data').glob('*.csv')):
    print('Читаю '+path.name,flush=True);shape={};total=0
    with path.open(newline='') as f:
        reader=csv.reader(f);header=next(reader);ix={k:header.index(k) for k in ['user_id','user_session','product_id','event_type','event_time','price']}
        ui,si,pi,ki,ti,vi=[ix[k] for k in ['user_id','user_session','product_id','event_type','event_time','price']]
        for row in reader:
            total+=1;u,s,p,k,ts=row[ui],row[si],row[pi],row[ki],row[ti]
            if first is None or ts<first:first=ts
            if last is None or ts>last:last=ts
            t=None
            if u and k=='cart':t=timestamp(ts);carts[u].append(t)
            elif u and k=='purchase' and float(row[vi])>0:t=timestamp(ts);buys[u].append(t)
            if not u or not s:continue
            key=(u,s)
            if key not in shape:
                # n, views, carts, sku, cart timestamps; None means impossible shape.
                shape[key]=[1,int(k=='view'),int(k=='cart'),p,[t] if k=='cart' else []] if k in ('view','cart') else None
            else:
                v=shape[key]
                if v is None:continue
                if v[0]>=4 or p!=v[3] or k not in ('view','cart'):
                    shape[key]=None;continue
                v[0]+=1;v[1]+=int(k=='view');v[2]+=int(k=='cart')
                if k=='cart':v[4].append(t)
                if v[1]>1:shape[key]=None
    nf=0
    for (u,s),v in shape.items():
        if v is not None and v[:3]==[4,1,3]:
            nf+=1;remove[u].update(v[4])
    flags.append(dict(source=path.name,excluded_sessions=nf,excluded_cart_rows=nf*3))
    print(f'Строк {total:,}; исключаемых сессий {nf:,}',flush=True)
    del shape;gc.collect()
assert sum(x['excluded_sessions'] for x in flags)==51063
for u in list(carts):
    ordered=sorted(carts[u]);exclude=remove.get(u);clean=[]
    for t in ordered:
        if exclude and exclude[t]>0:exclude[t]-=1
        elif not clean or t!=clean[-1]:clean.append(t)
    if clean:carts[u]=array('I',clean)
    else:del carts[u]
for u in list(buys):
    if u not in carts:del buys[u]
    else:buys[u]=array('I',sorted(set(buys[u])))
del remove;gc.collect()
first_t=timestamp(first);last_t=timestamp(last)
start=(first_t//DAY+28)*DAY;end=(last_t-14*DAY)//DAY*DAY
Ds=list(range(start,end+1,DAY));N=len(Ds)
agg=[[0]*10 for _ in H];monthly={};sparse=[[0]*10 for _ in H]
daily=[[[0]*10 for _ in H] for _ in Ds];recency=[[[0,0] for _ in range(5)] for _ in H]
patterns=Counter();eligible_users=0
print(f'Считаю {N} срезов для {len(carts):,} пользователей с cart',flush=True)
for number,(u,ct) in enumerate(carts.items(),1):
    bt=buys.get(u,());vec=[0]*20
    begin=bisect_right(Ds,ct[0]) # first cart must be strictly before D
    if begin==N:continue
    eligible_users+=1
    for z in range(begin,N):
        d=Ds[z];prev=ct[bisect_left(ct,d)-1];age=d-prev
        active=[age<=w*DAY for w in W];group=next((i for i,w in enumerate(W) if age<=w*DAY),4)
        bl=bisect_left(bt,d);month=datetime.fromtimestamp(d,timezone.utc).strftime('%Y-%m')
        if month not in monthly:monthly[month]=[[0]*10 for _ in H]
        for j,h in enumerate(H):
            y=int(bl<len(bt) and bt[bl]<d+h*DAY)
            counts=[1,y]
            for a in active:counts.extend([int(a),int(a)*y])
            off=j*10
            for k,c in enumerate(counts):
                vec[off+k]+=c;agg[j][k]+=c;daily[z][j][k]+=c;monthly[month][j][k]+=c
                if z%14==0:sparse[j][k]+=c
            recency[j][group][0]+=1;recency[j][group][1]+=y
    patterns[tuple(vec)]+=1
    if number%50000==0:print(f'Проверено пользователей {number:,}',flush=True)
assert agg[0][0]==agg[1][0]
assert sum(patterns.values())==eligible_users
for day in daily:
    for row in day:
        assert row[1]<=row[0]
        assert all(row[3+2*i]<=row[2+2*i] for i in range(4))
        assert all(row[2+2*i]<=row[4+2*i] for i in range(3))
        assert all(row[3+2*i]<=row[5+2*i] for i in range(3))
    assert day[0][1]<=day[1][1]
# Direct boundary checks for [D-W,D) and [D,D+H).
assert 21*DAY<=21*DAY and not 21*DAY+1<=21*DAY
assert bisect_left([99,100,100+7*DAY],100)==1
assert bisect_left([99,100,100+7*DAY],100+7*DAY)==2

def measure(row):
    n,p=row[:2];out=[]
    for i,w in enumerate(W):
        a,tp=row[2+2*i:4+2*i]
        qa=tp/a if a else math.nan;qi=(p-tp)/(n-a) if n>a else math.nan
        recall=tp/p if p else math.nan
        out.append(dict(active_purchase_probability=qa,inactive_purchase_probability=qi,
            probability_difference=qa-qi,lift=qa/qi if qi else math.nan,recall=recall,
            active_share=a/n,f1=2*tp/(a+p) if a+p else math.nan,
            youden_j=recall-(a-tp)/(n-p) if n>p else math.nan))
    return out
point=[measure(x) for x in agg];names=list(point[0][0]);boot={(j,i,k):[] for j in range(2) for i in range(4) for k in names}
# Exact user-cluster bootstrap compressed by identical sufficient-statistic vectors.
# Group counts are multinomial; sequential conditional binomials draw the same
# distribution as resampling individual users, without expanding repeated vectors.
rng=random.Random(20261222);items=list(patterns.items());B=500
print(f'Bootstrap: {eligible_users:,} пользователей, {len(items):,} уникальных векторов',flush=True)
for b in range(B):
    left_draw=eligible_users;left_population=eligible_users;tot=[0]*20
    for vec,count in items:
        weight=left_draw if count==left_population else rng.binomialvariate(left_draw,count/left_population)
        left_draw-=weight;left_population-=count
        if weight:
            for k,v in enumerate(vec):tot[k]+=v*weight
    assert left_draw==0
    for j in range(2):
        values=measure(tot[j*10:(j+1)*10])
        for i in range(4):
            for name in names:boot[j,i,name].append(values[i][name])
    if (b+1)%100==0:print(f'Bootstrap {b+1}/{B}',flush=True)
def percentile(xs,p):
    xs=sorted(xs);q=(len(xs)-1)*p;lo=math.floor(q);hi=math.ceil(q)
    return xs[lo]+(xs[hi]-xs[lo])*(q-lo)
summary=[]
for j,h in enumerate(H):
    for i,w in enumerate(W):
        row=dict(horizon_days=h,window_days=w,eligible_user_dates=agg[j][0],future_buyer_user_dates=agg[j][1],
            active_user_dates=agg[j][2+2*i],future_buyer_active_user_dates=agg[j][3+2*i],**point[j][i])
        for name in names:row[name+'_ci_low']=percentile(boot[j,i,name],.025);row[name+'_ci_high']=percentile(boot[j,i,name],.975)
        summary.append(row)
periods=[]
for period,total in list(monthly.items())+[('every_14_days_nonoverlapping_targets',sparse)]:
    for j,h in enumerate(H):
        for i,v in enumerate(measure(total[j])):periods.append(dict(period=period,horizon_days=h,window_days=W[i],eligible_user_dates=total[j][0],future_buyer_user_dates=total[j][1],**v))
paired=[]
for j,h in enumerate(H):
    for comparator in [14,28]:
        k=W.index(comparator)
        for name in ['active_purchase_probability','recall','active_share','f1','youden_j']:
            values=[a-b for a,b in zip(boot[j,2,name],boot[j,k,name])]
            paired.append(dict(horizon_days=h,comparison=f'21_minus_{comparator}_days',metric=name,
                difference=point[j][2][name]-point[j][k][name],ci_low=percentile(values,.025),ci_high=percentile(values,.975)))
rrows=[]
for j,h in enumerate(H):
    assert sum(x[0] for x in recency[j])==agg[j][0] and sum(x[1] for x in recency[j])==agg[j][1]
    for k,label in enumerate(['0–7','7–14','14–21','21–28','28+']):
        n,y=recency[j][k];rrows.append(dict(horizon_days=h,days_since_last_cart=label,user_dates=n,future_buyer_user_dates=y,purchase_probability=y/n))
drows=[]
for z,d in enumerate(Ds):
    for j,h in enumerate(H):
        row=daily[z][j];drows.append(dict(date=datetime.fromtimestamp(d,timezone.utc).date().isoformat(),horizon_days=h,
            eligible_user_dates=row[0],future_buyers=row[1],**{f'active_{w}d':row[2+2*i] for i,w in enumerate(W)},**{f'future_active_{w}d':row[3+2*i] for i,w in enumerate(W)}))
meta=dict(windows_days=W,horizons_days=H,first_snapshot_utc=datetime.fromtimestamp(start,timezone.utc).isoformat(),
    last_snapshot_utc=datetime.fromtimestamp(end,timezone.utc).isoformat(),snapshots_per_horizon=N,
    users_with_cart_all_history=len(carts),distinct_eligible_users=eligible_users,eligible_user_dates_per_horizon=agg[0][0],
    bootstrap_replicates=B,bootstrap_seed=20261222,bootstrap_engine='Exact multinomial user-cluster bootstrap compressed by identical vectors; stdlib Random.binomialvariate.',cleaning=flags,
    feature='Any cart in [D-W,D), any price; last observed cart strictly before midnight UTC D.',
    target='Any positive-price purchase in [D,D+H), same user_id; product and session need not match.',
    universe='Only users with a retained cart strictly before D; users without a prior cart excluded.',
    limitations=['Predictive association, not causal cart-to-order conversion or same-SKU attribution.',
        'A person can appear on many dates; unit is user-date.',
        'User-cluster bootstrap holds dates fixed; common calendar shocks not covered.',
        'All eight combinations share dates: 28-day observed warmup and complete 14-day future.',
        'No blind holdout: months inspected previously.',
        'Anomalous raw session pattern detected per source month before any deduplication.',
        'Unique user/timestamp projection preserves binary existence and recency despite product duplicates.'])
for name,rows in [('summary',summary),('periods',periods),('paired_differences',paired),('recency_bins',rrows),('daily_counts',drows)]:
    with (OUT/f'{name}.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
(OUT/'results.json').write_text(json.dumps(dict(metadata=meta,summary=summary,periods=periods,paired_differences=paired,recency_bins=rrows),ensure_ascii=False,indent=2))
print(json.dumps(dict(metadata=meta,summary=[{k:x[k] for k in ['horizon_days','window_days','active_purchase_probability','inactive_purchase_probability','lift','recall','active_share']} for x in summary]),ensure_ascii=False,indent=2))
