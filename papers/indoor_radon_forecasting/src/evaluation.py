"""Numerical routines adapted from RADIA for the paper-specific release."""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timedelta
from math import exp, isfinite, log, sqrt
from statistics import median
PHASES = ["baseline", "accumulation", "rapid_removal", "post_event"]

from . import transition as ss


def _evaluate(label, train_cycle, test_cycle, rows, parameters, q, r_name, r_value, mode, interval, model_label, measurement_update, observation_variance=None):
    if not rows:
        return ([], [])
    state = float(rows[0]['radon_bq_m3'])
    variance = r_value if observation_variance is None else observation_variance(state)
    last_time = rows[0]['measured_at']
    by_time = {row['measured_at']: row for row in rows}
    forecasts = []
    trace = []
    signed_history = []
    for index, row in enumerate(rows):
        current_time = row['measured_at']
        if index == 0:
            prior, prior_var = (state, variance)
        else:
            phase_for_transition = ss._phase_for_time(test_cycle, last_time)
            regime = ss._regime_for_phase(phase_for_transition)
            dt = ss._hours(last_time, current_time)
            prior, prior_var = ss._propagate(state, variance, parameters[regime], q, dt, interval)
        observed = float(row['radon_bq_m3'])
        # The prior, rather than the incoming reading, supplies the update variance.
        current_r = r_value if observation_variance is None else observation_variance(prior)
        kalman_gain = prior_var / (prior_var + current_r) if prior_var + current_r else 0.0
        if measurement_update:
            posterior, posterior_var = ss.kalman_update(prior, prior_var, observed, current_r)
        else:
            posterior, posterior_var = (prior, prior_var)
        innovation = observed - prior
        signed_history.append(1 if innovation > 0 else -1 if innovation < 0 else 0)
        current_phase = ss._phase_for_time(test_cycle, current_time)
        trace.append({'experiment': label, 'model': model_label, 'forecast_mode': mode, 'R_scenario': r_name, 'Q': q, 'timestamp': ss._iso(current_time), 'phase': current_phase, 'prior_variance': ss._round(prior_var), 'innovation': ss._round(innovation), 'innovation_variance': ss._round(prior_var + current_r), 'normalized_innovation_squared': ss._round(innovation * innovation / (prior_var + current_r)) if prior_var + current_r else None, 'kalman_gain': ss._round(kalman_gain), 'measurement_update_applied': measurement_update})
        if observation_variance is not None:
            trace[-1].update(prior_mean=ss._round(prior), update_R=ss._round(current_r))
        for horizon_label, horizon_hours in ss.HORIZONS.items():
            target_time = current_time + timedelta(hours=horizon_hours)
            target = by_time.get(target_time)
            target_phase = ss._phase_for_time(test_cycle, target_time)
            valid = target is not None and target_phase is not None
            mean, latent_var = ss._forecast_from_origin(posterior, posterior_var, current_time, target_time, test_cycle, parameters, q, mode, interval)
            # Target variance is based on the issue-time forecast, never the target reading.
            target_r = r_value if observation_variance is None else observation_variance(mean)
            obs_var = latent_var + target_r
            actual = float(target['radon_bq_m3']) if target else None
            latent_lower = mean - 1.96 * sqrt(max(latent_var, 0.0))
            latent_upper = mean + 1.96 * sqrt(max(latent_var, 0.0))
            obs_lower = mean - 1.96 * sqrt(max(obs_var, 0.0))
            obs_upper = mean + 1.96 * sqrt(max(obs_var, 0.0))
            forecasts.append({'experiment': label, 'training_cycle': train_cycle.cycle_label, 'test_cycle': test_cycle.cycle_label, 'model': model_label, 'measurement_update_applied': measurement_update, 'forecast_mode': mode, 'R_scenario': r_name, 'Q': q, 'horizon': horizon_label, 'forecast_origin': ss._iso(current_time), 'target_timestamp': ss._iso(target_time), 'observed_value': ss._round(actual) if actual is not None else None, 'forecast_mean': ss._round(mean), 'latent_state_variance': ss._round(latent_var), 'future_observation_variance': ss._round(obs_var), 'latent_lower': ss._round(latent_lower), 'latent_upper': ss._round(latent_upper), 'observation_lower': ss._round(obs_lower), 'observation_upper': ss._round(obs_upper), 'latent_covered': latent_lower <= actual <= latent_upper if actual is not None else None, 'observation_covered': obs_lower <= actual <= obs_upper if actual is not None else None, 'origin_phase': current_phase, 'target_phase': target_phase, 'event_knowledge_status': ss._event_knowledge_status(mode, current_time, target_time, test_cycle), 'valid_status': 'valid' if valid else 'excluded', 'exclusion_reason': None if valid else 'missing_target_or_outside_documented_cycle', 'error': ss._round(mean - actual) if actual is not None else None, 'absolute_error': ss._round(abs(mean - actual)) if actual is not None else None})
            if observation_variance is not None:
                forecasts[-1].update(update_R=ss._round(current_r), forecast_R=ss._round(target_r))
        state, variance = (posterior, posterior_var)
        last_time = current_time
    return (forecasts, trace)

def _local_level_parameters():
    payload = ss._parameter_payload(1.0, 0.0, 999, 1.0)
    payload['flags'] = 'GENERIC_LOCAL_LEVEL_COMPARATOR'
    return {'closed_reference': payload.copy(), 'rapid_removal': payload.copy()}
