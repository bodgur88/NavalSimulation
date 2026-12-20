"""Scenario discovery and instantiation helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

from .catalog import Catalog, load_catalog
from .engine import SimulationEngine
from .models import EnvironmentState, SUBSYSTEM_NAMES, Unit


def list_scenarios(data_dir: Path) -> List[dict]:
    scenarios_dir = data_dir / "scenarios"
    items: List[dict] = []
    if not scenarios_dir.exists():
        return items
    for p in sorted(scenarios_dir.glob("*.json")):
        with p.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        items.append({
            "id": raw["id"],
            "name": raw["name"],
            "description": raw.get("description", ""),
            "area_radius_nm": raw.get("area_radius_nm", 180),
            "unit_count": len(raw.get("units", [])),
        })
    return items


def build_unit_from_spec(spec: dict, catalog: Catalog) -> Unit:
    plat = catalog.platforms[spec["platform_id"]]
    alt_ft = float(spec.get("alt_ft", plat.get("default_alt_ft", 0.0)))
    speed = float(spec.get("speed_kts", plat["cruise_speed_kts"]))
    heading = float(spec.get("heading_deg", 0.0))
    return Unit(
        id=spec["id"],
        name=spec["name"],
        side=spec["side"],
        platform_id=plat["id"],
        class_name=plat["class_name"],
        category=plat["category"],
        symbol=plat["symbol"],
        domain=plat["domain"],
        software=plat.get("software", "Tactical CMS"),
        x_nm=float(spec["x_nm"]),
        y_nm=float(spec["y_nm"]),
        alt_ft=alt_ft,
        heading_deg=heading,
        speed_kts=speed,
        target_heading_deg=heading,
        target_speed_kts=speed,
        target_alt_ft=alt_ft,
        max_speed_kts=float(plat["max_speed_kts"]),
        cruise_speed_kts=float(plat["cruise_speed_kts"]),
        turn_rate_deg_s=float(plat["turn_rate_deg_s"]),
        hp=float(plat["max_hp"]),
        max_hp=float(plat["max_hp"]),
        rcs_m2=float(plat["rcs_m2"]),
        ir_sig=float(plat["ir_sig"]),
        acoustic_db=float(plat["acoustic_db"]),
        cavitation_kts=float(plat["cavitation_kts"]),
        has_link16=bool(plat.get("has_link16", True)),
        has_cec=bool(plat.get("has_cec", False)),
        illuminators=int(plat.get("illuminators", 0)),
        ecm_strength=float(plat.get("ecm_strength", 0.0)),
        decoys=int(plat.get("decoys", 0)),
        torp_countermeasures=int(plat.get("torp_countermeasures", 0)),
        sensors=list(plat.get("sensors", [])),
        weapons=dict(plat.get("weapons", {})),
        air_wing=dict(plat.get("air_wing", {})),
        subsystems={s: 1.0 for s in SUBSYSTEM_NAMES},
        emcon=spec.get("emcon", "ACTIVE"),
        wra=spec.get("wra", "FREE"),
        cms_mode=spec.get("cms_mode", "AUTO"),
        parent_id=spec.get("parent_id"),
    )


def load_scenario(data_dir: Path, scenario_id: str, seed: int = 42) -> SimulationEngine:
    catalog = load_catalog(data_dir)
    scenario_path = data_dir / "scenarios" / f"{scenario_id}.json"
    if not scenario_path.exists():
        raise FileNotFoundError(f"Scenario not found: {scenario_id}")
    with scenario_path.open("r", encoding="utf-8") as f:
        raw = json.load(f)

    env_raw = raw.get("environment", {})
    env = EnvironmentState(
        sea_state=int(env_raw.get("sea_state", 3)),
        wind_kts=float(env_raw.get("wind_kts", 12.0)),
        visibility_nm=float(env_raw.get("visibility_nm", 12.0)),
        ducting_bonus=float(env_raw.get("ducting_bonus", 1.0)),
        thermocline_depth_ft=float(env_raw.get("thermocline_depth_ft", -300.0)),
        thermocline_attenuation_db=float(env_raw.get("thermocline_attenuation_db", 18.0)),
        water_depth_ft=float(env_raw.get("water_depth_ft", -2000.0)),
        ambient_noise_db=float(env_raw.get("ambient_noise_db", 65.0)),
    )

    units = [build_unit_from_spec(u, catalog) for u in raw.get("units", [])]
    return SimulationEngine(
        catalog=catalog,
        scenario_id=raw["id"],
        scenario_name=raw["name"],
        scenario_description=raw.get("description", ""),
        area_radius_nm=float(raw.get("area_radius_nm", 180.0)),
        environment=env,
        units=units,
        seed=seed,
    )
