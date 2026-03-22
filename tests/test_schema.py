"""
V1 — Schema Self-Test
Verifies every Pydantic model can be instantiated, serialised to JSON,
and deserialised back to an identical object.
No LLM or external services required.
"""
import json
import pytest
from pydantic import ValidationError

from schema.commands import (
    CallScriptCommand,
    CartesianPositionCommand,
    JointPositionCommand,
    MoveIncrementallyCommand,
    TipRateLimitCommand,
    JointRateLimitCommand,
    GripperCommand,
    RepeatCommand,
    WhileCommand,
    UntilCommand,
    IfCommand,
    ConditionExpression,
    CommandSequence,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def roundtrip(model_instance):
    """Serialise to JSON then deserialise — result must equal original."""
    cls = type(model_instance)
    json_str = model_instance.model_dump_json()
    restored = cls.model_validate_json(json_str)
    assert restored == model_instance, (
        f"Roundtrip failed for {cls.__name__}:\n"
        f"  original:  {model_instance}\n"
        f"  restored:  {restored}"
    )


def make_condition(negated=False):
    return ConditionExpression(
        variable="gripper_force",
        operator="<",
        threshold=10.0,
        unit="N",
        negated=negated,
    )


# ---------------------------------------------------------------------------
# Primitive commands
# ---------------------------------------------------------------------------

def test_cartesian_roundtrip():
    cmd = CartesianPositionCommand(
        command_type="cartesian_position",
        x=0.3, y=0.1, z=0.5,
        roll=0.0, pitch=-1.5708, yaw=0.0,
    )
    roundtrip(cmd)


def test_cartesian_defaults():
    """roll/pitch/yaw should default to 0.0."""
    cmd = CartesianPositionCommand(command_type="cartesian_position", x=0.1, y=0.2, z=0.3)
    assert cmd.roll == 0.0
    assert cmd.pitch == 0.0
    assert cmd.yaw == 0.0
    roundtrip(cmd)


def test_joint_position_roundtrip():
    cmd = JointPositionCommand(
        command_type="joint_position",
        joints=[0.0, -1.5708, 1.5708, 0.0, 1.5708, 0.0],
    )
    roundtrip(cmd)


def test_joint_position_wrong_count():
    """Must have exactly 6 joint values."""
    with pytest.raises(ValidationError) as exc:
        JointPositionCommand(command_type="joint_position", joints=[0.0, 1.0, 2.0])
    assert "6 joint values" in str(exc.value)


def test_tip_rate_limit_roundtrip():
    cmd = TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.5)
    roundtrip(cmd)


def test_joint_rate_limit_all_joints():
    cmd = JointRateLimitCommand(command_type="joint_rate_limit", velocity=1.0)
    assert cmd.joint_index is None
    roundtrip(cmd)


def test_joint_rate_limit_single_joint():
    cmd = JointRateLimitCommand(command_type="joint_rate_limit", velocity=0.5, joint_index=2)
    assert cmd.joint_index == 2
    roundtrip(cmd)


def test_gripper_open_roundtrip():
    cmd = GripperCommand(command_type="gripper", state="open")
    roundtrip(cmd)


def test_gripper_close_roundtrip():
    cmd = GripperCommand(command_type="gripper", state="close")
    roundtrip(cmd)


def test_gripper_invalid_state():
    with pytest.raises(ValidationError):
        GripperCommand(command_type="gripper", state="half_open")


def test_move_incrementally_defaults():
    """All deltas should default to 0.0."""
    cmd = MoveIncrementallyCommand(command_type="move_incrementally", dz=0.05)
    assert cmd.dx == 0.0
    assert cmd.dy == 0.0
    assert cmd.dz == 0.05
    assert cmd.d_roll == 0.0
    assert cmd.d_pitch == 0.0
    assert cmd.d_yaw == 0.0
    roundtrip(cmd)


def test_move_incrementally_full():
    cmd = MoveIncrementallyCommand(
        command_type="move_incrementally",
        dx=0.05, dy=-0.02, dz=0.1,
        d_roll=0.0, d_pitch=0.785398, d_yaw=0.0,
    )
    roundtrip(cmd)


def test_call_script_no_params():
    cmd = CallScriptCommand(command_type="call_script", script_name="home_position")
    assert cmd.parameters == {}
    roundtrip(cmd)


def test_call_script_with_params():
    cmd = CallScriptCommand(
        command_type="call_script",
        script_name="grasp",
        parameters={"force": 15.0, "speed": 0.1},
    )
    assert cmd.parameters["force"] == 15.0
    roundtrip(cmd)


# ---------------------------------------------------------------------------
# ConditionExpression
# ---------------------------------------------------------------------------

