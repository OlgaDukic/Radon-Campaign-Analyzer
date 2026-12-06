"""Numerical routines adapted from RADIA for the paper-specific release."""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timedelta
from math import exp, isfinite, log, sqrt
from statistics import median
PHASES = ["baseline", "accumulation", "rapid_removal", "post_event"]


ALPHA_CANDIDATES = [0.01, 0.1, 1.0, 10.0]

def _examples(measurements, cycle, cycle_window, horizon, interval, rolling_window, training):
    by_time = {row['measured_at']: row for row in measurements}
    rows = [row for row in measurements if cycle_window[0] <= row['measured_at'] <= cycle_window[1]]
    examples = []
    exclusions = defaultdict(int)
    for origin in rows:
        origin_phase = _phase_for_time(cycle, origin['measured_at'])
        if not origin_phase:
            continue
        target_time = origin['measured_at'] + horizon
        if not cycle_window[0] <= target_time <= cycle_window[1]:
            exclusions['target_outside_cycle_window'] += 1
            continue
        target = by_time.get(target_time)
        if not target:
            exclusions['missing_future_target'] += 1
            continue
        if _is_quality_affected(target):
            exclusions['quality_affected_target'] += 1
            continue
        history = _history_rows(measurements, origin['measured_at'], 11)
        sequence = history + [origin]
        if len(sequence) < 6:
            exclusions['insufficient_history'] += 1
            continue
        if _crosses_gap(sequence[-6:], interval) or _origin_target_crosses_gap(by_time, origin['measured_at'], target_time, interval):
            exclusions['crosses_gap'] += 1
            continue
        feature_map = {'lag_1': _radon(sequence[-1]), 'lag_2': _radon(sequence[-2]), 'lag_3': _radon(sequence[-3]), 'lag_6': _radon(sequence[-6]), 'diff_1': _radon(sequence[-1]) - _radon(sequence[-2]), 'rolling_mean_3': _mean([_radon(row) for row in sequence[-3:]]), 'rolling_mean_6': _mean([_radon(row) for row in sequence[-6:]])}
        if len(sequence) >= 12:
            feature_map['lag_12'] = _radon(sequence[-12])
        examples.append({'origin_time': origin['measured_at'], 'target_time': target_time, 'origin_phase': origin_phase, 'target_phase': _phase_for_time(cycle, target_time), 'current': _radon(origin), 'rolling_mean': _mean([_radon(row) for row in sequence[-rolling_window:]]), 'features': feature_map, 'target': _radon(target)})
    return (examples, dict(exclusions))

def _predictions(sample, ridge_coefficients, use_lag12):
    features = _feature_vector(sample, use_lag12)
    return {'persistence': sample['current'], 'rolling_mean_3': sample['rolling_mean'], 'ridge_autoregressive': _predict(ridge_coefficients, features) if ridge_coefficients else sample['current']}

def _select_alpha(samples, use_lag12):
    if len(samples) < 12:
        return (1.0, [{'alpha': 1.0, 'validation_mae': None, 'selected': True, 'selection_metric': 'mae', 'training_rows': len(samples), 'validation_rows': 0, 'validation_rule': 'insufficient rows for blocked chronological validation; default alpha used'}])
    split = max(6, int(len(samples) * 0.7))
    train = samples[:split]
    validation = samples[split:]
    scores = []
    for alpha in ALPHA_CANDIDATES:
        coefficients = _fit_ridge_for_examples(train, alpha, use_lag12)
        predictions = [_predict(coefficients, _feature_vector(sample, use_lag12)) for sample in validation]
        scores.append(((_metrics([sample['target'] for sample in validation], predictions) or {}).get('mae'), alpha))
    valid = [row for row in scores if row[0] is not None]
    selected = min(valid, key=lambda row: (row[0], row[1]))[1] if valid else 1.0
    audit = []
    for score, alpha in scores:
        audit.append({'alpha': alpha, 'validation_mae': score, 'selected': alpha == selected, 'selection_metric': 'mae', 'training_rows': len(train), 'validation_rows': len(validation), 'training_start': _iso(train[0]['origin_time']) if train else None, 'training_end': _iso(train[-1]['origin_time']) if train else None, 'validation_start': _iso(validation[0]['origin_time']) if validation else None, 'validation_end': _iso(validation[-1]['origin_time']) if validation else None, 'validation_rule': 'blocked chronological validation inside the training cycle'})
    return (selected, audit)

