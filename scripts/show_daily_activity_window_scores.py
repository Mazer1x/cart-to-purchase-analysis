"""Show exact daily J(W), near-optimal sets, and descriptive stability. No refit."""
import csv,json,math
from pathlib import Path
from statistics import median
from render_cart_buy_validation import Scripts
ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'notebooks/purchase_return_analysis/purchase_window_selection/daily_scores_h14.csv'
OUT=ROOT/'notebooks/purchase_return_analysis/daily_window_dynamics';OUT.mkdir(parents=True,exist_ok=True)
rows=list(csv.DictReader(SRC.open()));by={}
for r in rows:
    r['window_days']=int(r['window_days']);r['youden_j']=float(r['youden_j'])
    by.setdefault(r['date'],[]).append(r)
for v in by.values():v.sort(key=lambda r:r['window_days'])
dates=sorted(by);windows=list(range(1,91));matrix=[[r['youden_j'] for r in by[d]] for d in dates]
assert len(dates)==103 and all(len(v)==90 for v in matrix)
special=json.loads((ROOT/'notebooks/purchase_return_analysis/special_date_sensitivity/results.json').read_text())
normal={x['date']:x['retained_future_all'] for x in special['daily']}
daily=[];membership=[]
for d,z in zip(dates,matrix):
    best=max(z);assert best>0
    near=[w for w,j in zip(windows,z) if j>=.95*best]
    ranges=[]
    for w in near:
        if ranges and w==ranges[-1][1]+1:ranges[-1][1]=w
        else:ranges.append([w,w])
    daily.append(dict(date=d,best_window_days=z.index(best)+1,max_j=best,
        shortest_95pct_window=min(near),longest_95pct_window=max(near),near_optimal_window_count=len(near),
        exact_95pct_ranges=ranges,j31=z[30],j31_share_of_daily_best=z[30]/best,
        w31_within_95pct=31 in near,future_without_marked_special_dates=normal[d]))
    membership.append([100*j/best for j in z])
frequency=[]
for w in windows:
    all_frequency=sum(x[w-1]>=.95*max(x) for x in matrix)/len(matrix)
    ordinary=[z for d,z in zip(dates,matrix) if normal[d]]
    frequency.append(dict(window_days=w,share_all_dates_within_95pct=all_frequency,
        share_ordinary_future_dates_within_95pct=sum(z[w-1]>=.95*max(z) for z in ordinary)/len(ordinary),
        mean_j=sum(z[w-1] for z in matrix)/len(matrix)))
def pctile(v,p):
    a=sorted(v);q=(len(a)-1)*p;i=math.floor(q);j=math.ceil(q);return a[i]+(a[j]-a[i])*(q-i)
summary=dict(snapshots=len(dates),windows=90,horizon_days=14,
    dates=[dates[0],dates[-1]],daily_best_window_median=median([x['best_window_days'] for x in daily]),
    daily_best_window_p25=pctile([x['best_window_days'] for x in daily],.25),
    daily_best_window_p75=pctile([x['best_window_days'] for x in daily],.75),
    daily_best_window_min=min(x['best_window_days'] for x in daily),daily_best_window_max=max(x['best_window_days'] for x in daily),
    daily_max_j_min=min(x['max_j'] for x in daily),daily_max_j_max=max(x['max_j'] for x in daily),
    median_near_optimal_window_count=median([x['near_optimal_window_count'] for x in daily]),
    disjoint_near_optimal_dates=sum(len(x['exact_95pct_ranges'])>1 for x in daily),
    days_w31_within_95pct=sum(x['w31_within_95pct'] for x in daily),
    share_days_w31_within_95pct=sum(x['w31_within_95pct'] for x in daily)/len(daily),
    most_frequently_near_optimal_window=max(frequency,key=lambda x:x['share_all_dates_within_95pct']),
    interpretation='Daily descriptive metrics. 95% is score tolerance, NOT confidence. Adjacent dates overlap and are dependent; no significance test or independent confirmations.',
    note='Same underlying daily outcomes as previous pooled analysis; purchases remain in history. This does not optimize the detection delay or noise of active-customer counts.')
fig1=dict(data=[dict(type='heatmap',x=windows,y=dates,z=matrix,colorscale='Viridis',
    colorbar=dict(title=dict(text='J')),
    hovertemplate='Дата среза: %{y}<br>W: %{x} суток<br>J: %{z:.4f}<extra></extra>')],
    layout=dict(title=dict(text='Ежедневные J_D(W): 103 даты × 90 окон<br><sup>Цель — покупка в следующие 14 суток; каждая строка рассчитана отдельно</sup>'),
        height=1150,width=1150,xaxis=dict(title=dict(text='Окно покупательской активности W, суток')),
        yaxis=dict(title=dict(text='Дата среза D'),type='category',autorange='reversed',nticks=26),margin=dict(l=125,t=100)),config=dict(responsive=True))
