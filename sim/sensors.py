"""Sensor & Electronic Warfare models: Radar, ESM, Active/Passive Sonar, EO/IR, MAD."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import List, Optional

from .catalog import Catalog
from .environment import (
    effective_ambient_noise_db,
    eo_visibility_range_nm,
    thermocline_loss_db,
    transmission_loss_db,
)
from .geo import bearing_deg, distance_nm, is_in_rear_baffle, offset_position, radar_horizon_nm
from .models import ActiveWeapon, EMCON_ORDER, EnvironmentState, Sonobuoy, Unit


@dataclass
class SensorDetection:
    observer_id: str
    side: str
    target_id: str
    target_kind: str  # "UNIT" or "MISSILE"
    sensor_type: str
    est_x_nm: float
    est_y_nm: float
    est_alt_ft: float
    error_nm: float
    confidence: float
    bearing_only: bool
    classification: str  # "UNKNOWN", "SUSPECT", "HOSTILE"
    category_guess: str
    name_guess: str
    domain: str


def _radar_effective_range(sensor: dict, target_rcs: float, target_jamming: float) -> float:
    base = sensor["max_range_nm"]
    ref_rcs = max(0.05, sensor.get("ref_rcs_m2", 5.0))
    rcs_factor = (max(0.03, target_rcs) / ref_rcs) ** 0.25
    # Cap scaling so giant ships stay bounded by horizon and stealth targets stay tough
    rcs_factor = max(0.28, min(1.55, rcs_factor))
    jam_resist = sensor.get("jam_resistance", 0.75)
    jam_penalty = 1.0 - max(0.0, target_jamming) * (1.0 - jam_resist) * 0.65
    return base * rcs_factor * jam_penalty


def _radiated_noise_db(target: Unit) -> float:
    if target.domain == "AIR":
        return 0.0
    base = target.acoustic_db
    # Speed raises machinery/flow noise; cavitation jumps sharply
    speed_ratio = target.speed_kts / max(1.0, target.cruise_speed_kts)
    noise = base + 8.0 * math.log10(max(0.4, speed_ratio))
    if target.is_cavitating():
        noise += 16.0 + (target.speed_kts - target.cavitation_kts) * 0.8
    return noise


def _sensor_can_operate(observer: Unit, sensor: dict) -> bool:
    req = EMCON_ORDER.get(sensor.get("emcon_level", "SILENT"), 0)
    cur = EMCON_ORDER.get(observer.emcon, 2)
    return cur >= req


def _compute_noise_offset(
    observer: Unit,
    target_x: float,
    target_y: float,
    range_nm: float,
    bearing_err_deg: float,
    range_err_nm: float,
    rng: random.Random,
    bearing_only: bool = False,
) -> tuple[float, float, float]:
    true_brg = bearing_deg(observer.x_nm, observer.y_nm, target_x, target_y)
    cross_err = range_nm * math.radians(bearing_err_deg)
    total_err = math.hypot(cross_err, range_err_nm)
    if bearing_only:
        total_err = max(total_err, range_nm * 0.25)
    brg_noisy = true_brg + rng.gauss(0.0, bearing_err_deg)
    rng_noisy = max(0.1, range_nm + rng.gauss(0.0, range_err_nm))
    ex, ey = offset_position(observer.x_nm, observer.y_nm, brg_noisy, rng_noisy)
    return ex, ey, max(0.15, total_err)


def update_emitter_flags(units: List[Unit], catalog: Catalog) -> None:
    """Update per-unit active emission flags used by ESM and UI."""
    for u in units:
        if not u.alive:
            u.is_emitting_radar = False
            u.is_emitting_sonar = False
            continue
        em_radar = False
        em_sonar = False
        for sid in u.sensors:
            s = catalog.sensors.get(sid)
            if not s:
                continue
            stype = s["type"]
            if stype == "RADAR_ACTIVE" and _sensor_can_operate(u, s) and u.radar_efficiency() > 0.2:
                # Submarines only radiate radar near the surface
                if u.domain != "SUBSURFACE" or u.alt_ft >= -65.0:
                    em_radar = True
            if stype == "SONAR_ACTIVE_PASSIVE" and u.emcon == "ACTIVE" and u.sonar_efficiency() > 0.2:
                em_sonar = True
        u.is_emitting_radar = em_radar
        u.is_emitting_sonar = em_sonar


def run_sensor_sweep(
    units: List[Unit],
    weapons: List[ActiveWeapon],
    sonobuoys: List[Sonobuoy],
    catalog: Catalog,
    env: EnvironmentState,
    rng: random.Random,
) -> List[SensorDetection]:
    """Evaluate all sensors across all live units & sonobuoys."""
    update_emitter_flags(units, catalog)
    detections: List[SensorDetection] = []
    ambient_db = effective_ambient_noise_db(env)

    # 1. Unit-to-Unit detections
    for obs in units:
        if not obs.alive:
            continue
        for tgt in units:
            if not tgt.alive or tgt.side == obs.side:
                continue
            rng_nm = distance_nm(obs.x_nm, obs.y_nm, tgt.x_nm, tgt.y_nm)
            brg = bearing_deg(obs.x_nm, obs.y_nm, tgt.x_nm, tgt.y_nm)

            best: Optional[SensorDetection] = None

            for sid in obs.sensors:
                sensor = catalog.sensors.get(sid)
                if not sensor or tgt.domain not in sensor.get("domains", []):
                    continue
                stype = sensor["type"]

                cand: Optional[SensorDetection] = None
                if stype == "RADAR_ACTIVE":
                    cand = _check_radar_unit(obs, tgt, sensor, rng_nm, env, rng)
                elif stype == "ESM_PASSIVE":
                    cand = _check_esm_unit(obs, tgt, sensor, rng_nm, catalog, env, rng)
                elif stype == "EO_IR":
                    cand = _check_eoir_unit(obs, tgt, sensor, rng_nm, env, rng)
                elif stype in ("SONAR_PASSIVE", "SONAR_ACTIVE_PASSIVE"):
                    cand = _check_sonar_unit(obs, tgt, sensor, rng_nm, brg, ambient_db, env, rng)
                elif stype == "MAD":
                    cand = _check_mad_unit(obs, tgt, sensor, rng_nm, rng)

                if cand and (best is None or cand.error_nm < best.error_nm):
                    best = cand

            if best is not None:
                detections.append(best)

    # 2. Unit-to-Missile / Torpedo detections
    for obs in units:
        if not obs.alive:
            continue
        for wp in weapons:
            if not wp.alive or wp.side == obs.side:
                continue
            is_torp = wp.flight_profile == "TORPEDO"
            wp_domain = "SUBSURFACE" if is_torp else "AIR"
            rng_nm = distance_nm(obs.x_nm, obs.y_nm, wp.x_nm, wp.y_nm)
            brg = bearing_deg(obs.x_nm, obs.y_nm, wp.x_nm, wp.y_nm)

            best_w: Optional[SensorDetection] = None
            for sid in obs.sensors:
                sensor = catalog.sensors.get(sid)
                if not sensor or wp_domain not in sensor.get("domains", []):
                    continue
                stype = sensor["type"]
                if not is_torp and stype == "RADAR_ACTIVE":
                    if not _sensor_can_operate(obs, sensor) or obs.radar_efficiency() < 0.2:
                        continue
                    if obs.domain == "SUBSURFACE" and obs.alt_ft < -65.0:
                        continue
                    ant_h = max(obs.alt_ft, 0.0) + sensor.get("antenna_height_ft", 60.0)
                    horizon = radar_horizon_nm(ant_h, wp.alt_ft, env.ducting_bonus)
                    eff_range = _radar_effective_range(sensor, max(0.05, wp.rcs_m2), 0.0) * obs.radar_efficiency()
                    if rng_nm <= min(horizon, eff_range):
                        ex, ey, err = _compute_noise_offset(
                            obs, wp.x_nm, wp.y_nm, rng_nm,
                            sensor["bearing_error_deg"], sensor["range_error_nm"], rng,
                        )
                        cand = SensorDetection(
                            observer_id=obs.id,
                            side=obs.side,
                            target_id=wp.id,
                            target_kind="MISSILE",
                            sensor_type="RADAR_ACTIVE",
                            est_x_nm=ex,
                            est_y_nm=ey,
                            est_alt_ft=wp.alt_ft,
                            error_nm=err,
                            confidence=0.92,
                            bearing_only=False,
                            classification="HOSTILE",
                            category_guess="MISSILE",
                            name_guess=wp.name,
                            domain="AIR",
                        )
                        if best_w is None or cand.error_nm < best_w.error_nm:
                            best_w = cand
                elif is_torp and stype in ("SONAR_PASSIVE", "SONAR_ACTIVE_PASSIVE"):
                    if obs.sonar_efficiency() < 0.2:
                        continue
                    if is_in_rear_baffle(obs.heading_deg, brg, sensor.get("baffle_half_angle_deg", 0.0)):
                        continue
                    max_r = min(sensor.get("passive_max_range_nm", 10.0), 6.5) * obs.sonar_efficiency()
                    if rng_nm <= max_r:
                        ex, ey, err = _compute_noise_offset(obs, wp.x_nm, wp.y_nm, rng_nm, 4.0, 0.8, rng)
                        cand = SensorDetection(
                            observer_id=obs.id,
                            side=obs.side,
                            target_id=wp.id,
                            target_kind="MISSILE",
                            sensor_type="SONAR_PASSIVE",
                            est_x_nm=ex,
                            est_y_nm=ey,
                            est_alt_ft=wp.alt_ft,
                            error_nm=err,
                            confidence=0.82,
                            bearing_only=False,
                            classification="HOSTILE",
                            category_guess="TORPEDO",
                            name_guess="INCOMING TORPEDO",
                            domain="SUBSURFACE",
                        )
                        if best_w is None or cand.error_nm < best_w.error_nm:
                            best_w = cand
            if best_w is not None:
                detections.append(best_w)

    # 3. Sonobuoy detections (submarines)
    for buoy in sonobuoys:
        if buoy.remaining_s <= 0:
            continue
        for tgt in units:
            if not tgt.alive or tgt.side == buoy.side or tgt.domain != "SUBSURFACE":
                continue
            r = distance_nm(buoy.x_nm, buoy.y_nm, tgt.x_nm, tgt.y_nm)
            t_loss = thermocline_loss_db(buoy.alt_ft, tgt.alt_ft, env)
            eff_r = buoy.radius_nm * (0.55 if t_loss > 0 and not buoy.active else 1.0)
            if tgt.is_cavitating():
                eff_r *= 1.6
            if r <= eff_r:
                ex = tgt.x_nm + rng.gauss(0.0, 0.6)
                ey = tgt.y_nm + rng.gauss(0.0, 0.6)
                detections.append(
                    SensorDetection(
                        observer_id=buoy.id,
                        side=buoy.side,
                        target_id=tgt.id,
                        target_kind="UNIT",
                        sensor_type="SONOBUOY",
                        est_x_nm=ex,
                        est_y_nm=ey,
                        est_alt_ft=tgt.alt_ft,
                        error_nm=0.85,
                        confidence=0.78 if buoy.active else 0.62,
                        bearing_only=False,
                        classification="HOSTILE" if buoy.active else "SUSPECT",
                        category_guess="SUBMARINE",
                        name_guess="SUB CONTACT (BUOY)",
                        domain="SUBSURFACE",
                    )
                )

    return detections


def _check_radar_unit(
    obs: Unit, tgt: Unit, sensor: dict, rng_nm: float, env: EnvironmentState, rng: random.Random
) -> Optional[SensorDetection]:
    if not _sensor_can_operate(obs, sensor) or obs.radar_efficiency() < 0.2:
        return None
    # Submerged submarines cannot radiate or be seen by radar unless at periscope/surface
    if obs.domain == "SUBSURFACE" and obs.alt_ft < -65.0:
        return None
    if tgt.domain == "SUBSURFACE" and tgt.alt_ft < -65.0:
        return None
    ant_h = max(obs.alt_ft, 0.0) + sensor.get("antenna_height_ft", 60.0)
    tgt_h = 25.0 if tgt.domain == "SURFACE" else (12.0 if tgt.domain == "SUBSURFACE" else max(50.0, tgt.alt_ft))
    horizon = radar_horizon_nm(ant_h, tgt_h, env.ducting_bonus)
    eff_range = _radar_effective_range(sensor, tgt.rcs_m2, tgt.ecm_strength) * obs.radar_efficiency()
    if rng_nm > min(horizon, eff_range):
        return None

    ex, ey, err = _compute_noise_offset(
        obs, tgt.x_nm, tgt.y_nm, rng_nm,
        sensor["bearing_error_deg"], sensor["range_error_nm"], rng,
    )
    conf = 0.85 if rng_nm < eff_range * 0.7 else 0.68
    return SensorDetection(
        observer_id=obs.id,
        side=obs.side,
        target_id=tgt.id,
        target_kind="UNIT",
        sensor_type="RADAR_ACTIVE",
        est_x_nm=ex,
        est_y_nm=ey,
        est_alt_ft=tgt.alt_ft,
        error_nm=err,
        confidence=conf,
        bearing_only=False,
        classification="HOSTILE" if conf >= 0.72 else "SUSPECT",
        category_guess=tgt.category,
        name_guess=f"{tgt.symbol} ({tgt.name})",
        domain=tgt.domain,
    )


def _check_esm_unit(
    obs: Unit, tgt: Unit, sensor: dict, rng_nm: float, catalog: Catalog, env: EnvironmentState, rng: random.Random
) -> Optional[SensorDetection]:
    # ESM detects active RF emissions at much longer range than enemy radar sees us!
    if not tgt.is_emitting_radar:
        return None
    if obs.domain == "SUBSURFACE" and obs.alt_ft < -65.0:
        return None
    max_kw = 20.0
    for sid in tgt.sensors:
        s = catalog.sensors.get(sid)
        if s and s["type"] == "RADAR_ACTIVE":
            max_kw = max(max_kw, s.get("em_emission_strength_kw", 20.0))
    ant_h = max(obs.alt_ft, 0.0) + 75.0
    tgt_h = max(tgt.alt_ft, 0.0) + 80.0
    # ESM benefits from diffraction beyond standard radar horizon
    esm_horizon = radar_horizon_nm(ant_h, tgt_h, env.ducting_bonus) * 1.45
    esm_range = sensor["max_range_nm"] * sensor.get("sensitivity", 1.0) * (max_kw / 80.0) ** 0.25
    if rng_nm > min(esm_horizon, esm_range):
        return None

    # Bearing-only emitter cut with wide range uncertainty
    err_r = max(sensor.get("range_error_nm", 15.0), rng_nm * 0.22)
    ex, ey, err = _compute_noise_offset(
        obs, tgt.x_nm, tgt.y_nm, rng_nm,
        sensor["bearing_error_deg"], err_r, rng, bearing_only=True,
    )
    return SensorDetection(
        observer_id=obs.id,
        side=obs.side,
        target_id=tgt.id,
        target_kind="UNIT",
        sensor_type="ESM_PASSIVE",
        est_x_nm=ex,
        est_y_nm=ey,
        est_alt_ft=tgt.alt_ft,
        error_nm=err,
        confidence=0.6,
        bearing_only=True,
        classification="SUSPECT",
        category_guess=tgt.category,
        name_guess=f"ESM EMITTER ({tgt.symbol})",
        domain=tgt.domain,
    )


def _check_eoir_unit(
    obs: Unit, tgt: Unit, sensor: dict, rng_nm: float, env: EnvironmentState, rng: random.Random
) -> Optional[SensorDetection]:
    if tgt.domain == "SUBSURFACE" and tgt.alt_ft < -40.0:
        return None
    vis_r = eo_visibility_range_nm(env, sensor["max_range_nm"]) * (0.7 + 0.3 * tgt.ir_sig)
    if rng_nm > vis_r:
        return None
    ex, ey, err = _compute_noise_offset(
        obs, tgt.x_nm, tgt.y_nm, rng_nm,
        sensor["bearing_error_deg"], sensor["range_error_nm"], rng,
    )
    return SensorDetection(
        observer_id=obs.id,
        side=obs.side,
        target_id=tgt.id,
        target_kind="UNIT",
        sensor_type="EO_IR",
        est_x_nm=ex,
        est_y_nm=ey,
        est_alt_ft=tgt.alt_ft,
        error_nm=err,
        confidence=0.96,
        bearing_only=False,
        classification="HOSTILE",
        category_guess=tgt.category,
        name_guess=tgt.name,
        domain=tgt.domain,
    )


def _check_sonar_unit(
    obs: Unit,
    tgt: Unit,
    sensor: dict,
    rng_nm: float,
    brg_to_tgt: float,
    ambient_db: float,
    env: EnvironmentState,
    rng: random.Random,
) -> Optional[SensorDetection]:
    if obs.sonar_efficiency() < 0.2 or tgt.domain == "AIR":
        return None
    # Helicopter dipping sonar only works slowly/hovering or low speed
    if obs.domain == "AIR" and sensor.get("id") == "dipping_sonar" and obs.speed_kts > 125.0:
        return None
    # Baffles behind stern
    if is_in_rear_baffle(obs.heading_deg, brg_to_tgt, sensor.get("baffle_half_angle_deg", 0.0)):
        return None

    obs_z = -220.0 if (obs.domain == "AIR" or sensor.get("is_towed")) else min(-25.0, obs.alt_ft)
    tgt_z = min(-15.0, tgt.alt_ft)
    t_loss = thermocline_loss_db(obs_z, tgt_z, env)

    # Own-ship flow noise degrades passive sonar when moving fast
    own_noise_penalty = 0.0
    if obs.domain in ("SURFACE", "SUBSURFACE"):
        own_noise_penalty = max(0.0, obs.speed_kts - 12.0) * 0.8

    # 1. Passive sonar equation check
    sl = _radiated_noise_db(tgt)
    tl = transmission_loss_db(rng_nm) + t_loss
    di = sensor.get("sensitivity_db", 2.0)
    snr_passive = sl - tl - (ambient_db + own_noise_penalty) + di
    passive_max = sensor.get("passive_max_range_nm", 0.0) * obs.sonar_efficiency()
    passive_hit = (snr_passive >= 2.0) and (rng_nm <= passive_max)

    # 2. Active sonar check (when EMCON is ACTIVE)
    active_hit = False
    if (
        sensor["type"] == "SONAR_ACTIVE_PASSIVE"
        and obs.emcon == "ACTIVE"
        and sensor.get("active_max_range_nm", 0.0) > 0.0
    ):
        active_max = sensor["active_max_range_nm"] * obs.sonar_efficiency()
        if t_loss > 0:
            active_max *= 0.58
        if rng_nm <= active_max:
            active_hit = True

    if not passive_hit and not active_hit:
        return None

    if active_hit:
        ex, ey, err = _compute_noise_offset(
            obs, tgt.x_nm, tgt.y_nm, rng_nm,
            sensor["bearing_error_deg"] * 0.7, sensor["range_error_nm"], rng,
        )
        return SensorDetection(
            observer_id=obs.id,
            side=obs.side,
            target_id=tgt.id,
            target_kind="UNIT",
            sensor_type="SONAR_ACTIVE",
            est_x_nm=ex,
            est_y_nm=ey,
            est_alt_ft=tgt.alt_ft,
            error_nm=err,
            confidence=0.92,
            bearing_only=False,
            classification="HOSTILE",
            category_guess=tgt.category,
            name_guess=f"{tgt.symbol} ({tgt.name})",
            domain=tgt.domain,
        )

    # Passive sonar gives tight bearing, looser range unless close or towed array
    r_err = sensor["range_error_nm"] if sensor.get("is_towed") else max(sensor["range_error_nm"], rng_nm * 0.16)
    ex, ey, err = _compute_noise_offset(
        obs, tgt.x_nm, tgt.y_nm, rng_nm,
        sensor["bearing_error_deg"], r_err, rng, bearing_only=(rng_nm > 12.0),
    )
    return SensorDetection(
        observer_id=obs.id,
        side=obs.side,
        target_id=tgt.id,
        target_kind="UNIT",
        sensor_type="SONAR_PASSIVE",
        est_x_nm=ex,
        est_y_nm=ey,
        est_alt_ft=tgt.alt_ft,
        error_nm=err,
        confidence=0.68 if rng_nm > 10.0 else 0.84,
        bearing_only=(rng_nm > 12.0),
        classification="SUSPECT" if rng_nm > 14.0 else "HOSTILE",
        category_guess=tgt.category,
        name_guess=f"ACOUSTIC ({tgt.symbol})",
        domain=tgt.domain,
    )


def _check_mad_unit(
    obs: Unit, tgt: Unit, sensor: dict, rng_nm: float, rng: random.Random
) -> Optional[SensorDetection]:
    if tgt.domain != "SUBSURFACE" or rng_nm > sensor["max_range_nm"]:
        return None
    ex, ey, err = _compute_noise_offset(
        obs, tgt.x_nm, tgt.y_nm, rng_nm,
        sensor["bearing_error_deg"], sensor["range_error_nm"], rng,
    )
    return SensorDetection(
        observer_id=obs.id,
        side=obs.side,
        target_id=tgt.id,
        target_kind="UNIT",
        sensor_type="MAD",
        est_x_nm=ex,
        est_y_nm=ey,
        est_alt_ft=tgt.alt_ft,
        error_nm=err,
        confidence=0.95,
        bearing_only=False,
        classification="HOSTILE",
        category_guess="SUBMARINE",
        name_guess=f"MAD SUB ({tgt.name})",
        domain="SUBSURFACE",
    )
