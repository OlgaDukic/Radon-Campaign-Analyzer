"""Numerical routines adapted from RADIA for the paper-specific release."""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timedelta
from math import exp, isfinite, log, sqrt
from statistics import median
PHASES = ["baseline", "accumulation", "rapid_removal", "post_event"]


HORIZONS = {'1h': 1.0, '3h': 3.0, '6h': 6.0}

FORECAST_MODES = ['F1_no_future_event_knowledge', 'F2_known_intervention_scenario']

R_SCENARIOS = {'R_low': {'observation_variance': 25.0, 'description': 'Low observation-noise scenario, not a RadonEye calibration claim.'}, 'R_nominal': {'observation_variance': 100.0, 'description': 'Primary transparent nominal scenario.'}, 'R_high': {'observation_variance': 400.0, 'description': 'High observation-noise sensitivity scenario.'}}

Q_GRID = [0.1, 1.0, 5.0, 10.0, 25.0, 50.0, 100.0, 250.0]

PRIMARY_R_SCENARIO = 'R_nominal'

SMALL_PHASE_N = 5

def _estimate_parameters(label, cycle, rows, interval):
    groups = {'closed_reference': [], 'rapid_removal': []}
    for prev, curr in zip(rows, rows[1:]):
        phase = _phase_for_time(cycle, prev['measured_at'])
        next_phase = _phase_for_time(cycle, curr['measured_at'])
        if not phase or phase != next_phase:
            continue
        regime = _regime_for_phase(phase)
        groups[regime].append((float(prev['radon_bq_m3']), float(curr['radon_bq_m3']), _hours(prev['measured_at'], curr['measured_at'])))
    audit = []
    parameters = {}
    for regime, pairs in groups.items():
        fit = _fit_ab_for_pairs(pairs, interval)
        flags = []
        if fit['sample_count'] < SMALL_PHASE_N:
            flags.append('SMALL_PHASE_SAMPLE')
        if fit['a'] <= 0.01 or fit['a'] >= 0.99:
            flags.append('PARAMETER_NEAR_BOUNDARY')
        if not isfinite(fit['a']) or not isfinite(fit['b']):
            flags.append('NUMERICAL_WARNING')
        fit['flags'] = '|'.join(flags or ['FIT_OK'])
        parameters[regime] = fit
        audit.append({'experiment': label, 'training_cycle': cycle.cycle_label, 'regime': regime, **fit, 'estimation_rule': 'development-cycle adjacent pairs; clipped OLS slope followed by non-negative intercept'})
    return (audit, parameters)

def _fit_ab_for_pairs(pairs, interval):
    if not pairs:
        return _parameter_payload(1.0, 0.0, 0, interval)
    xs = [pair[0] for pair in pairs]
    ys = [pair[1] for pair in pairs]
    x_mean = sum(xs) / len(xs)
    y_mean = sum(ys) / len(ys)
    denom = sum(((x - x_mean) ** 2 for x in xs))
    a = sum(((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))) / denom if denom else 1.0
    a = min(max(a, 0.0), 1.0)
    b = max(y_mean - a * x_mean, 0.0)
    return _parameter_payload(a, b, len(pairs), interval)

def _parameter_payload(a, b, sample_count, interval):
    if a <= 0:
        kappa = None
    elif a >= 1:
        kappa = 0.0
    else:
        kappa = -log(a) / interval
    ceq = b / (1 - a) if a < 0.999999 else None
    return {'a': _round(a, 6), 'b': _round(b, 6), 'sample_count': sample_count, 'kappa_h_minus_1': _round(kappa, 6) if kappa is not None else None, 'C_eq_bq_m3': _round(ceq, 6) if ceq is not None else None, 'identifiability_flag': 'C_EQ_NOT_STABLY_DEFINED' if ceq is None else 'IDENTIFIABLE_REDUCED_FORM'}

