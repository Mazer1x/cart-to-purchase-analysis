"""Per-date activity-window sensitivity to explicitly marked special periods.
No purchase is deleted. This is not a causal campaign correction.
"""
import csv,json,math
from pathlib import Path
from datetime import date,timedelta
from statistics import mean,median
from render_cart_buy_validation import Scripts
ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'notebooks/purchase_return_analysis/purchase_window_selection'
OUT=ROOT/'notebooks/purchase_return_analysis/special_date_sensitivity';OUT.mkdir(parents=True,exist_ok=True)
raw=list(csv.DictReader((SRC/'daily_scores_h14.csv').open()))
fields=['window_days','eligible_user_dates','future_buyer_user_dates','active_user_dates','future_buyer_active_user_dates']
for r in raw:
    for k in fields:r[k]=int(r[k])
    for k in ['youden_j','balanced_accuracy','active_purchase_probability','inactive_purchase_probability','recall','active_share']:r[k]=float(r[k])
bydate={}
for r in raw:bydate.setdefault(r['date'],[]).append(r)
for v in bydate.values():v.sort(key=lambda r:r['window_days'])
periods=[dict(label='Ноябрьский пик 7–8',start='2019-11-07',end='2019-11-08',kind='peak'),
 dict(label='Ноябрьские сниженные цены / пик 21–24',start='2019-11-21',end='2019-11-24',kind='peak'),
 dict(label='Ноябрьские сниженные цены / пик 28–30',start='2019-11-28',end='2019-11-30',kind='peak'),
 dict(label='Новогодний спад: рабочая разметка',start='2019-12-25',end='2020-01-05',kind='holiday'),
 dict(label='Январский пик 27–28: причина не подтверждена',start='2020-01-27',end='2020-01-28',kind='peak')]
def overlaps(d,p,lookback=0):
    # Whole marked UTC dates; half-open feature/future union [D-lookback,D+14).
    return d-timedelta(days=lookback)<date.fromisoformat(p['end'])+timedelta(days=1) and d+timedelta(days=14)>date.fromisoformat(p['start'])
def in_day(d,p):return date.fromisoformat(p['start'])<=d<=date.fromisoformat(p['end'])
def keep(ds,scenario):
    d=date.fromisoformat(ds)
    if scenario=='all':return True
    if scenario=='snapshot_only':return not any(in_day(d,p) for p in periods)
    ps=[p for p in periods if scenario=='future_all' or (scenario=='future_peaks' and p['kind']=='peak') or (scenario=='future_holiday' and p['kind']=='holiday')]
    return not any(overlaps(d,p) for p in ps)
labels={'all':'Все даты','snapshot_only':'Исключена только дата среза (неполная проверка)',
 'future_peaks':'Будущее H=14 без отмеченных пиков','future_holiday':'Будущее H=14 без новогоднего спада',
 'future_all':'Будущее H=14 без всех отмеченных периодов'}
curves=[];summaries=[]
for sc in labels:
    dates=[d for d in sorted(bydate) if keep(d,sc)]
    assert dates
    rr=[]
    for w in range(1,91):
        rows=[bydate[d][w-1] for d in dates]
        js=[x['youden_j'] for x in rows]
        n=sum(x['eligible_user_dates'] for x in rows);p=sum(x['future_buyer_user_dates'] for x in rows)
        a=sum(x['active_user_dates'] for x in rows);tp=sum(x['future_buyer_active_user_dates'] for x in rows)
        pooled=tp/p-(a-tp)/(n-p)
        rr.append(dict(scenario=sc,window_days=w,snapshots=len(rows),mean_daily_j=mean(js),median_daily_j=median(js),
            pooled_j=pooled,active_purchase_probability=tp/a,inactive_purchase_probability=(p-tp)/(n-a) if n>a else None,
            recall=tp/p,active_share=a/n))
    best=max(rr,key=lambda x:x['mean_daily_j']);short=next(x for x in rr if x['mean_daily_j']>=.95*best['mean_daily_j'])
    curves.extend(rr)
    streaks=[]
    for ds in dates:
        d=date.fromisoformat(ds)
        if streaks and d==streaks[-1][-1]+timedelta(days=1):streaks[-1].append(d)
        else:streaks.append([d])
    summaries.append(dict(scenario=sc,label=labels[sc],snapshots=len(dates),
        contiguous_blocks=[dict(start=x[0].isoformat(),end=x[-1].isoformat(),days=len(x)) for x in streaks],
        best_mean_daily_j_window=best['window_days'],best_mean_daily_j=best['mean_daily_j'],
        shortest_95pct_window=short['window_days'],
        w31=rr[30],dates=dates))
