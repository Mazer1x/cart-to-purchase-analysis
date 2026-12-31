"""Compare prices of actually purchased SKUs, read-only.

Run inside Jupyter. Exact duplicate source rows are collapsed for this audit.
Uses purchase price > 0; a row is a product event, not an identified order/unit.
JSON report is printed to stdout; progress to stderr.
"""
import gc
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import polars as pl


parts = []
raw_rows = 0
for path in sorted(Path('/home/jovyan/work/data').glob('*.csv')):
    print(f'Reading purchases: {path.name}', file=sys.stderr, flush=True)
    purchase = (
        pl.scan_csv(path)
        .filter((pl.col('event_type') == 'purchase') & (pl.col('price') > 0))
        .unique()  # Equality of all original nine fields, before projection.
        .select('event_time', 'product_id', 'price', 'user_id')
        .collect()
    )
    parts.append(purchase)
    del purchase
    gc.collect()

purchases = pl.concat(parts).with_columns(
    pl.col('event_time').str.slice(0, 10).alias('date')
)
del parts


def reference_prices(start, end):
    return (
        purchases.filter((pl.col('date') >= start) & (pl.col('date') < end))
        .group_by('product_id')
        .agg(
            pl.col('price').median().alias('reference_price'),
            pl.len().alias('reference_rows'),
            pl.col('date').n_unique().alias('reference_days'),
        )
    )


def compare(day, reference, label, reference_start, reference_end):
    target = purchases.filter(pl.col('date') == day)
    day_skus = target.group_by('product_id').agg(
        pl.col('price').median().alias('day_median_price'),
        pl.col('price').min().alias('day_min_price'),
        pl.col('price').max().alias('day_max_price'),
        pl.len().alias('purchase_rows'),
        pl.col('price').sum().alias('purchase_amount'),
    )
    matched_skus = day_skus.join(reference, on='product_id').with_columns(
        (pl.col('day_median_price') / pl.col('reference_price') - 1).alias('price_change')
    )
    matched_rows = target.join(reference, on='product_id')
    amounts = matched_rows.select(
        pl.col('price').sum().alias('actual'),
        pl.col('reference_price').sum().alias('reference_same_purchase_rows'),
    ).row(0, named=True)
    stats = matched_skus.select(
        pl.len().alias('matched_skus'),
        pl.col('price_change').median().alias('median_sku_price_change'),
        (pl.col('price_change') < -.02).mean().alias('sku_share_down_over_2pct'),
        (pl.col('price_change') > .02).mean().alias('sku_share_up_over_2pct'),
    ).row(0, named=True)
    strict = matched_skus.filter((pl.col('reference_days') >= 3) & (pl.col('reference_rows') >= 5))
    stats['strict_reference'] = strict.select(
        pl.len().alias('matched_skus'),
        pl.col('price_change').median().alias('median_sku_price_change'),
        (pl.col('price_change') < -.02).mean().alias('sku_share_down_over_2pct'),
    ).row(0, named=True)
    row_stats = matched_rows.select(
        (pl.col('price') < pl.col('reference_price') * .98).mean()
        .alias('purchase_row_share_below_reference_over_2pct'),
    ).row(0, named=True)
    stats.update(row_stats)
    stats.update({
        'date': day,
        'reference': label,
        'reference_start_inclusive': reference_start,
        'reference_end_exclusive': reference_end,
        'all_purchased_skus': day_skus.height,
        'all_purchase_rows': target.height,
        'matched_purchase_rows': matched_rows.height,
        'matched_rows_coverage': matched_rows.height / target.height,
        'purchase_amount': target['price'].sum(),
        'buyers': target['user_id'].drop_nulls().n_unique(),
        'same_composition_price_change': amounts['actual'] / amounts['reference_same_purchase_rows'] - 1,
        'matched_actual_sum': amounts['actual'],
        'matched_reference_sum': amounts['reference_same_purchase_rows'],
    })
    return stats, matched_skus


targets = ['2019-11-07', '2019-11-08', '2019-11-11', '2019-11-22', '2019-11-23',
           '2019-11-29', '2020-01-27', '2020-01-28']
results = []
examples = []
for day in targets:
    start = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    stats, matched = compare(day, reference_prices(start, day), 'previous_7_days', start, day)
    results.append(stats)
    if day in ['2019-11-07', '2019-11-11', '2019-11-22', '2020-01-27']:
        sample = matched.filter((pl.col('reference_days') >= 3) & (pl.col('reference_rows') >= 5)).sort('purchase_rows', descending=True).head(8)
        for row in sample.to_dicts():
            row['date'] = day
            examples.append(row)

# Fixed early-November reference avoids a prolonged discount disappearing
# from the comparison merely because it has entered the rolling baseline.
fixed_november = reference_prices('2019-11-01', '2019-11-07')
fixed_january = reference_prices('2020-01-13', '2020-01-27')
timeline = []
for day in purchases['date'].unique().sort().to_list():
    if '2019-11-01' <= day <= '2019-12-06':
        stats, _ = compare(day, fixed_november, 'fixed_nov_01_06', '2019-11-01', '2019-11-07')
        timeline.append(stats)
    elif '2020-01-20' <= day <= '2020-02-03':
        stats, _ = compare(day, fixed_january, 'fixed_jan_13_26', '2020-01-13', '2020-01-27')
        timeline.append(stats)

print(json.dumps({
    'definition': 'Only positive-price purchase rows. Exact duplicates across all nine source fields collapsed within each disjoint monthly source. Compare identical product_id, using median observed purchase prices per SKU in the reference window.',
    'target_days': results,
    'fixed_reference_timeline': timeline,
    'popular_product_examples': examples,
    'limitations': [
        'Recorded purchase price is not proof of final paid amount; coupons, shipping and order-level discounts are unavailable.',
        'SKU changes receive equal weights in median_sku_price_change and sku_share_down_over_2pct.',
        'same_composition_price_change weights reference prices by actual target-day purchase rows, using only matched SKUs; not a quantity-based or order-based index.',
        'A median reference price can mix promotions; fixed baselines supplement the rolling comparison.',
        'Strict-reference sensitivity uses SKUs observed on >=3 reference dates and in >=5 purchase rows.',
        'Prices alone cannot identify campaign names or prove the causal effect of discounts.',
    ],
}, ensure_ascii=False, indent=2), flush=True)
