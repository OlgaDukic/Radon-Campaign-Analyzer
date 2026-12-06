"""Reproduce RADIA Paper 1 calculations from measurements and phase windows.

Run: python run_analysis.py --verify
No application server, database, network connection, or AI service is required.
"""
from __future__ import annotations
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import argparse
import csv
import hashlib
import json
import math
import platform
import statistics

from src import transition as ss
from src import evaluation as ev
from src import baselines as bl
from src.observation_variance import ConcentrationVariance

ROOT = Path(__file__).resolve().parent
REDUCED = "reduced_sirem_informed_kalman"
GENERIC = "generic_local_level_kalman"
OPEN = "open_loop_reduced_transition"
F1, F2 = ss.FORECAST_MODES

def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))

def write_csv(path, rows):
    if not rows:
        return
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns)
        writer.writeheader()
        writer.writerows(rows)

def parse(value):
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp

def inputs():
    measurements = []
    for row in read_csv(ROOT / "data/radon_timeseries.csv"):
        t = parse(row["measured_at"])
        measurements.append(dict(row, measured_at=t, radon_bq_m3=float(row["radon_bq_m3"]),
                                 previous_interval_hours=(t-measurements[-1]["measured_at"]).total_seconds()/3600 if measurements else None))
    cycles = [SimpleNamespace(**{k: parse(v) if k.endswith(("_start", "_end")) else v for k, v in cycle.items()})
              for cycle in json.loads((ROOT / "config/cycles.json").read_text())]
    return measurements, cycles

def metrics(rows):
    errors = [float(r["forecast_mean"]) - float(r["observed_value"]) for r in rows]
    return dict(N=len(errors), MAE=statistics.mean(map(abs, errors)),
                RMSE=math.sqrt(statistics.mean(e*e for e in errors)),
                bias=statistics.mean(errors), median_AE=statistics.median(map(abs, errors)),
                maximum_AE=max(map(abs, errors)))

def usable(rows):
    return [r for r in rows if r["valid_status"] == "valid"]

def summaries(rows, **labels):
    result = []
    for h in ["1h", "3h", "6h"]:
        group = [r for r in usable(rows) if r["horizon"] == h]
        result.append(dict(labels, horizon=h, **metrics(group)))
    return result

def ridge_and_baselines(label, train, test, measurements, interval):
    forecasts, audit, purged_audit = [], [], []
    for h in [1, 3, 6]:
        horizon = timedelta(hours=h)
        development, _ = bl._examples(measurements, train, bl._cycle_window(train), horizon, interval, 3, True)
        evaluation, _ = bl._examples(measurements, test, bl._cycle_window(test), horizon, interval, 3, False)
        lag12 = bool(development) and all("lag_12" in x["features"] for x in development + evaluation)
        alpha, selection = bl._select_alpha(development, lag12)
        audit.extend(dict(r, experiment=label, horizon=f"{h}h") for r in selection)
        coefficients = bl._fit_ridge_for_examples(development, alpha, lag12)
        for sample in evaluation:
            for model, prediction in bl._predictions(sample, coefficients, lag12).items():
                forecasts.append(dict(experiment=label, training_cycle=train.cycle_label, test_cycle=test.cycle_label,
                    model=model, horizon=f"{h}h", forecast_origin=sample["origin_time"].isoformat(),
                    target_timestamp=sample["target_time"].isoformat(), observed_value=sample["target"],
                    forecast_mean=round(prediction, 3), origin_phase=sample["origin_phase"],
                    target_phase=sample["target_phase"], forecast_mode="radon_history_only",
                    event_knowledge_status="phase_not_used", valid_status="valid"))
        split = max(6, int(len(development)*.7))
        inner, validation = development[:split], development[split:]
        cutoff = validation[0]["origin_time"]
        purged = [x for x in inner if x["target_time"] < cutoff]
        lag12_development = bool(development) and all("lag_12" in x["features"] for x in development)
        choices = []
        for candidate in bl.ALPHA_CANDIDATES:
            coef = bl._fit_ridge_for_examples(purged, candidate, lag12_development)
            pred = [bl._predict(coef, bl._feature_vector(x, lag12_development)) for x in validation]
            score = bl._metrics([x["target"] for x in validation], pred)["mae"]
            choices.append((score, candidate))
        chosen = min(choices)[1]
        coef = bl._fit_ridge_for_examples(development, chosen, lag12_development)
        unchanged = all(round(bl._predict(coef, bl._feature_vector(x, lag12_development)), 3)
                        == round(bl._predict(coefficients, bl._feature_vector(x, lag12)), 3) for x in evaluation)
        purged_audit.append(dict(experiment=label, horizon=f"{h}h", excluded_training_examples=len(inner)-len(purged),
                                original_alpha=alpha, purged_alpha=chosen,
                                lag12_unchanged=lag12 == lag12_development, forecasts_unchanged=unchanged))
    return forecasts, audit, purged_audit

