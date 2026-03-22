"""
V3 — Lua Serialiser Tests
Verifies each command type emits the correct Lua string.
Tested independently of the LLM — uses known-good Pydantic objects directly.
No LLM or external services required.
"""
import pytest
from schema.commands import (
    CallScriptCommand,
    CartesianPositionCommand,
    CommandSequence,
    ConditionExpression,
    GripperCommand,
    IfCommand,
    JointPositionCommand,
    JointRateLimitCommand,
    MoveIncrementallyCommand,
    RepeatCommand,
    TipRateLimitCommand,
    UntilCommand,
    WaitUntilCommand,
    WhileCommand,
)
from serialisation.lua_serialiser import LuaSerialiser


def make_condition(variable="gripper_force", operator="<", threshold=10.0, negated=False):
    return ConditionExpression(
        variable=variable, operator=operator, threshold=threshold, negated=negated
    )


def serialise_one(cmd) -> str:
    """Return just the Lua lines for cmd (no header, no monitoring triple)."""
    return "\n".join(LuaSerialiser()._serialise_command(cmd, depth=0))


# ---------------------------------------------------------------------------
# Primitive commands
# ---------------------------------------------------------------------------

def test_cartesian_lua():
    cmd = CartesianPositionCommand(
        command_type="cartesian_position", x=0.3, y=0.1, z=0.5, roll=0.0, pitch=-1.5708, yaw=0.0
    )
    assert serialise_one(cmd) == "robot.move_to_pose(0.3, 0.1, 0.5, 0.0, -1.5708, 0.0)"


def test_cartesian_defaults():
    cmd = CartesianPositionCommand(command_type="cartesian_position", x=0.1, y=0.2, z=0.3)
    assert serialise_one(cmd) == "robot.move_to_pose(0.1, 0.2, 0.3, 0.0, 0.0, 0.0)"


def test_joint_lua():
    cmd = JointPositionCommand(
        command_type="joint_position",
        joints=[0.0, -1.5708, 1.5708, 0.0, 1.5708, 0.0],
    )
    assert serialise_one(cmd) == "robot.move_joints({0.0, -1.5708, 1.5708, 0.0, 1.5708, 0.0})"


def test_joint_all_zeros():
    cmd = JointPositionCommand(command_type="joint_position", joints=[0.0] * 6)
    assert serialise_one(cmd) == "robot.move_joints({0.0, 0.0, 0.0, 0.0, 0.0, 0.0})"


def test_tip_rate_limit_lua():
    cmd = TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.1)
    assert serialise_one(cmd) == "robot.set_tip_rate_limit(0.1)"


def test_joint_rate_limit_all_lua():
    cmd = JointRateLimitCommand(command_type="joint_rate_limit", velocity=0.5236)
    assert serialise_one(cmd) == "robot.set_joint_rate_limit(0.5236)"


def test_joint_rate_limit_single_lua():
    cmd = JointRateLimitCommand(command_type="joint_rate_limit", velocity=0.5, joint_index=1)
    assert serialise_one(cmd) == "robot.set_joint_rate_limit(0.5, 1)"


def test_gripper_open_lua():
    cmd = GripperCommand(command_type="gripper", state="open")
    assert serialise_one(cmd) == 'robot.gripper("open")'


def test_gripper_close_lua():
    cmd = GripperCommand(command_type="gripper", state="close")
    assert serialise_one(cmd) == 'robot.gripper("close")'


# ---------------------------------------------------------------------------
# Condition expressions
# ---------------------------------------------------------------------------

def test_condition_simple():
    cond = make_condition(variable="gripper_force", operator="<", threshold=10.0)
    lua = LuaSerialiser()._serialise_condition(cond)
    assert lua == "robot.get_gripper_force() < 10.0"


def test_condition_joint_angle_bracket():
    cond = make_condition(variable="joint_angle[2]", operator="==", threshold=1.5708)
    lua = LuaSerialiser()._serialise_condition(cond)
    assert lua == "robot.get_joint_angle(2) == 1.5708"


def test_condition_joint_angle_underscore():
    cond = make_condition(variable="joint_angle_0", operator=">", threshold=0.0)
    lua = LuaSerialiser()._serialise_condition(cond)
    assert lua == "robot.get_joint_angle(0) > 0.0"


def test_condition_negated():
    cond = make_condition(variable="gripper_force", operator="<", threshold=10.0, negated=True)
    lua = LuaSerialiser()._serialise_condition(cond)
    assert lua == "not (robot.get_gripper_force() < 10.0)"


def test_condition_not_equal():
    cond = make_condition(variable="gripper_force", operator="!=", threshold=0.0)
    lua = LuaSerialiser()._serialise_condition(cond)
    assert lua == "robot.get_gripper_force() != 0.0"


def test_condition_unknown_variable_get_state():
    cond = make_condition(variable="my_custom_sensor", operator="<", threshold=5.0)
    lua = LuaSerialiser()._serialise_condition(cond)
    assert lua == 'robot.get_state("my_custom_sensor") < 5.0'