strict_counts=[]
for w in range(1,91):
    strict_counts.append(dict(window_days=w,snapshots_without_special_past_or_future=sum(
        not any(overlaps(date.fromisoformat(d),p,lookback=w) for p in periods) for d in bydate)))
daily=[]
for ds,rr in sorted(bydate.items()):
    best=max(rr,key=lambda x:x['youden_j']);short=next(x for x in rr if x['youden_j']>=.95*best['youden_j'])
    daily.append(dict(date=ds,best_window_days=best['window_days'],shortest_95pct_window=short['window_days'],
        best_j=best['youden_j'],w31_j=rr[30]['youden_j'],retained_future_all=keep(ds,'future_all')))
meta=dict(horizon_days=14,windows_days=[1,90],snapshot_dates=[min(bydate),max(bydate)],
    special_periods=periods,history_preserved=True,
    interpretation='Daily J calculated first, dates weighted equally in mean_daily_j. Every W uses identical dates within each scenario.',
    limitations=['Dates are an explicit sensitivity scenario, not confirmed campaign labels.',
    'Past actual purchases are retained to avoid artificial inactivity; special-period influence on history remains.',
    'Excluding both past W=31 and future H=14 leaves no fully ordinary snapshots with this marking.',
    'Adjacent dates and future windows overlap; snapshot counts are not independent sample sizes.',
    'The score is predictive separation, not speed/noise control of the active-customer metric.',
    'Best W and 95% tolerance are descriptive exploratory results, not independently validated optima.'])
result=dict(metadata=meta,summaries=summaries,curves=curves,daily=daily,strict_counts=strict_counts)
(OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
for name,rows in [('curves',curves),('daily_optima',daily),('strict_coverage',strict_counts)]:
    with (OUT/f'{name}.csv').open('w',newline='') as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0]));wr.writeheader();wr.writerows(rows)
# Offline interactive figures, bundle already available locally.
traces=[]
for sc,color in [('all','#636EFA'),('future_peaks','#EF553B'),('future_holiday','#AB63FA'),('future_all','#00A878')]:
    rr=[r for r in curves if r['scenario']==sc]
    traces.append(dict(type='scatter',mode='lines',name=labels[sc],x=[x['window_days'] for x in rr],y=[x['mean_daily_j'] for x in rr],line=dict(color=color),hovertemplate='W=%{x} суток<br>Средний дневной J=%{y:.4f}<extra>%{fullData.name}</extra>'))
fig=dict(data=traces,layout=dict(title=dict(text='Выбор окна: чувствительность к особым датам<br><sup>Сначала J на каждой дате, затем среднее с равным весом дат; события из истории не удалены</sup>'),
    width=1150,height=650,xaxis=dict(title=dict(text='Окно активности W, суток')),yaxis=dict(title=dict(text='Средний ежедневный J')),
    legend=dict(orientation='h',y=-.2),margin=dict(b=140),hovermode='x unified'),config=dict(responsive=True))
fig2=dict(data=[dict(type='scatter',mode='markers',name='H=14 пересекает особые даты',
    x=[r['date'] for r in daily if not r['retained_future_all']],y=[r['best_window_days'] for r in daily if not r['retained_future_all']],marker=dict(color='#EF553B',size=6)),
    dict(type='scatter',mode='markers',name='H=14 без отмеченных особых дат',x=[r['date'] for r in daily if r['retained_future_all']],
         y=[r['best_window_days'] for r in daily if r['retained_future_all']],marker=dict(color='#00A878',size=7))],
    layout=dict(title=dict(text='Как меняется окно с максимальным J на каждой дате<br><sup>Это зависимые ежедневные срезы; точечный максимум может быть шумным</sup>'),
        width=1150,height=550,xaxis=dict(title=dict(text='Дата среза D')),yaxis=dict(title=dict(text='W с максимальным дневным J, суток')),
        legend=dict(orientation='h',y=-.2)),config=dict(responsive=True))
for name,f in [('sensitivity',fig),('daily_optima',fig2)]:
    (OUT/f'{name}.plotly.json').write_text(json.dumps(f,ensure_ascii=False))
