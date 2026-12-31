"""Inspect timestamp batches and observed gaps; no source changes."""
import json
from pathlib import Path

import polars as pl


results = []
for filename, dates in [
    ('2019-Nov.csv', ['2019-11-07', '2019-11-22']),
    ('2020-Jan.csv', ['2020-01-22', '2020-01-27']),
    ('2020-Feb.csv', ['2020-02-15', '2020-02-17']),
]:
    df = pl.scan_csv(Path('/home/jovyan/work/data') / filename).filter(
        pl.col('event_time').str.slice(0, 10).is_in(dates)
    ).collect()
    for day in dates:
        d = df.filter(pl.col('event_time').str.starts_with(day))
        busiest = d.group_by('event_time').len().sort('len', descending=True).head(3)
        batches = []
        for time, n in busiest.iter_rows():
            batch = d.filter(pl.col('event_time') == time)
            users = batch.group_by('user_id').len().sort('len', descending=True)
            batches.append({
                'time': time, 'rows': n, 'unique_rows': batch.unique().height,
                'users': batch['user_id'].drop_nulls().n_unique(),
                'products': batch['product_id'].n_unique(),
                'largest_user_rows': users['len'][0],
                'types': batch.group_by('event_type').agg(
                    pl.len().alias('rows'),
                    pl.col('product_id').n_unique().alias('products'),
                    pl.col('user_id').drop_nulls().n_unique().alias('users'),
                ).to_dicts(),
            })
        times = d.select(pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').alias('time')).unique().sort('time')
        gaps = times.with_columns(pl.col('time').shift(1).alias('previous')).with_columns(
            (pl.col('time') - pl.col('previous')).dt.total_seconds().alias('gap_seconds')
        ).drop_nulls().sort('gap_seconds', descending=True).head(5)
        gap_rows = [
            {'previous': row['previous'].isoformat(), 'next': row['time'].isoformat(), 'gap_seconds': row['gap_seconds']}
            for row in gaps.to_dicts()
        ]
        results.append({'date': day, 'rows': d.height, 'batches': batches, 'longest_gaps': gap_rows})
print(json.dumps(results, ensure_ascii=False, indent=2))
