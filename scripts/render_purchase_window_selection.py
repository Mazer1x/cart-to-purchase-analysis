import json,csv,math
from pathlib import Path
from render_cart_buy_validation import Scripts
root=Path(__file__).resolve().parents[1];p=root/'notebooks/purchase_return_analysis/purchase_window_selection'
r=json.loads((p/'results.json').read_text());m=r['metadata'];rows=r['scores'];w=m.get('recommended_window_days',m['selected_window_days'])
fig=dict(data=[],layout=dict(title=dict(text=f'Выбор окна покупательской активности: {w} суток<br><sup>Цель: покупка в следующие 14 суток; самое короткое окно с ≥95% лучшего J в обоих периодах</sup>'),
    xaxis=dict(title=dict(text='W — суток после последней покупки')),yaxis=dict(title=dict(text='Youden J = охват − доля ложноположительных')),
    width=1100,height=600,hovermode='x unified',shapes=[],annotations=[]),config=dict(responsive=True))
for period,label,color in [('training','Выбор: ноябрь–декабрь','#636EFA'),('validation','Проверка: январь–февраль','#EF553B')]:
    rr=[x for x in rows if x['period']==period and x['horizon_days']==14]
    fig['data'].append(dict(type='scatter',mode='lines',name=label,x=[x['window_days'] for x in rr],y=[x['youden_j'] for x in rr],line=dict(color=color),hovertemplate='W=%{x} суток<br>J=%{y:.4f}<extra>%{fullData.name}</extra>'))
fig['layout']['shapes']=[dict(type='line',x0=w,x1=w,y0=0,y1=1,xref='x',yref='paper',line=dict(color='gray',dash='dash')),
    dict(type='line',x0=0,x1=1,y0=.95*m['training_best_j'],y1=.95*m['training_best_j'],xref='paper',yref='y',line=dict(color='#00A878',dash='dot'))]
fig['layout']['annotations']=[dict(x=w,y=1,xref='x',yref='paper',text=f'Выбрано {w} суток',showarrow=False,yshift=15)]
(p/'selection.plotly.json').write_text(json.dumps(fig,ensure_ascii=False))
parser=Scripts();parser.feed((root/'notebooks/purchase_return_analysis/daily_repeat_increment.html').read_text());bundle=max(parser.scripts,key=len)
(p/'selection.html').write_text('<!doctype html><meta charset="utf-8"><title>Выбор окна</title><script>'+bundle+'</script><div id="chart"></div><script>Plotly.newPlot("chart",'+json.dumps(fig['data'],ensure_ascii=False)+','+json.dumps(fig['layout'],ensure_ascii=False)+',{responsive:true});</script>')
selected=m['selected_validation'];best=m['validation_best_for_diagnostics']
lines=['# Выбор окна покупательской активности\n',f'Рабочая рекомендация: **{w} суток**. Первичный выбор по одному периоду — {m["selected_window_days"]} суток — не сохранил 95% максимума на следующем периоде. Финальная рекомендация использует оба периода. Это рекомендация по заранее заданному критерию, не универсальный бизнес-оптимум.\n',
'## Критерий\n',
'Целевой исход — положительная покупка в следующие 14 суток. Признак — положительная покупка за предыдущие W суток. Популяция каждого среза — пользователи с хотя бы одной положительной покупкой до D. Проверены все целые W от 1 до 90. Основная область среднесрочного контроля — до 42 суток; более длинные окна проверены для диагностики границы.\n',
'J = чувствительность − доля ложноположительных. Здесь чувствительность — доля будущих покупатель-дней, признанных активными; доля ложноположительных — доля непокупатель-дней, признанных активными. J одинаково взвешивает эти две условные доли, а не денежную стоимость ошибок.\n',
'Правило задано до нового расчёта: найти максимум J на ноябре–декабре и выбрать самое короткое окно с J не ниже 95% максимума. Допуск 5% — практическое предпочтение более быстрого обновления активной группы. Это допуск на потерю J, не 95% доверительный интервал.\n',
f"Максимум обучающего J: W={m['training_best_window_days']}, J={m['training_best_j']:.5f}. Выбрано W={w}, J={m['selected_training']['youden_j']:.5f}.\n",
'## Временная проверка\n',
'Даты выбора: 05.11–31.12.2019. Даты проверки: 01.01–15.02.2020. Все срезы имеют полные будущие 14 суток. Данные этого периода уже изучались раньше: это временная проверка зафиксированного правила, не слепой holdout.\n',
f"На позднем периоде выбранное окно даёт: вероятность будущей покупки у активных {selected['active_purchase_probability']:.2%}, у неактивных {selected['inactive_purchase_probability']:.2%}; охват {selected['recall']:.2%}; размер активной группы {selected['active_share']:.2%}; J={selected['youden_j']:.5f}.\n",
f"Максимум J на позднем периоде (только диагностически, без перенастройки): W={best['window_days']}, J={best['youden_j']:.5f}. Выбранное окно сохраняет {m['validation_selected_j_share_of_best']:.2%} этого максимума.\n",
'| W | J: выбор | J: поздняя проверка | Купят активные: проверка | Охват: проверка |\n|---|---:|---:|---:|---:|\n']
for v in sorted(set([7,14,21,28,35,42,w,m['training_best_window_days']])):
    a=next(x for x in rows if x['period']=='training' and x['horizon_days']==14 and x['window_days']==v)
    b=next(x for x in rows if x['period']=='validation' and x['horizon_days']==14 and x['window_days']==v)
    lines.append(f"| {v} | {a['youden_j']:.4f} | {b['youden_j']:.4f} | {b['active_purchase_probability']:.2%} | {b['recall']:.2%} |\n")
