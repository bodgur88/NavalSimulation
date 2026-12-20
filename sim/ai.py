"""Doctrinal side AI consuming ONLY the side's own fused COP (never ground truth)."""

from __future__ import annotations

from typing import Callable, Dict, List

from .catalog import Catalog
from .cms import tewa_select_weapon
from .geo import bearing_deg, distance_nm, offset_position
from .models import ActiveWeapon, Track, Unit


def run_cms_and_ai(
    side: str,
    units: List[Unit],
    tracks: Dict[str, Track],
    active_weapons: List[ActiveWeapon],
    catalog: Catalog,
    is_player_side: bool,
    sim_time_s: float,
    fire_callback: Callable,
    launch_aircraft_callback: Callable,
    drop_sonobuoy_callback: Callable,
) -> None:
    """
    Execute CMS auto-engagement (TEWA) for any unit in AUTO mode,
    plus doctrinal maneuvering/tasking for the AI side (never cheating with ground truth!).
    """
    side_units = [u for u in units if u.alive and u.side == side]
    # Count weapons currently inbound on each target
    inbound: Dict[str, int] = {}
    for w in active_weapons:
        if w.alive and w.side == side:
            inbound[w.target_id] = inbound.get(w.target_id, 0) + 1

    # 1. TEWA Defensive & Offensive Auto-Engagement
    for u in side_units:
        if u.cms_mode == "MANUAL":
            continue
        allow_offensive = (u.cms_mode == "AUTO")
        # Prioritize incoming missiles/torpedoes first
        prioritized = sorted(
            tracks.values(),
            key=lambda t: (
                0 if t.target_kind == "MISSILE" else 1,
                distance_nm(u.x_nm, u.y_nm, t.x_nm, t.y_nm),
            ),
        )
        for trk in prioritized:
            # Skip very stale tracks
            if trk.age_s > 18.0:
                continue
            # Defensive missile interception fires for both SEMI and AUTO
            if trk.target_kind == "MISSILE":
                dist = distance_nm(u.x_nm, u.y_nm, trk.x_nm, trk.y_nm)
                if dist > 45.0:
                    continue
            elif not allow_offensive:
                continue

            choice = tewa_select_weapon(
                u, trk, catalog,
                incoming_count_on_target=inbound.get(trk.target_id, 0),
                allow_offensive=allow_offensive,
            )
            if choice is None:
                continue
            wid, wspec = choice
            # Check if track is maintained by another CEC platform (cooperative engagement!)
            via_cec = (
                u.has_cec
                and trk.via_cec
                and (u.id not in trk.detected_by)
                and trk.domain in ("AIR", "SURFACE")
            )
            salvo = 1 if (wspec["category"] in ("TORPEDO_HVY", "TORPEDO_LGT", "ASROC", "CIWS")) else 1
            for _ in range(salvo):
                launched = fire_callback(u, wid, trk, via_cec)
                if launched:
                    inbound[trk.target_id] = inbound.get(trk.target_id, 0) + 1
                    # Fire at most one weapon per unit per sweep
                    break
            if launched:
                break

    # 2. Doctrinal maneuvering for AI-controlled side only
    if is_player_side:
        return

    hostile_surface = [t for t in tracks.values() if t.domain == "SURFACE" and t.target_kind == "UNIT"]
    hostile_subs = [t for t in tracks.values() if t.domain == "SUBSURFACE" and t.target_kind == "UNIT"]
    incoming_missiles = [t for t in tracks.values() if t.target_kind == "MISSILE"]

    for u in side_units:
        # Submarines use quiet ambush / sprint-and-drift
        if u.domain == "SUBSURFACE":
            if hostile_surface:
                nearest = min(hostile_surface, key=lambda t: distance_nm(u.x_nm, u.y_nm, t.x_nm, t.y_nm))
                d = distance_nm(u.x_nm, u.y_nm, nearest.x_nm, nearest.y_nm)
                brg = bearing_deg(u.x_nm, u.y_nm, nearest.x_nm, nearest.y_nm)
                if d > 20.0:
                    u.target_heading_deg = brg
                    u.target_speed_kts = min(u.cavitation_kts - 1.0, u.cruise_speed_kts + 3.0)
                elif d < 7.0:
                    u.target_heading_deg = (brg + 120.0) % 360.0
                    u.target_speed_kts = max(4.0, u.cavitation_kts - 2.0)
                else:
                    u.target_heading_deg = (brg + 45.0) % 360.0
                    u.target_speed_kts = 5.0
            continue

        # Helicopters drop sonobuoys periodically near suspected subs or patrol axis
        if u.category == "HELO":
            if hostile_subs:
                nearest = min(hostile_subs, key=lambda t: distance_nm(u.x_nm, u.y_nm, t.x_nm, t.y_nm))
                u.target_heading_deg = bearing_deg(u.x_nm, u.y_nm, nearest.x_nm, nearest.y_nm)
                u.target_speed_kts = u.cruise_speed_kts if distance_nm(u.x_nm, u.y_nm, nearest.x_nm, nearest.y_nm) > 5.0 else 45.0
            if int(sim_time_s) % 75 == 0:
                drop_sonobuoy_callback(u, active=False)
            continue

        # Surface combatants evade inbound missiles with beam maneuver
        if incoming_missiles:
            nearest_m = min(incoming_missiles, key=lambda t: distance_nm(u.x_nm, u.y_nm, t.x_nm, t.y_nm))
            if distance_nm(u.x_nm, u.y_nm, nearest_m.x_nm, nearest_m.y_nm) < 25.0:
                brg = bearing_deg(u.x_nm, u.y_nm, nearest_m.x_nm, nearest_m.y_nm)
                u.target_heading_deg = (brg + 90.0) % 360.0
                u.target_speed_kts = u.max_speed_kts * 0.9
                continue

        if hostile_surface:
            nearest = min(hostile_surface, key=lambda t: distance_nm(u.x_nm, u.y_nm, t.x_nm, t.y_nm))
            d = distance_nm(u.x_nm, u.y_nm, nearest.x_nm, nearest.y_nm)
            brg = bearing_deg(u.x_nm, u.y_nm, nearest.x_nm, nearest.y_nm)
            if u.category == "CORVETTE":
                # Fast corvettes close to NSM/missile range and weave
                u.target_heading_deg = (brg + (25.0 if d > 35.0 else 95.0)) % 360.0
                u.target_speed_kts = u.cruise_speed_kts + 4.0
            elif u.category in ("DESTROYER", "CRUISER", "FRIGATE"):
                # Stand off around 55-85 nm if possible
                if d > 85.0:
                    u.target_heading_deg = brg
                    u.target_speed_kts = u.cruise_speed_kts
                elif d < 35.0:
                    u.target_heading_deg = (brg + 135.0) % 360.0
                    u.target_speed_kts = u.cruise_speed_kts
                else:
                    u.target_heading_deg = (brg + 80.0) % 360.0
                    u.target_speed_kts = max(12.0, u.cruise_speed_kts * 0.85)
        elif u.category in ("DESTROYER", "CRUISER", "FRIGATE", "CORVETTE"):
            # Maintain general patrol axis toward center if no contacts yet
            if distance_nm(u.x_nm, u.y_nm, 0.0, 0.0) > 140.0:
                u.target_heading_deg = bearing_deg(u.x_nm, u.y_nm, 0.0, 0.0)
            # AI may turn on radar intermittently if silent & blind
            if u.emcon == "SILENT" and (int(sim_time_s) % 120 < 25):
                u.emcon = "REDUCED"
