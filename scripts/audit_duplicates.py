"""Read-only audit of source CSVs; run inside the project's Jupyter container.

docker compose exec -T -e POLARS_MAX_THREADS=2 jupyter python - < scripts/audit_duplicates.py
Prints progress to stderr and a JSON report to stdout. Never deletes source rows.
"""
import gc
import json
import sys
from pathlib import Path

import polars as pl


root = Path('/home/jovyan/work/data')
monthly = []
source_ranges = []
examples = []
purchase_parts = []
core = ['event_time', 'event_type', 'product_id', 'user_id', 'user_session']

for path in sorted(root.glob('*.csv')):
    print(f'Reading {path.name}', file=sys.stderr, flush=True)
    df = pl.read_csv(path, infer_schema_length=10000)
    source_ranges.append({
        'file': path.name,
        'rows': df.height,
        'first': df['event_time'].min(),
        'last': df['event_time'].max(),
    })
    columns = df.columns
    totals = df.group_by('event_type').agg(
        pl.len().alias('rows'),
        pl.col('price').filter(pl.col('price') > 0).sum().alias('positive_price_sum'),
    )
    # Nulls are equal within a group, so rows with identical missing fields count.
    repeated = df.group_by(columns).len(name='copies').filter(pl.col('copies') > 1)
    summary = repeated.group_by('event_type').agg(
        pl.len().alias('duplicate_groups'),
        pl.col('copies').sum().alias('rows_in_duplicate_groups'),
        (pl.col('copies') - 1).sum().alias('extra_copies'),
        pl.col('copies').max().alias('max_copies'),
        (pl.col('price') * (pl.col('copies') - 1))
        .filter(pl.col('price') > 0).sum().alias('extra_positive_price_sum'),
    )
    result = totals.join(summary, on='event_type', how='left').fill_null(0)
    for row in result.to_dicts():
        row['file'] = path.name
        monthly.append(row)
    examples.extend(
        repeated.filter(pl.col('event_type') == 'purchase')
        .sort('copies', descending=True).head(3).to_dicts()
    )
    print(f'{path.name}: rows={df.height:,}; extra exact copies='
          f'{int(repeated.select((pl.col("copies") - 1).sum()).item() or 0):,}',
          file=sys.stderr, flush=True)
    del repeated
    gc.collect()
    # Compare business-event keys to full rows: differences in price/metadata
    # are not exact duplicates and are reported separately.
    key_summary = df.group_by(core).agg(
        pl.len().alias('copies'),
        pl.struct([c for c in columns if c not in core]).n_unique().alias('payload_variants'),
    ).filter(pl.col('copies') > 1)
    variants = key_summary.filter(pl.col('payload_variants') > 1)
    print(f'{path.name}: repeated keys with different payloads={variants.height:,}',
          file=sys.stderr, flush=True)
    for row in variants.group_by('event_type').agg(
        pl.len().alias('groups'), pl.col('copies').sum().alias('rows'),
    ).to_dicts():
        row['file'] = path.name
        row['kind'] = 'same_event_key_different_payload'
        monthly.append(row)
    del key_summary, variants
    # Store only deduplicated purchasing-event keys for the much smaller
    # cross-month repeat-purchaser check. This does not identify real orders.
    purchase_parts.append(
        df.filter((pl.col('event_type') == 'purchase') & (pl.col('price') > 0))
        .select('user_id', 'user_session', 'event_time', 'product_id')
        .drop_nulls('user_id').unique()
    )
    del df
    gc.collect()

purchases = pl.concat(purchase_parts).unique()
del purchase_parts
by_user = purchases.group_by('user_id').agg(
    pl.len().alias('purchase_event_keys'),
    pl.col('user_session').drop_nulls().n_unique().alias('purchasing_sessions'),
    pl.col('event_time').str.slice(0, 10).n_unique().alias('purchasing_dates'),
)
buyers = by_user.select(
    pl.len().alias('buyers'),
    (pl.col('purchase_event_keys') > 1).sum().alias('buyers_multiple_product_events'),
    (pl.col('purchasing_sessions') > 1).sum().alias('buyers_multiple_sessions'),
    (pl.col('purchasing_dates') > 1).sum().alias('buyers_multiple_dates'),
).row(0, named=True)
report = {
    'definition': 'Exact duplicate means equality of all nine CSV fields, including nulls. Extra copies = sum(group_size - 1). No rows were removed from source files.',
    'monthly': monthly,
    'source_ranges': source_ranges,
    'purchase_duplicate_examples': examples,
    'repeat_buyers': buyers,
    'limitations': [
        'The exact-row audit is per source file; files must cover disjoint timestamp ranges for this to equal a global audit.',
        'Same event key means time, event type, product, user and session; different payload is not an exact duplicate.',
        'Multiple product purchase events are not proof of multiple orders; sessions and dates are proxies.',
        'The audit does not determine whether identical rows are logging errors or real repeated actions.',
    ],
}
print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
