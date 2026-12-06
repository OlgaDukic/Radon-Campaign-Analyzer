"""Checks of the new variance scenario against hand-calculated Kalman updates."""
import json
import unittest
from run_analysis import ROOT, inputs, F1
from src import evaluation as ev, transition as ss
from src.observation_variance import ConcentrationVariance


class ObservationVarianceTests(unittest.TestCase):
    def setUp(self):
        self.r = ConcentrationVariance.from_config(json.loads((ROOT/'config/observation_variance.json').read_text()))
        measurements, cycles = inputs()
        self.cycle = cycles[0]
        selected = ss._rows_in_cycle(measurements, self.cycle)[:4]
        self.rows = [dict(row, radon_bq_m3=value) for row, value in zip(selected, [100.0, 300.0, 20.0, 80.0])]

    def evaluate(self, rows, function):
        return ev._evaluate('test', self.cycle, self.cycle, rows,
            ev._local_level_parameters(), 250.0, 'test', 100.0,
            F1, 1.0, 'local', True, observation_variance=function)

    def test_units_and_variance_floor(self):
        self.assertEqual(self.r(0), 25.0)
        self.assertEqual(self.r(-10), 25.0)
        self.assertAlmostEqual(self.r(100), 100/(0.69/100*60))

    def test_hand_calculated_update_and_forecast(self):
        forecasts, traces = self.evaluate(self.rows, self.r)
        r100 = 100 / 0.414
        prior_variance = r100/2 + 250
        gain = prior_variance / (prior_variance + r100)
        posterior_mean = 100 + gain*(300-100)
        posterior_variance = (1-gain)*prior_variance
        predicted_variance = posterior_variance + 250
        forecast_r = posterior_mean/0.414
        row = forecasts[3]  # second issue time, one-hour horizon
        self.assertEqual(traces[1]['update_R'], round(r100, 3))
        self.assertEqual(row['forecast_mean'], round(posterior_mean, 3))
        self.assertEqual(row['future_observation_variance'], round(predicted_variance+forecast_r, 3))

    def test_current_reading_does_not_set_its_own_R(self):
        _, a = self.evaluate(self.rows, self.r)
        changed = [dict(x) for x in self.rows]
        changed[1]['radon_bq_m3'] = 9999
        _, b = self.evaluate(changed, self.r)
        self.assertEqual(a[1]['update_R'], b[1]['update_R'])

    def test_constant_callable_preserves_original_calculations(self):
        original, _ = self.evaluate(self.rows, None)
        callable_rows, _ = self.evaluate(self.rows, lambda _: 100.0)
        for a, b in zip(original, callable_rows):
            for key in a:
                self.assertEqual(a[key], b[key], key)


if __name__ == '__main__':
    unittest.main()
