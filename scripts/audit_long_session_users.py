"""Describe users with any (user,session) span >48h, without changing data.

Run inside Jupyter. Partition by user to bound memory. Exact source duplicates
are collapsed but their multiplicity is retained for duplicate-rate checks.
Matched summaries are descriptive reweighting, not causal/predictive effects.
"""
import gc
import json
import sys
import tempfile
from pathlib import Path

import polars as pl


BUCKETS = 16
DAY = 86400


def log(s):
    print(s, file=sys.stderr, flush=True)


with tempfile.TemporaryDirectory(prefix='ecommerce-long-session-users-') as scratch:
    work = Path(scratch)
    for i, path in enumerate(sorted(Path('/home/jovyan/work/data').glob('*.csv'))):
        log(f'Preparing {path.name}')
        raw = pl.read_csv(path, infer_schema_length=10000)
        canonical = raw.group_by(raw.columns).len(name='copies')
        del raw
        e = canonical.select(
            pl.col('user_id').alias('user'), pl.col('user_session').alias('session'),
            pl.col('product_id').alias('product'),
            pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').dt.epoch('s').alias('t'),
            pl.col('event_type').replace_strict({'view': 0, 'cart': 1, 'remove_from_cart': 2, 'purchase': 3}, return_dtype=pl.UInt8).alias('kind'),
            (pl.col('price') * 100).round(0).cast(pl.Int64).alias('cents'), 'copies',
        ).drop_nulls('user')
        del canonical
        for bucket in range(BUCKETS):
            e.filter((pl.col('user') % BUCKETS) == bucket).write_parquet(work / f'events-{bucket:02d}-{i}.parquet')
        del e
        gc.collect()

    long_sessions_parts = []
    for bucket in range(BUCKETS):
        log(f'Profiling users {bucket+1}/{BUCKETS}')
        e = pl.read_parquet(str(work / f'events-{bucket:02d}-*.parquet'))
        sessions = e.drop_nulls('session').sort('user', 'session', 't').with_columns(
            pl.col('t').diff().over('user', 'session').alias('gap')
        ).group_by('user', 'session').agg(
            pl.col('t').min().alias('start'), pl.col('t').max().alias('end'),
            pl.len().alias('session_events'),
            (pl.col('t') // DAY).n_unique().alias('session_active_dates'),
            (pl.col('gap') > 1800).sum().alias('gaps_over_30min'),
            (pl.col('gap') > DAY).sum().alias('gaps_over_24h'),
            pl.col('gap').max().fill_null(0).alias('max_gap_seconds'),
            ((pl.col('t') // DAY).filter((pl.col('kind') == 3) & (pl.col('cents') > 0))).n_unique().alias('purchase_dates'),
            ((pl.col('kind') == 3) & (pl.col('cents') > 0)).sum().alias('purchase_rows'),
        ).with_columns((pl.col('end') - pl.col('start')).alias('span'))
        long_sessions = sessions.filter(pl.col('span') > 2 * DAY)
        long_sessions_parts.append(long_sessions)
        per_user_sessions = sessions.group_by('user').agg(
            (pl.col('span') > 2 * DAY).any().alias('long_session_user'),
            (pl.col('span') > 2 * DAY).sum().alias('long_sessions'),
            pl.col('session_events').filter(pl.col('span') > 2 * DAY).sum().alias('long_session_events'),
            pl.col('session_events').max().alias('max_events_in_one_session'),
        )
        buy = (pl.col('kind') == 3) & (pl.col('cents') > 0)
        profile = e.group_by('user').agg(
            pl.col('t').min().alias('first'), pl.col('t').max().alias('last'),
            pl.len().alias('events'), pl.col('copies').cast(pl.Int64).sum().alias('raw_events'),
            (pl.col('t') // DAY).n_unique().alias('active_dates'),
            pl.col('session').drop_nulls().n_unique().alias('session_ids'),
            pl.col('product').n_unique().alias('products'),
            (pl.col('kind') == 0).sum().alias('views'),
            (pl.col('kind') == 1).sum().alias('carts'),
            (pl.col('kind') == 2).sum().alias('removals'),
            buy.sum().alias('purchase_rows'),
            (pl.col('t') // DAY).filter(buy).n_unique().alias('purchase_dates'),
            pl.col('cents').filter(buy).sum().alias('purchase_cents'),
        ).join(per_user_sessions, on='user', how='left').with_columns(
            pl.col('long_session_user').fill_null(False),
            pl.col('long_sessions', 'long_session_events', 'max_events_in_one_session').fill_null(0),
            (pl.col('last') - pl.col('first')).alias('observed_span'),
            pl.from_epoch('first', time_unit='s').dt.strftime('%Y-%m').alias('first_month'),
            (pl.col('purchase_rows') > 0).alias('buyer'),
            (pl.col('purchase_dates') > 1).alias('repeat_purchase_dates'),
            (pl.col('carts') > 0).alias('cart_user'),
            (pl.col('removals') > 0).alias('removal_user'),
            ((pl.col('raw_events') - pl.col('events')) / pl.col('raw_events')).alias('user_duplicate_share'),
        ).with_columns(
            (pl.col('long_session_events') / pl.col('events')).alias('long_id_event_share'),
            (pl.col('max_events_in_one_session') / pl.col('events')).alias('dominant_session_event_share'),
            pl.col('events').cast(pl.Float64).log(2).floor().cast(pl.Int32).alias('event_bin'),
            pl.when(pl.col('active_dates') == 1).then(0)
            .when(pl.col('active_dates') <= 3).then(1)
            .when(pl.col('active_dates') <= 7).then(2)
            .when(pl.col('active_dates') <= 14).then(3)
            .when(pl.col('active_dates') <= 29).then(4).otherwise(5).alias('active_day_bin'),
            pl.when(pl.col('observed_span') <= 7*DAY).then(0)
            .when(pl.col('observed_span') <= 30*DAY).then(1)
            .when(pl.col('observed_span') <= 90*DAY).then(2).otherwise(3).alias('span_bin'),
        )
        profile.write_parquet(work / f'users-{bucket:02d}.parquet')
        del e, sessions, per_user_sessions, profile
        gc.collect()

    profiles = pl.read_parquet(str(work / 'users-*.parquet'))
    assert profiles.height == profiles['user'].n_unique() == 1639358
    assert profiles.filter(pl.col('long_session_user')).height == 19685
    long_sessions = pl.concat(long_sessions_parts)
    assert long_sessions.height == 26021

    def describe(frame, label):
        x = frame.select(
            pl.len().alias('users'),
            pl.col('events').sum().alias('events'), pl.col('raw_events').sum().alias('raw_events'),
            pl.col('buyer').sum().alias('buyers'),
            pl.col('repeat_purchase_dates').sum().alias('users_buying_on_multiple_dates'),
            pl.col('cart_user').mean().alias('cart_user_rate'),
            pl.col('removal_user').mean().alias('removal_user_rate'),
            pl.col('events').median().alias('median_events'),
            pl.col('events').quantile(.9).alias('p90_events'),
            pl.col('active_dates').median().alias('median_active_dates'),
            pl.col('session_ids').median().alias('median_session_ids'),
            pl.col('products').median().alias('median_products'),
            pl.col('observed_span').median().alias('median_observed_span_seconds'),
            pl.col('purchase_dates').filter(pl.col('buyer')).median().alias('median_purchase_dates_among_buyers'),
            pl.col('purchase_cents').sum().alias('purchase_cents'),
            pl.col('purchase_rows').sum().alias('purchase_rows'),
            pl.col('carts').sum().alias('carts'), pl.col('removals').sum().alias('removals'),
            pl.col('dominant_session_event_share').median().alias('median_dominant_session_event_share'),
            pl.col('long_id_event_share').median().alias('median_long_id_event_share'),
            (pl.col('long_id_event_share') >= .5).sum().alias('users_majority_events_under_long_ids'),
            (pl.col('session_ids') == 1).sum().alias('users_one_session_id'),
        ).row(0, named=True)
        x.update({'group': label, 'buyer_rate': x['buyers']/x['users'],
                  'repeat_purchase_date_rate_all_users': x['users_buying_on_multiple_dates']/x['users'],
                  'repeat_purchase_date_rate_among_buyers': x['users_buying_on_multiple_dates']/x['buyers'] if x['buyers'] else None,
                  'event_weighted_duplicate_share': (x['raw_events']-x['events'])/x['raw_events'],
                  'remove_to_cart_row_ratio': x['removals']/x['carts'] if x['carts'] else None})
        return x

    focus = profiles.filter(pl.col('long_session_user'))
    others = profiles.filter(~pl.col('long_session_user'))
    eligible_others = others.filter(pl.col('observed_span') > 2*DAY)
    summaries = [describe(focus, 'users_with_session_span_over_48h'),
                 describe(others, 'all_other_users'),
                 describe(eligible_others, 'other_users_observed_span_over_48h')]

    # Descriptive standardization: controls weighted to focus distribution.
    strata = ['first_month', 'active_day_bin', 'event_bin', 'span_bin']
    metrics = ['buyer', 'repeat_purchase_dates', 'cart_user', 'removal_user',
               'session_ids', 'products', 'carts', 'removals', 'purchase_cents', 'user_duplicate_share']
    f = focus.group_by(strata).agg(pl.len().alias('focus_n'), *[pl.col(c).cast(pl.Float64).mean().alias('focus_'+c) for c in metrics])
    controls = eligible_others.group_by(strata).agg(pl.len().alias('control_n'), *[pl.col(c).cast(pl.Float64).mean().alias('control_'+c) for c in metrics])
    common = f.join(controls, on=strata, how='inner')
    covered = common['focus_n'].sum()
    matched = {'strata': strata, 'focus_users_covered': covered, 'focus_users_total': focus.height,
               'coverage': covered/focus.height, 'control_users_in_common_strata': common['control_n'].sum(),
               'metrics': []}
    for metric in metrics:
        matched['metrics'].append({'metric': metric,
            'focus_mean': common.select((pl.col('focus_'+metric)*pl.col('focus_n')).sum()).item()/covered,
            'reweighted_control_mean': common.select((pl.col('control_'+metric)*pl.col('focus_n')).sum()).item()/covered})

    session_summary = long_sessions.select(
        pl.len().alias('long_user_session_pairs'),
        pl.col('span').median().alias('median_span_seconds'),
        pl.col('session_active_dates').median().alias('median_active_dates'),
        pl.col('session_events').median().alias('median_events'),
        pl.col('gaps_over_30min').median().alias('median_gaps_over_30min'),
        pl.col('gaps_over_24h').median().alias('median_gaps_over_24h'),
        (pl.col('gaps_over_24h') > 0).sum().alias('pairs_with_gap_over_24h'),
        (pl.col('purchase_rows') > 0).sum().alias('pairs_with_purchase'),
        (pl.col('purchase_dates') > 1).sum().alias('pairs_with_purchase_on_multiple_dates'),
    ).row(0, named=True)
    by_first_month = profiles.group_by('first_month', 'long_session_user').agg(
        pl.len().alias('users'), pl.col('buyer').mean().alias('buyer_rate'),
        pl.col('events').median().alias('median_events'),
    ).sort('first_month', 'long_session_user')
    print(json.dumps({
        'definition': 'Focus: users with at least one non-null (user_id,user_session) pair whose last-first event exceeds 48h in full five-month history. All events count for activity. Behavioral counts use exact nine-field deduplicated rows; raw multiplicity retained for duplicate shares. Purchases require price >0, not session validity. Purchase dates, product rows and source session IDs are not orders.',
        'groups': summaries,
        'long_session_pairs': session_summary,
        'matched_descriptive_comparison': matched,
        'first_observed_month': by_first_month.to_dicts(),
        'limitations': [
            'Group membership requires a long observed span and returning activity, so comparison with one-event users is mechanically biased.',
            'Descriptive strata match first observed month, active-day range, power-of-two event-count range and observed-span range; they do not establish causal effects or exact equality.',
            'All features use the same five-month history and cannot be interpreted as prospective predictors.',
            'Activity gaps and persistent IDs do not prove continuous visits or bot/human identity.',
        ],
    }, ensure_ascii=False, indent=2), flush=True)
