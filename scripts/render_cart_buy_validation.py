"""Render aggregate results using the existing local Plotly JS bundle; no network."""
import csv,json
from pathlib import Path
from html.parser import HTMLParser
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'notebooks/purchase_return_analysis/cart_buy_window_validation'
class Scripts(HTMLParser):
    def __init__(self):super().__init__();self.inside=False;self.current=[];self.scripts=[]
    def handle_starttag(self,tag,attrs):
        if tag=='script':self.inside=True;self.current=[]
    def handle_data(self,data):
        if self.inside:self.current.append(data)
    def handle_endtag(self,tag):
        if tag=='script' and self.inside:
            self.scripts.append(''.join(self.current));self.inside=False

def trace(rows,key,name,color,xa,ya,dash='solid'):
    return dict(type='scatter',mode='lines+markers',name=name,x=[r['window_days'] for r in rows],
        y=[r[key] for r in rows],line=dict(color=color,dash=dash),marker=dict(size=8),
        xaxis=xa,yaxis=ya,error_y=dict(type='data',symmetric=False,array=[r[key+'_ci_high']-r[key] for r in rows],
        arrayminus=[r[key]-r[key+'_ci_low'] for r in rows]),hovertemplate=(
            'W: %{x} суток<br>%{y:.2f} раза<extra>%{fullData.name}</extra>' if key=='lift' else
            'W: %{x} суток<br>%{y:.2%}<extra>%{fullData.name}</extra>'))

