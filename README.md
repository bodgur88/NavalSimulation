# AEGIS-SIM — Modern Naval Warfare Tactical Simulation (2D CIC)

A zero-dependency, data-driven, single-player modern naval warfare simulation with a **headless Python simulation engine** and an **AEGIS/NTDS-style 2D tactical command map** in the browser.

Designed from day one so the simulation core is cleanly decoupled from the UI — ready to scale to a **3D multiplayer** client (Godot / Unity / Unreal / C# server) later.

---

## Quick Start

Requires **Python 3.10+** (zero extra `pip` packages needed).

```powershell
cd "C:\Users\HP\Documents\Naval Simulation"
python run.py
```

Your browser will open automatically to `http://127.0.0.1:8765/`.

Optional flags:
- `python run.py --scenario csg_defense` — start in Carrier Strike Group Defense
- `python run.py --scenario sub_hunt` — start in Silent Abyss (ASW Hunt)
- `python run.py --port 9000 --no-browser` — custom port, headless start

---

## Scenarios Included

| Scenario ID | Name | Focus |
|---|---|---|
| `strait_intercept` | **Operation Strait Intercept** | Blue SAG (CG, DDG, FFG, FFL, SSN) vs Red surface raiding group + SSK ambush |
| `csg_defense` | **Carrier Strike Group Defense** | Full CVN strike group + E-2D AEW&C + screen vs Red DDG group & wolfpack |
| `sub_hunt` | **Silent Abyss (ASW Hunt)** | Frigates, corvette & MH-60R helo hunting an SSN & AIP SSK below the thermocline |

---

## What Is Modeled

- **Platforms (`data/platforms.json`)**: Stealth Littoral Corvette (`FFL`), ASW Multi-Role Frigate (`FFG`), Guided Missile Destroyer (`DDG`), Guided Missile Cruiser (`CG`), Nuclear Aircraft Carrier (`CVN`), Nuclear Attack Submarine (`SSN`), AIP Diesel-Electric Submarine (`SSK`), E-2D AEW&C, F-35C Strike Fighter, MH-60R ASW Helicopter.
- **Sensors & Electronic Warfare (`sim/sensors.py`)**: Active phased-array radar with 4/3 Earth radar horizon & RCS scaling, long-range passive ESM/ELINT (detects enemy radar emitters!), EO/IR, hull & towed-array passive/active sonar with **thermocline attenuation**, ambient sea-state noise, own-ship flow noise, cavitation penalty, rear acoustic baffles, sonobuoys, and MAD.
- **Combat Management System (`sim/cms.py`)**: Multi-sensor track fusion with uncertainty ellipses, dead-reckoning coasting, **Link 16** track sharing, **CEC** (Cooperative Engagement Capability), **TEWA** (Threat Evaluation & Weapon Assignment), illumination channel limits, **EMCON** (`SILENT` / `REDUCED` / `ACTIVE`), **WRA** (`HOLD` / `TIGHT` / `FREE`), and **CMS Mode** (`MANUAL` / `SEMI` / `AUTO`).
- **Weapons & Countermeasures (`sim/weapons.py`)**: SM-6, SM-2, ESSM, RAM, Phalanx CIWS, LRASM, NSM, supersonic ramjet AShMs, AIM-120D, Mk 48 heavyweight & Mk 54 lightweight torpedoes, VL-ASROC, 127mm gun, chaff/Nulka decoys, DRFM jamming, and acoustic torpedo countermeasures (NIXIE).
- **Subsystem Damage Control (`sim/damage.py`)**: `PROPULSION`, `RADAR`, `SONAR`, `CMS`, `POWER`, `VLS`, `STEERING`, plus fire & flooding progression and emergency crew repair.
- **Fog-of-War AI (`sim/ai.py`)**: The AI consumes **only** its own fused Common Operational Picture—never ground truth.

---

## Controls

- **Left-Click** unit or track: select and inspect
- **Right-Click** on map: move selected friendly unit (`Shift + Right-Click` appends waypoints)
- **Drag** map: pan · **Scroll wheel**: zoom · **`Space`**: pause/resume
- **Manual Fire**: select a friendly unit → click `FIRE` next to a weapon → click target track (`Esc` cancels)
- **Truth View** checkbox: toggle between realistic Fog-of-War COP and God View for learning/analysis

---

## Architecture & Path to 3D Multiplayer

```text
data/              JSON catalogs (sensors, weapons, platforms, scenarios)
sim/               Headless, deterministic simulation engine (no HTTP/UI imports)
server/app.py      REST commands + SSE live state stream (swappable for WebSockets / gRPC)
web/               2D HTML5 Canvas Naval CIC tactical display
tests/test_sim.py  Automated unit & determinism test suite
```

To scale to **3D multiplayer**:
1. Keep the headless server authoritative and expose the same command/snapshot protocol over WebSockets/UDP (or port `sim/` + `data/` directly into a **C#/.NET** dedicated server — the JSON catalogs transfer 1:1).
2. Add per-player side/station authorization (`BLUE`, `RED`, `TAO`, `ASW`, `Air Boss`) around `execute_command()` and `get_snapshot(side=...)`.
3. Swap or pair the 2D web client with a **Godot / Unity / Unreal** 3D frontend consuming the exact same state snapshots.

---

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
