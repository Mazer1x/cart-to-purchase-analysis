"""Clean purchase activity: block L x forecast H x recency W, all in 7/14/21/28 days.
Dependency-free, no source changes. Pool confusion counts within each block.
"""
import csv,json,math,html
from pathlib import Path
from datetime import datetime,timezone
from collections import defaultdict
from array import array
from bisect import bisect_left
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'notebooks/purchase_return_analysis/window_grid_7_14_21_28';OUT.mkdir(parents=True,exist_ok=True)
DAY=86400;WS=[7,14,21,28];HS=[7,14,21,28];LS=[7,14,21,28];THRESHOLD=.95
buys=defaultdict(lambda:array('I'));base={};audit=[]
def stamp(s):
    day=s[:10]
    if day not in base:base[day]=int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
    return base[day]+int(s[11:13])*3600+int(s[14:16])*60+int(s[17:19])
for path in sorted((ROOT/'data').glob('*.csv')):
    print('Читаю '+path.name,flush=True);seen=set();before=set();after=set();n=0
    with path.open(newline='') as f:
        reader=csv.reader(f);head=next(reader);ix={k:head.index(k) for k in head}
        ui,ki,ti,pi=[ix[k] for k in ['user_id','event_type','event_time','price']]
        for row in reader:
            if row[ki]!='purchase' or not row[ui] or not float(row[pi])>0:continue
            n+=1;t=stamp(row[ti]);before.add((row[ui],t))
            key=(row[ti],row[ki],int(row[ix['product_id']]),int(row[ix['category_id']]) if row[ix['category_id']] else None,
                 row[ix['category_code']] or None,row[ix['brand']] or None,float(row[pi]),int(row[ui]),row[ix['user_session']] or None)
            if key in seen:continue
            seen.add(key);after.add((row[ui],t));buys[row[ui]].append(t)
    assert before==after
    audit.append(dict(file=path.name,positive_purchase_rows_before=n,positive_purchase_rows_after=len(seen),removed_exact_copies=n-len(seen),user_timestamp_sets_identical=True))
    print(f'purchase > 0: {n:,} → {len(seen):,}',flush=True)
for u in buys:buys[u]=array('I',sorted(set(buys[u])))
start=stamp('2019-10-02 00:00:00 UTC');end=stamp('2020-02-01 00:00:00 UTC')
dates=list(range(start,end+1,DAY));N=len(dates)
# Five recency strata: (0,7], (7,14], (14,21], (21,28], (28,inf).
# Stats per stratum: eligible counts, Y_H7, Y_H14, Y_H21, Y_H28.
daily=[[[0]*5 for _ in range(5)] for _ in dates]
for num,(u,times) in enumerate(buys.items(),1):
    for z,d in enumerate(dates):
        p=bisect_left(times,d)
        if p==0:continue
        age=d-times[p-1]
        g=next((i for i,w in enumerate(WS) if age<=w*DAY),4)
        v=daily[z][g];v[0]+=1
        next_buy=times[p] if p<len(times) else math.inf
        for j,h in enumerate(HS,1):v[j]+=int(next_buy<d+h*DAY)
    if num%25000==0:print(f'Проверено пользователей {num:,}',flush=True)
# Boundary checks for activity and future outcomes.
assert next(i for i,w in enumerate(WS) if 14*DAY<=w*DAY)==1
assert next(i for i,w in enumerate(WS) if 14*DAY+1<=w*DAY)==2
for h in HS:
    t=[99,100,100+h*DAY-1,100+h*DAY]
    assert t[bisect_left(t,100):bisect_left(t,100+h*DAY)]==[100,100+h*DAY-1]
for dd in daily:
    for stratum in dd:
        assert 0<=stratum[1]<=stratum[2]<=stratum[3]<=stratum[4]<=stratum[0]
