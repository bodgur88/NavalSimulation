"""Headless, deterministic, fixed-timestep Naval Warfare Simulation Engine."""

from __future__ import annotations

import random
import threading
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

from .ai import run_cms_and_ai
from .catalog import Catalog
from .cms import fuse_tracks
from .damage import apply_damage, step_damage_control
from .environment import sea_state_speed_factor
from .geo import angle_diff_deg, bearing_deg, distance_nm, normalize_heading, step_position
from .models import (
    ActiveWeapon,
    EffectPulse,
    EnvironmentState,
    SUBSYSTEM_NAMES,
    SimEvent,
    Sonobuoy,
    Track,
    Unit,
)
from .sensors import run_sensor_sweep, update_emitter_flags
from .weapons import launch_weapon, step_weapons


class SimulationEngine:
    """
    Core simulation engine completely decoupled from HTTP/UI.
    All external interactions (local web UI today, 3D multiplayer clients later)
    go through `enqueue_command()` and `get_snapshot()`.
    """

    def __init__(
        self,
        catalog: Catalog,
        scenario_id: str,
        scenario_name: str,
        scenario_description: str,
        area_radius_nm: float,
        environment: EnvironmentState,
        units: List[Unit],
        seed: int = 42,
        player_side: str = "BLUE",
    ) -> None:
        self.catalog = catalog
        self.scenario_id = scenario_id
        self.scenario_name = scenario_name
        self.scenario_description = scenario_description
        self.area_radius_nm = area_radius_nm
        self.environment = environment
        self.units: List[Unit] = units
        self.player_side = player_side
        self.rng = random.Random(seed)
        self.lock = threading.RLock()

        self.sim_time_s: float = 0.0
        self.time_scale: float = 1.0
        self.paused: bool = False
        self.fixed_dt_s: float = 0.5
        self._accumulator_s: float = 0.0

        self.tracks: Dict[str, Dict[str, Track]] = {"BLUE": {}, "RED": {}}
        self.active_weapons: List[ActiveWeapon] = []
        self.sonobuoys: List[Sonobuoy] = []
        self.pulses: List[EffectPulse] = []
        self.events: Deque[SimEvent] = deque(maxlen=180)

        self._event_seq: int = 0
        self._track_seq: List[int] = [0]
        self._weapon_seq: List[int] = [0]
        self._buoy_seq: int = 0
        self._pulse_seq: int = 0
        self._aircraft_seq: int = 0
        self._sensor_timer_s: float = 0.0
        self._ai_timer_s: float = 0.0
        self._status: str = "ACTIVE"  # ACTIVE, BLUE_VICTORY, RED_VICTORY, DRAW

        update_emitter_flags(self.units, self.catalog)
        # Perform initial sensor sweep so the COP has immediate contacts if in range
        self._do_sensor_sweep(dt_s=1.0)
        self.emit_event("ALL", "SYSTEM", f"Scenario loaded: {scenario_name}. Tactical picture initialized.")

    # ------------------------------------------------------------------
    # Events & Visual Pulses
    # ------------------------------------------------------------------
    def emit_event(
        self, side: str, severity: str, message: str, x_nm: Optional[float] = None, y_nm: Optional[float] = None
    ) -> None:
        self._event_seq += 1
        self.events.appendleft(
            SimEvent(
                id=self._event_seq,
                sim_time_s=self.sim_time_s,
                side=side,
                severity=severity,
                message=message,
                x_nm=x_nm,
                y_nm=y_nm,
            )
        )

    def emit_pulse(
        self, kind: str, x_nm: float, y_nm: float, side: str, radius_nm: float, duration_s: float = 4.0
    ) -> None:
        self._pulse_seq += 1
        self.pulses.append(
            EffectPulse(
                id=f"P-{self._pulse_seq}",
                kind=kind,
                x_nm=x_nm,
                y_nm=y_nm,
                side=side,
                radius_nm=radius_nm,
                created_at_s=self.sim_time_s,
                duration_s=duration_s,
            )
        )

    def _units_by_id(self) -> Dict[str, Unit]:
        return {u.id: u for u in self.units}

    # ------------------------------------------------------------------
    # Main Simulation Step
    # ------------------------------------------------------------------
    def advance_realtime(self, real_dt_s: float) -> None:
        """Advance simulation according to time_scale using fixed internal steps."""
        with self.lock:
            if self.paused or self._status != "ACTIVE":
                return
            scaled_dt = min(real_dt_s * self.time_scale, 30.0)
            self._accumulator_s += scaled_dt
            max_steps = 60
            steps = 0
            while self._accumulator_s >= self.fixed_dt_s and steps < max_steps:
                self.step(self.fixed_dt_s)
                self._accumulator_s -= self.fixed_dt_s
                steps += 1

    def step(self, dt_s: float) -> None:
        """Run one deterministic fixed-timestep simulation tick."""
        with self.lock:
            self.sim_time_s += dt_s

            # 1. Kinematics & cooldowns
            self._step_units(dt_s)

            # 2. Sonobuoy battery life
            for b in self.sonobuoys:
                b.remaining_s -= dt_s
            self.sonobuoys = [b for b in self.sonobuoys if b.remaining_s > 0.0]

            # 3. Sensor sweep & track fusion (every 2.0 sim seconds for crisp pacing)
            self._sensor_timer_s += dt_s
            if self._sensor_timer_s >= 2.0:
                sweep_dt = self._sensor_timer_s
                self._sensor_timer_s = 0.0
                self._do_sensor_sweep(sweep_dt)

            # 4. Weapons kinematics & endgame
            units_map = self._units_by_id()
            step_weapons(
                self.active_weapons,
                units_map,
                self.tracks,
                dt_s,
                self.rng,
                lambda tgt, dmg, wp: apply_damage(tgt, dmg, wp, self.rng, self.emit_event, self.emit_pulse),
                self.emit_event,
                self.emit_pulse,
            )
            dead_wp_ids = {w.id for w in self.active_weapons if not w.alive}
            self.active_weapons = [w for w in self.active_weapons if w.alive]
            if dead_wp_ids:
                for side in ("BLUE", "RED"):
                    for wid in dead_wp_ids:
                        self.tracks[side].pop(wid, None)

            # 5. Damage control & fires/flooding
            step_damage_control(self.units, dt_s, self.emit_event)

            # 6. CMS / TEWA & Side AI (every 2.5 sim seconds)
            self._ai_timer_s += dt_s
            if self._ai_timer_s >= 2.5:
                self._ai_timer_s = 0.0
                for side in ("BLUE", "RED"):
                    run_cms_and_ai(
                        side=side,
                        units=self.units,
                        tracks=self.tracks[side],
                        active_weapons=self.active_weapons,
                        catalog=self.catalog,
                        is_player_side=(side == self.player_side),
                        sim_time_s=self.sim_time_s,
                        fire_callback=self._fire_from_track,
                        launch_aircraft_callback=self.launch_aircraft,
                        drop_sonobuoy_callback=self.drop_sonobuoy,
                    )

            # 7. Clean up old visual pulses
            self.pulses = [p for p in self.pulses if (self.sim_time_s - p.created_at_s) <= p.duration_s]

            # 8. Victory check
            self._check_outcome()

    def _step_units(self, dt_s: float) -> None:
        speed_env = sea_state_speed_factor(self.environment, "SURFACE")
        for u in self.units:
            if not u.alive:
                continue

            # Cooldowns
            for wid in list(u.weapon_cooldowns.keys()):
                u.weapon_cooldowns[wid] = max(0.0, u.weapon_cooldowns[wid] - dt_s)
                if u.weapon_cooldowns[wid] <= 0.0:
                    del u.weapon_cooldowns[wid]
            if u.launch_cooldown_s > 0.0:
                u.launch_cooldown_s = max(0.0, u.launch_cooldown_s - dt_s)

            # Waypoint steering
            if u.waypoints:
                wx, wy = u.waypoints[0]
                if distance_nm(u.x_nm, u.y_nm, wx, wy) <= max(1.0, (u.speed_kts * 3.0) / 3600.0):
                    u.waypoints.pop(0)
                else:
                    u.target_heading_deg = bearing_deg(u.x_nm, u.y_nm, wx, wy)

            # Turn toward target heading (affected by STEERING subsystem)
            steer_eff = max(0.25, u.subsystems.get("STEERING", 1.0))
            max_turn = u.turn_rate_deg_s * steer_eff * dt_s
            diff = angle_diff_deg(u.heading_deg, u.target_heading_deg)
            if abs(diff) <= max_turn:
                u.heading_deg = normalize_heading(u.target_heading_deg)
            else:
                u.heading_deg = normalize_heading(u.heading_deg + (max_turn if diff > 0 else -max_turn))

            # Speed adjustment (affected by PROPULSION and POWER)
            prop_eff = max(0.2, min(u.subsystems.get("PROPULSION", 1.0), 0.35 + 0.65 * u.subsystems.get("POWER", 1.0)))
            env_mult = speed_env if u.domain == "SURFACE" else 1.0
            eff_max_spd = u.max_speed_kts * prop_eff * env_mult
            desired_spd = max(0.0, min(u.target_speed_kts, eff_max_spd))
            accel = (4.5 if u.domain == "AIR" else 0.7) * dt_s
            if u.speed_kts < desired_spd:
                u.speed_kts = min(desired_spd, u.speed_kts + accel)
            elif u.speed_kts > desired_spd:
                u.speed_kts = max(desired_spd, u.speed_kts - accel)

            # Depth / altitude change
            if u.domain in ("SUBSURFACE", "AIR"):
                vert_rate = (25.0 if u.domain == "SUBSURFACE" else 180.0) * dt_s
                if u.alt_ft < u.target_alt_ft:
                    u.alt_ft = min(u.target_alt_ft, u.alt_ft + vert_rate)
                elif u.alt_ft > u.target_alt_ft:
                    u.alt_ft = max(u.target_alt_ft, u.alt_ft - vert_rate)
                if u.domain == "SUBSURFACE":
                    u.alt_ft = max(-1200.0, min(-20.0, u.alt_ft))

            # Move
            nx, ny = step_position(u.x_nm, u.y_nm, u.heading_deg, u.speed_kts, dt_s)
            # Soft arena boundary reflection
            bound = self.area_radius_nm * 0.98
            if abs(nx) > bound or abs(ny) > bound:
                nx = max(-bound, min(bound, nx))
                ny = max(-bound, min(bound, ny))
                u.target_heading_deg = bearing_deg(nx, ny, 0.0, 0.0)
            u.x_nm, u.y_nm = nx, ny

            # Aircraft fuel consumption
            if u.domain == "AIR":
                u.fuel_pct = max(0.0, u.fuel_pct - 0.004 * dt_s)

    def _do_sensor_sweep(self, dt_s: float) -> None:
        dets = run_sensor_sweep(self.units, self.active_weapons, self.sonobuoys, self.catalog, self.environment, self.rng)
        umap = self._units_by_id()
        for side in ("BLUE", "RED"):
            self.tracks[side] = fuse_tracks(
                side=side,
                existing=self.tracks[side],
                detections=dets,
                units_by_id=umap,
                sim_time_s=self.sim_time_s,
                next_track_num=self._track_seq,
                dt_s=dt_s,
            )

    def _fire_from_track(self, shooter: Unit, weapon_id: str, track: Track, via_cec: bool = False) -> bool:
        wspec = self.catalog.weapons.get(weapon_id)
        if not wspec:
            return False
        wp = launch_weapon(
            shooter=shooter,
            weapon_id=weapon_id,
            wspec=wspec,
            target_id=track.target_id,
            target_kind=track.target_kind,
            target_x=track.x_nm,
            target_y=track.y_nm,
            via_cec=via_cec,
            weapon_seq=self._weapon_seq,
            emit_event=self.emit_event,
            emit_pulse=self.emit_pulse,
        )
        if wp is not None:
            self.active_weapons.append(wp)
            return True
        return False

    def launch_aircraft(self, carrier: Unit, air_platform_id: str) -> Optional[Unit]:
        if not carrier.alive or carrier.air_wing.get(air_platform_id, 0) <= 0:
            return None
        if carrier.launch_cooldown_s > 0.0:
            return None
        plat = self.catalog.platforms.get(air_platform_id)
        if not plat:
            return None

        carrier.air_wing[air_platform_id] -= 1
        carrier.launch_cooldown_s = 12.0
        self._aircraft_seq += 1
        uid = f"{carrier.side.lower()}_air_{self._aircraft_seq}"
        callsign = {
            "aew_e2": f"Hawkeye-{self._aircraft_seq} (E-2D)",
            "fighter_f35c": f"Valkyrie-{self._aircraft_seq} (F-35C)",
            "asw_helo": f"Seahawk-{self._aircraft_seq} (MH-60R)",
        }.get(air_platform_id, f"{plat['symbol']}-{self._aircraft_seq}")

        alt = float(plat.get("default_alt_ft", 1000.0))
        spd = float(plat["cruise_speed_kts"])
        ac = Unit(
            id=uid,
            name=callsign,
            side=carrier.side,
            platform_id=plat["id"],
            class_name=plat["class_name"],
            category=plat["category"],
            symbol=plat["symbol"],
            domain="AIR",
            software=plat.get("software", "Airborne CMS"),
            x_nm=carrier.x_nm + self.rng.uniform(-1.0, 1.0),
            y_nm=carrier.y_nm + self.rng.uniform(-1.0, 1.0),
            alt_ft=alt,
            heading_deg=carrier.heading_deg,
            speed_kts=spd,
            target_heading_deg=carrier.heading_deg,
            target_speed_kts=spd,
            target_alt_ft=alt,
            max_speed_kts=float(plat["max_speed_kts"]),
            cruise_speed_kts=spd,
            turn_rate_deg_s=float(plat["turn_rate_deg_s"]),
            hp=float(plat["max_hp"]),
            max_hp=float(plat["max_hp"]),
            rcs_m2=float(plat["rcs_m2"]),
            ir_sig=float(plat["ir_sig"]),
            acoustic_db=0.0,
            cavitation_kts=999.0,
            has_link16=bool(plat.get("has_link16", True)),
            has_cec=bool(plat.get("has_cec", False)),
            illuminators=0,
            ecm_strength=float(plat.get("ecm_strength", 0.0)),
            decoys=int(plat.get("decoys", 0)),
            torp_countermeasures=0,
            sensors=list(plat.get("sensors", [])),
            weapons=dict(plat.get("weapons", {})),
            air_wing={},
            subsystems={s: 1.0 for s in SUBSYSTEM_NAMES},
            emcon="ACTIVE" if air_platform_id == "aew_e2" else "REDUCED",
            wra="HOLD" if air_platform_id == "aew_e2" else "FREE",
            cms_mode="AUTO",
            parent_id=carrier.id,
        )
        self.units.append(ac)
        self.emit_event(
            carrier.side,
            "SYSTEM",
            f"FLIGHT DECK: {carrier.name} launched {ac.name}.",
            carrier.x_nm,
            carrier.y_nm,
        )
        self.emit_pulse("LAUNCH", carrier.x_nm, carrier.y_nm, carrier.side, 3.0, 2.5)
        return ac

    def drop_sonobuoy(self, unit: Unit, active: bool = False) -> Sonobuoy:
        self._buoy_seq += 1
        buoy = Sonobuoy(
            id=f"SB-{self._buoy_seq}",
            side=unit.side,
            x_nm=unit.x_nm,
            y_nm=unit.y_nm,
            alt_ft=-350.0,
            radius_nm=11.0 if active else 9.0,
            remaining_s=300.0,
            active=active,
        )
        self.sonobuoys.append(buoy)
        self.emit_event(
            unit.side,
            "SYSTEM",
            f"{unit.name} deployed {'ACTIVE' if active else 'PASSIVE'} sonobuoy {buoy.id}.",
            unit.x_nm,
            unit.y_nm,
        )
        self.emit_pulse("SONAR_PING", unit.x_nm, unit.y_nm, unit.side, buoy.radius_nm, 3.2)
        return buoy

    def _check_outcome(self) -> None:
        if self._status != "ACTIVE":
            return
        blue_ships = [u for u in self.units if u.alive and u.side == "BLUE" and u.domain != "AIR"]
        red_ships = [u for u in self.units if u.alive and u.side == "RED" and u.domain != "AIR"]
        if not red_ships and blue_ships:
            self._status = "BLUE_VICTORY"
            self.emit_event("ALL", "SYSTEM", "SCENARIO COMPLETE: All hostile vessels neutralized. BLUE VICTORY!")
        elif not blue_ships and red_ships:
            self._status = "RED_VICTORY"
            self.emit_event("ALL", "SYSTEM", "SCENARIO COMPLETE: Friendly fleet lost. RED VICTORY.")
        elif not blue_ships and not red_ships:
            self._status = "DRAW"
            self.emit_event("ALL", "SYSTEM", "SCENARIO COMPLETE: Mutual fleet loss. DRAW.")

    # ------------------------------------------------------------------
    # Player Commands (clean command API for 2D UI & future 3D multiplayer)
    # ------------------------------------------------------------------
    def execute_command(self, cmd: dict) -> dict:
        with self.lock:
            ctype = cmd.get("type", "")

            if ctype == "SET_PAUSE":
                self.paused = bool(cmd.get("paused", not self.paused))
                return {"ok": True, "paused": self.paused}

            if ctype == "SET_TIME_SCALE":
                self.time_scale = max(0.5, min(100.0, float(cmd.get("scale", 1.0))))
                return {"ok": True, "time_scale": self.time_scale}

            if ctype == "STEP_ONCE":
                self.step(float(cmd.get("dt_s", 2.0)))
                return {"ok": True, "sim_time_s": self.sim_time_s}

            if ctype == "SET_FLEET_EMCON":
                emcon = cmd.get("emcon", "ACTIVE")
                if emcon not in ("SILENT", "REDUCED", "ACTIVE"):
                    return {"ok": False, "error": "Invalid EMCON"}
                for u in self.units:
                    if u.alive and u.side == self.player_side:
                        u.emcon = emcon
                update_emitter_flags(self.units, self.catalog)
                self.emit_event(self.player_side, "SYSTEM", f"Fleet EMCON order set to {emcon}.")
                return {"ok": True}

            unit = next((u for u in self.units if u.id == cmd.get("unit_id")), None)
            if not unit or not unit.alive:
                return {"ok": False, "error": "Unit not found or destroyed"}

            if ctype == "SET_COURSE":
                unit.waypoints.clear()
                unit.target_heading_deg = normalize_heading(float(cmd["heading_deg"]))
                return {"ok": True}

            if ctype == "SET_WAYPOINT":
                wx = float(cmd["x_nm"])
                wy = float(cmd["y_nm"])
                if not cmd.get("append", False):
                    unit.waypoints.clear()
                unit.waypoints.append((wx, wy))
                unit.target_heading_deg = bearing_deg(unit.x_nm, unit.y_nm, wx, wy)
                return {"ok": True}

            if ctype == "SET_SPEED":
                unit.target_speed_kts = max(0.0, min(unit.max_speed_kts, float(cmd["speed_kts"])))
                return {"ok": True}

            if ctype == "SET_DEPTH":
                if unit.domain in ("SUBSURFACE", "AIR"):
                    unit.target_alt_ft = float(cmd["alt_ft"])
                return {"ok": True}

            if ctype == "SET_EMCON":
                emcon = cmd.get("emcon", "ACTIVE")
                if emcon in ("SILENT", "REDUCED", "ACTIVE"):
                    unit.emcon = emcon
                    update_emitter_flags(self.units, self.catalog)
                    self.emit_event(unit.side, "SYSTEM", f"{unit.name} EMCON → {emcon}.")
                    return {"ok": True}
                return {"ok": False, "error": "Invalid EMCON"}

            if ctype == "SET_WRA":
                wra = cmd.get("wra", "FREE")
                if wra in ("HOLD", "TIGHT", "FREE"):
                    unit.wra = wra
                    self.emit_event(unit.side, "SYSTEM", f"{unit.name} WRA → {wra}.")
                    return {"ok": True}
                return {"ok": False, "error": "Invalid WRA"}

            if ctype == "SET_CMS_MODE":
                mode = cmd.get("cms_mode", "AUTO")
                if mode in ("MANUAL", "SEMI", "AUTO"):
                    unit.cms_mode = mode
                    self.emit_event(unit.side, "SYSTEM", f"{unit.name} CMS mode → {mode}.")
                    return {"ok": True}
                return {"ok": False, "error": "Invalid CMS mode"}

            if ctype == "FIRE_WEAPON":
                weapon_id = cmd.get("weapon_id")
                track_id = cmd.get("track_id")
                trk = next((t for t in self.tracks[unit.side].values() if t.id == track_id), None)
                if not trk:
                    return {"ok": False, "error": "Track not found in COP"}
                wspec = self.catalog.weapons.get(weapon_id)
                if not wspec:
                    return {"ok": False, "error": "Unknown weapon"}
                if trk.domain not in wspec.get("target_domains", []):
                    return {"ok": False, "error": f"{wspec['name']} cannot engage {trk.domain} targets"}
                dist = distance_nm(unit.x_nm, unit.y_nm, trk.x_nm, trk.y_nm)
                if dist > wspec["max_range_nm"]:
                    return {"ok": False, "error": f"Target out of range ({dist:.1f} nm > {wspec['max_range_nm']:.0f} nm)"}
                via_cec = unit.has_cec and trk.via_cec and (unit.id not in trk.detected_by)
                ok = self._fire_from_track(unit, weapon_id, trk, via_cec=via_cec)
                return {"ok": ok, "error": None if ok else "Weapon unavailable / reloading / no illuminator"}

            if ctype == "LAUNCH_AIRCRAFT":
                ac = self.launch_aircraft(unit, cmd.get("air_platform_id", ""))
                return {"ok": ac is not None, "unit_id": ac.id if ac else None}

            if ctype == "DROP_SONOBUOY":
                buoy = self.drop_sonobuoy(unit, active=bool(cmd.get("active", False)))
                return {"ok": True, "buoy_id": buoy.id}

            if ctype == "SONAR_PING":
                self.emit_pulse("SONAR_PING", unit.x_nm, unit.y_nm, unit.side, 14.0, 3.5)
                self.emit_event(unit.side, "SYSTEM", f"{unit.name} transmitted active sonar ping.")
                prev = unit.emcon
                unit.emcon = "ACTIVE"
                self._do_sensor_sweep(1.0)
                unit.emcon = prev
                update_emitter_flags(self.units, self.catalog)
                return {"ok": True}

            return {"ok": False, "error": f"Unknown command: {ctype}"}

    # ------------------------------------------------------------------
    # State Snapshot Serialization (Fog-of-War COP vs Truth View)
    # ------------------------------------------------------------------
    def _serialize_unit(self, u: Unit) -> dict:
        # Compute representative sensor rings for tactical display
        radar_range = 0.0
        sonar_passive_range = 0.0
        sonar_active_range = 0.0
        for sid in u.sensors:
            s = self.catalog.sensors.get(sid)
            if not s:
                continue
            if s["type"] == "RADAR_ACTIVE":
                radar_range = max(radar_range, s.get("max_range_nm", 0.0) * u.radar_efficiency())
            elif s["type"] in ("SONAR_PASSIVE", "SONAR_ACTIVE_PASSIVE"):
                sonar_passive_range = max(sonar_passive_range, s.get("passive_max_range_nm", 0.0) * u.sonar_efficiency())
                sonar_active_range = max(sonar_active_range, s.get("active_max_range_nm", 0.0) * u.sonar_efficiency())

        max_weapon_range = 0.0
        for wid, cnt in u.weapons.items():
            if cnt > 0:
                ws = self.catalog.weapons.get(wid)
                if ws:
                    max_weapon_range = max(max_weapon_range, ws.get("max_range_nm", 0.0))

        return {
            "id": u.id,
            "name": u.name,
            "side": u.side,
            "platform_id": u.platform_id,
            "class_name": u.class_name,
            "category": u.category,
            "symbol": u.symbol,
            "domain": u.domain,
            "software": u.software,
            "x_nm": round(u.x_nm, 2),
            "y_nm": round(u.y_nm, 2),
            "alt_ft": round(u.alt_ft, 0),
            "heading_deg": round(u.heading_deg, 1),
            "speed_kts": round(u.speed_kts, 1),
            "target_heading_deg": round(u.target_heading_deg, 1),
            "target_speed_kts": round(u.target_speed_kts, 1),
            "target_alt_ft": round(u.target_alt_ft, 0),
            "max_speed_kts": u.max_speed_kts,
            "hp": round(u.hp, 1),
            "max_hp": u.max_hp,
            "health_pct": round(u.health_pct(), 1),
            "alive": u.alive,
            "emcon": u.emcon,
            "wra": u.wra,
            "cms_mode": u.cms_mode,
            "has_link16": u.has_link16,
            "has_cec": u.has_cec,
            "is_emitting_radar": u.is_emitting_radar,
            "is_emitting_sonar": u.is_emitting_sonar,
            "is_cavitating": u.is_cavitating(),
            "illuminators": u.illuminators,
            "active_illuminations": u.active_illuminations,
            "decoys": u.decoys,
            "torp_countermeasures": u.torp_countermeasures,
            "fire": round(u.fire, 2),
            "flooding": round(u.flooding, 2),
            "fuel_pct": round(u.fuel_pct, 1),
            "launch_cooldown_s": round(u.launch_cooldown_s, 1),
            "sensors": list(u.sensors),
            "weapons": dict(u.weapons),
            "weapon_cooldowns": {k: round(v, 1) for k, v in u.weapon_cooldowns.items()},
            "air_wing": dict(u.air_wing),
            "subsystems": {k: round(v, 2) for k, v in u.subsystems.items()},
            "waypoints": [[round(x, 2), round(y, 2)] for x, y in u.waypoints],
            "radar_range_nm": round(radar_range, 1),
            "sonar_passive_range_nm": round(sonar_passive_range, 1),
            "sonar_active_range_nm": round(sonar_active_range, 1),
            "max_weapon_range_nm": round(max_weapon_range, 1),
        }

    def get_snapshot(self, truth: bool = False) -> dict:
        with self.lock:
            friendly_units = [self._serialize_unit(u) for u in self.units if u.side == self.player_side]
            enemy_units = [self._serialize_unit(u) for u in self.units if u.side != self.player_side] if truth else []

            tracks_list = [t.to_dict() for t in self.tracks[self.player_side].values()]

            visible_weapons = []
            for w in self.active_weapons:
                if truth or w.side == self.player_side or w.id in self.tracks[self.player_side]:
                    visible_weapons.append(w.to_dict())

            # Link 16 / CEC network graph between alive friendly units
            datalinks = []
            link_units = [u for u in self.units if u.alive and u.side == self.player_side and u.has_link16]
            for i in range(len(link_units)):
                for j in range(i + 1, len(link_units)):
                    a, b = link_units[i], link_units[j]
                    if distance_nm(a.x_nm, a.y_nm, b.x_nm, b.y_nm) <= 260.0:
                        datalinks.append({
                            "a": a.id,
                            "b": b.id,
                            "cec": bool(a.has_cec and b.has_cec),
                        })

            events = [
                e.to_dict()
                for e in self.events
                if truth or e.side in (self.player_side, "ALL")
            ][:60]

            blue_alive = sum(1 for u in self.units if u.alive and u.side == "BLUE" and u.domain != "AIR")
            red_alive = sum(1 for u in self.units if u.alive and u.side == "RED" and u.domain != "AIR")

            return {
                "scenario_id": self.scenario_id,
                "scenario_name": self.scenario_name,
                "scenario_description": self.scenario_description,
                "area_radius_nm": self.area_radius_nm,
                "sim_time_s": round(self.sim_time_s, 1),
                "time_scale": self.time_scale,
                "paused": self.paused,
                "status": self._status,
                "player_side": self.player_side,
                "truth": truth,
                "environment": self.environment.to_dict(),
                "score": {
                    "blue_ships_alive": blue_alive,
                    "red_ships_alive": red_alive,
                    "active_weapons": len(visible_weapons),
                    "cop_tracks": len(tracks_list),
                },
                "units": friendly_units + enemy_units,
                "tracks": tracks_list,
                "weapons": visible_weapons,
                "sonobuoys": [b.to_dict() for b in self.sonobuoys if truth or b.side == self.player_side],
                "pulses": [p.to_dict(self.sim_time_s) for p in self.pulses if truth or p.side == self.player_side],
                "datalinks": datalinks,
                "events": events,
            }
