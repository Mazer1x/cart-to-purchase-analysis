"""Read-only cart recency -> future buying validation; run in Jupyter workdir."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import gc,json
import numpy as np
import polars as pl
W=np.array([7,14,21,28]);H=np.array([7,14]);DAY=86400
OUT=Path('purchase_return_analysis/cart_buy_window_validation');OUT.mkdir(parents=True,exist_ok=True)
def metrics(v):
    v=np.asarray(v,dtype=float);n,p=v[...,0],v[...,1];a,tp=v[...,2::2],v[...,3::2]
    def div(x,y):
        return np.divide(x,y,out=np.full(np.broadcast_shapes(x.shape,y.shape),np.nan),where=y!=0)
    qa=div(tp,a);qi=div(p[...,None]-tp,n[...,None]-a);recall=div(tp,p[...,None])
    return dict(active_purchase_probability=qa,inactive_purchase_probability=qi,
        probability_difference=qa-qi,lift=div(qa,qi),recall=recall,active_share=div(a,n[...,None]),
        f1=div(2*tp,a+p[...,None]),youden_j=recall-div(a-tp,(n-p)[...,None]))
def snapshot(last,future,d):
    eligible=np.isfinite(last);active=eligible[:,None]&(last[:,None]>=d-W[None,:]*DAY);y=eligible&future
    cols=[eligible,y]
    for i in range(len(W)):cols.extend([active[:,i],active[:,i]&y])
    return np.column_stack(cols).astype(np.int16)
_test=snapshot(np.array([100-21*DAY,100-21*DAY-1,-np.inf]),np.ones(3,dtype=bool),100)
assert _test[:,6].tolist()==[1,0,0] and _test[:,0].tolist()==[1,1,0] and _test[:,1].tolist()==[1,1,0]
for h in H:
    t=np.array([99,100,100+h*DAY-1,100+h*DAY]);assert t[np.searchsorted(t,100):np.searchsorted(t,100+h*DAY)].tolist()==[100,100+h*DAY-1]
cp=[];bp=[];flags=[];first=None;last_time=None
for path in sorted(Path('data').glob('*.csv')):
    print('Читаю '+path.name,flush=True)
    raw=pl.read_csv(path,columns=['user_id','user_session','product_id','event_type','event_time','price'],infer_schema_length=10000)
    lo,hi=raw.select(pl.col('event_time').min().alias('lo'),pl.col('event_time').max().alias('hi')).row(0)
    lo=datetime.strptime(lo,'%Y-%m-%d %H:%M:%S UTC').replace(tzinfo=timezone.utc)
    hi=datetime.strptime(hi,'%Y-%m-%d %H:%M:%S UTC').replace(tzinfo=timezone.utc)
    first=min(first,lo) if first else lo;last_time=max(last_time,hi) if last_time else hi
    shape=raw.drop_nulls(['user_id','user_session']).group_by('user_id','user_session').agg(
        pl.len().alias('n'),(pl.col('event_type')=='view').sum().alias('v'),
        (pl.col('event_type')=='cart').sum().alias('c'),pl.col('product_id').n_unique().alias('p'))
    keys=shape.filter((pl.col('n')==4)&(pl.col('v')==1)&(pl.col('c')==3)&(pl.col('p')==1)).select('user_id','user_session')
    carts=raw.filter(pl.col('event_type')=='cart').drop_nulls('user_id')
    clean=carts.join(keys,on=['user_id','user_session'],how='anti')
    flags.append(dict(source=path.name,excluded_sessions=keys.height,excluded_cart_rows=carts.height-clean.height))
    assert carts.height-clean.height==keys.height*3
    for frame,parts in [(clean,cp),(raw.filter((pl.col('event_type')=='purchase')&(pl.col('price')>0)).drop_nulls('user_id'),bp)]:
        parts.append(frame.select('user_id',pl.col('event_time').str.to_datetime(format='%Y-%m-%d %H:%M:%S UTC',time_zone='UTC').alias('t')).unique())
    del raw,shape,keys,carts,clean,frame;gc.collect()
cart=pl.concat(cp).unique().sort('t');buy=pl.concat(bp).unique().sort('t');del cp,bp
assert sum(f['excluded_sessions'] for f in flags)==51063
users,ci=np.unique(cart['user_id'].to_numpy(),return_inverse=True);ct=cart['t'].dt.epoch('s').to_numpy()
buy=buy.join(pl.DataFrame({'user_id':users}),on='user_id',how='semi').sort('t')
bi=np.searchsorted(users,buy['user_id'].to_numpy());bt=buy['t'].dt.epoch('s').to_numpy()
assert np.array_equal(users[bi],buy['user_id'].to_numpy())
assert np.all(np.diff(ct)>=0) and np.all(np.diff(bt)>=0)
start=first.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=int(W.max()))
end=last_time-timedelta(days=int(H.max()));date=start;cursor_old=0
last=np.full(len(users),-np.inf);per_user=np.zeros((len(users),2,10),dtype=np.int16)
monthly={};sparse=np.zeros_like(per_user);daily=[];recency=np.zeros((2,5,2),dtype=np.int64)
print(f'Пользователей с cart: {len(users):,}',flush=True)
while date<=end:
    d=int(date.timestamp());cursor=np.searchsorted(ct,d,side='left')
    np.maximum.at(last,ci[cursor_old:cursor],ct[cursor_old:cursor]);cursor_old=cursor
    left=np.searchsorted(bt,d,side='left');totals=[];prev_future=None
    eligible=np.isfinite(last);group=np.searchsorted(W,(d-last)/DAY,side='left')
    for j,h in enumerate(H):
        right=np.searchsorted(bt,d+int(h)*DAY,side='left');future=np.zeros(len(users),dtype=bool);future[bi[left:right]]=True
        counts=snapshot(last,future,d)
        assert np.all(counts[:,1]<=counts[:,0]) and np.all(counts[:,3::2]<=counts[:,2::2])
        assert np.all(np.diff(counts[:,2::2],axis=1)>=0) and np.all(np.diff(counts[:,3::2],axis=1)>=0)
        if prev_future is not None:assert np.all(future>=prev_future)
        prev_future=future;per_user[:,j,:]+=counts
        if (date-start).days%14==0:sparse[:,j,:]+=counts
        total=counts.sum(axis=0,dtype=np.int64);totals.append(total)
        for k in range(5):
            mask=eligible&(group==k);recency[j,k,0]+=mask.sum();recency[j,k,1]+=(mask&future).sum()
        daily.append(dict(date=date.date().isoformat(),horizon_days=int(h),eligible_user_dates=int(total[0]),future_buyers=int(total[1]),
            **{f'active_{w}d':int(total[2+2*i]) for i,w in enumerate(W)},**{f'future_active_{w}d':int(total[3+2*i]) for i,w in enumerate(W)}))
    month=date.strftime('%Y-%m');monthly.setdefault(month,np.zeros((2,10),dtype=np.int64));monthly[month]+=np.stack(totals)
    date+=timedelta(days=1)
agg=per_user.sum(axis=0,dtype=np.int64);point=metrics(agg)
assert agg[0,0]==agg[1,0] and np.array_equal(agg[0,2::2],agg[1,2::2])
valid=per_user[:,0,0]>0;clusters=per_user[valid].reshape(int(valid.sum()),20).astype(float)
n=len(clusters);rng=np.random.default_rng(20261222);B=500;boot={k:[] for k in point}
print('Bootstrap по пользователям: 500 повторов',flush=True)
for begin in range(0,B,10):
    weights=rng.multinomial(n,np.full(n,1/n),size=min(10,B-begin));sample=(weights@clusters).reshape(-1,2,10);values=metrics(sample)
    for k in boot:boot[k].append(values[k])
boot={k:np.concatenate(v) for k,v in boot.items()};summary=[]
for j,h in enumerate(H):
    for i,w in enumerate(W):
        row=dict(horizon_days=int(h),window_days=int(w),eligible_user_dates=int(agg[j,0]),future_buyer_user_dates=int(agg[j,1]),
            active_user_dates=int(agg[j,2+2*i]),future_buyer_active_user_dates=int(agg[j,3+2*i]))
        for name in point:
            row[name]=float(point[name][j,i]);lo,hi=np.nanpercentile(boot[name][:,j,i],[2.5,97.5]);row[name+'_ci_low']=float(lo);row[name+'_ci_high']=float(hi)
        summary.append(row)
periods=[]
for period,total in list(monthly.items())+[('every_14_days_nonoverlapping_targets',sparse.sum(axis=0,dtype=np.int64))]:
    values=metrics(total)
    for j,h in enumerate(H):
        for i,w in enumerate(W):periods.append(dict(period=period,horizon_days=int(h),window_days=int(w),eligible_user_dates=int(total[j,0]),
            future_buyer_user_dates=int(total[j,1]),**{k:float(v[j,i]) for k,v in values.items()}))
paired=[]
for j,h in enumerate(H):
    for comparator in [14,28]:
        k=int(np.flatnonzero(W==comparator)[0])
        for name in ['active_purchase_probability','recall','active_share','f1','youden_j']:
            lo,hi=np.percentile(boot[name][:,j,2]-boot[name][:,j,k],[2.5,97.5])
            paired.append(dict(horizon_days=int(h),comparison=f'21_minus_{comparator}_days',metric=name,difference=float(point[name][j,2]-point[name][j,k]),ci_low=float(lo),ci_high=float(hi)))
rrows=[]
for j,h in enumerate(H):
    assert recency[j,:,0].sum()==agg[j,0] and recency[j,:,1].sum()==agg[j,1]
    for k,label in enumerate(['0–7','7–14','14–21','21–28','28+']):
        n0,y=recency[j,k];rrows.append(dict(horizon_days=int(h),days_since_last_cart=label,user_dates=int(n0),future_buyer_user_dates=int(y),purchase_probability=float(y/n0)))
meta=dict(windows_days=W.tolist(),horizons_days=H.tolist(),first_snapshot_utc=start.isoformat(),last_snapshot_utc=daily[-1]['date'],
    snapshots_per_horizon=len(daily)//2,users_with_cart_all_history=len(users),distinct_eligible_users=int(valid.sum()),
    eligible_user_dates_per_horizon=int(agg[0,0]),bootstrap_replicates=B,bootstrap_seed=20261222,cleaning=flags,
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
for name,rows in [('summary',summary),('periods',periods),('paired_differences',paired),('recency_bins',rrows),('daily_counts',daily)]:pl.DataFrame(rows).write_csv(OUT/f'{name}.csv')
(OUT/'results.json').write_text(json.dumps(dict(metadata=meta,summary=summary,periods=periods,paired_differences=paired,recency_bins=rrows),ensure_ascii=False,indent=2))
print(json.dumps(dict(metadata=meta,summary=[{k:x[k] for k in ['horizon_days','window_days','active_purchase_probability','inactive_purchase_probability','lift','recall','active_share','f1','youden_j']} for x in summary]),ensure_ascii=False,indent=2))