fig2=dict(data=[dict(type='heatmap',x=windows,y=dates,z=membership,zmin=80,zmax=100,
    colorscale=[[0,'#eeeeee'],[.74999,'#eeeeee'],[.75,'#b8e4d4'],[1,'#006d57']],
    colorbar=dict(title=dict(text='% дневного<br>максимума')),
    hovertemplate='Дата: %{y}<br>W: %{x} суток<br>% дневного максимума: %{z:.2f}%<extra></extra>')],
    layout=dict(title=dict(text='Какие окна близки к лучшему на каждой дате<br><sup>Зелёные клетки: J_D(W) ≥ 95% дневного максимума; серые — ниже. Это не доверительный интервал.</sup>'),
        height=1150,width=1150,xaxis=dict(title=dict(text='W, суток')),
        yaxis=dict(type='category',autorange='reversed',nticks=26),margin=dict(l=125,t=100)),config=dict(responsive=True))
# Interval segments are exact, including noncontiguous near-optimal sets.
segments_x=[];segments_y=[]
for row in daily:
    for lo,hi in row['exact_95pct_ranges']:
        segments_x.extend([row['date'],row['date'],None]);segments_y.extend([lo,hi,None])
fig3=dict(data=[dict(type='scatter',mode='lines',x=segments_x,y=segments_y,
    line=dict(color='rgba(99,110,250,.35)',width=5),name='Окна с ≥95% дневного максимума',hoverinfo='skip')],
    layout=dict(title=dict(text='Лучшее окно и диапазоны близкого качества по датам<br><sup>Вертикальные отрезки — точные диапазоны ≥95%; точки — дневные максимумы; пунктир — W=31</sup>'),
        height=600,width=1150,xaxis=dict(title=dict(text='Дата среза')),yaxis=dict(title=dict(text='W, суток'),range=[0,91]),
        legend=dict(orientation='h',y=-.22),margin=dict(b=140),
        shapes=[dict(type='line',x0=0,x1=1,xref='paper',y0=31,y1=31,yref='y',line=dict(color='gray',dash='dash'))]),config=dict(responsive=True))
for keep,label,col in [(False,'Будущие 14 суток пересекают особые даты','#EF553B'),(True,'Будущие 14 суток без отмеченных особых дат','#00A878')]:
    rr=[x for x in daily if x['future_without_marked_special_dates']==keep]
    fig3['data'].append(dict(type='scatter',mode='markers',name=label,x=[x['date'] for x in rr],y=[x['best_window_days'] for x in rr],marker=dict(color=col,size=6),
        customdata=[[x['max_j'],x['j31_share_of_daily_best']*100,x['near_optimal_window_count']] for x in rr],
        hovertemplate='Дата: %{x}<br>Лучшее W: %{y}<br>Максимальный J: %{customdata[0]:.4f}<br>W=31: %{customdata[1]:.2f}% максимума<br>Близких окон: %{customdata[2]}<extra></extra>'))
fig4=dict(data=[dict(type='scatter',mode='lines',name='Все 103 даты',x=windows,y=[x['share_all_dates_within_95pct'] for x in frequency],line=dict(color='#636EFA')),
    dict(type='scatter',mode='lines',name='37 дат без особых периодов в будущем окне',x=windows,y=[x['share_ordinary_future_dates_within_95pct'] for x in frequency],line=dict(color='#00A878'))],
    layout=dict(title=dict(text='Как часто окно близко к дневному максимуму<br><sup>Доля дат с J_D(W) ≥ 95% максимума; это частота по зависимым датам, не вероятность истинного оптимума</sup>'),
        height=550,width=1150,xaxis=dict(title=dict(text='W, суток')),yaxis=dict(title=dict(text='Доля дат'),tickformat='.0%'),
        legend=dict(orientation='h',y=-.2),margin=dict(b=110)),config=dict(responsive=True))
figures=[('daily_j',fig1),('relative_daily_j',fig2),('best_windows',fig3),('frequency',fig4)]
parser=Scripts();parser.feed((ROOT/'notebooks/purchase_return_analysis/daily_repeat_increment.html').read_text());bundle=max(parser.scripts,key=len)
html='<!doctype html><meta charset="utf-8"><title>Ежедневная динамика окон</title><script>'+bundle+'</script>'
for i,(name,fig) in enumerate(figures):
    (OUT/f'{name}.plotly.json').write_text(json.dumps(fig,ensure_ascii=False))
    html+=f'<div id="p{i}"></div><script>Plotly.newPlot("p{i}",'+json.dumps(fig['data'],ensure_ascii=False)+','+json.dumps(fig['layout'],ensure_ascii=False)+',{responsive:true});</script>'
