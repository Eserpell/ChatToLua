"""
Layer 3B — Semantic Validator

Checks robot-specific constraints after Pydantic structural validation.
Loads limits from config/robot_config.yaml.

Two classes of error are distinguished:
  ValidationError  — a command value is out of the allowed range
  UnitError        — a value looks like it may not have been converted to SI
                     (e.g. joint angle = 90 when it should be 1.5708 rad)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from schema.commands import (
    CartesianPositionCommand,
    CommandSequence,
    GripperCommand,
    IfCommand,
    JointPositionCommand,
    JointRateLimitCommand,
    RepeatCommand,
    TipRateLimitCommand,
    UntilCommand,
    WhileCommand,
)


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG_PATH = Path(__file__).parent.parent / "config" / "robot_config.yaml"


@dataclass
class RobotLimits:
    joint_count: int
    joint_min_rad: list[float]
    joint_max_rad: list[float]
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    z_min: float
    z_max: float
    tip_velocity_max: float
    joint_velocity_max: float
    max_nesting_depth: int
    confidence_threshold: float = 0.80


def load_config(path: Path = _DEFAULT_CONFIG_PATH) -> RobotLimits:
    with open(path) as f:
        cfg = yaml.safe_load(f)
    robot = cfg["robot"]
    ws = cfg["workspace"]
    lim = cfg["limits"]
    return RobotLimits(
        joint_count=robot["joint_count"],
        joint_min_rad=robot["joint_limits_rad"]["min"],
        joint_max_rad=robot["joint_limits_rad"]["max"],
        x_min=ws["x_min"], x_max=ws["x_max"],
        y_min=ws["y_min"], y_max=ws["y_max"],
        z_min=ws["z_min"], z_max=ws["z_max"],
        tip_velocity_max=lim["tip_velocity_max"],
        joint_velocity_max=lim["joint_velocity_max"],
        max_nesting_depth=lim["max_nesting_depth"],
        confidence_threshold=lim.get("confidence_threshold", 0.80),
    )


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------

@dataclass
class ValidationIssue:
    path: str                        # e.g. "commands[0].joints[2]"
    message: str
    suggestion: Optional[str] = None
    is_unit_warning: bool = False    # True = likely unit conversion error


@dataclass
class ValidationResult:
    passed: bool
    issues: list[ValidationIssue] = field(default_factory=list)

    def __bool__(self):
        return self.passed

    def format(self) -> str:
        if self.passed:
            return "PASS"
        lines = ["VALIDATION FAILED:"]
        for issue in self.issues:
            prefix = "  UNIT WARNING" if issue.is_unit_warning else "  ERROR"
            lines.append(f"{prefix} at {issue.path}:")
            lines.append(f"    {issue.message}")
            if issue.suggestion:
                lines.append(f"    Suggestion: {issue.suggestion}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------

class Validator:
    """
    Validates a CommandSequence against robot-specific limits.

    Usage:
        validator = Validator()          # loads config/robot_config.yaml
        result = validator.validate(seq)
        if not result:
            print(result.format())
    """

    def __init__(self, config: Optional[RobotLimits] = None):
        self.cfg = config or load_config()

    def validate(self, seq: CommandSequence) -> ValidationResult:
        issues: list[ValidationIssue] = []
        for i, cmd in enumerate(seq.commands):
            self._validate_command(cmd, path=f"commands[{i}]", depth=0, issues=issues)
        return ValidationResult(passed=len(issues) == 0, issues=issues)

    # ------------------------------------------------------------------
    # Internal — dispatch per command type
    # ------------------------------------------------------------------

    def _validate_command(self, cmd, path: str, depth: int, issues: list) -> None:
        if depth > self.cfg.max_nesting_depth:
            issues.append(ValidationIssue(
                path=path,
                message=f"Nesting depth {depth} exceeds maximum {self.cfg.max_nesting_depth}",
            ))
            return  # don't recurse further

        if isinstance(cmd, CartesianPositionCommand):
            self._check_cartesian(cmd, path, issues)

        elif isinstance(cmd, JointPositionCommand):
            self._check_joint_position(cmd, path, issues)

        elif isinstance(cmd, TipRateLimitCommand):
            self._check_tip_rate(cmd, path, issues)

        elif isinstance(cmd, JointRateLimitCommand):
            self._check_joint_rate(cmd, path, issues)

        elif isinstance(cmd, GripperCommand):
            pass  # no range checks needed

        elif isinstance(cmd, RepeatCommand):
            if cmd.iterations < 1:
                issues.append(ValidationIssue(
                    path=f"{path}.iterations",
                    message=f"iterations must be ≥ 1, got {cmd.iterations}",
                ))
            if cmd.iterations >= 9999:
                issues.append(ValidationIssue(
                    path=f"{path}.iterations",
                    message=f"iterations={cmd.iterations} looks like an infinite-loop sentinel — use command_type='while' with an appropriate condition instead",
                    suggestion="Replace repeat(N≥9999) with a while command",
                    is_unit_warning=True,
                ))
            for i, child in enumerate(cmd.body):
                self._validate_command(child, f"{path}.body[{i}]", depth + 1, issues)

        elif isinstance(cmd, (WhileCommand, UntilCommand)):
            body = cmd.body
            for i, child in enumerate(body):
                self._validate_command(child, f"{path}.body[{i}]", depth + 1, issues)

        elif isinstance(cmd, IfCommand):
            for i, child in enumerate(cmd.then_body):
                self._validate_command(child, f"{path}.then_body[{i}]", depth + 1, issues)
            for i, child in enumerate(cmd.else_body):
                self._validate_command(child, f"{path}.else_body[{i}]", depth + 1, issues)

    # ------------------------------------------------------------------
    # Per-type checks
    # ------------------------------------------------------------------

    def _check_cartesian(self, cmd: CartesianPositionCommand, path: str, issues: list) -> None:
        checks = [
            ("x", cmd.x, self.cfg.x_min, self.cfg.x_max),
            ("y", cmd.y, self.cfg.y_min, self.cfg.y_max),
            ("z", cmd.z, self.cfg.z_min, self.cfg.z_max),
        ]
        for name, val, lo, hi in checks:
            if not (lo <= val <= hi):
                issues.append(ValidationIssue(
                    path=f"{path}.{name}",
                    message=f"{name}={val} m is outside workspace [{lo}, {hi}] m",
                ))
            # Unit sanity: distance > 10m is almost certainly not in metres
            if abs(val) > 10.0:
                issues.append(ValidationIssue(
                    path=f"{path}.{name}",
                    message=f"{name}={val} — value exceeds 10 m, likely not in SI (metres)",
                    suggestion="Did you forget to convert from cm or mm?",
                    is_unit_warning=True,
                ))

    def _check_joint_position(self, cmd: JointPositionCommand, path: str, issues: list) -> None:
        n = len(cmd.joints)
        if n != self.cfg.joint_count:
            issues.append(ValidationIssue(
                path=f"{path}.joints",
                message=f"Expected {self.cfg.joint_count} joint values, got {n}",
            ))
            return  # can't do per-joint checks without the right count

        TWO_PI = 2 * math.pi
        for i, angle in enumerate(cmd.joints):
            lo = self.cfg.joint_min_rad[i]
            hi = self.cfg.joint_max_rad[i]

            # Unit sanity check FIRST: > 2π almost certainly means degrees
            if abs(angle) > TWO_PI:
                deg_equivalent = math.degrees(angle) if abs(angle) < TWO_PI * 100 else angle
                issues.append(ValidationIssue(
                    path=f"{path}.joints[{i}]",
                    message=(
                        f"Joint {i+1} angle {angle} rad exceeds 2π (6.28) — "
                        "this value was probably given in degrees and not converted"
                    ),
                    suggestion=f"{angle}° = {math.radians(angle):.4f} rad",
                    is_unit_warning=True,
                ))
                continue  # skip range check — value is almost certainly wrong

            if not (lo <= angle <= hi):
                issues.append(ValidationIssue(
                    path=f"{path}.joints[{i}]",
                    message=(
                        f"Joint {i+1} angle {angle:.4f} rad is outside "
                        f"limits [{lo:.4f}, {hi:.4f}] rad "
                        f"({math.degrees(lo):.1f}° to {math.degrees(hi):.1f}°)"
                    ),
                    suggestion=f"Maximum is {hi:.4f} rad ({math.degrees(hi):.1f}°)",
                ))

    def _check_tip_rate(self, cmd: TipRateLimitCommand, path: str, issues: list) -> None:
        v = cmd.velocity
        if v <= 0:
            issues.append(ValidationIssue(
                path=f"{path}.velocity",
                message=f"Tip velocity {v} m/s must be > 0",
            ))
        elif v > self.cfg.tip_velocity_max:
            issues.append(ValidationIssue(
                path=f"{path}.velocity",
                message=f"Tip velocity {v} m/s exceeds maximum {self.cfg.tip_velocity_max} m/s",
                suggestion=f"Maximum allowed is {self.cfg.tip_velocity_max} m/s",
            ))

    def _check_joint_rate(self, cmd: JointRateLimitCommand, path: str, issues: list) -> None:
        v = cmd.velocity
        if v <= 0:
            issues.append(ValidationIssue(
                path=f"{path}.velocity",
                message=f"Joint velocity {v} rad/s must be > 0",
            ))
        elif v > self.cfg.joint_velocity_max:
            issues.append(ValidationIssue(
                path=f"{path}.velocity",
                message=f"Joint velocity {v} rad/s exceeds maximum {self.cfg.joint_velocity_max} rad/s",
                suggestion=f"Maximum allowed is {self.cfg.joint_velocity_max} rad/s",
            ))
        if cmd.joint_index is not None:
            if not (0 <= cmd.joint_index < self.cfg.joint_count):
                issues.append(ValidationIssue(
                    path=f"{path}.joint_index",
                    message=(
                        f"joint_index {cmd.joint_index} is out of range "
                        f"[0, {self.cfg.joint_count - 1}]"
                    ),
                ))
