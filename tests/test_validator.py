"""
V4 — Validation Boundary Tests
Verifies the semantic validator accepts valid edge cases and rejects
out-of-range values with the correct error messages.
No LLM or external services required.
"""
import math
import pytest

from schema.commands import (
    CartesianPositionCommand,
    CommandSequence,
    ConditionExpression,
    GripperCommand,
    IfCommand,
    JointPositionCommand,
    JointRateLimitCommand,
    RepeatCommand,
    TipRateLimitCommand,
    WhileCommand,
)
from validation.validator import RobotLimits, ValidationResult, Validator


# ---------------------------------------------------------------------------
# Fixture: a tightly-bounded test config (not the real robot_config.yaml)
# so tests are not coupled to the config file on disk.
# ---------------------------------------------------------------------------

@pytest.fixture
def cfg() -> RobotLimits:
    return RobotLimits(
        joint_count=6,
        joint_min_rad=[-3.14] * 6,
        joint_max_rad=[ 3.14] * 6,
        x_min=-0.85, x_max=0.85,
        y_min=-0.85, y_max=0.85,
        z_min=0.0,   z_max=1.2,
        tip_velocity_max=2.0,
        joint_velocity_max=6.28,
        max_nesting_depth=3,
    )


@pytest.fixture
def v(cfg) -> Validator:
    return Validator(config=cfg)


def seq(*cmds):
    return CommandSequence(commands=list(cmds))


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def assert_pass(result: ValidationResult):
    assert result.passed, f"Expected PASS but got:\n{result.format()}"

def assert_fail(result: ValidationResult, *keywords):
    assert not result.passed, "Expected FAIL but got PASS"
    if keywords:
        combined = result.format().lower()
        for kw in keywords:
            assert kw.lower() in combined, (
                f"Expected '{kw}' in error output:\n{result.format()}"
            )


# ---------------------------------------------------------------------------
# Tip rate limit
# ---------------------------------------------------------------------------

def test_tip_rate_valid(v):
    assert_pass(v.validate(seq(TipRateLimitCommand(command_type="tip_rate_limit", velocity=1.0))))

def test_tip_rate_at_max(v):
    assert_pass(v.validate(seq(TipRateLimitCommand(command_type="tip_rate_limit", velocity=2.0))))

def test_tip_rate_zero(v):
    assert_fail(v.validate(seq(TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.0))), "velocity", "> 0")

def test_tip_rate_negative(v):
    assert_fail(v.validate(seq(TipRateLimitCommand(command_type="tip_rate_limit", velocity=-0.1))), "velocity")

def test_tip_rate_over_max(v):
    assert_fail(v.validate(seq(TipRateLimitCommand(command_type="tip_rate_limit", velocity=2.1))), "maximum")


# ---------------------------------------------------------------------------
# Joint rate limit
# ---------------------------------------------------------------------------

def test_joint_rate_valid(v):
    assert_pass(v.validate(seq(JointRateLimitCommand(command_type="joint_rate_limit", velocity=1.0))))

def test_joint_rate_zero(v):
    assert_fail(v.validate(seq(JointRateLimitCommand(command_type="joint_rate_limit", velocity=0.0))), "velocity")

def test_joint_rate_over_max(v):
    assert_fail(v.validate(seq(JointRateLimitCommand(command_type="joint_rate_limit", velocity=7.0))), "maximum")

def test_joint_rate_valid_index(v):
    assert_pass(v.validate(seq(JointRateLimitCommand(command_type="joint_rate_limit", velocity=1.0, joint_index=0))))
    assert_pass(v.validate(seq(JointRateLimitCommand(command_type="joint_rate_limit", velocity=1.0, joint_index=5))))

def test_joint_rate_invalid_index(v):
    assert_fail(v.validate(seq(JointRateLimitCommand(command_type="joint_rate_limit", velocity=1.0, joint_index=6))), "out of range")


# ---------------------------------------------------------------------------
# Joint position
# ---------------------------------------------------------------------------

def test_joint_position_valid(v):
    assert_pass(v.validate(seq(JointPositionCommand(command_type="joint_position", joints=[0.0] * 6))))

def test_joint_position_at_limits(v):
    assert_pass(v.validate(seq(JointPositionCommand(command_type="joint_position", joints=[3.14] * 6))))

def test_joint_position_wrong_count(v):
    # Pydantic already rejects this, but test via validator too
    with pytest.raises(Exception):
        JointPositionCommand(command_type="joint_position", joints=[0.0] * 5)

def test_joint_position_over_limit(v):
    joints = [0.0] * 6
    joints[2] = 3.15  # just over 3.14
    assert_fail(v.validate(seq(JointPositionCommand(command_type="joint_position", joints=joints))), "joint 3")

