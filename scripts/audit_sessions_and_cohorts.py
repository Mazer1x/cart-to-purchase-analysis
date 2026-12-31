"""Read-only full-history audit, partitioned by user to bound RAM.

Run inside the Jupyter container. Temporary parquet files are removed on exit.
No changes to raw CSVs, PostgreSQL, notebook or activity-window definitions.
The 30-minute threshold is only a pause diagnostic, not re-sessionization.
"""
import gc
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import polars as pl


BUCKETS = 16
DAY = 86400
WEEK = 7 * DAY
SOURCES = Path('/home/jovyan/work/data')


def log(message):
    print(message, file=sys.stderr, flush=True)


def make_cohort(e, last_time):
    carts = e.filter((pl.col('kind') == 1) & pl.col('session').is_not_null()).drop_nulls('user')
    first = carts.group_by('user').agg(pl.col('t').min().alias('t0'))
    ties = carts.join(first, on='user').filter(pl.col('t') == pl.col('t0')).group_by('user').agg(
        pl.col('session').n_unique().alias('source_sessions_at_t0')
    )
    # A deterministic tie-breaker, explicitly reported if multiple sessions
    # have a cart at the same earliest second. No within-second order assumed.
    cohort = carts.sort('user', 't', 'session', 'product').group_by('user', maintain_order=True).agg(
        pl.col('t').first().alias('t0'),
        pl.col('session').first().alias('source_session'),
    ).join(ties, on='user').with_columns((pl.col('t0') + WEEK <= last_time).alias('complete_7d'))
    assert cohort.height == cohort['user'].n_unique()
    purchase = e.filter((pl.col('kind') == 3) & (pl.col('cents') > 0) & pl.col('session').is_not_null()).drop_nulls('user')
    joined = purchase.join(cohort, on='user', how='inner')
    eligible_purchase = purchase.join(cohort.select('user'), on='user', how='semi')
    assert joined.height == eligible_purchase.height
    assert joined['cents'].sum() == eligible_purchase['cents'].sum()
    assert (joined['cents'] * joined['copies'].cast(pl.Int64)).sum() == (eligible_purchase['cents'] * eligible_purchase['copies'].cast(pl.Int64)).sum()
    within = joined.filter((pl.col('t') >= pl.col('t0')) & (pl.col('t') < pl.col('t0') + WEEK))
    outcomes = within.group_by('user').agg(
        (pl.col('t') < pl.col('t0') + DAY).any().alias('bought_24h'),
        pl.lit(True).alias('bought_7d'),
        (pl.col('session') == pl.col('source_session')).any().alias('same_session_7d'),
        (pl.col('session') != pl.col('source_session')).any().alias('other_session_7d'),
        (pl.col('t') == pl.col('t0')).any().alias('purchase_at_t0'),
        pl.col('cents').sum().alias('dedup_revenue_cents'),
        (pl.col('cents') * pl.col('copies').cast(pl.Int64)).sum().alias('raw_revenue_cents'),
        pl.col('t').min().alias('first_purchase_time'),
    )
    all_events = e.join(cohort.select('user', 't0', 'source_session'), on='user', how='inner')
    assert all_events.height == e.join(cohort.select('user'), on='user', how='semi').height
    returns = all_events.filter(
        (pl.col('t') >= pl.col('t0')) & (pl.col('t') < pl.col('t0') + WEEK)
        & pl.col('session').is_not_null() & (pl.col('session') != pl.col('source_session'))
    ).group_by('user').agg(pl.lit(True).alias('returned_other_session_7d'))
    final = cohort.join(outcomes, on='user', how='left').join(returns, on='user', how='left').with_columns(
        pl.col('bought_24h', 'bought_7d', 'same_session_7d', 'other_session_7d', 'purchase_at_t0', 'returned_other_session_7d').fill_null(False),
        pl.col('dedup_revenue_cents', 'raw_revenue_cents').fill_null(0),
        pl.from_epoch('t0', time_unit='s').dt.strftime('%Y-%m').alias('month'),
        pl.from_epoch('t0', time_unit='s').dt.strftime('%Y-%m-%d').alias('date'),
    ).with_columns(
        (pl.col('first_purchase_time') - pl.col('t0')).alias('first_purchase_lag_seconds'),
        (pl.col('bought_7d') & ~pl.col('same_session_7d')).alias('other_session_only_7d'),
    )
    assert final.height == cohort.height
    assert final.filter(pl.col('bought_24h') & ~pl.col('bought_7d')).height == 0
    assert final.filter(pl.col('raw_revenue_cents') < pl.col('dedup_revenue_cents')).height == 0
    assert final.filter(pl.col('first_purchase_lag_seconds') < 0).height == 0
    return final, {
        'candidate_users': cohort.height,
        'purchase_rows_before_join': eligible_purchase.height,
        'purchase_rows_after_join': joined.height,
        'event_rows_after_join': all_events.height,
        'ambiguous_source_session_users': final.filter(pl.col('source_sessions_at_t0') > 1).height,
    }