def test_condition_not_negated():
    cond = make_condition(negated=False)
    assert cond.negated is False
    roundtrip(cond)


def test_condition_negated():
    cond = make_condition(negated=True)
    assert cond.negated is True
    roundtrip(cond)


def test_condition_all_operators():
    for op in ["<", ">", "<=", ">=", "==", "!="]:
        cond = ConditionExpression(variable="x", operator=op, threshold=0.0)
        roundtrip(cond)


def test_condition_invalid_operator():
    with pytest.raises(ValidationError):
        ConditionExpression(variable="x", operator="~=", threshold=0.0)


# ---------------------------------------------------------------------------
# Control flow — flat bodies
# ---------------------------------------------------------------------------

def test_repeat_roundtrip():
    cmd = RepeatCommand(
        command_type="repeat",
        iterations=3,
        body=[
            GripperCommand(command_type="gripper", state="close"),
            GripperCommand(command_type="gripper", state="open"),
        ],
    )
    roundtrip(cmd)


def test_while_roundtrip():
    cmd = WhileCommand(
        command_type="while",
        condition=make_condition(),
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    roundtrip(cmd)


def test_until_roundtrip():
    cmd = UntilCommand(
        command_type="until",
        condition=make_condition(),
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    roundtrip(cmd)


def test_if_no_else():
    cmd = IfCommand(
        command_type="if",
        condition=make_condition(),
        then_body=[GripperCommand(command_type="gripper", state="close")],
    )
    assert cmd.else_body == []
    roundtrip(cmd)


def test_if_with_else():
    cmd = IfCommand(
        command_type="if",
        condition=make_condition(),
        then_body=[GripperCommand(command_type="gripper", state="close")],
        else_body=[GripperCommand(command_type="gripper", state="open")],
    )
    roundtrip(cmd)


# ---------------------------------------------------------------------------
# Nesting
# ---------------------------------------------------------------------------

def test_if_nested_inside_repeat():
    """repeat { if { gripper } else { gripper } } — two levels deep."""
    inner_if = IfCommand(
        command_type="if",
        condition=make_condition(),
        then_body=[GripperCommand(command_type="gripper", state="close")],
        else_body=[GripperCommand(command_type="gripper", state="open")],
    )
    outer_repeat = RepeatCommand(
        command_type="repeat",
        iterations=5,
        body=[inner_if],
    )
    roundtrip(outer_repeat)


def test_while_nested_inside_if():
    """if { while { cartesian } } — two levels deep."""
    inner_while = WhileCommand(
        command_type="while",
        condition=make_condition(),
        body=[
            CartesianPositionCommand(
                command_type="cartesian_position", x=0.1, y=0.0, z=0.5
            )
        ],
    )
    outer_if = IfCommand(
        command_type="if",
        condition=make_condition(negated=True),
        then_body=[inner_while],
    )
    roundtrip(outer_if)


# ---------------------------------------------------------------------------
# CommandSequence (top-level container)
# ---------------------------------------------------------------------------

def test_command_sequence_single_command():
    seq = CommandSequence(
        commands=[GripperCommand(command_type="gripper", state="open")],
        confidence=0.95,
    )
    assert seq.requires_clarification is False
    assert seq.clarification_question is None
    roundtrip(seq)


def test_command_sequence_requires_clarification():
    seq = CommandSequence(
        commands=[],
        confidence=0.4,
        requires_clarification=True,
        clarification_question="Which joint did you mean?",
    )
    assert seq.commands == []
    roundtrip(seq)


def test_command_sequence_mixed_commands():
    seq = CommandSequence(
        commands=[
            TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.1),
            CartesianPositionCommand(command_type="cartesian_position", x=0.3, y=0.0, z=0.5),
            GripperCommand(command_type="gripper", state="close"),
        ],
        confidence=0.99,
    )
    roundtrip(seq)


def test_command_sequence_from_json():
    """Parse a CommandSequence from a raw JSON string (simulates LLM output)."""
    raw = json.dumps({
        "commands": [
            {"command_type": "gripper", "state": "open"},
            {
                "command_type": "repeat",
                "iterations": 3,
                "body": [
                    {"command_type": "gripper", "state": "close"},
                    {"command_type": "gripper", "state": "open"},
                ],
            },
        ],
        "confidence": 0.9,
        "requires_clarification": False,
        "clarification_question": None,
    })
    seq = CommandSequence.model_validate_json(raw)
    assert len(seq.commands) == 2
    assert seq.commands[0].state == "open"       # type: ignore[union-attr]
    assert seq.commands[1].iterations == 3       # type: ignore[union-attr]