scores=[];choices=[];summaries=[]
for length in LS:
    block_hist=[]
    for z,v in enumerate(daily):
        k=z//length
        if len(block_hist)<=k:block_hist.append([[0]*5 for _ in range(5)])
        for g in range(5):
            for i in range(5):block_hist[k][g][i]+=v[g][i]
    for k,hh in enumerate(block_hist):
        ds=dates[k*length:min((k+1)*length,N)];n=sum(v[0] for v in hh)
        for j,h in enumerate(HS,1):
            positives=sum(v[j] for v in hh);a=tp=0;rows=[]
            for i,w in enumerate(WS):
                a+=hh[i][0];tp+=hh[i][j];fp=a-tp;fn=positives-tp;tn=n-positives-fp
                tpr=tp/positives if positives else None;fpr=fp/(n-positives) if n>positives else None
                score=tpr-fpr if tpr is not None and fpr is not None else None
                row=dict(block_days=length,block_number=k+1,block_start=datetime.fromtimestamp(ds[0],timezone.utc).date().isoformat(),
                    block_end=datetime.fromtimestamp(ds[-1],timezone.utc).date().isoformat(),snapshot_days=len(ds),full_block=len(ds)==length,
                    horizon_days=h,window_days=w,tp=tp,fp=fp,fn=fn,tn=tn,tpr=tpr,fpr=fpr,youden_j=score)
                rows.append(row)
            valid=[r['youden_j'] for r in rows if r['youden_j'] is not None];mx=max(valid) if valid else None
            informative=mx is not None and mx>1e-12
            allowed=[r['window_days'] for r in rows if informative and r['youden_j']>=THRESHOLD*mx]
            for r in rows:
                r['relative_j']=r['youden_j']/mx if informative and r['youden_j'] is not None else None
                r['allowed_95pct']=r['window_days'] in allowed;scores.append(r)
            choices.append(dict(block_days=length,block_number=k+1,block_start=rows[0]['block_start'],block_end=rows[0]['block_end'],
                snapshot_days=len(ds),full_block=len(ds)==length,horizon_days=h,max_j=mx,
                status='informative' if informative else 'no_positive_separation',
                best_windows=[r['window_days'] for r in rows if r['youden_j']==mx] if informative else [],allowed_windows=allowed))
    for h in HS:
        rr=[r for r in choices if r['block_days']==length and r['horizon_days']==h]
        positive=[r for r in rr if r['status']=='informative'];common=set(WS)
        for r in positive:common&=set(r['allowed_windows'])
        if not positive:common=set()
        full=[r for r in positive if r['full_block']];common_full=set(WS)
        for r in full:common_full&=set(r['allowed_windows'])
        if not full:common_full=set()
        summaries.append(dict(block_days=length,horizon_days=h,blocks=len(rr),informative_blocks=len(positive),
            noninformative_blocks=len(rr)-len(positive),common_windows_in_informative_blocks=sorted(common),common_windows_in_full_informative_blocks=sorted(common_full),
            all_blocks_rule_defined=len(positive)==len(rr)))