def sequence_audit(e):
    carts = e.filter(pl.col('kind') == 1).drop_nulls('user')
    targets = e.filter((pl.col('kind') == 2) | ((pl.col('kind') == 3) & (pl.col('cents') > 0))).drop_nulls('user')
    first_user = carts.group_by('user').agg(pl.col('t').min().alias('any_cart_time'))
    first_sku = carts.group_by('user', 'product').agg(pl.col('t').min().alias('sku_cart_time'))
    first_session_sku = carts.drop_nulls('session').group_by('user', 'session', 'product').agg(pl.col('t').min().alias('session_cart_time'))
    joined = targets.join(first_user, on='user', how='left').join(first_sku, on=['user', 'product'], how='left').join(first_session_sku, on=['user', 'session', 'product'], how='left')
    assert joined.height == targets.height
    assert joined['copies'].sum() == targets['copies'].sum()
    joined = joined.with_columns(pl.from_epoch('t', time_unit='s').dt.strftime('%Y-%m').alias('month'))
    parts = []
    for scope, column in [('any_sku_same_user', 'any_cart_time'), ('same_sku_same_user', 'sku_cart_time'), ('same_sku_same_user_session', 'session_cart_time')]:
        x = joined if scope != 'same_sku_same_user_session' else joined.filter(pl.col('session').is_not_null())
        before = (pl.col(column) < pl.col('t')).fill_null(False)
        tie = (pl.col(column) == pl.col('t')).fill_null(False)
        parts.append(x.group_by('month', 'kind').agg(
            pl.len().alias('dedup_targets'),
            pl.col('copies').cast(pl.Int64).sum().alias('raw_targets'),
            before.sum().alias('dedup_with_earlier_cart'),
            tie.sum().alias('dedup_first_cart_same_second'),
            (~before & ~tie).sum().alias('dedup_no_cart_at_or_before'),
            pl.col('copies').filter(before).cast(pl.Int64).sum().alias('raw_with_earlier_cart'),
            pl.col('copies').filter(tie).cast(pl.Int64).sum().alias('raw_first_cart_same_second'),
            pl.col('copies').filter(~before & ~tie).cast(pl.Int64).sum().alias('raw_no_cart_at_or_before'),
        ).with_columns(pl.lit(scope).alias('scope')))
    return pl.concat(parts)