def _fit_ridge_for_examples(samples, alpha, use_lag12):
    if len(samples) < 4:
        return None
    return _fit_ridge([_feature_vector(sample, use_lag12) for sample in samples], [sample['target'] for sample in samples], alpha)

def _feature_vector(sample, use_lag12):
    keys = ['lag_1', 'lag_2', 'lag_3', 'lag_6', 'diff_1', 'rolling_mean_3', 'rolling_mean_6']
    if use_lag12:
        keys.insert(4, 'lag_12')
    return [sample['features'][key] for key in keys]

def _metrics(actual, predicted):
    if not actual:
        return {'forecast_count': 0, 'mae': None, 'rmse': None, 'mean_bias': None, 'median_absolute_error': None, 'maximum_absolute_error': None}
    errors = [p - a for a, p in zip(actual, predicted)]
    absolute = [abs(error) for error in errors]
    return {'forecast_count': len(actual), 'mae': _round(sum(absolute) / len(absolute)), 'rmse': _round(sqrt(sum((error * error for error in errors)) / len(errors))), 'mean_bias': _round(sum(errors) / len(errors)), 'median_absolute_error': _round(median(absolute)), 'maximum_absolute_error': _round(max(absolute))}

def _cycle_window(cycle):
    starts = [getattr(cycle, f'{phase}_start') for phase in ['baseline', 'accumulation', 'rapid_removal', 'post_event']]
    ends = [getattr(cycle, f'{phase}_end') for phase in ['baseline', 'accumulation', 'rapid_removal', 'post_event']]
    return (min(starts), max(ends))

def _phase_for_time(cycle, timestamp):
    for phase in ['baseline', 'accumulation', 'rapid_removal', 'post_event']:
        if getattr(cycle, f'{phase}_start') <= timestamp <= getattr(cycle, f'{phase}_end'):
            return phase
    return None

def _history_rows(measurements, origin_time, max_lag):
    return [row for row in measurements if row['measured_at'] < origin_time][-max_lag:]

def _origin_target_crosses_gap(by_time, origin, target, interval):
    if not interval:
        return False
    current = origin
    while current < target:
        nxt = current + timedelta(hours=interval)
        if nxt > target:
            break
        if nxt not in by_time:
            return True
        current = nxt
    return False

def _crosses_gap(rows, interval):
    if not interval or len(rows) < 2:
        return False
    for previous, current in zip(rows, rows[1:]):
        if (current['measured_at'] - previous['measured_at']).total_seconds() / 3600 > interval * 1.5:
            return True
    return False

def _fit_ridge(features, targets, alpha):
    design = [[1.0, *row] for row in features]
    size = len(design[0])
    xtx = [[0.0] * size for _ in range(size)]
    xty = [0.0] * size
    for row, target in zip(design, targets):
        for i in range(size):
            xty[i] += row[i] * target
            for j in range(size):
                xtx[i][j] += row[i] * row[j]
    for i in range(1, size):
        xtx[i][i] += alpha
    return _solve(xtx, xty)

def _solve(matrix, vector):
    n = len(vector)
    augmented = [matrix[i][:] + [vector[i]] for i in range(n)]
    for pivot in range(n):
        row = max(range(pivot, n), key=lambda idx: abs(augmented[idx][pivot]))
        augmented[pivot], augmented[row] = (augmented[row], augmented[pivot])
        divisor = augmented[pivot][pivot] or 1e-12
        for col in range(pivot, n + 1):
            augmented[pivot][col] /= divisor
        for row in range(n):
            if row == pivot:
                continue
            factor = augmented[row][pivot]
            for col in range(pivot, n + 1):
                augmented[row][col] -= factor * augmented[pivot][col]
    return [augmented[i][-1] for i in range(n)]

def _predict(coefficients, features):
    return coefficients[0] + sum((coef * value for coef, value in zip(coefficients[1:], features)))

def _is_quality_affected(row):
    return (row.get('regime') or '').lower() == 'quality_affected'

def _radon(row):
    return float(row['radon_bq_m3'])

def _mean(values):
    return sum(values) / len(values)

def _iso(value):
    return value.isoformat() if value else None

def _round(value):
    return round(float(value), 3) if value is not None else None