(OUT/'daily_dynamics.html').write_text(html)
(OUT/'results.json').write_text(json.dumps(dict(summary=summary,daily=daily,frequency=frequency),ensure_ascii=False,indent=2))
for name,rr in [('daily_summary',daily),('window_frequency',frequency)]:
    with (OUT/f'{name}.csv').open('w',newline='') as f:
        wr=csv.DictWriter(f,fieldnames=list(rr[0]));wr.writeheader();wr.writerows(rr)
lines=['# Ежедневная динамика J_D(W)\n',
'Для каждого из 103 срезов 05.11.2019–15.02.2020 отдельно рассчитаны все целые W от 1 до 90. Цель: положительная покупка в следующие 14 суток. Признак: последняя положительная покупка строго до D попадает в [D−W,D). Популяция — ранее наблюдавшиеся покупатели. Предыстория сохранена; никаких покупок из отмеченных дат не удалено.\n',
'J = доля признанных активными среди будущих покупателей минус доля признанных активными среди тех, кто не купит.\n',
f"Медиана дневного лучшего W: {summary['daily_best_window_median']}; межквартильный диапазон {summary['daily_best_window_p25']}–{summary['daily_best_window_p75']}; минимум–максимум {summary['daily_best_window_min']}–{summary['daily_best_window_max']}.\n",
f"Медианное количество окон в пределах 5% от дневного максимума: {summary['median_near_optimal_window_count']}. Дат с несколькими несвязными диапазонами: {summary['disjoint_near_optimal_dates']}.\n",
f"W=31 попадает в такие диапазоны на {summary['days_w31_within_95pct']} из {summary['snapshots']} дат ({summary['share_days_w31_within_95pct']:.2%}).\n",
'Порог 95% — допуск на потерю J, не доверительный интервал. На графике диапазонов показаны точные отрезки допустимых целых W, без заполнения разрывов. Распределение максимумов не является доверительным интервалом для оптимального W.\n',
'Цвет точек показывает пересечение будущего окна с ранее помеченными особыми датами. Такие метки не доказывают причину различий. Подробный календарь — special_date_sensitivity/README.md.\n',
'Соседние даты перекрываются будущими окнами и повторяют пользователей: это не 103 независимые проверки. Максимумы могут быть шумными, а выбор конкретного W по тем же датам не является независимой валидацией. Динамика J оценивает прогнозное разделение, а не скорость обнаружения просадки самого числа активных покупателей.\n']
(OUT/'README.md').write_text('\n'.join(lines))
nbp=ROOT/'notebooks/Untitled.ipynb';nb=json.loads(nbp.read_text());ids={'daily-window-dynamics-note','daily-window-dynamics'}
nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
source="""from pathlib import Path
import json
from IPython.display import display
daily_window_dir = Path('purchase_return_analysis/daily_window_dynamics')
for chart in ['daily_j', 'relative_daily_j', 'best_windows', 'frequency']:
    display({'application/vnd.plotly.v1+json': json.loads((daily_window_dir/f'{chart}.plotly.json').read_text())}, raw=True)
print(json.dumps(json.loads((daily_window_dir/'results.json').read_text())['summary'], ensure_ascii=False, indent=2))
"""
nb['cells'].extend([dict(cell_type='markdown',id='daily-window-dynamics-note',metadata={},source=[
    '### Полная ежедневная динамика J_D(W): 103 даты × 90 окон\n',
    'Четыре графика: абсолютный J; доля дневного максимума; лучшее W и точные диапазоны ≥95%; ',
    'частота близости каждого W к дневному максимуму. 95% — допуск, не доверительный интервал. ',
    'Даты зависимы; пользователи и будущие 14-дневные окна повторяются.\n']),
    dict(cell_type='code',id='daily-window-dynamics',metadata={},execution_count=None,source=source.splitlines(keepends=True),outputs=[dict(output_type='display_data',data={'application/vnd.plotly.v1+json':fig},metadata={}) for _,fig in figures]+[dict(output_type='stream',name='stdout',text=[json.dumps(summary,ensure_ascii=False,indent=2)+'\n'])])])
nbp.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print(json.dumps(summary,ensure_ascii=False,indent=2))