with tempfile.TemporaryDirectory(prefix='ecommerce-integrity-') as scratch:
    work = Path(scratch)
    source_stats = []
    first_time, last_time = None, None
    for source_index, path in enumerate(sorted(SOURCES.glob('*.csv'))):
        log(f'Preparing bounded partitions: {path.name}')
        raw = pl.read_csv(path, infer_schema_length=10000)
        original_columns = raw.columns
        shapes = raw.drop_nulls(['user_id', 'user_session']).group_by('user_id', 'user_session').agg(
            pl.len().alias('rows'), (pl.col('event_type') == 'view').sum().alias('views'),
            (pl.col('event_type') == 'cart').sum().alias('carts'), pl.col('product_id').n_unique().alias('products'),
        )
        pattern_keys = shapes.filter((pl.col('rows') == 4) & (pl.col('views') == 1) & (pl.col('carts') == 3) & (pl.col('products') == 1)).select('user_id', 'user_session').with_columns(pl.lit(True).alias('flagged'))
        canonical = raw.group_by(original_columns).len(name='copies')
        source_stats.append({'file': path.name, 'raw_rows': raw.height, 'unique_rows': canonical.height, 'flagged_sessions': pattern_keys.height})
        del raw, shapes
        gc.collect()
        e = canonical.join(pattern_keys, on=['user_id', 'user_session'], how='left').select(
            pl.col('user_id').alias('user'), pl.col('user_session').alias('session'),
            pl.col('product_id').alias('product'),
            pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').dt.epoch('s').alias('t'),
            pl.col('event_type').replace_strict({'view': 0, 'cart': 1, 'remove_from_cart': 2, 'purchase': 3}, return_dtype=pl.UInt8).alias('kind'),
            (pl.col('price') * 100).round(0).cast(pl.Int64).alias('cents'),
            'copies', pl.col('flagged').fill_null(False), pl.lit(source_index).cast(pl.UInt8).alias('source'),
        )
        del canonical, pattern_keys
        gc.collect()
        lo, hi = e['t'].min(), e['t'].max()
        first_time = lo if first_time is None else min(first_time, lo)
        last_time = hi if last_time is None else max(last_time, hi)
        for bucket in range(BUCKETS):
            e.filter((pl.col('user').fill_null(-1) % BUCKETS) == bucket).write_parquet(work / f'events-{bucket:02d}-{source_index}.parquet')
        del e
        gc.collect()

    sequence_parts = []
    join_checks = []
    examples = []
    for bucket in range(BUCKETS):
        log(f'Auditing full-history user partition {bucket + 1}/{BUCKETS}')
        e = pl.read_parquet(str(work / f'events-{bucket:02d}-*.parquet'))
        valid = e.drop_nulls(['user', 'session']).sort('user', 'session', 't').with_columns(
            pl.col('t').diff().over('user', 'session').alias('gap')
        )
        sessions = valid.group_by('user', 'session').agg(
            pl.col('t').min().alias('start'), pl.col('t').max().alias('end'),
            pl.len().alias('dedup_rows'), pl.col('copies').cast(pl.Int64).sum().alias('raw_rows'),
            pl.col('gap').max().fill_null(0).alias('largest_gap_seconds'),
            (pl.col('gap') > 1800).sum().alias('gaps_over_30min'),
            (pl.col('gap') > DAY).sum().alias('gaps_over_24h'),
            (pl.col('t') // DAY).n_unique().alias('days'),
            pl.col('source').n_unique().alias('source_months'),
            (pl.col('kind') == 3).any().alias('has_purchase_event'),
        ).with_columns((pl.col('end') - pl.col('start')).alias('duration_seconds'))
        sessions.write_parquet(work / f'sessions-{bucket:02d}.parquet')
        examples.extend(sessions.sort('duration_seconds', descending=True).head(2).to_dicts())
        del valid, sessions
        gc.collect()
        sequence_parts.append(sequence_audit(e))
        base, checks = make_cohort(e, last_time)
        checks.update({'bucket': bucket, 'variant': 'base'})
        join_checks.append(checks)
        base.write_parquet(work / f'cohort-base-{bucket:02d}.parquet')
        del base
        without, checks = make_cohort(e.filter(~pl.col('flagged')), last_time)
        checks.update({'bucket': bucket, 'variant': 'without_flagged_sessions'})
        join_checks.append(checks)
        without.write_parquet(work / f'cohort-filtered-{bucket:02d}.parquet')
        del without, e
        gc.collect()

    log('Combining full-history session and cohort diagnostics')
    sessions = pl.scan_parquet(str(work / 'sessions-*.parquet'))
    session_summary = sessions.select(
        pl.len().alias('user_session_pairs'),
        (pl.col('duration_seconds') == 0).sum().alias('zero_duration_pairs'),
        (pl.col('duration_seconds') > 1800).sum().alias('duration_over_30min'),
        (pl.col('duration_seconds') > DAY).sum().alias('duration_over_24h'),
        (pl.col('duration_seconds') > WEEK).sum().alias('duration_over_7d'),
        (pl.col('duration_seconds') > 30 * DAY).sum().alias('duration_over_30d'),
        (pl.col('largest_gap_seconds') > 1800).sum().alias('pairs_with_gap_over_30min'),
        (pl.col('largest_gap_seconds') > DAY).sum().alias('pairs_with_gap_over_24h'),
        (pl.col('days') > 1).sum().alias('pairs_on_multiple_utc_dates'),
        (pl.col('source_months') > 1).sum().alias('pairs_on_multiple_source_months'),
        pl.col('duration_seconds').median().alias('median_duration_seconds'),
        pl.col('duration_seconds').quantile(.95).alias('p95_duration_seconds'),
        pl.col('duration_seconds').quantile(.99).alias('p99_duration_seconds'),
        pl.col('duration_seconds').max().alias('max_duration_seconds'),
        pl.col('raw_rows').sum().alias('raw_rows_with_session_and_user'),
        pl.col('raw_rows').filter(pl.col('duration_seconds') > DAY).sum().alias('raw_rows_in_pairs_over_24h'),
    ).collect().row(0, named=True)
    uuids = sessions.group_by('session').agg(pl.col('user').n_unique().alias('users')).select(
        pl.len().alias('distinct_session_ids'),
        (pl.col('users') > 1).sum().alias('session_ids_used_by_multiple_users'),
        pl.col('users').max().alias('max_users_per_session_id'),
    ).collect().row(0, named=True)
    sequence = pl.concat(sequence_parts).group_by('scope', 'month', 'kind').agg(pl.exclude('scope', 'month', 'kind').sum()).sort('scope', 'month', 'kind')
    summaries = []
    completeness = []
    peak_dates = ['2019-11-07', '2019-11-08', '2019-11-22', '2019-11-23', '2019-11-29', '2020-01-27', '2020-01-28', '2020-02-03']
    for variant, pattern, revenue_col in [
        ('raw', 'cohort-base-*.parquet', 'raw_revenue_cents'),
        ('dedup', 'cohort-base-*.parquet', 'dedup_revenue_cents'),
        ('dedup_without_flagged_sessions', 'cohort-filtered-*.parquet', 'dedup_revenue_cents'),
    ]:
        cohort = pl.scan_parquet(str(work / pattern))
        coverage = cohort.group_by('month').agg(
            pl.len().alias('candidate_users'), pl.col('complete_7d').sum().alias('complete_7d_users'),
            (pl.col('t0') + DAY <= last_time).sum().alias('complete_24h_users'),
            (pl.col('source_sessions_at_t0') > 1).sum().alias('ambiguous_source_session_users'),
        ).sort('month').collect().to_dicts()
        for row in coverage:
            row['variant'] = variant
            completeness.append(row)
        full = cohort.filter(pl.col('complete_7d'))
        for granularity, grouped in [('all', full.with_columns(pl.lit('all').alias('group')).group_by('group')),
                                     ('month', full.group_by(pl.col('month').alias('group'))),
                                     ('peak_vs_other_cart_entry_days', full.with_columns(pl.when(pl.col('date').is_in(peak_dates)).then(pl.lit('peak_entry_days')).otherwise(pl.lit('other_entry_days')).alias('group')).group_by('group'))]:
            stats = grouped.agg(
                pl.len().alias('users'), pl.col('bought_24h').sum().alias('buyers_24h'), pl.col('bought_7d').sum().alias('buyers_7d'),
                pl.col('same_session_7d').sum().alias('same_session_buyers'),
                pl.col('other_session_only_7d').sum().alias('other_session_only_buyers'),
                (~pl.col('bought_7d')).sum().alias('no_purchase_7d_users'),
                pl.col(revenue_col).sum().alias('revenue_cents'),
                pl.col('first_purchase_lag_seconds').median().alias('median_seconds_to_purchase_among_buyers'),
                pl.col('purchase_at_t0').sum().alias('users_purchase_at_t0_same_second'),
                pl.col('returned_other_session_7d').sum().alias('returned_other_session_users'),
                (pl.col('source_sessions_at_t0') > 1).sum().alias('ambiguous_source_session_users'),
            ).sort('group').collect().to_dicts()
            for row in stats:
                row.update({'variant': variant, 'granularity': granularity})
                assert row['buyers_24h'] <= row['buyers_7d'] <= row['users']
                assert row['same_session_buyers'] + row['other_session_only_buyers'] + row['no_purchase_7d_users'] == row['users']
                row['conversion_24h'] = row['buyers_24h'] / row['users'] if row['users'] else None
                row['conversion_7d'] = row['buyers_7d'] / row['users'] if row['users'] else None
                row['rpu7'] = row['revenue_cents'] / 100 / row['users'] if row['users'] else None
                summaries.append(row)

    report = {
        'definitions': {
            'session_key': ['user_id', 'user_session'],
            'session_history': 'Full five-month history, not limited to monthly files. Thirty minutes is only a descriptive gap threshold; original sessions are not split.',
            'cart_entry': 'First observed cart with non-null user and session; cart price is not an eligibility filter. Lexicographic source-session tie-breaker at t0 is deterministic, and ambiguous users are reported.',
            'purchase': 'Positive-price purchase with non-null user and session. Windows [t0,t0+24h) and [t0,t0+168h), same cohort with complete seven-day observation for both metrics.',
            'last_event': datetime.fromtimestamp(last_time, tz=timezone.utc).isoformat(),
            'first_event': datetime.fromtimestamp(first_time, tz=timezone.utc).isoformat(),
            'same_second': 'A purchase exactly at t0 is included by the half-open window but event order within the second is unknown; counts reported.',
            'pattern': 'Flag one view + three cart rows, one SKU, four raw source rows in a (user,session) pair inside a monthly source. Remove marked sessions, not all history of their users. This is sensitivity analysis, not a validated bot classifier.',
            'sequence': 'Targets: positive-price purchases, and removals regardless of price. Cart existence uses all observed cart rows; comparisons are strictly earlier, first matching cart at same second, or none at/before. Session-scoped metrics exclude targets with missing session.',
            'units': 'Revenue is sum of event price, not confirmed payment; one cohort row per user, not per cart/order.',
        },
        'sources': source_stats,
        'sessions': session_summary,
        'session_id_reuse': uuids,
        'long_session_examples': sorted(examples, key=lambda x: x['duration_seconds'], reverse=True)[:5],
        'sequence_checks': sequence.to_dicts(),
        'join_checks': join_checks,
        'cohort_completeness': completeness,
        'cohort_metrics': summaries,
        'limitations': [
            'No independent event or payment reference; sequence anomalies can reflect prior history, direct purchase or missing events.',
            'The existing analytics database has only public.events and the notebook has no primary first-cart cohort table. This audit builds a temporary reference, not a review of a nonexistent production cohort pipeline.',
            'Entry-day peak comparisons are descriptive and not randomized. Time stability here tests cleaning sensitivity, not a prespecified product-segment hypothesis.',
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
