"""Choose buying-recency window by a prespecified responsiveness rule.
Stdlib only; source events unchanged; daily known-buyer universe.
"""
import csv,json,math,argparse
from array import array
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path
DAY=86400;WS=range(1,91);HS=[7,14]
parser=argparse.ArgumentParser()
parser.add_argument('--start-date',default='2019-11-05')
parser.add_argument('--output-dir',default='notebooks/purchase_return_analysis/purchase_window_selection')
parser.add_argument('--daily-only',action='store_true')
parser.add_argument('--daily-horizon',type=int,choices=[7,14],default=14)
parser.add_argument('--exact-nine',action='store_true')
args=parser.parse_args()
OUT=Path(args.output_dir);OUT.mkdir(parents=True,exist_ok=True)
buys=defaultdict(lambda:array('I'));base={}
def ts(s):
    day=s[:10]
    if day not in base:base[day]=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
    return base[day]+int(s[11:13])*3600+int(s[14:16])*60+int(s[17:19])
purchase_cleaning_audit=[]
for path in sorted(Path('data').glob('*.csv')):
    print('Читаю '+path.name,flush=True)
    with path.open(newline='') as f:
        reader=csv.reader(f);head=next(reader);ui,ki,ti,pi=[head.index(k) for k in ['user_id','event_type','event_time','price']]
        seen=set();raw_pairs=set();clean_pairs=set();raw_count=0;kept_count=0
        ix={name:head.index(name) for name in head}
        for row in reader:
            if row[ki]=='purchase' and row[ui] and float(row[pi])>0:
                t=ts(row[ti])
                if args.exact_nine:
                    raw_count+=1;raw_pairs.add((row[ui],t))
                    # Canonical parsed values match the chart's all-nine-column unique.
                    key=(row[ix['event_time']],row[ix['event_type']],int(row[ix['product_id']]),
                        int(row[ix['category_id']]) if row[ix['category_id']] else None,
                        row[ix['category_code']] or None,row[ix['brand']] or None,
                        float(row[ix['price']]),int(row[ix['user_id']]),row[ix['user_session']] or None)
                    if key in seen:continue
                    seen.add(key);kept_count+=1;clean_pairs.add((row[ui],t))
                buys[row[ui]].append(t)
    if args.exact_nine:
        assert raw_pairs==clean_pairs
        purchase_cleaning_audit.append(dict(file=path.name,positive_purchase_rows_before=raw_count,
            positive_purchase_rows_after=kept_count,removed_extra_copies=raw_count-kept_count,
            distinct_user_purchase_times=len(clean_pairs),raw_clean_user_time_sets_identical=True))
        print(f'Положительных purchase: {raw_count:,} → {kept_count:,}; пары user/time совпали',flush=True)
if args.exact_nine:
    (OUT/'purchase_cleaning_audit.json').write_text(json.dumps(purchase_cleaning_audit,ensure_ascii=False,indent=2))
    assert all(x['positive_purchase_rows_before']-x['positive_purchase_rows_after']==x['removed_extra_copies'] for x in purchase_cleaning_audit)
