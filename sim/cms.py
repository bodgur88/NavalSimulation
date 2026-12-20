"""Combat Management System (CMS): Track Fusion, Link 16/CEC, and TEWA."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .catalog import Catalog
from .geo import distance_nm, velocity_vector_kts
from .models import ActiveWeapon, Track, Unit
from .sensors import SensorDetection


TRACK_STALE_S = 28.0
CLASSIFICATION_RANK = {"UNKNOWN": 0, "SUSPECT": 1, "HOSTILE": 2, "FRIENDLY": 3}


def fuse_tracks(
    side: str,
    existing: Dict[str, Track],
    detections: List[SensorDetection],
    units_by_id: Dict[str, Unit],
    sim_time_s: float,
    next_track_num: List[int],
    dt_s: float,
) -> Dict[str, Track]:
    """Fuse multi-sensor detections into a side-wide Common Operational Picture (COP)."""
    # Group detections by target_id for this side
    grouped: Dict[str, List[SensorDetection]] = {}
    for det in detections:
        if det.side == side:
            grouped.setdefault(det.target_id, []).append(det)

    updated: Dict[str, Track] = {}

    # Preserve/extrapolate existing tracks briefly (dead reckoning)
    for tid, trk in existing.items():
        age = sim_time_s - trk.last_seen_s
        if age <= TRACK_STALE_S:
            dt_h = dt_s / 3600.0
            trk.x_nm += trk.vx_kts * dt_h
            trk.y_nm += trk.vy_kts * dt_h
            trk.age_s = age
            # Uncertainty grows when coasting
            trk.error_nm = min(35.0, trk.error_nm + dt_s * 0.08)
            updated[tid] = trk

    # Fuse fresh detections
    for target_id, dets in grouped.items():
        # Pick highest-quality (lowest error) measurement as anchor
        dets.sort(key=lambda d: d.error_nm)
        best = dets[0]

        # Weighted fusion of position estimate
        w_sum = 0.0
        x_sum = 0.0
        y_sum = 0.0
        observers: List[str] = []
        sensor_types: List[str] = []
        via_link16 = False
        via_cec = False
        best_class = best.classification
        best_conf = best.confidence
        best_name = best.name_guess

        for d in dets:
            w = 1.0 / max(0.08, d.error_nm * d.error_nm)
            x_sum += d.est_x_nm * w
            y_sum += d.est_y_nm * w
            w_sum += w
            if d.observer_id not in observers:
                observers.append(d.observer_id)
            if d.sensor_type not in sensor_types:
                sensor_types.append(d.sensor_type)
            obs = units_by_id.get(d.observer_id)
            if obs:
                if obs.has_link16:
                    via_link16 = True
                if obs.has_cec:
                    via_cec = True
            if CLASSIFICATION_RANK.get(d.classification, 0) > CLASSIFICATION_RANK.get(best_class, 0):
                best_class = d.classification
            if d.confidence > best_conf:
                best_conf = d.confidence
                best_name = d.name_guess

        fx = x_sum / w_sum
        fy = y_sum / w_sum
        fused_err = max(0.12, (1.0 / (w_sum ** 0.5)) * (0.85 if len(dets) > 1 else 1.0))

        # Estimate velocity from previous position if correlated
        prev = updated.get(target_id)
        if prev is not None:
            dt_obs = max(0.5, sim_time_s - prev.last_seen_s)
            raw_vx = ((fx - prev.x_nm) / dt_obs) * 3600.0
            raw_vy = ((fy - prev.y_nm) / dt_obs) * 3600.0
            # Blend smoothly to suppress jitter
            vx = prev.vx_kts * 0.65 + raw_vx * 0.35
            vy = prev.vy_kts * 0.65 + raw_vy * 0.35
            prev.x_nm = fx
            prev.y_nm = fy
            prev.alt_ft = best.est_alt_ft
            prev.vx_kts = max(-2600.0, min(2600.0, vx))
            prev.vy_kts = max(-2600.0, min(2600.0, vy))
            prev.error_nm = fused_err
            prev.confidence = max(prev.confidence, best_conf)
            if CLASSIFICATION_RANK.get(best_class, 0) > CLASSIFICATION_RANK.get(prev.classification, 0):
                prev.classification = best_class
            prev.category_guess = best.category_guess
            if best.confidence >= prev.confidence * 0.95:
                prev.name_guess = best_name
            prev.last_seen_s = sim_time_s
            prev.age_s = 0.0
            prev.detected_by = observers
            prev.sensor_types = sensor_types
            prev.via_datalink = via_link16 or len(observers) > 1
            prev.via_cec = via_cec
            prev.bearing_only = all(d.bearing_only for d in dets)
            updated[target_id] = prev
        else:
            next_track_num[0] += 1
            prefix = "T" if side == "BLUE" else "R"
            trk_id = f"{prefix}-{next_track_num[0]:04d}"
            vx0, vy0 = 0.0, 0.0
            updated[target_id] = Track(
                id=trk_id,
                side=side,
                target_id=target_id,
                target_kind=best.target_kind,
                x_nm=fx,
                y_nm=fy,
                alt_ft=best.est_alt_ft,
                vx_kts=vx0,
                vy_kts=vy0,
                domain=best.domain,
                classification=best_class,
                category_guess=best.category_guess,
                error_nm=fused_err,
                confidence=best_conf,
                last_seen_s=sim_time_s,
                first_seen_s=sim_time_s,
                detected_by=observers,
                sensor_types=sensor_types,
                via_datalink=via_link16,
                via_cec=via_cec,
                name_guess=best_name,
                bearing_only=best.bearing_only,
                age_s=0.0,
            )

    return updated


def tewa_select_weapon(
    shooter: Unit,
    track: Track,
    catalog: Catalog,
    incoming_count_on_target: int,
    allow_offensive: bool = True,
) -> Optional[Tuple[str, dict]]:
    """Threat Evaluation & Weapon Assignment (TEWA): pick best weapon in magazine."""
    if shooter.cms_efficiency() < 0.25 or shooter.vls_efficiency() < 0.2:
        return None
    if shooter.wra == "HOLD":
        return None
    if shooter.wra == "TIGHT" and track.target_kind != "MISSILE" and track.classification != "HOSTILE":
        return None

    rng_nm = distance_nm(shooter.x_nm, shooter.y_nm, track.x_nm, track.y_nm)
    candidates: List[Tuple[float, str, dict]] = []

    for wid, count in shooter.weapons.items():
        if count <= 0:
            continue
        if shooter.weapon_cooldowns.get(wid, 0.0) > 0.0:
            continue
        wspec = catalog.weapons.get(wid)
        if not wspec:
            continue
        if track.domain not in wspec.get("target_domains", []):
            continue
        if rng_nm > wspec["max_range_nm"] or rng_nm < wspec["min_range_nm"]:
            continue
        if wspec.get("requires_illuminator") and shooter.active_illuminations >= shooter.illuminators:
            continue

        cat = wspec["category"]
        if track.target_kind == "MISSILE":
            if not wspec.get("can_intercept_missiles", False):
                continue
            # Prefer layered defense: CIWS/RAM close-in, ESSM mid, SM-2/SM-6 outer
            if rng_nm <= 2.0 and cat == "CIWS":
                score = 100.0
            elif rng_nm <= 6.0 and cat == "POINT_SAM":
                score = 92.0
            elif rng_nm <= 26.0 and wid == "essm":
                score = 86.0
            elif cat == "SAM":
                score = 78.0 - (12.0 if wid == "sm6" else 0.0)
            elif cat == "AAM":
                score = 82.0
            else:
                score = 50.0
            # Cap salvo already flying at same missile
            if incoming_count_on_target >= 2:
                continue
        else:
            if not allow_offensive:
                continue
            if track.classification not in ("HOSTILE", "SUSPECT"):
                continue
            # Require decent localization before firing expensive missiles
            if track.bearing_only and track.error_nm > 18.0 and cat != "ASM":
                continue
            if track.domain == "SURFACE":
                if cat == "ASM":
                    score = 95.0 - rng_nm * 0.05
                elif cat == "TORPEDO_HVY" and rng_nm <= 18.0:
                    score = 98.0
                elif cat == "GUN" and rng_nm <= 12.0:
                    score = 70.0
                elif wid == "sm6" and rng_nm <= 90.0:
                    score = 62.0
                else:
                    continue
            elif track.domain == "SUBSURFACE":
                if cat in ("TORPEDO_HVY", "TORPEDO_LGT"):
                    score = 96.0
                elif cat == "ASROC":
                    score = 90.0
                else:
                    continue
            else:  # AIR
                if cat in ("SAM", "AAM", "POINT_SAM"):
                    score = 88.0
                else:
                    continue
            if incoming_count_on_target >= 3:
                continue

        candidates.append((score, wid, wspec))

    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0], reverse=True)
    return candidates[0][1], candidates[0][2]