# Independently recover the existing H7/H14 daily confusion counts on shared dates.
checks=0
for h,old_dir in [(7,'fortnight_window_validation_unique_h7'),(14,'fortnight_window_validation_unique')]:
    old=ROOT/'notebooks/purchase_return_analysis'/old_dir/f'daily_scores_h{h}.csv'
    for row in csv.DictReader(old.open()):
        d=stamp(row['date']+' 00:00:00 UTC');w=int(row['window_days'])
        if d<start or d>end or w not in WS:continue
        hh=daily[(d-start)//DAY];wi=WS.index(w);j=HS.index(h)+1
        n=sum(v[0] for v in hh);pos=sum(v[j] for v in hh);a=sum(v[0] for v in hh[:wi+1]);tp=sum(v[j] for v in hh[:wi+1])
        assert [n,pos,a,tp]==[int(row[x]) for x in ['eligible_user_dates','future_buyer_user_dates','active_user_dates','future_buyer_active_user_dates']]
        checks+=1
assert checks==N*4*2
meta=dict(block_lengths_days=LS,horizons_days=HS,windows_days=WS,relative_threshold=THRESHOLD,
    dates=[datetime.fromtimestamp(start,timezone.utc).date().isoformat(),datetime.fromtimestamp(end,timezone.utc).date().isoformat()],snapshots=N,
    users_with_positive_purchase=len(buys),cleaning_audit=audit,independent_daily_checks=checks,
    universe='Users with an observed positive-price purchase strictly before D; target any positive-price purchase in [D,D+H).',
    aggregation='Pool TP/FP/FN/TN over daily snapshots within each consecutive block, then calculate J=TPR-FPR. All L/H/W use identical dates.',
    normalization='Maximum among W={7,14,21,28} within each block and H. Relative 95% score tolerance, NOT confidence interval.',
    cleanup='Exact all-nine-field purchase dedup; marked one-view/three-cart sessions contain no purchases and cannot affect these features or outcomes.',
    limitations=['First and final calendar dates chosen for observed buyers and full H=28 follow-up. Later dates are excluded for every H to preserve comparability.',
    'Blocks start 2019-10-02; they are consecutive chunks, not Monday-Sunday calendar weeks. Last chunk may be incomplete.',
    'Early blocks have short available buyer history; for large W all users may be active and J=0.',
    'If maximum J<=0, relative normalization is not informative; allowed set is marked undefined, not treated as an optimal choice.',
    'Dates repeat users and overlapping future windows. No independence or causal effect is claimed.'])
result=dict(metadata=meta,scores=scores,choices=choices,summaries=summaries)
(OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
for name,rows in [('all_j_scores',scores),('allowed_windows',choices),('intersections',summaries)]:
    with (OUT/f'{name}.csv').open('w',newline='') as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0]));wr.writeheader();wr.writerows(rows)
# Four compact tables; columns are the four H, cells are exact discrete W sets.
css='body{font-family:Arial,sans-serif;color:#203341;max-width:1250px;margin:32px auto;padding:0 20px;line-height:1.45}table{border-collapse:collapse;width:100%;margin:16px 0 32px}th,td{border-bottom:1px solid #d8e2e4;padding:9px 12px;text-align:left}th{background:#e8f1f1}small{color:#5d737d}.partial{color:#9a651e}.none{color:#7a5965}details{margin:8px 0 28px}h2{color:#18565b}'
intro=f'<h1>J: разбиения × горизонты × окна</h1><p>Даты срезов: {meta["dates"][0]} - {meta["dates"][1]}; {N} дней. W и H: 7, 14, 21, 28 суток. Допустимые W: J ≥ 95% максимума среди четырёх W при данном блоке и H.</p><p><small>Это относительный допуск, не J &gt; 0,95 и не доверительный интервал. Н/О: максимальный J ≤ 0, относительный выбор неинформативен. «*» - неполный последний блок.</small></p>'
sections=[]
for length in LS:
    rr=[r for r in choices if r['block_days']==length];numbers=sorted({r['block_number'] for r in rr})
    table=f'<h2>Разбиение по {length} дней</h2><table><thead><tr><th>Блок дат срезов</th><th>Дат</th>'+''.join(f'<th>H={h}: допустимые W</th>' for h in HS)+'</tr></thead><tbody>'
    for k in numbers:
        cc=[r for r in rr if r['block_number']==k];first=cc[0]
        table+=f'<tr><td>{first["block_start"]} - {first["block_end"]}{" *" if not first["full_block"] else ""}</td><td>{first["snapshot_days"]}</td>'
        for h in HS:
            r=next(x for x in cc if x['horizon_days']==h)
            value=', '.join(map(str,r['allowed_windows'])) if r['status']=='informative' else 'Н/О'
            table+=f'<td title="Максимальный J: {r["max_j"]}">{value}</td>'
        table+='</tr>'
    table+='</tbody></table><details><summary>Все значения J этого разбиения</summary><table><thead><tr><th>Блок</th><th>H</th>'+''.join(f'<th>W={w}</th>' for w in WS)+'</tr></thead><tbody>'
    for k in numbers:
        for h in HS:
            rrs=[r for r in scores if r['block_days']==length and r['block_number']==k and r['horizon_days']==h]
            first=rrs[0];table+=f'<tr><td>{first["block_start"]} - {first["block_end"]}</td><td>{h}</td>'
            for r in rrs:table+=f'<td style="{"background:#d9eee6;font-weight:bold" if r["allowed_95pct"] else ""}">{r["youden_j"]:.5f}</td>'
            table+='</tr>'
    table+='</tbody></table></details>';sections.append(table)
