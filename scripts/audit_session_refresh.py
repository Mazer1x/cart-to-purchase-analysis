"""Empirical session-ID transitions vs gaps between observed user events.

Run inside Jupyter. All four event types count as activity; no price filter.
Only consecutive distinct timestamps with exactly one known session ID at
each endpoint are used. No data changes or session redefinition are made.
"""
import gc
import json
import sys
import tempfile
from pathlib import Path

import polars as pl


BUCKETS = 16
BOUNDS = [30, 60, 300, 900, 1500, 1800, 2100, 3600, 7200, 21600, 43200, 86400, 172800, 604800, 2592000]
LABELS = ['0–30 с', '30–60 с', '1–5 мин', '5–15 мин', '15–25 мин', '25–30 мин',
          '30–35 мин', '35–60 мин', '1–2 ч', '2–6 ч', '6–12 ч', '12–24 ч',
          '1–2 суток', '2–7 суток', '7–30 суток', '>30 суток']


def transitions(events):
    # There may be multiple product/event rows for one user and timestamp.
    # Do not impose an arbitrary order on different IDs within the same second.
    moments = events.group_by('user', 't').agg(
        pl.col('session').drop_nulls().n_unique().alias('session_ids'),
        pl.col('session').is_null().any().alias('has_null_session'),
        pl.col('session').drop_nulls().first().alias('session'),
    ).with_columns(((pl.col('session_ids') == 1) & ~pl.col('has_null_session')).alias('valid'))
    first_seen = events.drop_nulls('session').group_by('user', 'session').agg(
        pl.col('t').min().alias('session_first_seen')
    )
    moments = moments.join(first_seen, on=['user', 'session'], how='left').sort('user', 't').with_columns(
        pl.col('t').shift(1).over('user').alias('previous_t'),
        pl.col('session').shift(1).over('user').alias('previous_session'),
        pl.col('valid').shift(1).over('user').fill_null(False).alias('previous_valid'),
        pl.col('session').shift(2).over('user').alias('two_steps_back_session'),
    )
    candidates = moments.filter(pl.col('previous_t').is_not_null())
    pairs = candidates.filter(pl.col('valid') & pl.col('previous_valid')).with_columns(
        (pl.col('t') - pl.col('previous_t')).alias('gap_seconds'),
        (pl.col('session') != pl.col('previous_session')).alias('changed'),
        (pl.col('session_first_seen') == pl.col('t')).alias('id_first_seen_now'),
        ((pl.col('t') // 86400) != (pl.col('previous_t') // 86400)).alias('crosses_utc_date'),
        (pl.col('session') == pl.col('two_steps_back_session')).fill_null(False).alias('returns_to_two_steps_back_id'),
    ).with_columns(
        pl.from_epoch('t', time_unit='s').dt.strftime('%Y-%m').alias('month')
    )
    assert pairs.filter(pl.col('gap_seconds') <= 0).height == 0
    quality = {
        'users': events['user'].n_unique(),
        'user_timestamp_moments': moments.height,
        'ambiguous_multiple_id_moments': moments.filter(pl.col('session_ids') > 1).height,
        'moments_with_missing_id': moments.filter(pl.col('has_null_session')).height,
        'candidate_consecutive_pairs': candidates.height,
        'valid_consecutive_pairs': pairs.height,
    }
    return pairs, quality


def agg_counts():
    return [
        pl.len().alias('pairs'),
        pl.col('changed').sum().alias('changed'),
        (pl.col('changed') & pl.col('id_first_seen_now')).sum().alias('changed_to_first_seen_id'),
        (pl.col('changed') & ~pl.col('id_first_seen_now')).sum().alias('changed_to_previously_seen_id'),
        (pl.col('changed') & pl.col('returns_to_two_steps_back_id')).sum().alias('a_b_a_transitions'),
    ]


with tempfile.TemporaryDirectory(prefix='ecommerce-session-refresh-') as scratch:
    work = Path(scratch)
    for i, path in enumerate(sorted(Path('/home/jovyan/work/data').glob('*.csv'))):
        print(f'Preparing activity: {path.name}', file=sys.stderr, flush=True)
        e = (
            pl.scan_csv(path).select('user_id', 'user_session', 'event_time')
            .drop_nulls('user_id').unique()
            .select(pl.col('user_id').alias('user'), pl.col('user_session').alias('session'),
                    pl.col('event_time').str.to_datetime('%Y-%m-%d %H:%M:%S UTC', time_zone='UTC').dt.epoch('s').alias('t'))
            .collect()
        )
        for bucket in range(BUCKETS):
            e.filter((pl.col('user') % BUCKETS) == bucket).write_parquet(work / f'activity-{bucket:02d}-{i}.parquet')
        del e
        gc.collect()

    quality_rows = []
    bin_parts = []
    monthly_parts = []
    midnight_parts = []
    user_bin_parts = []
    for bucket in range(BUCKETS):
        print(f'Consecutive activity: {bucket+1}/{BUCKETS}', file=sys.stderr, flush=True)
        events = pl.read_parquet(str(work / f'activity-{bucket:02d}-*.parquet'))
        pairs, quality = transitions(events)
        quality_rows.append(quality)
        bin_expr = pl.when(pl.col('gap_seconds') <= BOUNDS[0]).then(pl.lit(0))
        for index, bound in enumerate(BOUNDS[1:], 1):
            bin_expr = bin_expr.when(pl.col('gap_seconds') <= bound).then(pl.lit(index))
        pairs = pairs.with_columns(bin_expr.otherwise(len(BOUNDS)).alias('bin'))
        bin_parts.append(pairs.group_by('bin').agg(*agg_counts(), pl.col('user').n_unique().alias('users')))
        monthly_parts.append(pairs.group_by('bin', 'month').agg(*agg_counts()))
        # A second view gives every user equal weight within a gap bin.
        user_bins = pairs.group_by('bin', 'user').agg(pl.col('changed').mean().alias('change_rate'))
        user_bin_parts.append(user_bins.group_by('bin').agg(
            pl.len().alias('user_bin_count'), pl.col('change_rate').sum().alias('sum_user_change_rates')
        ))
        midnight_parts.append(pairs.filter(pl.col('gap_seconds') <= 1800).group_by('crosses_utc_date').agg(*agg_counts()))
        pairs.select('gap_seconds', 'changed', 'id_first_seen_now', 'month').write_parquet(work / f'pairs-{bucket:02d}.parquet')
        del events, pairs, user_bins
        gc.collect()

    quality = {key: sum(row[key] for row in quality_rows) for key in quality_rows[0]}
    bins = pl.concat(bin_parts).group_by('bin').agg(pl.exclude('bin').sum()).sort('bin')
    user_weighted = pl.concat(user_bin_parts).group_by('bin').agg(pl.exclude('bin').sum()).with_columns(
        (pl.col('sum_user_change_rates') / pl.col('user_bin_count')).alias('equal_user_change_rate')
    )
    bins = bins.join(user_weighted.select('bin', 'equal_user_change_rate'), on='bin').with_columns(
        (pl.col('changed') / pl.col('pairs')).alias('change_rate'),
        pl.col('bin').replace_strict(dict(enumerate(LABELS)), return_dtype=pl.String).alias('gap'),
    ).sort('bin')
    monthly = pl.concat(monthly_parts).group_by('bin', 'month').agg(pl.exclude('bin', 'month').sum()).with_columns(
        (pl.col('changed') / pl.col('pairs')).alias('change_rate'),
        pl.col('bin').replace_strict(dict(enumerate(LABELS)), return_dtype=pl.String).alias('gap'),
    ).sort('month', 'bin')
    midnight = pl.concat(midnight_parts).group_by('crosses_utc_date').agg(pl.exclude('crosses_utc_date').sum()).with_columns(
        (pl.col('changed') / pl.col('pairs')).alias('change_rate')
    ).sort('crosses_utc_date')
    all_pairs = pl.scan_parquet(str(work / 'pairs-*.parquet'))
    gap_quantiles = []
    for changed in [False, True]:
        q = all_pairs.filter(pl.col('changed') == changed).select(
            pl.len().alias('pairs'),
            pl.col('gap_seconds').median().alias('median_gap_seconds'),
            pl.col('gap_seconds').quantile(.25).alias('p25_gap_seconds'),
            pl.col('gap_seconds').quantile(.75).alias('p75_gap_seconds'),
            pl.col('gap_seconds').quantile(.95).alias('p95_gap_seconds'),
        ).collect().row(0, named=True)
        q['changed'] = changed
        gap_quantiles.append(q)
    thresholds = []
    for threshold in [300, 900, 1800, 3600, 7200, 21600, 86400]:
        thresholds.append(all_pairs.select(
            (pl.col('gap_seconds') <= threshold).sum().alias('pairs_at_or_below'),
            ((pl.col('gap_seconds') <= threshold) & pl.col('changed')).sum().alias('changed_at_or_below'),
            (pl.col('gap_seconds') > threshold).sum().alias('pairs_above'),
            ((pl.col('gap_seconds') > threshold) & ~pl.col('changed')).sum().alias('same_id_above'),
        ).collect().row(0, named=True) | {'threshold_seconds': threshold})

    report = {
        'definition': 'Gap between adjacent distinct observed UTC timestamps of the same user, using any event type and any price. Both endpoints must have exactly one known session ID; no skipping across ambiguous/missing-ID moments. Multiple rows at the same timestamp are collapsed. Results are transition frequencies, not a measured server-side TTL.',
        'quality': quality,
        'gap_bins': bins.to_dicts(),
        'monthly_gap_bins': monthly.to_dicts(),
        'gap_quantiles': gap_quantiles,
        'short_gaps_crossing_utc_midnight': midnight.to_dicts(),
        'threshold_diagnostics': thresholds,
        'limitations': [
            'Unobserved activity, tracker outages, multiple devices/tabs, cookie resets and ID reuse can all affect observed transitions.',
            'A changed ID may be previously seen, not newly issued. New here means first seen in the available five-month history.',
            'A session ID can be reused after another ID; equality does not establish a continuous visit.',
            'Transition-weighted rates give active users more weight; equal-user-per-bin rates are also reported.',
            'No activity window, raw data or session definition was changed.',
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
