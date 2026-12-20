"""Core domain dataclasses for the naval warfare simulation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


SUBSYSTEM_NAMES = (
    "PROPULSION",
    "RADAR",
    "SONAR",
    "CMS",
    "POWER",
    "VLS",
    "STEERING",
)

EMCON_ORDER = {
    "SILENT": 0,
    "REDUCED": 1,
    "ACTIVE": 2,
}


@dataclass
class EnvironmentState:
    sea_state: int = 3
    wind_kts: float = 12.0
    visibility_nm: float = 12.0
    ducting_bonus: float = 1.0
    thermocline_depth_ft: float = -300.0
    thermocline_attenuation_db: float = 18.0
    water_depth_ft: float = -2000.0
    ambient_noise_db: float = 65.0

    def to_dict(self) -> dict:
        return {
            "sea_state": self.sea_state,
            "wind_kts": self.wind_kts,
            "visibility_nm": self.visibility_nm,
            "ducting_bonus": self.ducting_bonus,
            "thermocline_depth_ft": self.thermocline_depth_ft,
            "thermocline_attenuation_db": self.thermocline_attenuation_db,
            "water_depth_ft": self.water_depth_ft,
            "ambient_noise_db": self.ambient_noise_db,
        }


@dataclass
class Unit:
    id: str
    name: str
    side: str  # "BLUE" or "RED"
    platform_id: str
    class_name: str
    category: str
    symbol: str
    domain: str  # "SURFACE", "SUBSURFACE", "AIR"
    software: str

    x_nm: float
    y_nm: float
    alt_ft: float
    heading_deg: float
    speed_kts: float
    target_heading_deg: float
    target_speed_kts: float
    target_alt_ft: float
    max_speed_kts: float
    cruise_speed_kts: float
    turn_rate_deg_s: float

    hp: float
    max_hp: float
    rcs_m2: float
    ir_sig: float
    acoustic_db: float
    cavitation_kts: float

    has_link16: bool
    has_cec: bool
    illuminators: int
    ecm_strength: float
    decoys: int
    torp_countermeasures: int

    sensors: List[str] = field(default_factory=list)
    weapons: Dict[str, int] = field(default_factory=dict)
    air_wing: Dict[str, int] = field(default_factory=dict)
    subsystems: Dict[str, float] = field(default_factory=dict)

    emcon: str = "ACTIVE"  # SILENT, REDUCED, ACTIVE
    wra: str = "FREE"  # HOLD, TIGHT, FREE
    cms_mode: str = "AUTO"  # MANUAL, SEMI, AUTO

    waypoints: List[Tuple[float, float]] = field(default_factory=list)
    weapon_cooldowns: Dict[str, float] = field(default_factory=dict)
    active_illuminations: int = 0
    launch_cooldown_s: float = 0.0
    flooding: float = 0.0  # 0..1
    fire: float = 0.0  # 0..1
    alive: bool = True
    destroyed_at_s: Optional[float] = None
    is_emitting_radar: bool = False
    is_emitting_sonar: bool = False
    parent_id: Optional[str] = None
    fuel_pct: float = 100.0
    assigned_target_id: Optional[str] = None

    def health_pct(self) -> float:
        return max(0.0, min(100.0, (self.hp / self.max_hp) * 100.0)) if self.max_hp > 0 else 0.0

    def is_cavitating(self) -> bool:
        return self.domain in ("SURFACE", "SUBSURFACE") and self.speed_kts > self.cavitation_kts

    def radar_efficiency(self) -> float:
        return min(self.subsystems.get("RADAR", 1.0), 0.35 + 0.65 * self.subsystems.get("POWER", 1.0))

    def sonar_efficiency(self) -> float:
        return min(self.subsystems.get("SONAR", 1.0), 0.4 + 0.6 * self.subsystems.get("POWER", 1.0))

    def cms_efficiency(self) -> float:
        return min(self.subsystems.get("CMS", 1.0), 0.4 + 0.6 * self.subsystems.get("POWER", 1.0))

    def vls_efficiency(self) -> float:
        return self.subsystems.get("VLS", 1.0)


@dataclass
class Track:
    id: str
    side: str
    target_id: str  # ground-truth link for correlation & scoring (never exposed as truth in COP UI)
    target_kind: str  # "UNIT" or "MISSILE"
    x_nm: float
    y_nm: float
    alt_ft: float
    vx_kts: float
    vy_kts: float
    domain: str
    classification: str  # "UNKNOWN", "SUSPECT", "HOSTILE", "FRIENDLY"
    category_guess: str
    error_nm: float
    confidence: float  # 0..1
    last_seen_s: float
    first_seen_s: float
    detected_by: List[str] = field(default_factory=list)
    sensor_types: List[str] = field(default_factory=list)
    via_datalink: bool = False
    via_cec: bool = False
    name_guess: str = "UNKNOWN TRACK"
    bearing_only: bool = False
    age_s: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "side": self.side,
            "target_kind": self.target_kind,
            "x_nm": round(self.x_nm, 2),
            "y_nm": round(self.y_nm, 2),
            "alt_ft": round(self.alt_ft, 0),
            "vx_kts": round(self.vx_kts, 1),
            "vy_kts": round(self.vy_kts, 1),
            "domain": self.domain,
            "classification": self.classification,
            "category_guess": self.category_guess,
            "error_nm": round(self.error_nm, 2),
            "confidence": round(self.confidence, 2),
            "last_seen_s": round(self.last_seen_s, 1),
            "detected_by": list(self.detected_by),
            "sensor_types": list(self.sensor_types),
            "via_datalink": self.via_datalink,
            "via_cec": self.via_cec,
            "name_guess": self.name_guess,
            "bearing_only": self.bearing_only,
            "age_s": round(self.age_s, 1),
        }


@dataclass
class ActiveWeapon:
    id: str
    weapon_id: str
    name: str
    category: str
    side: str
    launcher_id: str
    target_id: str
    target_kind: str  # "UNIT" or "MISSILE"
    x_nm: float
    y_nm: float
    alt_ft: float
    heading_deg: float
    speed_kts: float
    rcs_m2: float
    flight_profile: str
    guidance: str
    base_pk: float
    damage: float
    requires_illuminator: bool
    traveled_nm: float = 0.0
    max_range_nm: float = 50.0
    age_s: float = 0.0
    alive: bool = True
    trail: List[Tuple[float, float]] = field(default_factory=list)
    intercept_bonus_vs_missile: float = 0.0
    is_countermeasure_target: bool = False
    via_cec: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "weapon_id": self.weapon_id,
            "name": self.name,
            "category": self.category,
            "side": self.side,
            "launcher_id": self.launcher_id,
            "target_id": self.target_id,
            "target_kind": self.target_kind,
            "x_nm": round(self.x_nm, 2),
            "y_nm": round(self.y_nm, 2),
            "alt_ft": round(self.alt_ft, 0),
            "heading_deg": round(self.heading_deg, 1),
            "speed_kts": round(self.speed_kts, 1),
            "flight_profile": self.flight_profile,
            "via_cec": self.via_cec,
            "trail": [[round(p[0], 2), round(p[1], 2)] for p in self.trail[-12:]],
        }


@dataclass
class Sonobuoy:
    id: str
    side: str
    x_nm: float
    y_nm: float
    alt_ft: float
    radius_nm: float
    remaining_s: float
    active: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "side": self.side,
            "x_nm": round(self.x_nm, 2),
            "y_nm": round(self.y_nm, 2),
            "radius_nm": round(self.radius_nm, 1),
            "remaining_s": round(self.remaining_s, 1),
            "active": self.active,
        }


@dataclass
class EffectPulse:
    id: str
    kind: str  # "EXPLOSION", "INTERCEPT", "DECOY", "LAUNCH", "SONAR_PING", "HIT"
    x_nm: float
    y_nm: float
    side: str
    radius_nm: float
    created_at_s: float
    duration_s: float = 4.0

    def to_dict(self, sim_time_s: float) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "x_nm": round(self.x_nm, 2),
            "y_nm": round(self.y_nm, 2),
            "side": self.side,
            "radius_nm": self.radius_nm,
            "progress": max(0.0, min(1.0, (sim_time_s - self.created_at_s) / max(0.1, self.duration_s))),
        }


@dataclass
class SimEvent:
    id: int
    sim_time_s: float
    side: str  # "BLUE", "RED", "ALL"
    severity: str  # "INFO", "CONTACT", "ALERT", "COMBAT", "DAMAGE", "SYSTEM"
    message: str
    x_nm: Optional[float] = None
    y_nm: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "sim_time_s": round(self.sim_time_s, 1),
            "side": self.side,
            "severity": self.severity,
            "message": self.message,
            "x_nm": round(self.x_nm, 2) if self.x_nm is not None else None,
            "y_nm": round(self.y_nm, 2) if self.y_nm is not None else None,
        }
