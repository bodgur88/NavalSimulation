"""Subsystem damage, fire/flooding progression, and crew damage control."""

from __future__ import annotations

import random
from typing import Callable

from .models import ActiveWeapon, SUBSYSTEM_NAMES, Unit


def apply_damage(
    target: Unit,
    damage: float,
    weapon: ActiveWeapon,
    rng: random.Random,
    emit_event: Callable,
    emit_pulse: Callable,
) -> None:
    if not target.alive:
        return
    target.hp = max(0.0, target.hp - damage)

    # Pick 1-2 subsystems affected by the hit
    hit_subs = rng.sample(list(SUBSYSTEM_NAMES), k=2 if damage >= 45.0 else 1)
    damaged_notes = []
    for sub in hit_subs:
        # Torpedoes preferentially damage propulsion/steering & trigger flooding
        if weapon.flight_profile == "TORPEDO" and sub not in ("PROPULSION", "STEERING", "POWER"):
            sub = rng.choice(["PROPULSION", "STEERING", "POWER", "SONAR"])
        loss = min(0.85, (damage / max(50.0, target.max_hp)) * rng.uniform(0.8, 1.7))
        target.subsystems[sub] = max(0.0, target.subsystems.get(sub, 1.0) - loss)
        damaged_notes.append(f"{sub} {int(target.subsystems[sub] * 100)}%")

    if weapon.flight_profile == "TORPEDO":
        target.flooding = min(1.0, target.flooding + rng.uniform(0.18, 0.42))
    else:
        target.fire = min(1.0, target.fire + rng.uniform(0.12, 0.34))

    if target.hp <= 0.0:
        target.alive = False
        emit_event(
            "ALL",
            "DAMAGE",
            f"KILL: {target.side} {target.name} ({target.symbol}) sunk/destroyed by {weapon.name}!",
            target.x_nm,
            target.y_nm,
        )
        emit_pulse("EXPLOSION", target.x_nm, target.y_nm, target.side, 9.0, 6.5)
    else:
        note = ", ".join(damaged_notes)
        emit_event(
            target.side,
            "DAMAGE",
            f"HIT: {target.name} struck by {weapon.name} (-{damage:.0f} HP, {target.health_pct():.0f}% rem). Subsystems: {note}.",
            target.x_nm,
            target.y_nm,
        )
        emit_event(
            weapon.side,
            "COMBAT",
            f"BDA: Confirmed hit on {target.category} target ({weapon.name}).",
            target.x_nm,
            target.y_nm,
        )


def step_damage_control(units: list[Unit], dt_s: float, emit_event: Callable) -> None:
    """Fires/flooding slowly hurt the ship; DC teams fight casualties and patch systems."""
    for u in units:
        if not u.alive:
            continue
        # Ongoing hazard damage
        if u.fire > 0.0 or u.flooding > 0.0:
            hp_drain = (u.fire * 0.25 + u.flooding * 0.38) * dt_s
            u.hp = max(0.0, u.hp - hp_drain)
            # DC teams suppress fire & flooding
            u.fire = max(0.0, u.fire - 0.008 * dt_s)
            u.flooding = max(0.0, u.flooding - 0.006 * dt_s)
            if u.hp <= 0.0:
                u.alive = False
                emit_event(
                    "ALL",
                    "DAMAGE",
                    f"{u.side} {u.name} lost to uncontrollable fire/flooding!",
                    u.x_nm,
                    u.y_nm,
                )
                continue

        # Partial emergency repair of subsystems up to 80%
        if u.fire < 0.15 and u.flooding < 0.15:
            for sub, val in u.subsystems.items():
                if val < 0.8:
                    u.subsystems[sub] = min(0.8, val + 0.0022 * dt_s)
