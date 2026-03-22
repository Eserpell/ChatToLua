"""
Script Library — define, save, and list named robot scripts.

A saved script is:
  - A JSON file  (scripts/definitions/<name>.json)  — stores the command tree
  - A Lua file   (scripts/lua/<name>.lua)            — standalone Lua function

Parameters are inferred from ConditionExpression thresholds:
  "close gripper until gripper_force > 10.0"
    → parameter: gripper_force = 10.0  (default)

When the Lua function is generated, the threshold literal is replaced by a
local variable so callers can override it:
    grasp()                      -- uses default force 10.0
    grasp({gripper_force=15.0})  -- override
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from schema.commands import CommandSequence

_DEFAULT_SCRIPTS_DIR = Path(__file__).parent.parent / "scripts"


def _sanitize_lua_name(name: str) -> str:
    """Convert an internal field name to a valid Lua identifier.

    joint_angle[1]  →  joint_angle_1
    Any remaining non-alphanumeric/underscore chars are replaced with '_'.
    """
    name = re.sub(r'\[(\d+)\]', r'_\1', name)
    name = re.sub(r'[^a-zA-Z0-9_]', '_', name)
    return name


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ScriptParameter:
    name: str        # user-facing / Lua local variable name (editable)
    default: float
    field: str = "" # original field name used for param_map lookup (immutable)


@dataclass
class SavedScript:
    name: str
    defined: str           # ISO-format datetime string
    parameters: list[ScriptParameter]
    commands: list[dict]   # model_dump() of each RobotCommand


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------

class ScriptLibrary:
    """
    Persists named scripts to disk and provides lookup for the LLM prompt.

    Usage:
        lib = ScriptLibrary()
        params = lib.infer_parameters(seq)          # preview inferred params
        lib.save("grasp", seq, params)              # write JSON + Lua
        signatures = lib.signatures_for_prompt()    # inject into LLM prompt
    """

    def __init__(self, scripts_dir: Path = _DEFAULT_SCRIPTS_DIR):
        self._defs_dir = scripts_dir / "definitions"
        self._lua_dir  = scripts_dir / "lua"
        self._defs_dir.mkdir(parents=True, exist_ok=True)
        self._lua_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Parameter inference
    # ------------------------------------------------------------------

    def infer_parameters(self, seq: CommandSequence) -> list[ScriptParameter]:
        """
        Walk the command tree and collect all non-zero numeric values as parameters.

        Sources (in order):
          - MoveIncrementallyCommand: each non-zero delta field (dx, dy, dz, d_roll, d_pitch, d_yaw)
          - CartesianPositionCommand: each non-zero field (x, y, z, roll, pitch, yaw)
          - TipRateLimitCommand: velocity → tip_velocity
          - JointRateLimitCommand: velocity → joint_velocity
          - ConditionExpression.threshold → named after the sensor variable
          - RepeatCommand.iterations → iterations

        If the same name appears more than once with a different value, a counter
        suffix is added (e.g. x, x_2, x_3).
        """
        seen: dict[str, tuple[str, float]] = {}  # param_name → (field, default)
        counters: dict[str, int] = {}
        self._collect_params(seq.commands, seen, counters)
        # Sanitize names to valid Lua identifiers; keep `field` as the original
        # so the serialiser param_map lookup still finds the right condition variable.
        return [
            ScriptParameter(name=_sanitize_lua_name(k), default=v, field=f)
            for k, (f, v) in seen.items()
        ]

    def _add(self, field: str, value: float,
             seen: dict[str, tuple[str, float]], counters: dict[str, int]) -> None:
        """
        Add a (field, value) pair.  seen maps param_name -> (field, default).
        If `field` is new, use it as the param name.
        If it already exists with the same value, skip (already covered).
        If it exists with a different value, create a suffixed name.
        """
        name = field
        if name not in seen:
            seen[name] = (field, value)
            counters[field] = 1
        elif seen[name][1] == value:
            pass  # same value — already in map
        else:
            counters[field] = counters.get(field, 1) + 1
            self._add(f"{field}_{counters[field]}", value, seen, counters)

    def _collect_params(self, commands, seen: dict, counters: dict) -> None:
        from schema.commands import (
            CartesianPositionCommand, MoveIncrementallyCommand,
            TipRateLimitCommand, JointRateLimitCommand, RepeatCommand,
        )
        for cmd in commands:
            if isinstance(cmd, MoveIncrementallyCommand):
                for f, v in [
                    ("dx", cmd.dx), ("dy", cmd.dy), ("dz", cmd.dz),
                    ("d_roll", cmd.d_roll), ("d_pitch", cmd.d_pitch), ("d_yaw", cmd.d_yaw),
                ]:
                    if v != 0.0:
                        self._add(f, v, seen, counters)

            elif isinstance(cmd, CartesianPositionCommand):
                for f, v in [
                    ("x", cmd.x), ("y", cmd.y), ("z", cmd.z),
                    ("roll", cmd.roll), ("pitch", cmd.pitch), ("yaw", cmd.yaw),
                ]:
                    if v != 0.0:
                        self._add(f, v, seen, counters)

            elif isinstance(cmd, TipRateLimitCommand):
                self._add("tip_velocity", cmd.velocity, seen, counters)

            elif isinstance(cmd, JointRateLimitCommand):
                self._add("joint_velocity", cmd.velocity, seen, counters)

            elif isinstance(cmd, RepeatCommand):
                self._add("iterations", float(cmd.iterations), seen, counters)

            if hasattr(cmd, "condition"):
                self._add(cmd.condition.variable, cmd.condition.threshold, seen, counters)

            for attr in ("body", "then_body", "else_body"):
                if hasattr(cmd, attr):
                    self._collect_params(getattr(cmd, attr), seen, counters)

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------

    def save(
        self,
        name: str,
        seq: CommandSequence,
        parameters: list[ScriptParameter],
    ) -> tuple[Path, Path]:
        """
        Persist the script. Returns (json_path, lua_path).
        Overwrites an existing script with the same name.
        """
        script = SavedScript(
            name=name,
            defined=datetime.now().isoformat(timespec="seconds"),
            parameters=parameters,
            commands=[cmd.model_dump() for cmd in seq.commands],
        )

        json_path = self._defs_dir / f"{name}.json"
        lua_path  = self._lua_dir  / f"{name}.lua"

        json_path.write_text(
            json.dumps(asdict(script), indent=2), encoding="utf-8"
        )
        lua_path.write_text(
            self._to_lua_function(script, seq), encoding="utf-8"
        )
        return json_path, lua_path

    # ------------------------------------------------------------------
    # Load / list
    # ------------------------------------------------------------------

    def load(self, name: str) -> SavedScript | None:
        path = self._defs_dir / f"{name}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        data["parameters"] = [ScriptParameter(**p) for p in data["parameters"]]
        return SavedScript(**data)

    def list_all(self) -> list[SavedScript]:
        scripts = []
        for path in sorted(self._defs_dir.glob("*.json")):
            s = self.load(path.stem)
            if s:
                scripts.append(s)
        return scripts

    # ------------------------------------------------------------------
    # Prompt injection
    # ------------------------------------------------------------------

    def signatures_for_prompt(self) -> str:
        """
        Return a compact string describing all saved scripts for injection
        into the LLM system prompt.  Empty string when no scripts exist.
        """
        scripts = self.list_all()
        if not scripts:
            return ""
        lines = ["=== SAVED SCRIPTS (callable with call_script) ==="]
        for s in scripts:
            if s.parameters:
                params = ", ".join(
                    f"{p.name}={p.default}" for p in s.parameters
                )
                lines.append(f'  {s.name}({params})')
            else:
                lines.append(f'  {s.name}()')
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Lua function generation
    # ------------------------------------------------------------------

    def _to_lua_function(self, script: SavedScript, seq: CommandSequence) -> str:
        from serialisation.lua_serialiser import LuaSerialiser

        # Key is (field_name, default_value) so substitution only fires
        # when BOTH the field and the exact value match — not globally by name.
        param_map = {(p.field, p.default): p.name for p in script.parameters}
        serialiser = LuaSerialiser(param_map=param_map)

        lines: list[str] = [
            f"-- ChatToLua script: {script.name}",
            f"-- Defined: {script.defined}",
        ]
        if script.parameters:
            param_docs = ", ".join(
                f"{p.name} (default: {p.default})" for p in script.parameters
            )
            lines.append(f"-- Parameters: {param_docs}")
        lines.append("")
        lines.append(f"function {script.name}(params)")
        lines.append("    params = params or {}")
        for p in script.parameters:
            lines.append(f"    local {p.name} = params.{p.name} or {p.default}")
        if script.parameters:
            lines.append("")

        # Serialise the command body at indent depth 1
        body_lines = serialiser._serialise_commands(seq.commands, depth=1)
        lines.extend(body_lines)
        lines.append("end")
        return "\n".join(lines) + "\n"