def verify_table(generated, expected_name, keys, fields, tolerance=1e-9):
    expected = read_csv(ROOT / "expected" / expected_name)
    lookup = {tuple(str(r[k]) for k in keys): r for r in generated}
    assert len(expected) == len(generated), (expected_name, len(expected), len(generated))
    for row in expected:
        k = tuple(str(row[x]) for x in keys)
        actual = lookup[k]
        for field in fields:
            assert abs(float(row[field])-float(actual[field])) <= tolerance, (expected_name, k, field, row[field], actual[field])
    return dict(table=expected_name, rows=len(expected), status="pass", maximum_tolerance=tolerance)

def run(output, verify):
    output.mkdir(parents=True, exist_ok=True)
    measurements, cycles = inputs()
    interval = ss._median_interval(measurements)
    noise_config = json.loads((ROOT / 'config/observation_variance.json').read_text())
    variable_r = ConcentrationVariance.from_config(noise_config)
    cycle_summary = []
    for cycle in cycles:
        rows = ss._rows_in_cycle(measurements, cycle)
        summary = dict(cycle=cycle.cycle_label, observations=len(rows),
                       start=rows[0]["measured_at"].isoformat(), end=rows[-1]["measured_at"].isoformat(),
                       maximum=max(x["radon_bq_m3"] for x in rows))
        for phase in ["baseline", "accumulation", "rapid_removal", "post_event"]:
            phase_rows = [x for x in rows if ss._phase_for_time(cycle, x["measured_at"]) == phase]
            summary[f"{phase}_count"] = len(phase_rows)
            summary[f"{phase}_mean"] = statistics.mean(x["radon_bq_m3"] for x in phase_rows)
        cycle_summary.append(summary)
    primary, r_sensitivity, f2, q_sensitivity, boundary, parameter_rows = [], [], [], [], [], []
    q_audit, ridge_audit, ridge_purge, invariant, all_traces = [], [], [], [], []
    noise_comparison, noise_forecasts, noise_traces, noise_invariance = [], [], [], []
    for i, label in enumerate(["Experiment A", "Experiment B"]):
        train, test = (cycles[0], cycles[1]) if i == 0 else (cycles[1], cycles[0])
        training = ss._rows_in_cycle(measurements, train)
        testing = ss._rows_in_cycle(measurements, test)
        parameters_audit, parameters = ss._estimate_parameters(label, train, training, interval)
        parameter_rows.extend(parameters_audit)
        qa, q = ss._select_q(label, train, training, parameters, interval)
        lqa, local_q = ss._select_q(label, train, training, ev._local_level_parameters(), interval)
        q_audit.extend(dict(r, model=REDUCED) for r in qa)
        q_audit.extend(dict(r, model=GENERIC) for r in lqa)
        primary_by_model = {}
        for model, params, variance, update in [(REDUCED, parameters, q, True),
                                               (GENERIC, ev._local_level_parameters(), local_q, True),
                                               (OPEN, parameters, q, False)]:
            rows, trace = ev._evaluate(label, train, test, testing, params, variance, "R_nominal", 100, F1, interval, model, update)
            primary_by_model[model] = rows
            for row in usable(rows):
                row["forecast_mode"] = "local_level_no_phase_dependence" if model == GENERIC else "F1_hold_origin_phase"
                row["event_knowledge_status"] = "phase_not_used" if model == GENERIC else "documented_phase_at_issue_time"
                primary.append(row)
            all_traces.extend(trace)
            if model in [REDUCED, GENERIC]:
                alternative, alt_trace = ev._evaluate(label, train, test, testing, params, variance,
                    'concentration_dependent', 100, F1, interval, model, True,
                    observation_variance=variable_r)
                noise_forecasts.extend(usable(alternative))
                noise_traces.extend(alt_trace)
                reference_keys = {(x['forecast_origin'], x['target_timestamp']) for x in usable(rows)}
                assert reference_keys == {(x['forecast_origin'], x['target_timestamp']) for x in usable(alternative)}
                for scenario, scenario_rows in [('fixed_100', rows), ('concentration_dependent', alternative)]:
                    for result in summaries(scenario_rows, experiment=label, model=model,
                                            scenario=scenario, Q=variance):
                        group = [x for x in usable(scenario_rows) if x['horizon'] == result['horizon']]
                        result.update(coverage=statistics.mean(x['observation_covered'] for x in group),
                            mean_PI_width=statistics.mean(x['observation_upper']-x['observation_lower'] for x in group))
                        noise_comparison.append(result)
                # At every issue time, remove every future reading and re-evaluate.
                # Means, variances and bounds must still match the full-series run.
                forecast_fields = ['forecast_mean', 'latent_state_variance', 'future_observation_variance',
                                   'observation_lower', 'observation_upper', 'forecast_R', 'update_R']
                lookup = {(x['forecast_origin'], x['horizon']): x for x in alternative}
                for stop in range(1, len(testing)+1):
                    prefix, _ = ev._evaluate(label, train, test, testing[:stop], params, variance,
                        'concentration_dependent', 100, F1, interval, model, True,
                        observation_variance=variable_r)
                    for x in prefix[-len(ss.HORIZONS):]:
                        reference = lookup[(x['forecast_origin'], x['horizon'])]
                        passed = all(x[field] == reference[field] for field in forecast_fields)
                        assert passed, (label, model, x['forecast_origin'], x['horizon'])
                        noise_invariance.append(dict(experiment=label, model=model,
                            forecast_origin=x['forecast_origin'], horizon=x['horizon'],
                            all_future_readings_removed=True, means_variances_bounds_invariant=passed))
        base, alpha, purge = ridge_and_baselines(label, train, test, measurements, interval)
        primary.extend(base)
        ridge_audit.extend(alpha)
        ridge_purge.extend(purge)
        for r in [25, 100, 400]:
            rows, _ = ev._evaluate(label, train, test, testing, parameters, q, f"R_{r}", r, F1, interval, REDUCED, True)
            for result in summaries(rows, experiment=label, Q=q, R=r):
                group = [x for x in usable(rows) if x["horizon"] == result["horizon"]]
                result.update(coverage=statistics.mean(x["observation_covered"] for x in group),
                              mean_PI_width=statistics.mean(x["observation_upper"]-x["observation_lower"] for x in group))
                r_sensitivity.append(result)
        rows, _ = ev._evaluate(label, train, test, testing, parameters, q, "R_nominal", 100, F2, interval, REDUCED, True)
        f2.extend(summaries(rows, experiment=label, scenario="F2_schedule_informed"))
        split = max(3, int(len(training)*.7))
        _, prefix_params = ss._estimate_parameters(label, train, training[:split], interval)
        _, prefix_q = ss._select_q(label, train, training, prefix_params, interval)
        rows, _ = ev._evaluate(label, train, test, testing, parameters, prefix_q, "R_nominal", 100, F1, interval, REDUCED, True)
        q_sensitivity.extend(summaries(rows, experiment=label, model=REDUCED, Q=prefix_q,
                                      variant="new_Q_prefix_and_causal"))
        # Development-boundary perturbation: test windows, phase labels, Q and R stay fixed.
        for onset in [-1, 0, 1]:
            for ending in [-1, 0, 1]:
                altered = deepcopy(train)
                for key in ["accumulation_end", "rapid_removal_start"]:
                    setattr(altered, key, getattr(altered, key)+timedelta(hours=onset))
                for key in ["rapid_removal_end", "post_event_start"]:
                    setattr(altered, key, getattr(altered, key)+timedelta(hours=ending))
                _, altered_params = ss._estimate_parameters(label, altered, training, interval)
                rows, _ = ev._evaluate(label, altered, test, testing, altered_params, q, "R_nominal", 100, F1, interval, REDUCED, True)
                fast = altered_params["rapid_removal"]
                boundary.extend(summaries(rows, experiment=label, onset_shift_h=onset, end_shift_h=ending,
                                          rapid_pairs=fast["sample_count"], rapid_a=fast["a"], rapid_b=fast["b"]))
        # Forecasts at a fixed issue time must be unchanged by later measurements or event ends.
        ref = primary_by_model[REDUCED]
        for row in testing:
            origin = row["measured_at"]
            if ss._phase_for_time(test, origin) != "rapid_removal" or origin >= test.rapid_removal_end:
                continue
            changed = [dict(x, radon_bq_m3=x["radon_bq_m3"]+9999) if x["measured_at"] > origin else dict(x) for x in testing]
            future_cycle = deepcopy(test)
            future_cycle.rapid_removal_end += timedelta(hours=12)
            future_cycle.post_event_start += timedelta(hours=12)
            changed_y, _ = ev._evaluate(label, train, test, changed, parameters, q, "R_nominal", 100, F1, interval, REDUCED, True)
            changed_phase, _ = ev._evaluate(label, train, future_cycle, testing, parameters, q, "R_nominal", 100, F1, interval, REDUCED, True)
            for a, b, c in zip(ref, changed_y, changed_phase):
                if a["forecast_origin"] == origin.isoformat():
                    invariant.append(dict(experiment=label, horizon=a["horizon"], forecast_origin=a["forecast_origin"],
                        future_measurements_invariant=a["forecast_mean"] == b["forecast_mean"],
                        future_phase_end_invariant=a["forecast_mean"] == c["forecast_mean"]))

    groups = defaultdict(list)
    for row in primary:
        groups[(row["experiment"], row["horizon"], row["model"])].append(row)
    comparison, uncertainty = [], []
    for (experiment, horizon, model), rows in sorted(groups.items()):
        keys = {(x["forecast_origin"], x["target_timestamp"]) for x in rows}
        reference = {(x["forecast_origin"], x["target_timestamp"]) for x in groups[(experiment, horizon, REDUCED)]}
        assert keys == reference and len(keys) == len(rows)
        assert all(parse(x["target_timestamp"])-parse(x["forecast_origin"]) == timedelta(hours=int(horizon[0])) for x in rows)
        comparison.append(dict(experiment=experiment, horizon=horizon, model=model, **metrics(rows)))
        if model == REDUCED:
            uncertainty.append(dict(experiment=experiment, horizon=horizon, N=len(rows),
                covered=sum(x["observation_covered"] for x in rows),
                coverage=statistics.mean(x["observation_covered"] for x in rows),
                readings_in_latent_interval=statistics.mean(x["latent_covered"] for x in rows),
                mean_PI_width=statistics.mean(x["observation_upper"]-x["observation_lower"] for x in rows)))
    assert all(x["future_measurements_invariant"] and x["future_phase_end_invariant"] for x in invariant)
    assert all(x["forecasts_unchanged"] and x["lag12_unchanged"] for x in ridge_purge)
    # Descriptive coverage of the campaign, not a new phase assignment or validation set.
    inside = [x for x in measurements if any(ss._phase_for_time(c, x['measured_at']) is not None for c in cycles)]
    inside_times = {x['measured_at'] for x in inside}
    outside = [x for x in measurements if x['measured_at'] not in inside_times]
    campaign_coverage = []
    for subset, group in [('full_campaign', measurements), ('selected_cycles', inside), ('outside_cycles', outside)]:
        values = [x['radon_bq_m3'] for x in group]
        campaign_coverage.append(dict(subset=subset, observations=len(group),
            mean_bq_m3=statistics.mean(values), minimum_bq_m3=min(values), maximum_bq_m3=max(values),
            readings_above_100_bq_m3=sum(x > 100 for x in values),
            supplied_quality_affected_flags=sum(x.get('regime') == 'quality_affected' for x in group)))
    datasets = {"Cycle_summary": cycle_summary, "Primary_forecasts": primary, "Primary_model_comparison": comparison,
        "Primary_uncertainty": uncertainty, "Observation_variance_sensitivity": r_sensitivity,
        "Q_selection_sensitivity": q_sensitivity, "F2_schedule_scenario": f2,
        "Development_boundary_sensitivity": boundary, "Transition_parameters": parameter_rows,
        "Q_selection": q_audit, "Ridge_alpha_selection": ridge_audit, "Ridge_purge_sensitivity": ridge_purge,
        "Future_information_tests": invariant, "Filter_diagnostics": all_traces,
        "Concentration_dependent_R_comparison": noise_comparison,
        "Concentration_dependent_R_forecasts": noise_forecasts,
        "Concentration_dependent_R_diagnostics": noise_traces,
        "Concentration_dependent_R_causality": noise_invariance,
        "Campaign_selection_summary": campaign_coverage}
    for name, rows in datasets.items():
        write_csv(output / f"{name}.csv", rows)
    checks = []
    if verify:
        checks.append(verify_table(comparison, "Primary_model_comparison.csv", ["experiment", "horizon", "model"], ["N", "MAE", "RMSE", "bias"]))
        checks.append(verify_table(uncertainty, "Primary_uncertainty.csv", ["experiment", "horizon"], ["N", "coverage", "mean_PI_width"]))
        checks.append(verify_table(r_sensitivity, "Corrected_R_sensitivity.csv", ["experiment", "horizon", "R"], ["N", "MAE", "RMSE", "coverage", "mean_PI_width"]))
        checks.append(verify_table(f2, "F2_schedule_scenario.csv", ["experiment", "horizon"], ["N", "MAE", "RMSE", "bias"]))
        checks.append(verify_table(q_sensitivity, "Q_selection_sensitivity.csv", ["experiment", "horizon", "model"], ["N", "MAE", "RMSE", "bias"]))
    report = dict(status="pass", python=platform.python_version(), observations=len(measurements),
        total_primary_forecasts=len(primary), comparison_rows=len(comparison),
        identical_target_sets=True, future_information_cases=len(invariant),
        future_information_tests_pass=True, ridge_purge_tests_pass=True, expected_table_checks=checks,
        concentration_dependent_R=dict(scenario=noise_config, comparison_rows=len(noise_comparison),
            forecast_rows=len(noise_forecasts), prefix_invariance_checks=len(noise_invariance),
            identical_primary_target_sets=True, all_prefix_checks_pass=True),
        inputs={p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in [ROOT/"data/radon_timeseries.csv", ROOT/"config/cycles.json", ROOT/'config/observation_variance.json']})
    (output / "verification.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT/"outputs")
    args = parser.parse_args()
    run(args.output, args.verify)
