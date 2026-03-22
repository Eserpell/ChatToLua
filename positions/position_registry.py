"""
Named Position Registry

Stores named Cartesian poses (x, y, z, roll, pitch, yaw) so operators can
reference them by name in natural language ("go to pick_position").

Saved positions are injected into the LLM system prompt so the model can
resolve named references and compute offsets ("5 cm above pick_position").
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from validation.validator import RobotLimits

_DEFAULT_POSITIONS_DIR = Path(__file__).parent.parent / "positions"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class NamedPosition:
    name: str
    defined: str       # ISO-format datetime string
    x: float           # metres
    y: float           # metres
    z: float           # metres
    roll: float = 0.0  # radians
    pitch: float = 0.0
    yaw: float = 0.0


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

class PositionRegistry:
    """
    Persists named positions to disk and provides prompt injection.

    Usage:
        reg = PositionRegistry()
        reg.save("pick_position", x=0.3, y=0.1, z=0.5, limits=load_config())
        reg.save("home", x=0.0, y=0.0, z=0.8)
        prompt_section = reg.positions_for_prompt()   # injected into LLM prompt
    """

    @staticmethod
    def list_sets(positions_dir: Path = _DEFAULT_POSITIONS_DIR) -> list[str]:
        """Return names of all existing position sets (sorted)."""
        defs = positions_dir / "definitions"
        if not defs.exists():
            return []
        return sorted(p.name for p in defs.iterdir() if p.is_dir())

    def __init__(self, set_name: str = "positions", positions_dir: Path = _DEFAULT_POSITIONS_DIR):
        self._set_name = set_name
        self._defs_dir = positions_dir / "definitions" / set_name
        self._lua_dir  = positions_dir / "lua"
        self._defs_dir.mkdir(parents=True, exist_ok=True)
        self._lua_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Save / delete
    # ------------------------------------------------------------------

    def save(
        self,
        name: str,
        x: float,
        y: float,
        z: float,
        roll: float = 0.0,
        pitch: float = 0.0,
        yaw: float = 0.0,
        limits: RobotLimits | None = None,
    ) -> Path:
        """
        Persist a named position.  Returns the json path.
        Raises ValueError if any coordinate is outside the workspace envelope.
        """
        if limits:
            checks = [
                ("x", x, limits.x_min, limits.x_max),
                ("y", y, limits.y_min, limits.y_max),
                ("z", z, limits.z_min, limits.z_max),
            ]
            for axis, val, lo, hi in checks:
                if not (lo <= val <= hi):
                    raise ValueError(
                        f"Position '{name}' {axis}={val:.4f} m is outside the "
                        f"workspace envelope [{lo}, {hi}] m."
                    )

        pos = NamedPosition(
            name=name,
            defined=datetime.now().isoformat(timespec="seconds"),
            x=x, y=y, z=z,
            roll=roll, pitch=pitch, yaw=yaw,
        )
        path = self._defs_dir / f"{name}.json"
        path.write_text(json.dumps(asdict(pos), indent=2), encoding="utf-8")
        self._write_lua_file()
        return path

    def delete(self, name: str) -> bool:
        """Remove a saved position.  Returns True if it existed."""
        path = self._defs_dir / f"{name}.json"
        if path.exists():
            path.unlink()
            self._write_lua_file()
            return True
        return False

    # ------------------------------------------------------------------
    # Load / list
    # ------------------------------------------------------------------

    def load(self, name: str) -> NamedPosition | None:
        path = self._defs_dir / f"{name}.json"
        if not path.exists():
            return None
        return NamedPosition(**json.loads(path.read_text(encoding="utf-8")))

    def list_all(self) -> list[NamedPosition]:
        result = []
        for path in sorted(self._defs_dir.glob("*.json")):
            try:
                result.append(NamedPosition(**json.loads(path.read_text(encoding="utf-8"))))
            except Exception:
                pass  # skip corrupt files silently
        return result

    # ------------------------------------------------------------------
    # Prompt injection
    # ------------------------------------------------------------------

    @property
    def lua_path(self) -> Path:
        return self._lua_dir / f"{self._set_name}.lua"

    def _write_lua_file(self) -> None:
        """Regenerate positions/lua/positions.lua from all saved positions."""
        positions = self.list_all()
        from datetime import datetime as _dt
        lines = [
            f"-- ChatToLua: Named Positions — {self._set_name}",
            f"-- Generated: {_dt.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"-- Load with: local pos = require('{self._set_name}')",
            "",
            "local positions = {}",
        ]
        for p in positions:
            lines.append(
                f"positions.{p.name} = "
                f"{{{p.x}, {p.y}, {p.z}, {p.roll}, {p.pitch}, {p.yaw}}}"
            )
        lines += ["", "return positions", ""]
        self.lua_path.write_text("\n".join(lines), encoding="utf-8")

    def positions_for_prompt(self) -> str:
        """
        Return a compact block describing all saved positions for injection
        into the LLM system prompt.  Empty string when no positions exist.
        """
        positions = self.list_all()
        if not positions:
            return ""
        lines = [
            "=== NAMED POSITIONS (use absolute coordinates when referring to these) ==="
        ]
        for p in positions:
            lines.append(
                f"  {p.name}: x={p.x:.4f} m, y={p.y:.4f} m, z={p.z:.4f} m, "
                f"roll={p.roll:.4f} rad, pitch={p.pitch:.4f} rad, yaw={p.yaw:.4f} rad"
            )
        return "\n".join(lines)
