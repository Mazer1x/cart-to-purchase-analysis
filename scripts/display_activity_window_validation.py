from pathlib import Path
import json
import polars as pl
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from IPython.display import display

activity_validation_dir = Path('purchase_return_analysis/activity_window_validation')
activity_validation = json.loads((activity_validation_dir/'results.json').read_text())
activity_windows = activity_validation['summary']
activity_x = [r['window_days'] for r in activity_windows]
activity_fig = make_subplots(rows=2, cols=2, vertical_spacing=.18,
    subplot_titles=('Вероятность покупки в следующие 7 суток',
                    'Охват будущих повторных покупателей',
                    'Доля активных среди уже известных покупателей',
                    'Отношение вероятностей: активные / неактивные'))
for activity_metric, activity_name, activity_row, activity_col, activity_color in [
    ('active_purchase_probability','Активные',1,1,'#636EFA'),
    ('inactive_purchase_probability','Неактивные',1,1,'#EF553B'),
    ('recall','Охват будущих покупателей',1,2,'#00A878'),
    ('active_share','Размер активной группы',2,1,'#AB63FA'),
    ('lift','Отношение вероятностей',2,2,'#FFA15A')]:
    activity_values=[r[activity_metric] for r in activity_windows]
    activity_fig.add_trace(go.Scatter(
        x=activity_x,y=activity_values,mode='lines+markers',name=activity_name,
        line={'color':activity_color,'width':2},marker={'size':8},
        error_y={'type':'data','array':[r[activity_metric+'_ci_high']-r[activity_metric] for r in activity_windows],
                 'arrayminus':[r[activity_metric]-r[activity_metric+'_ci_low'] for r in activity_windows]},
        customdata=[[r[activity_metric+'_ci_low'],r[activity_metric+'_ci_high']] for r in activity_windows],
        hovertemplate=('Окно: %{x} суток<br>%{y:.2%}<br>95% ДИ: %{customdata[0]:.2%}–%{customdata[1]:.2%}<extra>%{fullData.name}</extra>'
                       if activity_metric!='lift' else 'Окно: %{x} суток<br>%{y:.2f} раза<br>95% ДИ: %{customdata[0]:.2f}–%{customdata[1]:.2f}<extra></extra>')
    ),row=activity_row,col=activity_col)
activity_fig.add_vline(x=21,line_dash='dash',line_color='gray')
for activity_row,activity_col in [(1,1),(1,2),(2,1)]:
    activity_fig.update_yaxes(tickformat='.1%',row=activity_row,col=activity_col)
activity_fig.update_xaxes(title_text='Окно активности, суток',tickvals=activity_x)
activity_fig.update_layout(height=850,width=1150,hovermode='x unified',
    title='Проверка окон активности по будущим покупкам<br>'
          '<sup>110 ежедневных срезов: 05.11.2019–22.02.2020; 95% интервалы — bootstrap по пользователям</sup>',
    legend={'orientation':'h','y':-.15},margin={'b':150,'t':140})
activity_fig.write_html(activity_validation_dir/'window_comparison.html',include_plotlyjs=True)
activity_fig.show()

activity_recency=activity_validation['recency_bins']
activity_recency_fig=go.Figure(go.Bar(
    x=[r['days_since_last_purchase'] for r in activity_recency],
    y=[r['purchase_probability_next_7d'] for r in activity_recency],
    marker_color=['#636EFA']*3+['#EF553B']*3,
    text=[f"{r['purchase_probability_next_7d']:.2%}" for r in activity_recency],textposition='outside',
    customdata=[[r['user_dates'],r['future_buyer_user_dates']] for r in activity_recency],
    hovertemplate='После последней покупки: %{x} суток<br>Купят в следующие 7 суток: %{y:.2%}'
        '<br>Наблюдений пользователь × дата: %{customdata[0]:,}'
        '<br>С будущей покупкой: %{customdata[1]:,}<extra></extra>'))
activity_recency_fig.update_layout(title='Как вероятность будущей покупки зависит от давности последней<br>'
    '<sup>Синие столбцы — активные при окне 21 день; группы: (0,7], (7,14], …, (35,+∞)</sup>',
    xaxis_title='Сутки после последней покупки',yaxis_title='Покупка в следующие 7 суток',
    yaxis={'tickformat':'.1%'},height=550,width=1100)
activity_recency_fig.write_html(activity_validation_dir/'recency_probabilities.html',include_plotlyjs=True)
activity_recency_fig.show()

activity_periods=[r for r in activity_validation['periods'] if r['window_days']==21 and r['period']!='monday_snapshots_only']
activity_period_fig=go.Figure()
for activity_metric,activity_label,activity_color in [('active_purchase_probability','Активные: окно 21 день','#636EFA'),
        ('inactive_purchase_probability','Неактивные','#EF553B')]:
    activity_period_fig.add_trace(go.Scatter(x=[r['period'] for r in activity_periods],
        y=[r[activity_metric] for r in activity_periods],mode='lines+markers',
        name=activity_label,line={'color':activity_color},hovertemplate='%{x}<br>%{y:.2%}<extra>%{fullData.name}</extra>'))
activity_period_fig.update_layout(title='Окно 21 день: проверка по месяцам<br>'
    '<sup>Месяц даты среза D; ноябрь с 5-го числа, февраль по 22-е; это не слепая тестовая выборка</sup>',
    yaxis={'title':'Покупка в следующие 7 суток','tickformat':'.1%'},height=500,width=1100)
activity_period_fig.write_html(activity_validation_dir/'monthly_21days.html',include_plotlyjs=True)
activity_period_fig.show()

display(pl.DataFrame(activity_windows).select(
    pl.col('window_days').alias('Окно, суток'),
    (pl.col('active_purchase_probability')*100).round(3).alias('Купят активные, %'),
    (pl.col('inactive_purchase_probability')*100).round(3).alias('Купят неактивные, %'),
    pl.col('lift').round(3).alias('Отношение вероятностей'),
    (pl.col('recall')*100).round(2).alias('Охват будущих покупателей, %'),
    (pl.col('active_share')*100).round(2).alias('Размер активной группы, %'),
))
print('Единица анализа — пользователь × дата. Один пользователь может участвовать в нескольких срезах.')
print('Только ранее наблюдавшиеся покупатели с положительной ценой; пользователи без предшествующих покупок исключены.')
print('Все окна сравниваются на одних датах после 35 суток истории и с полными будущими 7 сутками.')
print('500 повторов bootstrap с выборкой пользователей целиком; даты фиксированы. Сезонность проверяется по месяцам отдельно.')
print('21 день даёт полезное разделение, но уникальная оптимальность не установлена. Показатели меняются с размером окна.')
