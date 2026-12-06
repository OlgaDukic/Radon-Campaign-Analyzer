"""A literature-informed observation-variance sensitivity scenario.

Mitev et al. (2025), doi:10.1016/j.apradiso.2025.112209, equation (3),
report an empirical equivalent sensitivity of 0.69 cpm per 100 Bq/m3.
This is not the manufacturer's nominal sensitivity or a calibration of
the monitor used in the present campaign. The configured floor is a
modelling convention. Inputs must be available when the variance is used.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ConcentrationVariance:
    equivalent_sensitivity: float
    integration_minutes: float
    floor: float

    @classmethod
    def from_config(cls, config):
        return cls(config['equivalent_sensitivity_cpm_per_bq_m3'],
                   config['integration_minutes'],
                   config['variance_floor_bq_m3_squared'])

    def __post_init__(self):
        if min(self.equivalent_sensitivity, self.integration_minutes, self.floor) <= 0:
            raise ValueError('Sensitivity, integration time and variance floor must be positive.')

    def __call__(self, predicted_concentration):
        return max(self.floor, max(0.0, predicted_concentration) /
                   (self.equivalent_sensitivity * self.integration_minutes))