for u in buys:buys[u]=array('I',sorted(set(buys[u])))
start=ts(args.start_date+' 00:00:00 UTC');end=ts('2020-02-15 00:00:00 UTC');split=ts('2020-01-01 00:00:00 UTC')
dates=list(range(start,end+1,DAY));hist={};daily=[[[0,0] for _ in range(92)] for _ in dates]
# hist key=(training/validation/month, H), value: [known-buyer count, future-buyer count] by ceil recency days.
for num,(u,times) in enumerate(buys.items(),1):
    for z,d in enumerate(dates):
        p=bisect_left(times,d)
        if p==0:continue
        age=min(91,(d-times[p-1]+DAY-1)//DAY)
        month=datetime.fromtimestamp(d,timezone.utc).strftime('%Y-%m');period='training' if d<split else 'validation'
        daily[z][age][0]+=1
        for h in HS:
            y=int(p<len(times) and times[p]<d+h*DAY)
            if h==args.daily_horizon:daily[z][age][1]+=y
            for label in [period,month]:
                k=(label,h)
                if k not in hist:hist[k]=[[0,0] for _ in range(92)]
                hist[k][age][0]+=1;hist[k][age][1]+=y
    if num%25000==0:print(f'Проверено покупателей {num:,}',flush=True)
def scores(hh):
    n=sum(x[0] for x in hh);pos=sum(x[1] for x in hh);a=tp=0;rows=[]
    for w in WS:
        a+=hh[w][0];tp+=hh[w][1]
        recall=tp/pos if pos else math.nan
        fpr=(a-tp)/(n-pos) if n>pos else math.nan
        qa=tp/a if a else math.nan;qi=(pos-tp)/(n-a) if n>a else math.nan
        rows.append(dict(window_days=w,eligible_user_dates=n,future_buyer_user_dates=pos,active_user_dates=a,
            future_buyer_active_user_dates=tp,active_purchase_probability=qa,inactive_purchase_probability=qi,
            recall=recall,active_share=a/n,youden_j=recall-fpr,balanced_accuracy=(1+recall-fpr)/2,
            lift=qa/qi if qi and not math.isnan(qi) else None))
    return rows
# Export per-date metrics: one independent calculation for each snapshot,
# preserving the dependence of adjacent future windows in interpretation.
with (OUT/f'daily_scores_h{args.daily_horizon}.csv').open('w',newline='') as _df:
    _writer=None
    for _d,_hh in zip(dates,daily):
        for _row in scores(_hh):
            _out=dict(date=datetime.fromtimestamp(_d,timezone.utc).date().isoformat(),horizon_days=args.daily_horizon,**_row)
            if _writer is None:
                _writer=csv.DictWriter(_df,fieldnames=list(_out));_writer.writeheader()
            _writer.writerow(_out)
if args.daily_only:
    print(f'Сохранено ежедневных срезов: {len(dates)}; окон на дату: 90',flush=True)
    raise SystemExit(0)
allrows=[];by={}
for (period,h),hh in sorted(hist.items()):
    rr=scores(hh);by[period,h]=rr
    allrows.extend([dict(period=period,horizon_days=h,**x) for x in rr])
training=by['training',14];best=max(training,key=lambda x:x['youden_j'])
selected=next(x for x in training if x['youden_j']>=.95*best['youden_j'])
w=selected['window_days'];validation=by['validation',14][w-1]
validation_best=max(by['validation',14],key=lambda x:x['youden_j'])
meta=dict(primary_horizon_days=14,windows_tested_days=[1,90],training_dates=['2019-11-05','2019-12-31'],
    validation_dates=['2020-01-01','2020-02-15'],buyers_all_history=len(buys),
    rule='Smallest W preserving >=95% of maximal training Youden J. J=TPR-FPR; balanced accuracy=(1+J)/2.',
    selected_window_days=w,training_best_window_days=best['window_days'],training_best_j=best['youden_j'],
    selected_training=selected,selected_validation=validation,validation_best_for_diagnostics=validation_best,
    validation_selected_j_share_of_best=validation['youden_j']/validation_best['youden_j'],
    limitations=['Observed previously purchasing users only; features use observed last purchase before D, no unknown prehistory needed for those users.',
        'Calendar periods have already been inspected; this is temporal validation, not a blind holdout.',
        'The 95% tolerance and 14-day target are operational choices, not truths inferred from the data.',
        'Youden weights sensitivity and specificity equally; it does not encode financial costs.',
        'The rule prefers shorter windows but response to an actual demand shock has not been validated.',
        'Window selection uncertainty is not quantified; aggregate monthly stability is reported.',
        'One buyer can appear on many daily snapshots; this is not a count of independent people.'])
# Exploratory response to the shift across periods: both periods enter the
# final operational recommendation; do NOT call it independently validated.
_train=by['training',14];_later=by['validation',14]
_tm=max(x['youden_j'] for x in _train);_lm=max(x['youden_j'] for x in _later)
_rw=next(i+1 for i,(x,y) in enumerate(zip(_train,_later)) if x['youden_j']>=.95*_tm and y['youden_j']>=.95*_lm)
meta.update(recommended_window_days=_rw,
    recommendation_rule='Exploratory shortest W retaining >=95% of maximal J in BOTH periods at H=14. Both periods used; no independent validation of this final W.',
    recommended_training=_train[_rw-1],recommended_later_period=_later[_rw-1],
    recommended_training_j_share=_train[_rw-1]['youden_j']/_tm,
    recommended_later_j_share=_later[_rw-1]['youden_j']/_lm)
with (OUT/'scores.csv').open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(allrows[0]));writer.writeheader();writer.writerows(allrows)
with (OUT/'daily_active_counts.csv').open('w',newline='') as f:
    writer=csv.writer(f);writer.writerow(['date','eligible_buyers']+[f'active_{x}d' for x in sorted(set([7,14,21,28,35,w]))])
    for d,hh in zip(dates,daily):writer.writerow([datetime.fromtimestamp(d,timezone.utc).date().isoformat(),sum(x[0] for x in hh)]+[sum(x[0] for x in hh[:v+1]) for v in sorted(set([7,14,21,28,35,w]))])
(OUT/'results.json').write_text(json.dumps(dict(metadata=meta,scores=allrows),ensure_ascii=False,indent=2,allow_nan=True))
print(json.dumps(meta,ensure_ascii=False,indent=2))
