"""Read-only daily spike audit; run with Python in the Jupyter container."""
import gc
import json
import sys
from pathlib import Path

import polars as pl


root = Path('/home/jovyan/work/data')
daily_parts = []
for path in sorted(root.glob('*.csv')):
    print(f'Daily summary: {path.name}', file=sys.stderr, flush=True)
    daily_parts.append(
        pl.scan_csv(path).with_columns(pl.col('event_time').str.slice(0, 10).alias('date'))
        .group_by('date', 'event_type').agg(
            pl.len().alias('events'),
            pl.col('price').filter(pl.col('price') > 0).sum().alias('amount'),
            pl.col('user_id').drop_nulls().n_unique().alias('users'),
            pl.struct('user_id', 'user_session')
            .filter(pl.col('user_id').is_not_null() & pl.col('user_session').is_not_null())
            .n_unique().alias('sessions'),
            pl.col('product_id').n_unique().alias('products'),
            pl.col('price').median().alias('median_price'),
            pl.col('price').quantile(.99).alias('p99_price'),
            pl.col('price').max().alias('max_price'),
        ).collect()
    )

daily = pl.concat(daily_parts).sort('date', 'event_type')
october = pl.read_csv(root / '2019-Oct.csv', infer_schema_length=10000)
print('Deduplicating October in memory for comparison', file=sys.stderr, flush=True)
clean = october.unique()
clean_daily = clean.with_columns(pl.col('event_time').str.slice(0, 10).alias('date')).group_by('date', 'event_type').agg(
    pl.len().alias('events'),
    pl.col('price').filter(pl.col('price') > 0).sum().alias('amount'),
)
del clean
gc.collect()
cart = daily.filter((pl.col('event_type') == 'cart') & pl.col('date').str.starts_with('2019-10'))
peak_dates = cart.sort('amount', descending=True).head(5)['date'].to_list()
details = []
for date in peak_dates:
    print(f'Examining {date}', file=sys.stderr, flush=True)
    actions = october.filter(
        (pl.col('event_type') == 'cart') & (pl.col('price') > 0)
        & pl.col('event_time').str.starts_with(date)
    )
    total = actions['price'].sum()
    users = actions.group_by('user_id').agg(
        pl.len().alias('events'), pl.col('price').sum().alias('amount'),
        pl.col('product_id').n_unique().alias('products'),
        pl.col('user_session').drop_nulls().n_unique().alias('sessions'),
        pl.col('event_time').min().alias('first'), pl.col('event_time').max().alias('last'),
    ).sort('amount', descending=True)
    products = actions.group_by('product_id').agg(
        pl.len().alias('events'), pl.col('price').sum().alias('amount'),
        pl.col('user_id').drop_nulls().n_unique().alias('users'),
        pl.col('price').min().alias('min_price'), pl.col('price').max().alias('max_price'),
        pl.col('brand').drop_nulls().unique().head(3).alias('brands'),
    ).sort('amount', descending=True)
    hourly = actions.with_columns(pl.col('event_time').str.slice(11, 2).alias('hour')).group_by('hour').agg(
        pl.len().alias('events'), pl.col('price').sum().alias('amount'),
        pl.col('user_id').drop_nulls().n_unique().alias('users'),
    ).sort('hour')
    # Amounts on peak days after excluding the largest contributors: concentration
    # is diagnostic and does not by itself establish bots or erroneous events.
    details.append({
        'date': date, 'cart_amount': total,
        'top1_user_share': users.head(1)['amount'].sum() / total,
        'top10_users_share': users.head(10)['amount'].sum() / total,
        'top1_product_share': products.head(1)['amount'].sum() / total,
        'top10_products_share': products.head(10)['amount'].sum() / total,
        'top_users': users.head(10).to_dicts(),
        'top_products': products.head(10).to_dicts(),
        'hourly': hourly.to_dicts(),
        'top_user_dedup': actions.filter(pl.col('user_id') == users['user_id'][0]).unique().select(
            pl.len().alias('events'), pl.col('price').sum().alias('amount'),
        ).row(0, named=True),
    })

print(json.dumps({
    'daily_raw': daily.to_dicts(),
    'october_daily_exact_dedup': clean_daily.sort('date', 'event_type').to_dicts(),
    'peak_cart_dates': details,
}, ensure_ascii=False, indent=2), flush=True)
