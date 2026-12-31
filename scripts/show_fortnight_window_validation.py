"""Pool user/date confusion counts inside 14-day blocks, then apply all-block J rule."""
import csv,json,math,argparse
from pathlib import Path
from datetime import date,timedelta
from render_cart_buy_validation import Scripts
ROOT=Path(__file__).resolve().parents[1]
parser_args=argparse.ArgumentParser()
parser_args.add_argument('--clean-unique',action='store_true')
parser_args.add_argument('--horizon',type=int,choices=[7,14],default=14)
args=parser_args.parse_args()
artifact_name='fortnight_window_validation_unique' if args.clean_unique else 'fortnight_window_validation'
if args.horizon!=14:artifact_name+=f'_h{args.horizon}'
OUT=ROOT/'notebooks/purchase_return_analysis'/artifact_name
raw=list(csv.DictReader((OUT/f'daily_scores_h{args.horizon}.csv').open()))
origin=min(date.fromisoformat(r['date']) for r in raw)
counts={};block_dates={}
for r in raw:
    d=date.fromisoformat(r['date']);k=(d-origin).days//14+1;w=int(r['window_days'])
    block_dates.setdefault(k,set()).add(d)
    v=counts.setdefault((k,w),[0,0,0,0])
    for i,name in enumerate(['eligible_user_dates','future_buyer_user_dates','active_user_dates','future_buyer_active_user_dates']):v[i]+=int(r[name])
curves=[];blocks=[]
for k in sorted(block_dates):
    rr=[]
    for w in range(1,91):
        n,p,a,tp=counts[k,w]
        tpr=tp/p;fpr=(a-tp)/(n-p);j=tpr-fpr
        rr.append(dict(block=k,window_days=w,eligible_user_dates=n,future_buyer_user_dates=p,
            active_user_dates=a,future_buyer_active_user_dates=tp,tpr=tpr,fpr=fpr,youden_j=j))
    best=max(rr,key=lambda r:r['youden_j']);mx=best['youden_j']
    assert mx>0,'A block has no positive maximum; normalization would be undefined.'
    near=[r['window_days'] for r in rr if r['youden_j']>=.95*mx]
    ranges=[]
    for w in near:
        if ranges and w==ranges[-1][1]+1:ranges[-1][1]=w
        else:ranges.append([w,w])
    ds=sorted(block_dates[k])
    for r in rr:r['share_of_block_max']=r['youden_j']/mx
    blocks.append(dict(block=k,start=ds[0].isoformat(),end=ds[-1].isoformat(),snapshot_days=len(ds),
        full_block=len(ds)==14,best_window_days=best['window_days'],max_j=mx,
        allowed_windows_95pct=near,allowed_ranges_95pct=ranges,w31_share=rr[30]['share_of_block_max']))
    curves.extend(rr)
common=set(range(1,91));common_full=set(range(1,91))
for b in blocks:
    common&=set(b['allowed_windows_95pct'])
    if b['full_block']:common_full&=set(b['allowed_windows_95pct'])
assert len(blocks)==10 and sum(b['snapshot_days'] for b in blocks)==137
assert sum(b['full_block'] for b in blocks)==9
# Dates partitioned exactly once. Complete future horizon preserved.
assert len({r['date'] for r in raw})==137
assert sum(b['snapshot_days'] for b in blocks)==len(set(r['date'] for r in raw))
result=dict(metadata=dict(horizon_days=args.horizon,windows_days=[1,90],snapshot_dates=[min(r['date'] for r in raw),max(r['date'] for r in raw)],
    threshold=.95,aggregation='Sum TP, FP, FN, TN within each block; calculate pooled TPR-FPR, exactly as for previous two periods.',
    event_rule='Positive-price purchase; observed known buyers before each midnight UTC D. No source event removed.',
    last_block_partial=True,early_history_caution='Early blocks contain only recently observed buyers; large W can classify everyone active, J=0. This restricts generalization.'),
    blocks=blocks,curves=curves,common_allowed_windows=sorted(common),common_allowed_full_blocks=sorted(common_full),
    selected_window=min(common) if common else None)
(OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
with (OUT/'block_scores.csv').open('w',newline='') as f:
    wr=csv.DictWriter(f,fieldnames=list(curves[0]));wr.writeheader();wr.writerows(curves)
with (OUT/'block_summary.csv').open('w',newline='') as f:
    wr=csv.DictWriter(f,fieldnames=list(blocks[0]));wr.writeheader();wr.writerows(blocks)
labels=[f"{b['block']}. {b['start']} — {b['end']} ({b['snapshot_days']} дн.)" for b in blocks]
z=[[r['share_of_block_max']*100 for r in curves if r['block']==b['block']] for b in blocks]
fig=dict(data=[dict(type='heatmap',x=list(range(1,91)),y=labels,z=z,zmin=0,zmax=100,
    colorscale=[[0,'#eeeeee'],[.949999,'#eeeeee'],[.95,'#b8e4d4'],[1,'#006d57']],
    colorbar=dict(title=dict(text='% максимума<br>своего блока')),
    hovertemplate='%{y}<br>W: %{x} суток<br>% максимума J: %{z:.2f}%<extra></extra>')],
    layout=dict(title=dict(text=f'J по 10 последовательным двухнедельным блокам<br><sup>Зелёные клетки: ≥95% максимума своего блока. Последний блок - 11 дней. H={args.horizon} суток.</sup>'),
        width=1250,height=650,xaxis=dict(title=dict(text='W — окно покупательской активности, суток')),
        yaxis=dict(type='category',autorange='reversed'),margin=dict(l=350,t=120)),config=dict(responsive=True))
colors=['#636EFA','#EF553B','#00A878','#AB63FA','#FFA15A','#19D3F3','#FF6692','#B6E880','#FF97FF','#FECB52']
fig2=dict(data=[dict(type='scatter',mode='lines',name=labels[i],x=list(range(1,91)),
    y=[r['youden_j'] for r in curves if r['block']==b['block']],line=dict(color=colors[i]),
    hovertemplate='W=%{x}<br>J=%{y:.4f}<extra>%{fullData.name}</extra>') for i,b in enumerate(blocks)],
    layout=dict(title=dict(text='Абсолютные J_k(W) каждого блока'),width=1250,height=650,
        xaxis=dict(title=dict(text='W, суток')),yaxis=dict(title=dict(text='J_k(W)')),
        legend=dict(orientation='h',y=-.2),margin=dict(b=180),hovermode='x unified'),config=dict(responsive=True))
for name,f in [('normalized_blocks',fig),('block_curves',fig2)]:
    (OUT/f'{name}.plotly.json').write_text(json.dumps(f,ensure_ascii=False))
parser=Scripts();parser.feed((ROOT/'notebooks/purchase_return_analysis/daily_repeat_increment.html').read_text());bundle=max(parser.scripts,key=len)
html='<!doctype html><meta charset="utf-8"><title>10 блоков</title><script>'+bundle+'</script>'
for i,f in enumerate([fig,fig2]):html+=f'<div id="p{i}"></div><script>Plotly.newPlot("p{i}",'+json.dumps(f['data'],ensure_ascii=False)+','+json.dumps(f['layout'],ensure_ascii=False)+',{responsive:true});</script>'
(OUT/'ten_blocks.html').write_text(html)
def fmt(ranges):return ', '.join(str(a) if a==b else f'{a}–{b}' for a,b in ranges)
lines=['# J по десяти последовательным двухнедельным блокам\n',
f'Сохраняются исходные положительные покупки. Для каждого среза D классификация: был purchase в [D−W,D); целевой исход: будет purchase в [D,D+{args.horizon}). Популяция — ранее наблюдавшиеся покупатели. Сессии и SKU не ограничивают связь. W=1..90 целых суток.\n',
'## Блоки\n',
('137 дат срезов: 02.10.2019–15.02.2020; 9 полных блоков по 14 дней и последний 11 дней. При H=7 даты сохранены ровно как для H=14, чтобы изменить только горизонт цели. Поздние дополнительные даты не включены.\n' if args.horizon==7 else '137 доступных дат срезов: 02.10.2019–15.02.2020. Первого октября нет наблюдаемой предыстории; последние 14 суток оставлены для будущего. 9 полных блоков и последний 11 дней.\n'),
'Внутри каждого блока суммируются TP, FP, FN, TN по датам, затем рассчитывается J_k(W)=TPR_k(W)−FPR_k(W). Это тот же принцип, что прежде для двух периодов; не среднее ежедневных J. Пользователи и будущие окна повторяются, поэтому блоки не являются независимыми выборками.\n',
'| Блок | Даты | Срезов | Лучшее W | Макс. J | W с ≥95% максимума |\n|---|---|---:|---:|---:|---|\n']
for b in blocks:lines.append(f"| {b['block']} | {b['start']}–{b['end']} | {b['snapshot_days']} | {b['best_window_days']} | {b['max_j']:.4f} | {fmt(b['allowed_ranges_95pct'])} |\n")
lines+=['\n## Общее правило\n',
'Ищем минимальное W, удовлетворяющее J_k(W)/max_v J_k(v) ≥ 0,95 для каждого k=1..10. 95% — выбранный допуск потери качества, не доверительный интервал.\n',
f"Общее пересечение для всех десяти блоков: {sorted(common)}. Только для девяти полных блоков: {sorted(common_full)}.\n",
'Если пересечение пустое, выбранного W по этой формуле не существует. Нельзя усреднять блоковые оптимумы или объявлять 31 день решением исходного условия.\n',
'## Ограничения\n',
f'Начальные блоки имеют короткую наблюдаемую предысторию и ограниченный состав ранее наблюдавшихся покупателей: для большого W почти все оказываются активными, J стремится к нулю. Поэтому строгий общий порог может не существовать и из-за календарного поведения, и из-за ограниченного наблюдения. Чтобы убрать первые 90 суток и сохранить десять полноценных блоков после прогрева, нужна более длинная история. Пики и праздники в этом расчёте сохранены, чтобы не создавать дыр в последовательных блоках. Будущие окна соседних блоков также пересекаются. Критерий описывает прогнозное разделение, не финансовый оптимум и не скорость обнаружения просадки.\n']
(OUT/'README.md').write_text('\n'.join(lines))
if args.clean_unique:
    for _fig in [fig,fig2]:
        _fig['layout']['title']['text']+=' — после unique()'
    # Re-save labeled figures and standalone HTML after changing the titles.
    html='<!doctype html><meta charset="utf-8"><title>10 блоков после unique</title><script>'+bundle+'</script>'
    for _i,(_name,_fig) in enumerate([('normalized_blocks',fig),('block_curves',fig2)]):
        (OUT/f'{_name}.plotly.json').write_text(json.dumps(_fig,ensure_ascii=False))
        html+=f'<div id="p{_i}"></div><script>Plotly.newPlot("p{_i}",'+json.dumps(_fig['data'],ensure_ascii=False)+','+json.dumps(_fig['layout'],ensure_ascii=False)+',{responsive:true});</script>'
    (OUT/'ten_blocks.html').write_text(html)
    audit=json.loads((OUT/'purchase_cleaning_audit.json').read_text())
    original=json.loads((ROOT/'notebooks/purchase_return_analysis/fortnight_window_validation/results.json').read_text())
    assert len(original['curves'])==len(curves)
    for _a,_b in zip(original['curves'],curves):
        assert _a['block']==_b['block'] and _a['window_days']==_b['window_days']
        # Dates and activity features must be unchanged across horizons.
        for _key in ['eligible_user_dates','active_user_dates']:
            assert _a[_key]==_b[_key]
        if args.horizon==14:
            for _key in ['future_buyer_user_dates','future_buyer_active_user_dates','youden_j']:
                assert _a[_key]==_b[_key]
        else:
            assert _b['future_buyer_user_dates']<=_a['future_buyer_user_dates']
            assert _b['future_buyer_active_user_dates']<=_a['future_buyer_active_user_dates']
    result['cleaning_audit']=audit
    result['comparison_with_original']=('All 900 block/window confusion-count tables and J values identical.' if args.horizon==14 else 'H=7 on identical dates and activity features as H=14; future outcomes are nested, J recalculated.')
    (OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    _extra='\n## Повтор на выборке графика после unique()\n'
    _extra+='Фильтр сценария 1 view + 3 cart одного SKU не содержит purchase по определению и не удаляет покупки. '
    _extra+='Для покупок применена unique по всем девяти исходным полям с каноническими типами, как в Polars. '
    _extra+=f"Положительных строк purchase: {sum(x['positive_purchase_rows_before'] for x in audit):,} → {sum(x['positive_purchase_rows_after'] for x in audit):,}. "
    _extra+='В каждом месяце отдельно проверено равенство множеств (user_id, время покупки) до и после очистки. '
    _extra+=('После повторного расчёта все 900 таблиц численностей и J совпали с исходными. ' if args.horizon==14 else 'Для H=7 повторно рассчитаны все 900 таблиц: даты и активность совпали с H=14; будущие покупки составляют подмножество покупок за 14 суток. ')
    _extra+='Это ожидаемо: удаление копий строки не меняет ни факт покупки, ни её последнее время. '
    _extra+='Тест использует пользовательские события, из которых построен график; дневные суммы price не являются входом J.\n'
    with (OUT/'README.md').open('a') as _f:_f.write(_extra)
nbp=ROOT/'notebooks/Untitled.ipynb';nb=json.loads(nbp.read_text())
cell_id='fortnight-window-unique' if args.clean_unique else 'fortnight-window'
if args.horizon!=14:cell_id+=f'-h{args.horizon}'
ids={cell_id+'-note',cell_id}
nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
source="""from pathlib import Path
import json
from IPython.display import display
fortnight_dir=Path('purchase_return_analysis/fortnight_window_validation')
for name in ['normalized_blocks','block_curves']:
    display({'application/vnd.plotly.v1+json':json.loads((fortnight_dir/f'{name}.plotly.json').read_text())},raw=True)
fortnight_result=json.loads((fortnight_dir/'results.json').read_text())
for b in fortnight_result['blocks']:
    print(b['block'],b['start'],b['end'],'дней:',b['snapshot_days'],'лучшее W:',b['best_window_days'],'диапазоны 95%:',b['allowed_ranges_95pct'])
print('Общее пересечение:',fortnight_result['common_allowed_windows'])
print('Пересечение только полных блоков:',fortnight_result['common_allowed_full_blocks'])
"""
source=source.replace('purchase_return_analysis/fortnight_window_validation',f'purchase_return_analysis/{artifact_name}')
nb['cells'].extend([dict(cell_type='markdown',id=cell_id+'-note',metadata={},source=[
    f'### J по 10 последовательным двухнедельным блокам: H={args.horizon}'+(' — после unique()' if args.clean_unique else '')+'\n',
    '9 полных блоков по 14 дней + последний 11 дней. В каждом блоке суммируем численности по датам, ',
    'считаем J_k(W), нормируем на максимум своего блока и ищем общее W с ≥95% всех максимумов. ',
    f'H={args.horizon}, W=1..90. Пики и праздники сохранены. Пустое пересечение означает отсутствие решения по этому правилу.\n']),
    dict(cell_type='code',id=cell_id,metadata={},execution_count=None,source=source.splitlines(keepends=True),outputs=[dict(output_type='display_data',data={'application/vnd.plotly.v1+json':f},metadata={}) for f in [fig,fig2]])])
nbp.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print(json.dumps(dict(blocks=blocks,common=sorted(common),common_full=sorted(common_full)),ensure_ascii=False,indent=2))