page='<!doctype html><html lang="ru"><meta charset="utf-8"><title>Сетка J по блокам</title><style>'+css+'</style><body>'+intro+''.join(sections)+'</body></html>'
(OUT/'tables.html').write_text(page)
notes=['# Разбиения L × горизонты H × окна W\n',
intro.replace('<',' <'),
'\nВход - пользовательские purchase с price > 0, точная дедупликация по всем девяти полям. Для текущих бинарных признаков и исходов отмеченный сценарий view/cart не удаляет purchase; это проверено в предшествующих аудитах. Исходные данные не изменяются.\n',
'В каждом разбиении L=7/14/21/28 даты идут последовательно с 02.10.2019. Они одинаковы для всех H и W и заканчиваются 01.02.2020 ради полного H=28. Это не календарные недели понедельник-воскресенье. Все строки пользователя после даты D используются только как целевой исход, а не для определения активности.\n',
'В каждом блоке суммируются TP, FP, FN, TN, затем J=TP/(TP+FN)−FP/(FP+TN). Нормировка производится отдельно для H по максимуму четырёх W, а не по предыдущей сетке 1..90. При максимуме J≤0 выбираемый набор не определён: Н/О. Даты и пользователи зависимы.\n',
'Полные значения: all_j_scores.csv. Выбранные множества: allowed_windows.csv. Пересечения информативных блоков: intersections.csv. Таблицы с раскрывающимися деталями: tables.html. Проверены граничные условия и совпадение ежедневных численностей с прежними H=7/14 расчётами.\n']
(OUT/'README.md').write_text('\n'.join(notes))
nbp=ROOT/'notebooks/Untitled.ipynb';nb=json.loads(nbp.read_text());ids={'window-grid-blocks-note','window-grid-blocks'}
nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
source="""from pathlib import Path
from IPython.display import HTML, display
window_grid_dir=Path('purchase_return_analysis/window_grid_7_14_21_28')
display(HTML((window_grid_dir/'tables.html').read_text()))
"""
nb['cells'].extend([dict(cell_type='markdown',id='window-grid-blocks-note',metadata={},source=[
    '### J: разбиения по 7/14/21/28 дней; H и W = 7/14/21/28\n',
    'Общие даты 02.10.2019–01.02.2020 для полного H=28. В каждом блоке - J из суммарных численностей. ',
    'Выбираем W с ≥95% максимального J среди четырёх W отдельно при каждом H. ',
    'Н/О означает max J ≤ 0; даты зависимы, последние блоки могут быть неполными.\n']),
    dict(cell_type='code',id='window-grid-blocks',metadata={},execution_count=None,source=source.splitlines(keepends=True),outputs=[dict(output_type='display_data',data={'text/html':intro+''.join(sections),'text/plain':'Четыре таблицы разбиений и полные значения J в раскрывающихся деталях'},metadata={})])])
nbp.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print(json.dumps(dict(metadata={k:meta[k] for k in ['dates','snapshots','users_with_positive_purchase','independent_daily_checks']},summaries=summaries),ensure_ascii=False,indent=2))
