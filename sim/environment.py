"""Oceanographic & atmospheric environment helpers."""

from __future__ import annotations

import math
from .models import EnvironmentState


def effective_ambient_noise_db(env: EnvironmentState) -> float:
    """Higher sea state raises ambient underwater noise, reducing passive sonar range."""
    return env.ambient_noise_db + max(0, env.sea_state - 2) * 2.2


def thermocline_loss_db(z1_ft: float, z2_ft: float, env: EnvironmentState) -> float:
    """Acoustic attenuation when sound crosses the thermocline layer."""
    layer = env.thermocline_depth_ft
    crossed = (z1_ft > layer and z2_ft < layer) or (z1_ft < layer and z2_ft > layer)
    return env.thermocline_attenuation_db if crossed else 0.0


def transmission_loss_db(range_nm: float) -> float:
    """Spherical-to-cylindrical spreading + low-frequency absorption approximation."""
    r_m = max(100.0, range_nm * 1852.0)
    spreading = 15.0 * math.log10(r_m)
    absorption = 0.0005 * r_m * 0.25
    return spreading + absorption


def eo_visibility_range_nm(env: EnvironmentState, sensor_max_nm: float) -> float:
    return min(sensor_max_nm, max(3.0, env.visibility_nm * 1.45))


def sea_state_speed_factor(env: EnvironmentState, domain: str) -> float:
    if domain != "SURFACE":
        return 1.0
    if env.sea_state <= 3:
        return 1.0
    return max(0.75, 1.0 - (env.sea_state - 3) * 0.045)
