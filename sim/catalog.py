"""Data-driven catalog loader for sensors, weapons, and platforms."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict


@dataclass
class Catalog:
    sensors: Dict[str, dict]
    weapons: Dict[str, dict]
    platforms: Dict[str, dict]

    def summary(self) -> dict:
        return {
            "sensors": self.sensors,
            "weapons": self.weapons,
            "platforms": self.platforms,
        }


def load_catalog(data_dir: Path) -> Catalog:
    sensors_path = data_dir / "sensors.json"
    weapons_path = data_dir / "weapons.json"
    platforms_path = data_dir / "platforms.json"

    with sensors_path.open("r", encoding="utf-8") as f:
        sensors = json.load(f)["sensors"]
    with weapons_path.open("r", encoding="utf-8") as f:
        weapons = json.load(f)["weapons"]
    with platforms_path.open("r", encoding="utf-8") as f:
        platforms = json.load(f)["platforms"]

    return Catalog(sensors=sensors, weapons=weapons, platforms=platforms)