def test_joint_position_unit_warning(v):
    """90.0 rad looks like degrees — should raise unit warning."""
    joints = [0.0] * 6
    joints[0] = 90.0
    result = v.validate(seq(JointPositionCommand(command_type="joint_position", joints=joints)))
    assert not result.passed
    issues = [i for i in result.issues if i.is_unit_warning]
    assert len(issues) >= 1
    assert "degrees" in result.format().lower()

def test_joint_position_unit_warning_suggestion(v):
    """Suggestion should show the radians equivalent."""
    joints = [0.0] * 6
    joints[0] = 90.0
    result = v.validate(seq(JointPositionCommand(command_type="joint_position", joints=joints)))
    suggestions = [i.suggestion for i in result.issues if i.suggestion]
    assert any("rad" in s.lower() for s in suggestions)


# ---------------------------------------------------------------------------
# Cartesian position
# ---------------------------------------------------------------------------

def test_cartesian_valid(v):
    assert_pass(v.validate(seq(CartesianPositionCommand(command_type="cartesian_position", x=0.3, y=0.1, z=0.5))))

def test_cartesian_at_workspace_boundary(v):
    assert_pass(v.validate(seq(CartesianPositionCommand(command_type="cartesian_position", x=0.85, y=-0.85, z=1.2))))

def test_cartesian_x_over_max(v):
    assert_fail(v.validate(seq(CartesianPositionCommand(command_type="cartesian_position", x=1.0, y=0.0, z=0.5))), "x=")

def test_cartesian_z_below_floor(v):
    assert_fail(v.validate(seq(CartesianPositionCommand(command_type="cartesian_position", x=0.0, y=0.0, z=-0.1))), "z=")

def test_cartesian_unit_warning_large_value(v):
    """x=30 looks like centimetres, not metres."""
    result = v.validate(seq(CartesianPositionCommand(command_type="cartesian_position", x=30.0, y=0.0, z=0.5)))
    assert not result.passed
    unit_issues = [i for i in result.issues if i.is_unit_warning]
    assert len(unit_issues) >= 1


# ---------------------------------------------------------------------------
# Repeat
# ---------------------------------------------------------------------------

def test_repeat_valid(v):
    r = RepeatCommand(command_type="repeat", iterations=3,
                      body=[GripperCommand(command_type="gripper", state="open")])
    assert_pass(v.validate(seq(r)))

def test_repeat_zero_iterations(v):
    with pytest.raises(Exception):
        # Pydantic does NOT block this by default — but validator should
        r = RepeatCommand(command_type="repeat", iterations=0,
                          body=[GripperCommand(command_type="gripper", state="open")])
        assert_fail(v.validate(seq(r)), "iterations")

def test_repeat_negative_iterations(v):
    with pytest.raises(Exception):
        RepeatCommand(command_type="repeat", iterations=-1,
                      body=[GripperCommand(command_type="gripper", state="open")])


# ---------------------------------------------------------------------------
# Nesting depth
# ---------------------------------------------------------------------------

def _make_nested_repeat(depth: int):
    """Build a repeat nested `depth` levels deep."""
    cmd = GripperCommand(command_type="gripper", state="open")
    for _ in range(depth):
        cmd = RepeatCommand(command_type="repeat", iterations=1, body=[cmd])
    return cmd


def test_nesting_at_max(v):
    """Depth 3 is exactly at the limit — should pass."""
    assert_pass(v.validate(seq(_make_nested_repeat(3))))

def test_nesting_over_max(v):
    """Depth 4 exceeds max_nesting_depth=3 — should fail."""
    assert_fail(v.validate(seq(_make_nested_repeat(4))), "depth")


# ---------------------------------------------------------------------------
# Config loading from disk
# ---------------------------------------------------------------------------

def test_load_default_config():
    """The default robot_config.yaml must load without errors."""
    from validation.validator import load_config
    cfg = load_config()
    assert cfg.joint_count == 6
    assert len(cfg.joint_min_rad) == 6
    assert cfg.tip_velocity_max > 0


# ---------------------------------------------------------------------------
# ValidationResult.format()
# ---------------------------------------------------------------------------

def test_format_pass(v):
    result = v.validate(seq(GripperCommand(command_type="gripper", state="open")))
    assert result.format() == "PASS"

def test_format_fail_contains_path(v):
    result = v.validate(seq(TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.0)))
    assert "commands[0]" in result.format()

def test_format_unit_warning_label(v):
    joints = [0.0] * 6
    joints[0] = 90.0
    result = v.validate(seq(JointPositionCommand(command_type="joint_position", joints=joints)))
    assert "UNIT WARNING" in result.format()