parser=Scripts();parser.feed((ROOT/'notebooks/purchase_return_analysis/daily_repeat_increment.html').read_text());bundle=max(parser.scripts,key=len)
html='<!doctype html><meta charset="utf-8"><title>Особые даты</title><script>'+bundle+'</script>'
for i,f in enumerate([fig,fig2]):html+=f'<div id="p{i}"></div><script>Plotly.newPlot("p{i}",'+json.dumps(f['data'],ensure_ascii=False)+','+json.dumps(f['layout'],ensure_ascii=False)+',{responsive:true});</script>'
(OUT/'sensitivity.html').write_text(html)
lines=['# Чувствительность окна активности к особым периодам\n',
'## Метод\n','Положительные покупки сохраняются в истории. Каждый день D: активность — покупка в [D−W,D), цель — покупка в [D,D+14). На каждом дне отдельно рассчитывается J=TPR−FPR. Затем J усредняется с одинаковым весом дат, без предварительного объединения в два периода. Пользователи ранее наблюдавшиеся покупатели. Все W внутри сценария сравниваются на одних датах.\n',
'Помечены следующие интервалы (обе даты включительно):\n']
for p in periods:lines.append(f"- {p['start']} — {p['end']}: {p['label']}\n")
lines+=['\nОсновной сценарий исключает дату D, если её будущие 14 суток пересекают помеченный период. Удалять только саму дату акции недостаточно: покупка в акцию влияет и на цели предшествующих дат. Исторические покупки не удаляются, иначе возникает искусственная неактивность и завышенные интервалы между покупками.\n',
'## Результаты\n','| Сценарий | Дат | W с максимумом среднего дневного J | Самое короткое W с ≥95% максимума | Средний J при W=31 |\n|---|---:|---:|---:|---:|\n']
for s in summaries:lines.append(f"| {s['label']} | {s['snapshots']} | {s['best_mean_daily_j_window']} | {s['shortest_95pct_window']} | {s['w31']['mean_daily_j']:.4f} |\n")
normal=next(s for s in summaries if s['scenario']=='future_all')
lines+=['\nОставшиеся интервалы дат срезов в основном сценарии:\n']
for b in normal['contiguous_blocks']:lines.append(f"- {b['start']} — {b['end']}: {b['days']} дат\n")
lines+=['\n## Ограничения\n','\n'.join('- '+x for x in meta['limitations']),
'\n\n95% — выбранный допуск потери среднего J, не доверительный интервал. Конкретный календарь исключений тоже выбран исследователем; изменение границ способно изменить вывод. После исключения дат сравнение относится к другому календарному составу, а не доказывает причинный эффект акций. Удалённые пики могли быть реальным спросом. Новогодняя сезонность не объявляется ошибкой логирования.\n']
(OUT/'README.md').write_text('\n'.join(lines))
nbp=ROOT/'notebooks/Untitled.ipynb';nb=json.loads(nbp.read_text());ids={'special-date-window-note','special-date-window'}
nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
source="""from pathlib import Path
import json
from IPython.display import display
special_dir = Path('purchase_return_analysis/special_date_sensitivity')
for name in ['sensitivity', 'daily_optima']:
    display({'application/vnd.plotly.v1+json': json.loads((special_dir/f'{name}.plotly.json').read_text())}, raw=True)
special_result = json.loads((special_dir/'results.json').read_text())
for s in special_result['summaries']:
    print(s['label'], 'дат:', s['snapshots'], 'максимум W:', s['best_mean_daily_j_window'], 'кратчайшее 95% W:', s['shortest_95pct_window'])
"""
nb['cells'].extend([dict(cell_type='markdown',id='special-date-window-note',metadata={},source=[
    '### Окно активности: ежедневные срезы и особые периоды\n',
    'Каждый день J считается отдельно. Сравнение средних дневных J на всех датах и без срезов с особыми датами в будущем H=14. ',
    'Покупки из предыстории сохранены; помеченные интервалы — исследовательский сценарий, не доказанные акции. ',
    'Полностью исключить влияние всех особых дат и из прошлого W=31, и из будущего H=14 здесь нельзя: не остаётся срезов.\n']),
    dict(cell_type='code',id='special-date-window',metadata={},execution_count=None,source=source.splitlines(keepends=True),outputs=[dict(output_type='display_data',data={'application/vnd.plotly.v1+json':f},metadata={}) for f in [fig,fig2]])])
nbp.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print(json.dumps(dict(summaries=[{k:s[k] for k in ['scenario','snapshots','best_mean_daily_j_window','best_mean_daily_j','shortest_95pct_window','contiguous_blocks']} for s in summaries],strict_W31=strict_counts[30]),ensure_ascii=False,indent=2))
