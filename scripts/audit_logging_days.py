"""Read-only logging diagnostics for all days and selected spike dates.

Run inside Jupyter. Missing coverage, duplicates or unusual sessions are
diagnostic signals, not proof of data loss, bots or failed purchases.
"""
import gc
import json
import sys
from pathlib import Path

import polars as pl


daily_parts = []
type_parts = []
session_parts = []
target_hours = []
targets = ['2019-11-07', '2019-11-22', '2020-01-27']
for path in sorted(Path('/home/jovyan/work/data').glob('*.csv')):
    print(f'Logging audit: {path.name}', file=sys.stderr, flush=True)
    df = pl.read_csv(path, infer_schema_length=10000)
    original_columns = df.columns
    df = df.with_columns(
        pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC', strict=False).alias('timestamp'),
        pl.col('event_time').str.slice(0, 10).alias('date'),
        pl.col('event_time').str.slice(11, 5).alias('minute'),
        pl.col('event_time').str.slice(11, 2).alias('hour'),
    )
    raw_types = df.group_by('date', 'event_type').agg(
        pl.len().alias('rows'),
        pl.col('price').filter(pl.col('price') > 0).sum().alias('amount'),
    )
    unique_types = df.unique(subset=original_columns).group_by('date', 'event_type').agg(
        pl.len().alias('unique_rows'),
        pl.col('price').filter(pl.col('price') > 0).sum().alias('unique_amount'),
    )
    type_parts.append(raw_types.join(unique_types, on=['date', 'event_type']).with_columns(
        (pl.col('rows') - pl.col('unique_rows')).alias('extra_exact_copies')
    ))
    del unique_types
    gc.collect()
    daily = df.group_by('date').agg(
        pl.len().alias('rows'),
        pl.col('timestamp').is_null().sum().alias('invalid_timestamps'),
        pl.col('user_id').is_null().sum().alias('null_users'),
        pl.col('user_session').is_null().sum().alias('null_sessions'),
        pl.col('product_id').is_null().sum().alias('null_products'),
        pl.col('price').is_null().sum().alias('null_prices'),
        (pl.col('price') < 0).sum().alias('negative_prices'),
        (pl.col('price') == 0).sum().alias('zero_prices'),
        (~pl.col('event_type').is_in(['view', 'cart', 'remove_from_cart', 'purchase'])).sum().alias('unknown_event_types'),
        pl.col('timestamp').min().dt.strftime('%H:%M:%S').alias('first_event'),
        pl.col('timestamp').max().dt.strftime('%H:%M:%S').alias('last_event'),
        pl.col('hour').n_unique().alias('hours_with_events'),
        pl.col('minute').n_unique().alias('minutes_with_events'),
        pl.col('user_id').drop_nulls().n_unique().alias('users'),
    )
    second_counts = df.group_by('date', 'timestamp').len(name='events_in_second')
    second_summary = second_counts.group_by('date').agg(
        pl.col('events_in_second').max().alias('max_events_in_second'),
        pl.col('timestamp').sort().diff().dt.total_seconds().max().alias('largest_internal_gap_seconds'),
    )
    del second_counts
    hourly = df.group_by('date', 'hour').len(name='events')
    hour_summary = hourly.group_by('date').agg(
        pl.col('events').min().alias('min_hour_events'),
        pl.col('events').max().alias('max_hour_events'),
    )
    daily_parts.append(daily.join(second_summary, on='date').join(hour_summary, on='date'))
    target_hours.extend(hourly.filter(pl.col('date').is_in(targets)).sort('date', 'hour').to_dicts())
    del second_summary, hourly, hour_summary, daily
    gc.collect()
    # One UUID appearing under different users may be an identity transition;
    # the diagnostics do not label it as an error without tracking definitions.
    by_session = df.drop_nulls(['user_id', 'user_session']).group_by('user_session').agg(
        pl.col('user_id').n_unique().alias('users_per_session_id'),
        pl.col('timestamp').min().alias('start'),
        pl.col('timestamp').max().alias('end'),
    )
    bad_id_keys = by_session.filter(pl.col('users_per_session_id') > 1).select('user_session')
    id_summary = df.drop_nulls(['user_id', 'user_session']).join(bad_id_keys, on='user_session', how='semi').group_by('date').agg(
        pl.len().alias('rows_session_id_multiple_users'),
        pl.col('user_session').n_unique().alias('session_ids_multiple_users'),
    )
    del by_session, bad_id_keys
    gc.collect()
    # Duration uses (user_id, session_id), not UUID alone.
    user_sessions = df.drop_nulls(['user_id', 'user_session']).group_by('user_id', 'user_session').agg(
        pl.col('timestamp').min().alias('start'),
        pl.col('timestamp').max().alias('end'),
        pl.col('date').unique().alias('dates'),
    ).with_columns((pl.col('end') - pl.col('start')).dt.total_seconds().alias('duration_seconds'))
    session_summary = user_sessions.explode('dates').group_by('dates').agg(
        pl.len().alias('sessions'),
        (pl.col('duration_seconds') > 86400).sum().alias('sessions_spanning_over_24h'),
        pl.col('duration_seconds').max().alias('max_session_duration_seconds'),
    ).rename({'dates': 'date'})
    session_parts.append(session_summary.join(id_summary, on='date', how='left').fill_null(0))
    del df, user_sessions, id_summary, session_summary
    gc.collect()

daily = pl.concat(daily_parts).join(pl.concat(session_parts), on='date', how='left').sort('date')
types = pl.concat(type_parts).sort('date', 'event_type')
print(json.dumps({
    'definition': 'Raw source files, exact duplicates compare all original nine columns. Session duration and UUID reuse are scoped to each monthly source file. Coverage measures observed events only and cannot establish completeness of unobserved events.',
    'daily': daily.to_dicts(),
    'daily_event_types': types.to_dicts(),
    'target_hourly': target_hours,
}, ensure_ascii=False, indent=2), flush=True)
