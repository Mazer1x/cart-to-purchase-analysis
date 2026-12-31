"""Read-only investigation of one view + three carts of one SKU per session.

Run inside Jupyter, streaming this file to python. A session is (user_id,
user_session), scoped to each source month; edge-spanning sessions need care.
The pattern flags suspicious sessions, not proven bots or logging errors.
"""
import gc
import json
import sys
from pathlib import Path

import polars as pl


daily_parts = []
lag_parts = []
flagged_users = []
buyer_parts = []
examples = []
for path in sorted(Path('/home/jovyan/work/data').glob('*.csv')):
    print(f'Checking session pattern: {path.name}', file=sys.stderr, flush=True)
    df = pl.read_csv(path)
    buyer_parts.append(df.filter((pl.col('event_type') == 'purchase') & (pl.col('price') > 0))
                       .select('user_id').drop_nulls().unique())
    sessions = df.drop_nulls(['user_id', 'user_session']).group_by('user_id', 'user_session').agg(
        pl.len().alias('events'),
        (pl.col('event_type') == 'view').sum().alias('views'),
        (pl.col('event_type') == 'cart').sum().alias('carts'),
        pl.col('product_id').n_unique().alias('products'),
    )
    keys = sessions.filter(
        (pl.col('events') == 4) & (pl.col('views') == 1)
        & (pl.col('carts') == 3) & (pl.col('products') == 1)
    ).select('user_id', 'user_session')
    selected = df.join(keys, on=['user_id', 'user_session'], how='semi')
    flagged_users.append(keys.select('user_id').unique())
    pattern = selected.with_columns(
        pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').alias('time')
    ).group_by('user_id', 'user_session').agg(
        pl.col('time').filter(pl.col('event_type') == 'view').first().alias('view_at'),
        pl.col('time').filter(pl.col('event_type') == 'cart').sort().alias('cart_times'),
        pl.col('price').filter((pl.col('event_type') == 'cart') & (pl.col('price') > 0)).sum().alias('cart_amount'),
    ).with_columns(
        pl.col('cart_times').list.get(0).dt.strftime('%Y-%m-%d').alias('date'),
        (pl.col('cart_times').list.get(0) - pl.col('view_at')).dt.total_seconds().alias('view_to_cart1'),
        (pl.col('cart_times').list.get(1) - pl.col('cart_times').list.get(0)).dt.total_seconds().alias('cart1_to_cart2'),
        (pl.col('cart_times').list.get(2) - pl.col('cart_times').list.get(1)).dt.total_seconds().alias('cart2_to_cart3'),
    )
    daily = pattern.group_by('date').agg(
        pl.len().alias('sessions'), pl.col('user_id').n_unique().alias('users'),
        pl.col('cart_amount').sum().alias('cart_amount'),
        (pl.col('view_to_cart1') >= 0).sum().alias('view_before_or_equal_cart'),
    )
    dup_daily = selected.filter(pl.col('event_type') == 'cart').with_columns(
        pl.col('event_time').str.slice(0, 10).alias('date')
    ).group_by('date').agg(
        pl.len().alias('raw_cart_rows'),
        pl.struct(df.columns).n_unique().alias('unique_cart_rows'),
        pl.col('price').filter(pl.col('price') > 0).sum().alias('cart_amount_on_actual_date'),
    )
    unique_daily = selected.unique().filter(pl.col('event_type') == 'cart').with_columns(
        pl.col('event_time').str.slice(0, 10).alias('date')
    ).group_by('date').agg(
        pl.col('price').filter(pl.col('price') > 0).sum().alias('unique_cart_amount_on_actual_date')
    )
    daily_parts.append(daily.join(dup_daily, on='date', how='full', coalesce=True)
                       .join(unique_daily, on='date', how='left'))
    lag_parts.append(pattern.group_by('date', 'view_to_cart1', 'cart1_to_cart2', 'cart2_to_cart3').len())
    if path.name == '2019-Oct.csv':
        for date in ['2019-10-02', '2019-10-06', '2019-10-07']:
            sample_keys = pattern.filter(pl.col('date') == date).sort('user_id').head(2).select('user_id', 'user_session')
            examples.extend(selected.join(sample_keys, on=['user_id', 'user_session'], how='semi')
                            .sort('user_id', 'event_time').to_dicts())
    del df, sessions, keys, selected, pattern
    gc.collect()

users = pl.concat(flagged_users).unique()
buyers = pl.concat(buyer_parts).unique()
daily = pl.concat(daily_parts).sort('date')
lags = pl.concat(lag_parts)
print(json.dumps({
    'definition': 'Within a source month: non-null (user_id,user_session), exactly four rows, one view and three cart rows, one product_id.',
    'daily': daily.to_dicts(),
    'common_lag_patterns': lags.group_by('view_to_cart1', 'cart1_to_cart2', 'cart2_to_cart3')
        .agg(pl.col('len').sum()).sort('len', descending=True).head(20).to_dicts(),
    'lags_october_peak_days': lags.filter(pl.col('date').is_in(['2019-10-02', '2019-10-06', '2019-10-07']))
        .sort('len', descending=True).head(15).to_dicts(),
    'flagged_users': users.height,
    'flagged_users_with_any_positive_purchase_in_full_history': users.join(buyers, on='user_id', how='inner').height,
    'examples': examples,
}, ensure_ascii=False, indent=2), flush=True)
