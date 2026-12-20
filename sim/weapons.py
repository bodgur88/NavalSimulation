"""Weapon launch, kinematics, soft-kill countermeasures, and endgame resolution."""

from __future__ import annotations

import random
from typing import Callable, Dict, List, Optional

from .geo import bearing_deg, distance_nm, step_position
from .models import ActiveWeapon, Track, Unit


def launch_weapon(
    shooter: Unit,
    weapon_id: str,
    wspec: dict,
    target_id: str,
    target_kind: str,
    target_x: float,
    target_y: float,
    via_cec: bool,
    weapon_seq: List[int],
    emit_event: Callable,
    emit_pulse: Callable,
) -> Optional[ActiveWeapon]:
    if shooter.weapons.get(weapon_id, 0) <= 0:
        return None
    if shooter.weapon_cooldowns.get(weapon_id, 0.0) > 0.0:
        return None
    if wspec.get("requires_illuminator") and shooter.active_illuminations >= shooter.illuminators:
        return None

    shooter.weapons[weapon_id] -= 1
    reload_s = wspec.get("reload_time_s", 2.0) / max(0.35, shooter.vls_efficiency())
    shooter.weapon_cooldowns[weapon_id] = reload_s
    if wspec.get("requires_illuminator"):
        shooter.active_illuminations += 1

    weapon_seq[0] += 1
    wid = f"W-{weapon_seq[0]:04d}"
    brg = bearing_deg(shooter.x_nm, shooter.y_nm, target_x, target_y)

    wp = ActiveWeapon(
        id=wid,
        weapon_id=weapon_id,
        name=wspec["name"],
        category=wspec["category"],
        side=shooter.side,
        launcher_id=shooter.id,
        target_id=target_id,
        target_kind=target_kind,
        x_nm=shooter.x_nm,
        y_nm=shooter.y_nm,
        alt_ft=wspec.get("cruise_alt_ft", 100.0),
        heading_deg=brg,
        speed_kts=wspec["speed_kts"],
        rcs_m2=wspec.get("rcs_m2", 0.25),
        flight_profile=wspec.get("flight_profile", "DIRECT"),
        guidance=wspec.get("guidance", "ACTIVE_RADAR"),
        base_pk=wspec.get("base_pk", 0.75),
        damage=wspec.get("damage", 35.0),
        requires_illuminator=bool(wspec.get("requires_illuminator", False)),
        max_range_nm=wspec.get("max_range_nm", 50.0) * 1.15,
        trail=[(shooter.x_nm, shooter.y_nm)],
        intercept_bonus_vs_missile=wspec.get("intercept_bonus_vs_missile", 0.0),
        via_cec=via_cec,
    )

    tag = " [CEC]" if via_cec else ""
    emit_event(
        shooter.side,
        "COMBAT",
        f"{shooter.name} launched {wp.name}{tag} ({wid}).",
        shooter.x_nm,
        shooter.y_nm,
    )
    emit_pulse("LAUNCH", shooter.x_nm, shooter.y_nm, shooter.side, 2.2, 2.5)
    return wp


def step_weapons(
    weapons: List[ActiveWeapon],
    units_by_id: Dict[str, Unit],
    tracks_by_side: Dict[str, Dict[str, Track]],
    dt_s: float,
    rng: random.Random,
    apply_unit_damage: Callable,
    emit_event: Callable,
    emit_pulse: Callable,
) -> None:
    """Advance all in-flight missiles & torpedoes and resolve impacts/intercepts."""
    weapons_by_id = {w.id: w for w in weapons}

    for wp in weapons:
        if not wp.alive:
            continue
        wp.age_s += dt_s

        # Determine target position
        tx: Optional[float] = None
        ty: Optional[float] = None
        target_unit: Optional[Unit] = None
        target_wp: Optional[ActiveWeapon] = None

        if wp.target_kind == "UNIT":
            target_unit = units_by_id.get(wp.target_id)
            if not target_unit or not target_unit.alive:
                wp.alive = False
                _release_illuminator(wp, units_by_id)
                continue
            # Semi-active / wire-guided missiles rely on live track or shooter
            trk = tracks_by_side.get(wp.side, {}).get(wp.target_id)
            if trk is not None:
                # Blend toward truth as terminal homing takes over close to target
                true_d = distance_nm(wp.x_nm, wp.y_nm, target_unit.x_nm, target_unit.y_nm)
                if true_d <= 8.0:
                    tx, ty = target_unit.x_nm, target_unit.y_nm
                else:
                    tx, ty = trk.x_nm, trk.y_nm
            else:
                tx, ty = target_unit.x_nm, target_unit.y_nm
        else:
            target_wp = weapons_by_id.get(wp.target_id)
            if not target_wp or not target_wp.alive:
                wp.alive = False
                _release_illuminator(wp, units_by_id)
                continue
            tx, ty = target_wp.x_nm, target_wp.y_nm

        if tx is None or ty is None:
            wp.alive = False
            _release_illuminator(wp, units_by_id)
            continue

        # Steer toward target
        wp.heading_deg = bearing_deg(wp.x_nm, wp.y_nm, tx, ty)
        step_nm = (wp.speed_kts * dt_s) / 3600.0
        dist_to_target = distance_nm(wp.x_nm, wp.y_nm, tx, ty)

        # Hit/intercept envelope
        hit_radius = max(0.35, step_nm * 1.15)
        if wp.target_kind == "UNIT" and target_unit and dist_to_target <= hit_radius:
            _resolve_unit_impact(wp, target_unit, rng, apply_unit_damage, emit_event, emit_pulse)
            wp.alive = False
            _release_illuminator(wp, units_by_id)
            continue
        elif wp.target_kind == "MISSILE" and target_wp and dist_to_target <= hit_radius * 1.2:
            _resolve_missile_intercept(wp, target_wp, rng, emit_event, emit_pulse, units_by_id)
            wp.alive = False
            _release_illuminator(wp, units_by_id)
            continue

        nx, ny = step_position(wp.x_nm, wp.y_nm, wp.heading_deg, wp.speed_kts, dt_s)
        wp.traveled_nm += distance_nm(wp.x_nm, wp.y_nm, nx, ny)
        wp.x_nm, wp.y_nm = nx, ny

        if len(wp.trail) == 0 or distance_nm(wp.trail[-1][0], wp.trail[-1][1], nx, ny) >= 1.2:
            wp.trail.append((nx, ny))
            if len(wp.trail) > 16:
                wp.trail.pop(0)

        # Fuel exhaustion
        if wp.traveled_nm >= wp.max_range_nm or wp.age_s >= 900.0:
            wp.alive = False
            _release_illuminator(wp, units_by_id)