lines+=['\n## Ограничения\n','\n'.join('- '+x for x in m['limitations']),
'\n\nТоварные дубли схлопнуты в уникальные пары (user_id, время purchase); они не меняют последний момент покупки и бинарный будущий исход. Первое наблюдение не является регистрацией. Для известных покупателей последняя наблюдаемая покупка всегда находится внутри доступной истории, поэтому для сравнения W дополнительное 90-дневное ожидание не требуется; неизвестные покупатели до начала выгрузки не представлены.\n',
'Количество активных обновляется ежедневно, а не раз в W суток. Повторная покупка продлевает активность. Эффект реального падения спроса и шум метрики в этом расчёте не оптимизировались. Точность выбора срока и интервалы для самого выбранного W не оценивались.\n']
(p/'README.md').write_text('\n'.join(lines))
nbp=root/'notebooks/Untitled.ipynb';nb=json.loads(nbp.read_text());ids={'purchase-window-selection-note','purchase-window-selection'}
nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
source="""import json
from pathlib import Path
from IPython.display import display
selection_dir = Path('purchase_return_analysis/purchase_window_selection')
selection_result = json.loads((selection_dir/'results.json').read_text())
display({'application/vnd.plotly.v1+json': json.loads((selection_dir/'selection.plotly.json').read_text())}, raw=True)
print(json.dumps(selection_result['metadata'], ensure_ascii=False, indent=2))
"""
nb['cells'].extend([dict(cell_type='markdown',id='purchase-window-selection-note',metadata={},source=[
    '### Выбор окна покупательской активности\n',
    f'По заранее заданному правилу выбрано **{w} суток**. Цель: покупка в следующие 14 суток. ',
    'Исследовательское правило: кратчайшее W с ≥95% максимума J = TPR−FPR отдельно в ноябре–декабре и январе–феврале. Оба периода участвуют в выборе; независимой проверки этого финального W нет. ',
    '95% здесь — допуск на потерю качества, не доверительный интервал. ',
    'Это операционный выбор, а не доказанный универсальный оптимум.\n']),
    dict(cell_type='code',id='purchase-window-selection',metadata={},execution_count=None,source=source.splitlines(keepends=True),
        outputs=[dict(output_type='display_data',data={'application/vnd.plotly.v1+json':fig},metadata={}),dict(output_type='stream',name='stdout',text=[f'Выбрано окно {w} суток. Подробности и ограничения — в purchase_return_analysis/purchase_window_selection/README.md\n'])])])
nbp.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print('Отчёт, график и ячейка сохранены')