def _select_q(label, cycle, rows, parameters, interval):
    if len(rows) < 8:
        q = Q_GRID[len(Q_GRID) // 2]
        return ([{'experiment': label, 'training_cycle': cycle.cycle_label, 'q_candidate': q, 'validation_metric_rmse': None, 'selected': True, 'validation_rule': 'insufficient rows for blocked validation; deterministic middle-grid fallback'}], q)
    split = max(3, int(len(rows) * 0.7))
    validation = rows[split:]
    audit = []
    best = (None, None)
    for q in Q_GRID:
        errors = _validation_errors(cycle, rows[:split], validation, parameters, q, R_SCENARIOS[PRIMARY_R_SCENARIO]['observation_variance'], interval)
        rmse = sqrt(sum((error * error for error in errors)) / len(errors)) if errors else float('inf')
        if best[0] is None or rmse < best[0]:
            best = (rmse, q)
        audit.append({'experiment': label, 'training_cycle': cycle.cycle_label, 'q_candidate': q, 'validation_metric_rmse': _round(rmse), 'selected': False, 'validation_start': _iso(validation[0]['measured_at']) if validation else None, 'validation_end': _iso(validation[-1]['measured_at']) if validation else None, 'validation_rule': 'blocked chronological validation inside training cycle only'})
    selected = best[1]
    for row in audit:
        row['selected'] = row['q_candidate'] == selected
    return (audit, selected)

def _validation_errors(cycle, warmup, validation, parameters, q, r, interval):
    if not warmup or not validation:
        return []
    state = float(warmup[-1]['radon_bq_m3'])
    variance = max(r, 1.0)
    last_time = warmup[-1]['measured_at']
    errors = []
    for row in validation:
        phase = _phase_for_time(cycle, last_time) or _phase_for_time(cycle, row['measured_at'])
        regime = _regime_for_phase(phase)
        dt = max(_hours(last_time, row['measured_at']), interval)
        prior, prior_var = _propagate(state, variance, parameters[regime], q, dt, interval)
        errors.append(prior - float(row['radon_bq_m3']))
        state, variance = kalman_update(prior, prior_var, float(row['radon_bq_m3']), r)
        last_time = row['measured_at']
    return errors

def kalman_update(prior_mean, prior_variance, observation, observation_variance):
    gain = prior_variance / (prior_variance + observation_variance) if prior_variance + observation_variance else 0.0
    posterior = prior_mean + gain * (observation - prior_mean)
    posterior_variance = (1 - gain) * prior_variance
    return (posterior, max(posterior_variance, 1e-09))

def _forecast_from_origin(state, variance, origin, target, cycle, parameters, q, mode, interval):
    current = origin
    mean = state
    var = variance
    while current < target:
        step = min(interval, _hours(current, target))
        phase = _forecast_phase(cycle, origin, current, target, mode)
        regime = _regime_for_phase(phase)
        mean, var = _propagate(mean, var, parameters[regime], q, step, interval)
        current = current + timedelta(hours=step)
    return (mean, var)

def _forecast_phase(cycle, origin, current, target, mode):
    """F1 holds the issue-time phase; F2 uses the documented future schedule."""
    if mode == "F1_no_future_event_knowledge":
        return _phase_for_time(cycle, origin)
    if mode == "F2_known_intervention_scenario" and origin <= cycle.rapid_removal_start <= target and current >= cycle.rapid_removal_start:
        return "rapid_removal"
    return _phase_for_time(cycle, current)


def _propagate(mean, variance, parameter, q, dt, interval):
    a = float(parameter['a'])
    b = float(parameter['b'])
    power = dt / interval if interval else dt
    a_dt = a ** power if a >= 0 else 0.0
    if abs(1 - a) < 1e-09:
        b_dt = b * power
    else:
        b_dt = b * (1 - a_dt) / (1 - a)
    return (a_dt * mean + b_dt, a_dt * a_dt * variance + q * max(dt / interval, 0.0))

def _rows_in_cycle(rows, cycle):
    start, end = _cycle_window(cycle)
    return [row for row in rows if start <= row['measured_at'] <= end]

def _cycle_window(cycle):
    starts = [getattr(cycle, f'{phase}_start') for phase in PHASES]
    ends = [getattr(cycle, f'{phase}_end') for phase in PHASES]
    return (min(starts), max(ends))

def _phase_for_time(cycle, timestamp):
    if not timestamp:
        return None
    for phase in PHASES:
        if getattr(cycle, f'{phase}_start') <= timestamp <= getattr(cycle, f'{phase}_end'):
            return phase
    return None

def _regime_for_phase(phase):
    return 'rapid_removal' if phase == 'rapid_removal' else 'closed_reference'

def _event_knowledge_status(mode, origin, target, cycle):
    if mode.startswith('F2') and origin <= cycle.rapid_removal_start <= target:
        return 'known_intervention_transition_used_after_declared_start'
    if mode.startswith('F1') and origin < cycle.rapid_removal_start <= target:
        return 'no_future_event_knowledge_closed_transition_used'
    return 'current_phase_transition'

def _median_interval(rows):
    intervals = [_hours(a['measured_at'], b['measured_at']) for a, b in zip(rows, rows[1:]) if b['measured_at'] > a['measured_at']]
    return _round(median(intervals), 6) if intervals else None

def _hours(start, end):
    return (end - start).total_seconds() / 3600 if start and end else 0.0

def _iso(value):
    return value.isoformat() if value else None

def _round(value, digits=3):
    return round(float(value), digits) if value is not None else None
