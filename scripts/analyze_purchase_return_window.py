"""Time from first observed buying episode to second; right-censored KM estimate.
Purchase episodes are a proxy, not orders. Run in Jupyter with data/*.csv.
"""
from pathlib import Path
import json
import numpy as np
import polars as pl
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from IPython.display import display

return_output = Path('purchase_return_analysis')
return_output.mkdir(exist_ok=True)
return_parts = []
return_last = None
for return_path in sorted(Path('data').glob('*.csv')):
    print(f'Читаю {return_path.name}', flush=True)
    return_source = (
        pl.scan_csv(return_path, infer_schema_length=10000)
        .select('user_id', 'event_type', 'price',
                pl.col('event_time').str.to_datetime(
                    format='%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').alias('t'))
    )
    return_file_last = return_source.select(pl.col('t').max()).collect().item()
    return_last = max(return_last, return_file_last) if return_last else return_file_last
    # Unique user/timestamp bundles suffice: duplicate product rows cannot
    # change the sequence of purchase times. No session ID is required.
    return_parts.append(
        return_source.filter((pl.col('event_type') == 'purchase') &
                             (pl.col('price') > 0) & pl.col('user_id').is_not_null())
        .select('user_id', 't').unique().collect()
    )
return_times = pl.concat(return_parts).unique().sort('user_id', 't')
assert return_times.height > 0
return_last_seconds = return_last.timestamp()


def return_km(duration_hours, observed):
    """Events precede censoring at ties; risk set includes all ties."""
    times, inverse, counts = np.unique(duration_hours, return_inverse=True, return_counts=True)
    deaths = np.bincount(inverse, weights=observed.astype(int), minlength=len(times))
    risk = len(duration_hours) - np.r_[0, np.cumsum(counts)[:-1]]
    survival = np.cumprod(1.0 - deaths / risk)
    return times, risk, deaths.astype(int), counts - deaths.astype(int), survival


def return_survival_at(km_times, km_survival, points):
    idx = np.searchsorted(km_times, points, side='right') - 1
    return np.where(idx >= 0, km_survival[np.maximum(idx, 0)], 1.0)


# Small correctness check: one event and one censoring tied at hour 2.
_return_test = return_km(np.array([1., 2., 2., 3.]), np.array([True, True, False, False]))
assert np.allclose(_return_test[-1], [.75, .5, .5])
assert np.allclose(return_survival_at(_return_test[0], _return_test[-1], np.array([0., 1., 2.])), [1., .75, .5])

return_curves = {}
return_summaries = []
return_subjects_main = None
for return_gap in [5, 30, 60]:
    # Consecutive purchase timestamps <= threshold belong to the same episode.
    # Chain grouping: an episode may span longer than threshold in total.
    return_starts = (
        return_times.with_columns(pl.col('t').diff().over('user_id').dt.total_seconds().alias('gap_s'))
        .filter(pl.col('gap_s').is_null() | (pl.col('gap_s') > return_gap * 60))
    )
    return_subjects = (
        return_starts.group_by('user_id', maintain_order=True)
        .agg(pl.col('t').first().alias('first_purchase_episode'),
             pl.col('t').get(1, null_on_oob=True).alias('second_purchase_episode'))
        .with_columns(pl.col('second_purchase_episode').is_not_null().alias('observed'))
        .with_columns((
            (pl.col('second_purchase_episode').fill_null(pl.lit(return_last)) -
             pl.col('first_purchase_episode')).dt.total_seconds() / 3600
        ).alias('duration_hours'))
    )
    return_duration = return_subjects['duration_hours'].to_numpy()
    return_observed = return_subjects['observed'].to_numpy()
    assert np.all(return_duration >= 0)
    return_kt, return_kr, return_kd, return_kc, return_ks = return_km(return_duration, return_observed)
    # Full 24h bins only. Survival estimates are evaluated at exact boundaries.
    return_max_full_day = int(np.floor(return_duration.max() / 24))
    return_grid = np.arange(return_max_full_day + 1) * 24.0
    return_s = return_survival_at(return_kt, return_ks, return_grid)
    return_risk = np.array([np.sum(return_duration >= x) for x in return_grid])
    return_mass = return_s[:-1] - return_s[1:]
    return_hazard = np.divide(return_mass, return_s[:-1], out=np.full_like(return_mass, np.nan), where=return_s[:-1] > 0)
    return_daily = pl.DataFrame({
        'day_since_first_purchase': return_grid[:-1] / 24,
        't_hours': return_grid[:-1], 'delta_hours': np.full(len(return_mass), 24),
        'p_t': return_s[:-1], 'p_t_plus_24h': return_s[1:],
        'probability_mass_next_24h': return_mass,
        'conditional_probability_next_24h': return_hazard,
        # At risk immediately before t: includes censoring/events exactly at t.
        'at_risk_at_t': return_risk[:-1], 'at_risk_at_t_plus_24h': return_risk[1:],
    })
    return_daily.write_csv(return_output / f'daily_gap_{return_gap}min.csv')
    return_curves[return_gap] = return_daily
    return_summary = {
        'episode_gap_minutes': return_gap, 'buyers': return_subjects.height,
        'observed_second_episode': int(return_observed.sum()),
        'right_censored': int((~return_observed).sum()),
        'last_event_utc': return_last.isoformat(),
    }
    for return_day in [1, 7, 17, 30, 60, 90]:
        return_s_here = float(return_survival_at(return_kt, return_ks, np.array([return_day * 24.]))[0])
        return_summary[f'km_repeat_by_day_{return_day}'] = 1 - return_s_here
        return_summary[f'at_risk_day_{return_day}'] = int(np.sum(return_duration >= return_day * 24))
    return_summaries.append(return_summary)
    if return_gap == 30:
        return_subjects_main = return_subjects
        pl.DataFrame({'duration_hours': return_kt, 'at_risk': return_kr,
                      'repeat_events': return_kd, 'censored': return_kc,
                      'survival': return_ks}).write_csv(return_output / 'kaplan_meier_30min.csv')

