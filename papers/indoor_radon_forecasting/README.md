# RADIA Paper 1: reproducible indoor radon forecasting

Version 1.0.0 · 6 December 2026

This package reproduces the calculations and figures for:

**Short-term indoor radon forecasting with phase-conditioned dynamics and sequential Kalman updating**

Manuscript authors: Olga Dukić, Danijela Milošević, Nataša Todorović,
Michele Guida and Simona Mancini. Analysis software: Olga Dukić.

## Run the analysis

The numerical pipeline uses only the Python standard library. It was tested
with Python 3.12.16, including a separate copied directory with site packages
disabled. No RADIA web application, Django installation or database is needed.

From this directory:

```bash
python run_analysis.py --verify
```

This reads the measurement CSV and cycle configuration, fits the models,
regenerates forecasts and sensitivity results, and writes `outputs/`.
Verification compares regenerated summaries with the retained `expected/`
values. It also checks exact forecast horizons, common target sets,
future-information invariance and ridge target-overlap sensitivity.

The default output directory is relative to this script, so the command may
also be called by its full path. Use `python run_analysis.py --help` for options.

## Recreate the figures

Figure generation requires Matplotlib and NumPy. Install the versions used
for the supplied figures, then generate all five main and two supplementary figures:

```bash
python -m pip install -r requirements-figures.txt
python make_figures.py
```

PDF, 300-dpi PNG and 600-dpi LZW-compressed TIFF files are written to `figures/`.
Matplotlib's dependencies are resolved by pip; the requirements file pins the
two directly used scientific packages, rather than a complete operating-system image.

## Inputs and provenance

`data/radon_timeseries.csv` contains 1,583 RadonEye Plus2 readings from
17 May–25 July 2024 in Salerno, Italy. Columns are `measured_at`,
`radon_bq_m3` and the supplied `regime` label. Database and upload identifiers
have been omitted. The timestamps retain the stored UTC convention; they do
not independently establish the physical times of window operation.

`config/cycles.json` defines two analysis cycles containing 192 and 168
hourly readings. The explicit phase windows determine model phases; the
CSV's original `regime` labels are not used to assign the cycle phases.
Boundaries are inclusive, with first-match precedence: baseline,
accumulation, rapid removal, then post-event.

The numerical functions were adapted from RADIA's reduced-state-space,
validation and baseline-analysis modules. This standalone implementation
preserves the finalized phase-holding F1 specification and reproduces the
retained primary summaries. It also adds the development-boundary sensitivity.
It is the implementation for this paper; other application snapshots need
not reproduce this specification.

The measurement input and cycle configuration are fingerprinted in
`outputs/verification.json`. `MANIFEST.sha256` fingerprints the source,
input and expected-result files in this package.

## Model and evaluation specification

Experiment A develops models on Cycle 1 and evaluates Cycle 2; Experiment B
reverses the direction. All six models use identical forecast targets within
each experiment and horizon. Primary F1 uses observations through issue time
and holds the documented issue-time phase throughout the horizon. Its
evaluation is conditional on that phase being available. Future schedule
information is evaluated separately as F2.

The reduced transitions use a clipped OLS slope and non-negative intercept.
Primary Q selection is conditional on full-development transition estimates;
a prefix-fitted alternative is reported separately. R = 100 (Bq m⁻³)² is
the primary assumed observation variance, with 25 and 400 as sensitivity
scenarios. These values are not a calibration of the individual monitor.

Reported point errors use forecasts retained to three decimals. Future-reading
intervals include both propagated state variance and R. They are conditional
on the fitted parameters and phase assignments. Complete equations and
initialisation details are in the manuscript and Supplementary Material S2.

Development-boundary sensitivity evaluates nine combinations of ±1-hour
onset and end shifts in each direction. It refits development transitions
while retaining the original test phases, Q and R. A phase with no adjacent
development pair uses a = 1, b = 0, including one Experiment A perturbation.

## Outputs

| File in `outputs/` | Contents |
| --- | --- |
| `Primary_forecasts.csv` | 6,360 forecast rows across six models |
| `Primary_model_comparison.csv` | 36 experiment/horizon/model summaries |
| `Primary_uncertainty.csv` | Six primary interval summaries |
| `Observation_variance_sensitivity.csv` | 18 R-sensitivity summaries |
| `Development_boundary_sensitivity.csv` | 54 boundary/horizon summaries |
| `Q_selection_sensitivity.csv` | Six prefix-calibration summaries |
| `F2_schedule_scenario.csv` | Six future-schedule scenario summaries |
| `Transition_parameters.csv` | Fitted primary transition coefficients |
| `Q_selection.csv` | Candidate-Q calibration scores |
| `Ridge_alpha_selection.csv` | Selected ridge penalties |
| `Ridge_purge_sensitivity.csv` | Inner-training target-overlap checks |
| `Future_information_tests.csv` | 15 invariance checks |
| `Cycle_summary.csv` | Cycle counts and descriptive statistics |
| `Filter_diagnostics.csv` | Filter-state diagnostics |
| `verification.json` | Verification outcome and input fingerprints |

The 6,360 forecast rows include repeated targets across models and horizons;
they are not independent measurements. The number of unique forecast pairs
is 1,060 across the two experiments and three horizons.

## Verification and interpretation

The primary comparison, primary intervals, R sensitivity, Q-prefix sensitivity
and F2 summaries reproduce the retained expected values within an absolute
tolerance of 10⁻⁹ for the checked fields. Boundary results are newly computed
and are not represented as pre-existing reference results.

The results concern two cycles from one apartment. This package makes the
analysis inspectable and repeatable; it does not establish external validation
at other buildings or real-time ventilation control.

## Citation and assistance

Use `CITATION.cff` and identify the exact repository commit or accompanying
package version when citing this implementation. No DOI is claimed.

ChatGPT and Codex (OpenAI) assisted with code development, computational
checks, plotting and workflow-diagram scripts, manuscript formatting and
language editing under the corresponding author's direction. The manuscript
contains the associated disclosure.
