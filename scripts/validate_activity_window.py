"""Read-only validation of 7/14/21/28/35-day buying activity windows.
Run from /home/jovyan/work inside Jupyter. Writes aggregate artifacts only.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import numpy as np
import polars as pl

WINDOWS = np.array([7, 14, 21, 28, 35])
DAY = 86400
OUT = Path('purchase_return_analysis/activity_window_validation')
OUT.mkdir(parents=True, exist_ok=True)


def metrics(counts):
    """Columns: eligible, future buyers, active_7, positive_active_7, ... ."""
    v = np.asarray(counts, dtype=float)
    n, positives = v[..., 0], v[..., 1]
    a, tp = v[..., 2::2], v[..., 3::2]
    def div(x, y):
        return np.divide(x, y, out=np.full(np.broadcast_shapes(x.shape, y.shape), np.nan), where=y != 0)
    qa = div(tp, a)
    qi = div(positives[..., None] - tp, n[..., None] - a)
    recall = div(tp, positives[..., None])
    specificity = 1 - div(a - tp, (n - positives)[..., None])
    return {
        'active_purchase_probability': qa,
        'inactive_purchase_probability': qi,
        'probability_difference': qa - qi,
        'lift': div(qa, qi),
        'recall': recall,
        'active_share': div(a, n[..., None]),
        'f1': div(2 * tp, a + positives[..., None]),
        'youden_j': recall + specificity - 1,
    }


def snapshot_counts(last, future, d):
    # last is the most recent purchase strictly before D; unknown prior buyers
    # are excluded, so this is validation of repeat purchasing, not acquisition.
    eligible = np.isfinite(last)
    active = eligible[:, None] & (last[:, None] >= d - WINDOWS[None, :] * DAY)
    y = eligible & future
    cols = [eligible.astype(np.int16), y.astype(np.int16)]
    for i in range(len(WINDOWS)):
        cols.extend([active[:, i].astype(np.int16), (active[:, i] & y).astype(np.int16)])
    return np.column_stack(cols)


# Meaningful boundary checks: active lower bound inclusive, no prior purchase
# is excluded, and a purchase before lower bound is inactive.
_test = snapshot_counts(np.array([100-21*DAY, 100-21*DAY-1, np.nan]),
                        np.array([True, True, True]), 100)
assert _test[:, 6].tolist() == [1, 0, 0]  # 21-day activity
assert _test[:, 0].tolist() == [1, 1, 0]
assert _test[:, 1].tolist() == [1, 1, 0]
_test_times = np.array([99, 100, 100+7*DAY-1, 100+7*DAY])
assert _test_times[np.searchsorted(_test_times,100,side='left'):
                   np.searchsorted(_test_times,100+7*DAY,side='left')].tolist() == [100,100+7*DAY-1]
assert np.isclose(metrics(np.array([100,20,20,10]*1 + [20,10]*4))['recall'][0], .5)

parts=[]
first_time=None
last_time=None
for path in sorted(Path('data').glob('*.csv')):
    print(f'Читаю {path.name}', flush=True)
    src=pl.scan_csv(path,infer_schema_length=10000).select(
        'user_id','event_type','price',
        pl.col('event_time').str.to_datetime(format='%Y-%m-%d %H:%M:%S UTC',time_zone='UTC').alias('t'))
    lo,hi=src.select(pl.col('t').min().alias('lo'),pl.col('t').max().alias('hi')).collect().row(0)
    first_time=min(first_time,lo) if first_time else lo
    last_time=max(last_time,hi) if last_time else hi
    # Binary purchase existence and last timestamp cannot change due to duplicate
    # product lines. Unique user/timestamp projection is sufficient for this task.
    parts.append(src.filter((pl.col('event_type')=='purchase') & (pl.col('price')>0)
                           & pl.col('user_id').is_not_null()).select('user_id','t').unique().collect())
buys=pl.concat(parts).unique().sort('t')
user_ids=buys['user_id'].to_numpy()
unique_users,indices=np.unique(user_ids,return_inverse=True)
timestamps=buys['t'].dt.epoch('s').to_numpy()
assert np.all(np.diff(timestamps)>=0)
nusers=len(unique_users)
print(f'Покупателей: {nusers:,}; уникальных моментов покупок: {len(timestamps):,}',flush=True)

start=first_time.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=int(WINDOWS.max()))
end=last_time-timedelta(days=7)
last=np.full(nusers,-np.inf)
previous_cursor=0
per_user=np.zeros((nusers,2+2*len(WINDOWS)),dtype=np.int16)
monthly={}
weekly_per_user=np.zeros_like(per_user)
daily_rows=[]
recency_counts=np.zeros((6,2),dtype=np.int64)
date=start
while date<=end:
    d=int(date.timestamp())
    cursor=np.searchsorted(timestamps,d,side='left')
    np.maximum.at(last,indices[previous_cursor:cursor],timestamps[previous_cursor:cursor])
    previous_cursor=cursor
    right=np.searchsorted(timestamps,d+7*DAY,side='left')
    future=np.zeros(nusers,dtype=bool)
    future[indices[cursor:right]]=True
    counts=snapshot_counts(last,future,d)
    assert np.all(counts[:,1]<=counts[:,0])
    assert np.all(counts[:,3::2]<=counts[:,2::2])
    assert np.all(np.diff(counts[:,2::2],axis=1)>=0)
    assert np.all(np.diff(counts[:,3::2],axis=1)>=0)
    per_user+=counts
    total=counts.sum(axis=0,dtype=np.int64)
    if date.weekday()==0:
        weekly_per_user+=counts
    month=date.strftime('%Y-%m')
    monthly.setdefault(month,np.zeros(counts.shape[1],dtype=np.int64))
    monthly[month]+=total
    eligible=np.isfinite(last)
    age=(d-last)/DAY
    # Exact disjoint groups matching activity windows: (0,7], (7,14], ... .
    group=np.searchsorted(WINDOWS,age,side='left')
    for i in range(6):
        mask=eligible & (group==i)
        recency_counts[i,0]+=mask.sum()
        recency_counts[i,1]+=(mask & future).sum()
    daily_rows.append({'date':date.date().isoformat(),'eligible_user_dates':int(total[0]),
                       'future_buyers':int(total[1]),
                       **{f'active_{w}d':int(total[2+2*i]) for i,w in enumerate(WINDOWS)},
                       **{f'future_active_{w}d':int(total[3+2*i]) for i,w in enumerate(WINDOWS)}})
    date+=timedelta(days=1)

aggregate=per_user.sum(axis=0,dtype=np.int64)
point=metrics(aggregate)
# User-cluster bootstrap: the entire time history of a sampled user is carried
# together. Dates are held fixed; this is not uncertainty over calendar shocks.
rng=np.random.default_rng(20261221)
B=500
valid_user=per_user[:,0]>0
cluster=per_user[valid_user].astype(float)
nclusters=len(cluster)
prob=np.full(nclusters,1/nclusters)
boot={name:[] for name in point}
for begin in range(0,B,20):
    weights=rng.multinomial(nclusters,prob,size=min(20,B-begin))
    sampled=weights @ cluster
    m=metrics(sampled)
    for name in boot:boot[name].append(m[name])
boot={name:np.concatenate(values) for name,values in boot.items()}

summary=[]
for i,w in enumerate(WINDOWS):
    row={'window_days':int(w),'eligible_user_dates':int(aggregate[0]),
         'future_buyer_user_dates':int(aggregate[1]),
         'active_user_dates':int(aggregate[2+2*i]),
         'future_buyer_active_user_dates':int(aggregate[3+2*i])}
    for name in point:
        row[name]=float(point[name][i])
        lo,hi=np.nanpercentile(boot[name][:,i],[2.5,97.5])
        row[f'{name}_ci_low']=float(lo);row[f'{name}_ci_high']=float(hi)
    summary.append(row)

period_rows=[]
for label,total in list(monthly.items())+[('monday_snapshots_only',weekly_per_user.sum(axis=0,dtype=np.int64))]:
    m=metrics(total)
    for i,w in enumerate(WINDOWS):
        period_rows.append({'period':label,'window_days':int(w),
                            'eligible_user_dates':int(total[0]),'future_buyer_user_dates':int(total[1]),
                            **{name:float(values[i]) for name,values in m.items()}})

paired=[]
for comparator in [14,28]:
    j=int(np.flatnonzero(WINDOWS==comparator)[0]);i=2
    for name in ['active_purchase_probability','recall','active_share','f1','youden_j']:
        delta=boot[name][:,i]-boot[name][:,j]
        lo,hi=np.percentile(delta,[2.5,97.5])
        paired.append({'comparison':f'21_minus_{comparator}_days','metric':name,
                       'difference':float(point[name][i]-point[name][j]),
                       'ci_low':float(lo),'ci_high':float(hi)})

recency=[]
for i,label in enumerate(['0–7','7–14','14–21','21–28','28–35','35+']):
    n,y=recency_counts[i]
    recency.append({'days_since_last_purchase':label,'user_dates':int(n),
                    'future_buyer_user_dates':int(y),'purchase_probability_next_7d':float(y/n)})
assert recency_counts[:,0].sum()==aggregate[0]
assert recency_counts[:,1].sum()==aggregate[1]

metadata={
 'windows_days':WINDOWS.tolist(),'future_window_days':7,
 'first_snapshot_utc':start.isoformat(),'last_snapshot_utc':daily_rows[-1]['date'],
 'snapshots':len(daily_rows),'known_buyers_all_history':nusers,
 'distinct_eligible_buyers':int(valid_user.sum()),
 'eligible_user_dates':int(aggregate[0]),'future_buyer_user_dates':int(aggregate[1]),
 'bootstrap_user_clusters':nclusters,'bootstrap_replicates':B,'bootstrap_seed':20261221,
 'definition':'At midnight D, previously observed positive-price buyers only. Active if a positive-price purchase is in [D-W days,D); target is any positive-price purchase in [D,D+7 days). 35-day warmup for identical observation dates. Binary existence ignores duplicate item lines; no session ID or inferred order required.',
 'limitations':['First observed buyer is not a known registration date.',
 'No claim of a blind holdout: all months have been inspected before.',
 'Bootstrap clusters users, conditioning on these dates; monthly variation is shown separately.',
 'Daily future windows overlap; user clustering preserves within-user dependence.',
 'Unknown unobserved visits, actual orders and calendar-dependent censoring are not corrected.',
 'Larger windows mechanically increase recall and group size; statistical significance does not define business optimality.'],
}
pl.DataFrame(summary).write_csv(OUT/'summary.csv')
pl.DataFrame(period_rows).write_csv(OUT/'periods.csv')
pl.DataFrame(paired).write_csv(OUT/'paired_differences.csv')
pl.DataFrame(recency).write_csv(OUT/'recency_bins.csv')
pl.DataFrame(daily_rows).write_csv(OUT/'daily_counts.csv')
(OUT/'results.json').write_text(json.dumps({'metadata':metadata,'summary':summary,
 'periods':period_rows,'paired_differences':paired,'recency_bins':recency},ensure_ascii=False,indent=2))
print(json.dumps({'metadata':metadata,'summary':[{k:r[k] for k in ['window_days',
 'active_purchase_probability','inactive_purchase_probability','lift','recall','active_share','f1','youden_j']} for r in summary],
 'recency_bins':recency},ensure_ascii=False,indent=2))