return_fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=.09,
    subplot_titles=(
        'p(t): следующая покупка ещё не произошла',
        'p(t) − p(t + 24 ч): следующая покупка в этом интервале',
        'Условная вероятность купить в следующие 24 часа среди ещё не вернувшихся'))
return_colors = {5: '#AB63FA', 30: '#636EFA', 60: '#00A878'}
for return_gap, return_daily in return_curves.items():
    return_display = return_daily.filter(pl.col('day_since_first_purchase') <= 90)
    return_x = return_display['day_since_first_purchase'].to_list()
    return_custom = list(zip(return_display['at_risk_at_t'].to_list(),
                            return_display['at_risk_at_t_plus_24h'].to_list()))
    for return_row, return_col in [(1, 'p_t'), (2, 'probability_mass_next_24h'),
                                   (3, 'conditional_probability_next_24h')]:
        return_fig.add_trace(go.Scatter(
            x=return_x, y=return_display[return_col].to_list(), mode='lines',
            line={'color': return_colors[return_gap], 'width': 3 if return_gap == 30 else 1.5,
                  'shape': 'hv' if return_row == 1 else 'linear'},
            name=f'Эпизод: пауза ≤ {return_gap} мин', legendgroup=str(return_gap),
            showlegend=return_row == 1, customdata=return_custom,
            hovertemplate='После первой покупки: %{x:.0f} суток<br>Оценка: %{y:.2%}'
                '<br>Под наблюдением перед t: %{customdata[0]:,}'
                '<br>Перед t + 24 ч: %{customdata[1]:,}<extra>%{fullData.name}</extra>',
        ), row=return_row, col=1)
return_fig.add_vline(x=17, line_dash='dash', line_color='gray')
return_fig.update_yaxes(tickformat='.1%')
return_fig.update_xaxes(title_text='Время от первого наблюдаемого покупательского эпизода, суток', row=3, col=1)
return_fig.update_layout(height=1080, width=1150, hovermode='x unified',
    title={'text': 'Повторные покупки и выбор окна активности<br><sup>Каплан — Мейер; '
           'один покупатель — одно наблюдение; справа учтено цензурирование; пунктир — 17 суток</sup>'},
    legend={'orientation': 'h', 'y': 1.08}, margin={'t': 160, 'b': 80})
return_fig.write_html(return_output / 'purchase_return_window.html', include_plotlyjs=True)
return_fig.show()
return_summary_table = pl.DataFrame(return_summaries)
return_summary_table.write_csv(return_output / 'summary.csv')
(return_output / 'summary.json').write_text(json.dumps(return_summaries, ensure_ascii=False, indent=2))
print('\nОдна строка — один покупатель. Положительные цены; все месяцы; без зависимости от user_session.')
print('Эпизод ≠ заказ: строки объединены по паузам 5 / 30 / 60 минут. Основной порог — 30 минут.')
print('Первая покупка — первая НАБЛЮДАЕМАЯ, не обязательно первая в жизни пользователя.')
print('p(t) — оценка доли без следующего эпизода. Цензурирование: второй эпизод не наблюдался до конца данных.')
print('Кривые характеризуют ранний повтор после первой наблюдаемой покупки, а не все интервалы постоянных покупателей.')
print('Оценка КМ предполагает независимость цензурирования и времени возврата; календарная сезонность может это нарушать.')
print('Нижняя часть хвоста менее надёжна: смотрите число под наблюдением в подсказке и таблицах.')
print(json.dumps(return_summaries, ensure_ascii=False, indent=2))