def main():
    r=json.loads((OUT/'results.json').read_text());s=r['summary'];m=r['metadata']
    data=[]
    for h,colors in [(7,('#636EFA','#EF553B')),(14,('#AB63FA','#00A878'))]:
        rows=[x for x in s if x['horizon_days']==h]
        for key,label,x,y,color,dash in [
          ('active_purchase_probability',f'Активные; H={h}', 'x','y',colors[0],'solid'),
          ('inactive_purchase_probability',f'Неактивные; H={h}', 'x','y',colors[1],'dash'),
          ('recall',f'Охват; H={h}', 'x2','y2',colors[0],'solid'),
          ('lift',f'Отношение вероятностей; H={h}', 'x4','y4',colors[0],'solid')]:
            data.append(trace(rows,key,label,color,x,y,dash))
    rows=[x for x in s if x['horizon_days']==7]
    data.append(trace(rows,'active_share','Размер активной группы (одинаков для H=7/14)','#FFA15A','x3','y3'))
    layout=dict(title=dict(text='Cart → buy: проверка окон активности<br><sup>'
        f"{m['snapshots_per_horizon']} одинаковых ежедневных срезов; 28 суток истории, 14 суток будущего; 95% ДИ — bootstrap по пользователям</sup>"),
        height=850,width=1150,hovermode='x unified',margin=dict(t=150,b=160),
        legend=dict(orientation='h',y=-.18),annotations=[],shapes=[])
    for i,(xd,yd,title) in enumerate([
        ([0,.44],[.58,1],'Вероятность покупки за следующие H суток'),
        ([.56,1],[.58,1],'Охват будущих покупателей'),
        ([0,.44],[0,.4],'Доля активных среди пользователей с прошлым cart'),
        ([.56,1],[0,.4],'Вероятность покупки: активные / неактивные')],1):
        suffix='' if i==1 else str(i);xa='x'+suffix;ya='y'+suffix
        layout['xaxis'+suffix]=dict(domain=xd,anchor=ya,tickvals=[7,14,21,28],title=dict(text='W, суток назад'))
        layout['yaxis'+suffix]=dict(domain=yd,anchor=xa,**(dict(tickformat='.1%') if i!=4 else {}))
        layout['annotations'].append(dict(x=sum(xd)/2,y=yd[1]+.045,xref='paper',yref='paper',text=title,showarrow=False))
        layout['shapes'].append(dict(type='line',x0=21,x1=21,y0=yd[0],y1=yd[1],xref=xa,yref='paper',line=dict(color='gray',dash='dash',width=1)))
    fig=dict(data=data,layout=layout,config=dict(responsive=True))
    (OUT/'window_comparison.plotly.json').write_text(json.dumps(fig,ensure_ascii=False))
    recency=r['recency_bins'];bar=[]
    for h,col in [(7,'#636EFA'),(14,'#AB63FA')]:
        rr=[x for x in recency if x['horizon_days']==h]
        bar.append(dict(type='bar',name=f'Покупка за следующие {h} суток',
            x=[x['days_since_last_cart'] for x in rr],y=[x['purchase_probability'] for x in rr],marker=dict(color=col),
            hovertemplate='%{x} суток после последнего cart<br>%{y:.2%}<extra>%{fullData.name}</extra>'))
    fig2=dict(data=bar,layout=dict(title=dict(text='Давность последнего cart и будущая покупка<br><sup>Группы (0,7], (7,14], (14,21], (21,28], (28,+∞) суток</sup>'),
        height=550,width=1100,barmode='group',xaxis=dict(title=dict(text='Сутки после последнего cart')),yaxis=dict(tickformat='.1%'),legend=dict(orientation='h',y=-.2)),config=dict(responsive=True))
    (OUT/'recency_probabilities.plotly.json').write_text(json.dumps(fig2,ensure_ascii=False))
    parser=Scripts();parser.feed((ROOT/'notebooks/purchase_return_analysis/daily_repeat_increment.html').read_text())
    bundle=max(parser.scripts,key=len);assert len(bundle)>100000
    html='<!doctype html><html lang="ru"><meta charset="utf-8"><title>Cart → buy</title><body><script>'+bundle+'</script>'
    for i,f in enumerate([fig,fig2]):
        html+=f'<div id="chart{i}"></div><script>Plotly.newPlot("chart{i}",'+json.dumps(f['data'],ensure_ascii=False)+','+json.dumps(f['layout'],ensure_ascii=False)+',{responsive:true});</script>'
    html+='</body></html>';(OUT/'window_comparison.html').write_text(html)
    def pct(x):return f'{100*x:.2f}%'
    table='<table><thead><tr>'+''.join(f'<th>{x}</th>' for x in ['H','W','Купят активные','Купят неактивные','Отношение','Охват','Размер группы'])+'</tr></thead><tbody>'
    for x in s:
        table+='<tr>'+''.join(f'<td>{v}</td>' for v in [x['horizon_days'],x['window_days'],pct(x['active_purchase_probability']),pct(x['inactive_purchase_probability']),f"{x['lift']:.2f}",pct(x['recall']),pct(x['active_share'])])+'</tr>'
    table+='</tbody></table>'
    (OUT/'summary_table.html').write_text(table)
    nbpath=ROOT/'notebooks/Untitled.ipynb';nb=json.loads(nbpath.read_text())
    ids={'cart-buy-window-validation-note','cart-buy-window-validation'};nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
    source="""from pathlib import Path
import json
from IPython.display import display, HTML
cart_buy_dir = Path('purchase_return_analysis/cart_buy_window_validation')
for cart_buy_chart in ['window_comparison', 'recency_probabilities']:
    cart_buy_figure = json.loads((cart_buy_dir / f'{cart_buy_chart}.plotly.json').read_text())
    display({'application/vnd.plotly.v1+json': cart_buy_figure}, raw=True)
display(HTML((cart_buy_dir / 'summary_table.html').read_text()))
print('Активность: cart в [D-W,D); результат: purchase с price > 0 в [D,D+H).')
print('Только пользователи с cart до D. Связь по user_id; товар и сессия могут отличаться.')
print('Восемь комбинаций проверены на одинаковых датах. Один пользователь может участвовать в нескольких срезах.')
print('500 повторов кластерного bootstrap по пользователям; даты фиксированы. Это ассоциация, не причинная конверсия.')
"""
    outputs=[dict(output_type='display_data',data={'application/vnd.plotly.v1+json':f},metadata={}) for f in [fig,fig2]]
    outputs.append(dict(output_type='display_data',data={'text/html':table,'text/plain':'Cart → buy: таблица восьми комбинаций'},metadata={}))
    nb['cells'].extend([
        dict(cell_type='markdown',id='cart-buy-window-validation-note',metadata={},source=[
            '### Cart → buy: W = 7/14/21/28, H = 7/14 суток\n',
            'На дату D активность — любой cart в [D−W,D), цель — положительный purchase в [D,D+H). ',
            'Универсум — пользователи с cart до D, включая ранее не покупавших. Это пользовательская связь, ',
            'а не покупка того же SKU. Известный сценарий 1 view + 3 cart одного SKU исключён по сырым сессиям каждого месяца до unique. ',
            'Товарные дубли не влияют на наличие события и его последнее время.\n',
            f"Единые даты: {m['first_snapshot_utc'][:10]}–{m['last_snapshot_utc'][:10]}, {m['snapshots_per_horizon']} срезов. ",
            '28 суток предыстории, полные 14 суток будущего. 500 bootstrap-выборок пользователей целиком. ',
            'Расчёт выполнен локально стандартной библиотекой Python; эта ячейка отображает сохранённые результаты.\n']),
        dict(cell_type='code',id='cart-buy-window-validation',metadata={},execution_count=None,source=source.splitlines(keepends=True),outputs=outputs)])
    nbpath.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
    print('Сохранены два графика, таблица и результаты в ноутбуке.')
if __name__=='__main__':main()