def _release_illuminator(wp: ActiveWeapon, units_by_id: Dict[str, Unit]) -> None:
    if wp.requires_illuminator:
        launcher = units_by_id.get(wp.launcher_id)
        if launcher and launcher.active_illuminations > 0:
            launcher.active_illuminations -= 1


def _resolve_missile_intercept(
    interceptor: ActiveWeapon,
    target_wp: ActiveWeapon,
    rng: random.Random,
    emit_event: Callable,
    emit_pulse: Callable,
    units_by_id: Dict[str, Unit],
) -> None:
    pk = min(0.95, interceptor.base_pk + interceptor.intercept_bonus_vs_missile)
    if target_wp.flight_profile == "SEA_SKIM":
        pk -= 0.08
    if target_wp.speed_kts > 1400.0:
        pk -= 0.1
    pk = max(0.25, pk)
    if rng.random() <= pk:
        target_wp.alive = False
        _release_illuminator(target_wp, units_by_id)
        emit_event(
            interceptor.side,
            "COMBAT",
            f"INTERCEPT: {interceptor.name} destroyed incoming {target_wp.name}!",
            target_wp.x_nm,
            target_wp.y_nm,
        )
        emit_event(
            target_wp.side,
            "ALERT",
            f"{target_wp.name} intercepted by enemy defense.",
            target_wp.x_nm,
            target_wp.y_nm,
        )
        emit_pulse("INTERCEPT", target_wp.x_nm, target_wp.y_nm, interceptor.side, 2.8, 3.0)
    else:
        emit_pulse("DECOY", target_wp.x_nm, target_wp.y_nm, interceptor.side, 1.5, 2.0)


def _resolve_unit_impact(
    wp: ActiveWeapon,
    target: Unit,
    rng: random.Random,
    apply_unit_damage: Callable,
    emit_event: Callable,
    emit_pulse: Callable,
) -> None:
    pk = wp.base_pk
    # Soft-kill countermeasures (chaff / Nulka / acoustic decoys / DRFM jamming)
    if wp.flight_profile == "TORPEDO":
        if target.torp_countermeasures > 0:
            target.torp_countermeasures -= 1
            pk -= 0.24
            emit_event(
                target.side,
                "ALERT",
                f"{target.name} deployed acoustic torpedo countermeasure (NIXIE)!",
                target.x_nm,
                target.y_nm,
            )
            emit_pulse("DECOY", target.x_nm, target.y_nm, target.side, 2.0, 3.0)
    else:
        if target.decoys > 0 and wp.category in ("ASM", "AAM", "SAM"):
            target.decoys -= 1
            pk -= 0.16
            emit_event(
                target.side,
                "ALERT",
                f"{target.name} deployed chaff / Nulka decoy against {wp.name}!",
                target.x_nm,
                target.y_nm,
            )
            emit_pulse("DECOY", target.x_nm, target.y_nm, target.side, 2.2, 2.8)
        pk -= target.ecm_strength * 0.14

    pk = max(0.18, min(0.95, pk))
    if rng.random() <= pk:
        dmg = wp.damage * rng.uniform(0.82, 1.2)
        apply_unit_damage(target, dmg, wp)
        emit_pulse("HIT", target.x_nm, target.y_nm, target.side, 4.5, 4.5)
    else:
        emit_event(
            target.side,
            "INFO",
            f"{wp.name} seduced / missed {target.name}.",
            target.x_nm,
            target.y_nm,
        )
        emit_pulse("DECOY", target.x_nm, target.y_nm, target.side, 2.0, 2.2)
