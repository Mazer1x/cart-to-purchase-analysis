"""Read-only audit of Nov 7, Nov 22 and Jan 27; JSON to stdout."""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import polars as pl


root = Path('/home/jovyan/work/data')
results = []
for filename, targets in [
    ('2019-Nov.csv', ['2019-11-07', '2019-11-22']),
    ('2020-Jan.csv', ['2020-01-27']),
]:
    print(f'Examining {filename}', file=sys.stderr, flush=True)
    df = pl.read_csv(root / filename)
    columns = df.columns
    df = df.with_columns(pl.col('event_time').str.slice(0, 10).alias('date'))
    for day in targets:
        d = df.filter(pl.col('date') == day)
        clean = d.unique(subset=columns)
        item = {'date': day, 'visitors': d['user_id'].drop_nulls().n_unique(), 'types': []}
        for typ in ['view', 'cart', 'remove_from_cart', 'purchase']:
            t = d.filter((pl.col('event_type') == typ) & (pl.col('price') > 0))
            tc = clean.filter((pl.col('event_type') == typ) & (pl.col('price') > 0))
            user_sums = t.group_by('user_id').agg(pl.col('price').sum().alias('amount')).sort('amount', descending=True)
            product_sums = t.group_by('product_id').agg(pl.col('price').sum().alias('amount')).sort('amount', descending=True)
            amount = t['price'].sum()
            item['types'].append({
                'event_type': typ,
                'positive_price_rows': t.height,
                'users': t['user_id'].drop_nulls().n_unique(),
                'amount': amount,
                'dedup_amount': tc['price'].sum(),
                'extra_exact_rows': t.height - tc.height,
                'top1_user_share': user_sums.head(1)['amount'].sum() / amount,
                'top10_users_share': user_sums.head(10)['amount'].sum() / amount,
                'top1_product_share': product_sums.head(1)['amount'].sum() / amount,
                'top10_products_share': product_sums.head(10)['amount'].sum() / amount,
            })
        start = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
        baseline = df.filter((pl.col('date') >= start) & (pl.col('date') < day) & (pl.col('event_type') == 'view') & (pl.col('price') > 0))
        prices_before = baseline.group_by('product_id').agg(pl.col('price').median().alias('before'))
        prices_day = d.filter((pl.col('event_type') == 'view') & (pl.col('price') > 0)).group_by('product_id').agg(pl.col('price').median().alias('on_day'))
        comparison = prices_before.join(prices_day, on='product_id').with_columns((pl.col('on_day') / pl.col('before')).alias('ratio'))
        item['same_product_view_prices'] = comparison.select(
            pl.len().alias('matched_products'),
            pl.col('ratio').median().alias('median_price_ratio'),
            (pl.col('ratio') < .98).mean().alias('share_products_price_down_over_2pct'),
            (pl.col('ratio') > 1.02).mean().alias('share_products_price_up_over_2pct'),
        ).row(0, named=True)
        item['same_product_view_prices']['baseline_first_available_date'] = baseline['date'].min()
        item['same_product_view_prices']['baseline_last_available_date'] = baseline['date'].max()
        # Inspect the most frequent source-month session shapes that have cart
        # on the target date; source-month boundary caveat applies.
        keys = d.filter(pl.col('event_type') == 'cart').select('user_id', 'user_session').drop_nulls().unique()
        session_rows = df.join(keys, on=['user_id', 'user_session'], how='semi')
        shapes = session_rows.group_by('user_id', 'user_session').agg(
            pl.len().alias('rows'),
            (pl.col('event_type') == 'view').sum().alias('views'),
            (pl.col('event_type') == 'cart').sum().alias('carts'),
            (pl.col('event_type') == 'remove_from_cart').sum().alias('removals'),
            (pl.col('event_type') == 'purchase').sum().alias('purchases'),
            pl.col('product_id').n_unique().alias('products'),
        )
        item['top_cart_session_shapes'] = shapes.group_by('rows', 'views', 'carts', 'removals', 'purchases', 'products').len().sort('len', descending=True).head(8).to_dicts()
        item['cart_sessions'] = keys.height
        results.append(item)

print(json.dumps(results, ensure_ascii=False, indent=2), flush=True)
