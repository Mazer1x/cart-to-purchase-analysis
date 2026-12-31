"""Read-only decomposition of Jan 27-30 vs prior same weekdays."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl


parts = []
for path in sorted(Path('/home/jovyan/work/data').glob('*.csv')):
    parts.append(
        pl.scan_csv(path)
        .filter((pl.col('event_type') == 'purchase') & (pl.col('price') > 0))
        .unique()
        .select('event_time', 'user_id', 'price')
        .collect()
    )
purchases = pl.concat(parts).drop_nulls('user_id').with_columns(
    pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').alias('time')
).with_columns(pl.col('time').dt.truncate('1d').alias('day_start'))
first = purchases.group_by('user_id').agg(pl.col('time').min().alias('first_purchase'))
daily_users = purchases.filter(
    (pl.col('day_start') >= datetime(2020, 1, 13, tzinfo=timezone.utc))
    & (pl.col('day_start') < datetime(2020, 1, 31, tzinfo=timezone.utc))
).group_by('user_id', 'day_start').agg(
    pl.col('price').sum().alias('amount'), pl.len().alias('product_rows')
).sort('day_start')
history = purchases.select('user_id', pl.col('time').alias('previous_purchase')).sort('previous_purchase')
users = daily_users.join(first, on='user_id').sort('day_start').join_asof(
    history, left_on='day_start', right_on='previous_purchase', by='user_id',
    strategy='backward', allow_exact_matches=False, check_sortedness=False,
).with_columns(
    (pl.col('first_purchase') >= pl.col('day_start')).alias('first_observed_buyer'),
    (pl.col('previous_purchase') >= pl.col('day_start') - timedelta(days=17)).fill_null(False).alias('active_prior_17d'),
    (pl.col('previous_purchase') < pl.col('day_start') - timedelta(days=17)).fill_null(False).alias('returning_after_17d_gap'),
)
summary = users.group_by('day_start').agg(
    pl.len().alias('buyers'),
    pl.col('amount').sum().alias('amount'),
    pl.col('product_rows').sum().alias('product_rows'),
    pl.col('first_observed_buyer').sum().alias('first_observed_buyers'),
    pl.col('active_prior_17d').sum().alias('active_prior_17d_buyers'),
    pl.col('returning_after_17d_gap').sum().alias('returning_after_17d_gap_buyers'),
    pl.col('amount').filter(pl.col('first_observed_buyer')).sum().alias('first_observed_amount'),
    pl.col('amount').filter(pl.col('active_prior_17d')).sum().alias('active_prior_17d_amount'),
    pl.col('amount').filter(pl.col('returning_after_17d_gap')).sum().alias('returning_after_17d_gap_amount'),
).with_columns(
    (pl.col('amount') / pl.col('buyers')).alias('amount_per_buyer'),
    (pl.col('product_rows') / pl.col('buyers')).alias('product_rows_per_buyer'),
    pl.col('day_start').dt.strftime('%Y-%m-%d').alias('date'),
).sort('day_start').drop('day_start')
rows = summary.to_dicts()
for row in rows:
    assert row['buyers'] == row['first_observed_buyers'] + row['active_prior_17d_buyers'] + row['returning_after_17d_gap_buyers']
print(json.dumps({
    'definition': 'Positive-price purchase rows with all-nine-field exact duplicates collapsed. Buyer = distinct non-null user_id per UTC date. First-observed = first purchase in available history falls on date. Active = prior positive-price purchase in [day_start-17d,day_start), returning after gap = earlier purchase but none in that interval. First-observed does not necessarily mean new to the shop.',
    'daily': rows,
}, ensure_ascii=False, indent=2))