# ---------------------------------------------------------------------------
# Control flow — structure and keyword placement
# ---------------------------------------------------------------------------

def test_repeat_lua():
    cmd = RepeatCommand(
        command_type="repeat",
        iterations=3,
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    lines = lua.splitlines()
    assert lines[0] == "for i = 1, 3 do"
    assert lines[-1] == "end"


def test_while_lua():
    cmd = WhileCommand(
        command_type="while",
        condition=make_condition(),
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    lines = lua.splitlines()
    assert lines[0].startswith("while ")
    assert lines[0].endswith(" do")
    assert lines[-1] == "end"


def test_until_lua():
    """until maps to Lua's repeat...until — condition comes AFTER the body."""
    cmd = UntilCommand(
        command_type="until",
        condition=make_condition(operator=">", threshold=10.0),
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    lines = lua.splitlines()
    assert lines[0] == "repeat"           # keyword first
    assert lines[-1].startswith("until ") # condition last
    assert "do" not in lines[0]           # NOT a while loop


def test_if_lua():
    cmd = IfCommand(
        command_type="if",
        condition=make_condition(),
        then_body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    lines = lua.splitlines()
    assert lines[0].startswith("if ")
    assert lines[0].endswith(" then")
    assert lines[-1] == "end"
    assert "else" not in lua


def test_if_else_lua():
    cmd = IfCommand(
        command_type="if",
        condition=make_condition(),
        then_body=[GripperCommand(command_type="gripper", state="close")],
        else_body=[GripperCommand(command_type="gripper", state="open")],
    )
    lua = serialise_one(cmd)
    assert "else" in lua
    lines = lua.splitlines()
    assert lines[-1] == "end"


def test_not_condition_in_if():
    cmd = IfCommand(
        command_type="if",
        condition=make_condition(negated=True),
        then_body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    assert "not (" in lua


# ---------------------------------------------------------------------------
# Indentation
# ---------------------------------------------------------------------------

def test_repeat_body_indented():
    cmd = RepeatCommand(
        command_type="repeat",
        iterations=3,
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    body_line = [l for l in lua.splitlines() if "gripper" in l][0]
    assert body_line.startswith("    ")   # 4-space indent


def test_nested_if_in_repeat_indentation():
    """repeat { if { gripper } } — verify two levels of indentation."""
    inner = IfCommand(
        command_type="if",
        condition=make_condition(),
        then_body=[GripperCommand(command_type="gripper", state="close")],
    )
    outer = RepeatCommand(command_type="repeat", iterations=2, body=[inner])
    lua = serialise_one(outer)
    lines = lua.splitlines()
    # "if" line inside repeat should have 4 spaces
    if_line = next(l for l in lines if l.lstrip().startswith("if "))
    assert if_line.startswith("    ")
    # gripper command line inside if inside repeat should have 8 spaces
    gripper_line = next(l for l in lines if "robot.gripper(" in l)
    assert gripper_line.startswith("        ")


# ---------------------------------------------------------------------------
# Full example: nested if inside repeat (from PLAN.md)
# ---------------------------------------------------------------------------

def test_full_repeat_if_example():
    """
    Repeat 5 times: if gripper_force < 20 close else open
    Expected Lua:
        for i = 1, 5 do
            if robot.get_gripper_force() < 20.0 then
                robot.gripper("close")
            else
                robot.gripper("open")
            end
        end
    """
    cmd = RepeatCommand(
        command_type="repeat",
        iterations=5,
        body=[
            IfCommand(
                command_type="if",
                condition=make_condition(operator="<", threshold=20.0),
                then_body=[GripperCommand(command_type="gripper", state="close")],
                else_body=[GripperCommand(command_type="gripper", state="open")],
            )
        ],
    )
    lua = serialise_one(cmd)
    assert "for i = 1, 5 do" in lua
    assert "robot.get_gripper_force() < 20.0" in lua
    assert 'robot.gripper("close")' in lua
    assert 'robot.gripper("open")' in lua
    # Count "end" as whole word (not as substring of "end_step")
    assert sum(1 for l in lua.splitlines() if l.strip() == "end") == 2


def test_until_condition_placement():
    """
    Until gripper_force > 10N → repeat...until robot.get_gripper_force() > 10.0
    The condition must appear on the LAST line, not the first.
    """
    cmd = UntilCommand(
        command_type="until",
        condition=make_condition(operator=">", threshold=10.0),
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    lines = lua.splitlines()
    assert lines[0] == "repeat"
    assert "robot.get_gripper_force() > 10.0" in lines[-1]
    assert lines[-1].startswith("until")


# ---------------------------------------------------------------------------
# end_step() injection in loop bodies without motion commands
# ---------------------------------------------------------------------------

def test_until_empty_body_injects_end_step():
    """An until loop with no body commands must still advance the frame."""
    cmd = UntilCommand(
        command_type="until",
        condition=make_condition(operator=">", threshold=20.0),
        body=[],
    )
    lua = serialise_one(cmd)
    assert "robot.end_step()" in lua
    lines = lua.splitlines()
    assert lines[0] == "repeat"
    assert lines[-1].startswith("until")


def test_while_empty_body_injects_end_step():
    """A while loop with no body commands must still advance the frame."""
    cmd = WhileCommand(
        command_type="while",
        condition=make_condition(operator="<", threshold=10.0),
        body=[],
    )
    lua = serialise_one(cmd)
    assert "robot.end_step()" in lua
    lines = lua.splitlines()
    assert lines[0].startswith("while ")
    assert lines[-1] == "end"


def test_wait_until_standalone_has_end_step():
    """WaitUntilCommand serialised standalone (not after a motion) must include end_step()."""
    cmd = WaitUntilCommand(
        command_type="wait_until",
        condition=make_condition(operator=">", threshold=20.0),
    )
    lua = serialise_one(cmd)
    assert "robot.end_step()" in lua
    lines = lua.splitlines()
    assert lines[0] == "repeat"
    assert lines[-1].startswith("until")


def test_until_with_motion_body_no_extra_end_step():
    """Until loop with a motion body must NOT inject an extra end_step() at the top."""
    cmd = UntilCommand(
        command_type="until",
        condition=make_condition(operator=">", threshold=10.0),
        body=[GripperCommand(command_type="gripper", state="close")],
    )
    lua = serialise_one(cmd)
    lines = lua.splitlines()
    # First line after "repeat" should be the gripper command, not end_step
    assert lines[1].strip() == 'robot.gripper("close")'


# ---------------------------------------------------------------------------
# Header comment
# ---------------------------------------------------------------------------

def test_header_contains_input():
    seq = CommandSequence(commands=[GripperCommand(command_type="gripper", state="open")])
    lua = LuaSerialiser().serialise(seq, source_input="open the gripper")
    assert "-- Input: open the gripper" in lua


def test_header_contains_timestamp():
    seq = CommandSequence(commands=[GripperCommand(command_type="gripper", state="open")])
    lua = LuaSerialiser().serialise(seq)
    assert "-- Generated:" in lua


# ---------------------------------------------------------------------------
# Multi-command sequence
# ---------------------------------------------------------------------------

def test_sequence_multiple_commands():
    seq = CommandSequence(
        commands=[
            TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.1),
            CartesianPositionCommand(command_type="cartesian_position", x=0.3, y=0.0, z=0.5),
            GripperCommand(command_type="gripper", state="close"),
        ]
    )
    lua = LuaSerialiser().serialise(seq)
    assert "robot.set_tip_rate_limit(0.1)" in lua
    assert "robot.move_to_pose(0.3" in lua
    assert 'robot.gripper("close")' in lua


# ---------------------------------------------------------------------------
# move_incrementally
# ---------------------------------------------------------------------------

def test_move_incrementally_z_only():
    cmd = MoveIncrementallyCommand(command_type="move_incrementally", dz=0.05)
    assert serialise_one(cmd) == "robot.move_incrementally(0.0, 0.0, 0.05, 0.0, 0.0, 0.0)"


def test_move_incrementally_full():
    cmd = MoveIncrementallyCommand(
        command_type="move_incrementally",
        dx=0.1, dy=-0.02, dz=0.0,
        d_roll=0.0, d_pitch=0.785398, d_yaw=0.0,
    )
    assert serialise_one(cmd) == "robot.move_incrementally(0.1, -0.02, 0.0, 0.0, 0.785398, 0.0)"


# ---------------------------------------------------------------------------
# call_script
# ---------------------------------------------------------------------------

def test_call_script_no_params():
    cmd = CallScriptCommand(command_type="call_script", script_name="home_position")
    assert serialise_one(cmd) == "home_position()"


def test_call_script_with_params():
    cmd = CallScriptCommand(
        command_type="call_script",
        script_name="grasp",
        parameters={"force": 15.0},
    )
    assert serialise_one(cmd) == "grasp({force = 15.0})"


def test_call_script_inside_repeat():
    cmd = RepeatCommand(
        command_type="repeat",
        iterations=3,
        body=[CallScriptCommand(
            command_type="call_script",
            script_name="pick_and_place",
            parameters={"height": 0.3},
        )],
    )
    lua = serialise_one(cmd)
    assert "for i = 1, 3 do" in lua
    assert "pick_and_place({height = 0.3})" in lua


# ---------------------------------------------------------------------------
# Condition variables — target_position_reached / target_joint_positions_reached
# ---------------------------------------------------------------------------

def test_condition_target_position_reached():
    cmd = UntilCommand(
        command_type="until",
        condition=make_condition(
            variable="target_position_reached", operator="==", threshold=1.0
        ),
        body=[MoveIncrementallyCommand(command_type="move_incrementally", dz=0.01)],
    )
    lua = serialise_one(cmd)
    assert 'robot.get_state("target_position_reached") == 1.0' in lua


def test_condition_target_joint_positions_reached():
    cond = ConditionExpression(
        variable="target_joint_positions_reached", operator="==", threshold=1.0
    )
    from serialisation.lua_serialiser import LuaSerialiser
    s = LuaSerialiser()
    assert s._serialise_condition(cond) == 'robot.get_state("target_joint_positions_reached") == 1.0'
