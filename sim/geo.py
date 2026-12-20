"""Local tangent-plane geodesy and radar horizon math (nautical miles, degrees true)."""

from __future__ import annotations

import math
from typing import Tuple


def normalize_heading(deg: float) -> float:
    return deg % 360.0


def angle_diff_deg(from_deg: float, to_deg: float) -> float:
    """Shortest signed angle from `from_deg` to `to_deg` in [-180, 180]."""
    return ((to_deg - from_deg + 180.0) % 360.0) - 180.0


def distance_nm(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(x2 - x1, y2 - y1)


def bearing_deg(x1: float, y1: float, x2: float, y2: float) -> float:
    """Bearing from (x1, y1) to (x2, y2): 0=North (+y), 90=East (+x)."""
    dx = x2 - x1
    dy = y2 - y1
    if dx == 0.0 and dy == 0.0:
        return 0.0
    return normalize_heading(math.degrees(math.atan2(dx, dy)))


def velocity_vector_kts(heading_deg: float, speed_kts: float) -> Tuple[float, float]:
    rad = math.radians(heading_deg)
    return speed_kts * math.sin(rad), speed_kts * math.cos(rad)


def step_position(x_nm: float, y_nm: float, heading_deg: float, speed_kts: float, dt_s: float) -> Tuple[float, float]:
    vx, vy = velocity_vector_kts(heading_deg, speed_kts)
    dt_h = dt_s / 3600.0
    return x_nm + vx * dt_h, y_nm + vy * dt_h


def radar_horizon_nm(h1_ft: float, h2_ft: float, ducting_bonus: float = 1.0) -> float:
    """4/3 Earth standard radar horizon in nautical miles."""
    h1 = max(0.0, h1_ft)
    h2 = max(0.0, h2_ft)
    return 1.23 * (math.sqrt(h1) + math.sqrt(h2)) * ducting_bonus


def is_in_rear_baffle(observer_heading: float, bearing_to_target: float, baffle_half_angle_deg: float) -> bool:
    if baffle_half_angle_deg <= 0.0:
        return False
    rear = normalize_heading(observer_heading + 180.0)
    return abs(angle_diff_deg(rear, bearing_to_target)) <= baffle_half_angle_deg


def offset_position(x_nm: float, y_nm: float, bearing: float, range_nm: float) -> Tuple[float, float]:
    rad = math.radians(bearing)
    return x_nm + range_nm * math.sin(rad), y_nm + range_nm * math.cos(rad)
