"""
V7 — Lua Execution Sandbox Tests

Verifies that sandbox/lua_sandbox.py:
  - Passes valid serialiser output without errors
  - Catches syntax errors in malformed Lua
  - Catches unknown robot API calls (nil-call errors)
  - Handles call_script invocations (unknown globals) gracefully
  - Produces a correct call log with the right method names and args
  - Correctly classifies infrastructure vs. user-action calls
  - Fires the loop-limit guard on infinite while loops
  - Integrates cleanly with real serialiser output

No LLM or external services required. Requires: pip install lupa
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from sandbox.lua_sandbox import run, SandboxResult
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
from serialisation.lua_serialiser import LuaSerialiser

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_serialiser = LuaSerialiser()


def _seq(*commands) -> CommandSequence:
    return CommandSequence(
        commands=list(commands),
        confidence=1.0,
        requires_clarification=False,
    )


def _lua(*commands) -> str:
    return _serialiser.serialise(_seq(*commands), "test")


def _gripper(state: str) -> GripperCommand:
    return GripperCommand(command_type="gripper", state=state)


def _cart(x=0.3, y=0.1, z=0.5) -> CartesianPositionCommand:
    return CartesianPositionCommand(
        command_type="cartesian_position", x=x, y=y, z=z
    )


def _condition(var="gripper_force", op="<", threshold=10.0) -> ConditionExpression:
    return ConditionExpression(variable=var, operator=op, threshold=threshold)


# ---------------------------------------------------------------------------
# Basic pass/fail
# ---------------------------------------------------------------------------

class TestPassFail:

    def test_empty_script_passes(self):
        r = run("-- just a comment")
        assert r.success
        assert r.calls == []

    def test_valid_gripper_script_passes(self):
        lua = _lua(_gripper("open"))
        r = run(lua)
        assert r.success
        assert not r.error

    def test_valid_move_script_passes(self):
        lua = _lua(_cart())
        r = run(lua)
        assert r.success

    def test_valid_joint_script_passes(self):
        cmd = JointPositionCommand(
            command_type="joint_position",
            joints=[0.0, 0.785, -1.571, 0.0, 0.785, 0.0],
        )
        lua = _lua(cmd)
        r = run(lua)
        assert r.success

    def test_syntax_error_fails(self):
        r = run("for i = 1, 3 do\n  -- unclosed loop, no 'end'")
        assert not r.success
        assert r.error is not None

    def test_unknown_robot_method_fails(self):
        # Typo: moev_to_pose is not in the mock table
        r = run("robot.moev_to_pose(0.3, 0.1, 0.5, 0.0, 0.0, 0.0)")
        assert not r.success
        assert "moev_to_pose" in r.error or "nil" in r.error.lower()

    def test_nil_arithmetic_fails(self):
        r = run("local x = nil + 1")
        assert not r.success


# ---------------------------------------------------------------------------
# Call log contents
# ---------------------------------------------------------------------------

class TestCallLog:

    def test_gripper_open_logged(self):
        r = run(_lua(_gripper("open")))
        methods = [c.method for c in r.calls]
        assert "gripper" in methods
        gripper_calls = [c for c in r.calls if c.method == "gripper" and '"open"' in c.args_str]
        assert len(gripper_calls) >= 1

    def test_move_to_pose_args(self):
        r = run(_lua(_cart(0.3, 0.1, 0.5)))
        motion = [c for c in r.calls if c.method == "move_to_pose"]
        assert len(motion) == 1
        assert "0.3" in motion[0].args_str
        assert "0.1" in motion[0].args_str
        assert "0.5" in motion[0].args_str

    def test_repeat_unrolls_correctly(self):
        """repeat N times: open, move  →  2*N user calls in the log."""
        cmd = RepeatCommand(
            command_type="repeat",
            iterations=3,
            body=[_gripper("open"), _cart()],
        )
        r = run(_lua(cmd))
        assert r.success
        opens = [c for c in r.calls if c.method == "gripper" and '"open"' in c.args_str]
        moves = [c for c in r.calls if c.method == "move_to_pose"]
        assert len(opens) == 3
        assert len(moves) == 3

    def test_rate_limit_logged(self):
        cmd = TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.1)
        r = run(_lua(cmd))
        assert r.success
        rate_calls = [c for c in r.calls if c.method == "set_tip_rate_limit"]
        assert len(rate_calls) == 1
        assert "0.1" in rate_calls[0].args_str

    def test_joint_rate_limit_logged(self):
        cmd = JointRateLimitCommand(
            command_type="joint_rate_limit", velocity=0.5, joint_index=2
        )
        r = run(_lua(cmd))
        assert r.success
        rate_calls = [c for c in r.calls if c.method == "set_joint_rate_limit"]
        assert len(rate_calls) == 1


# ---------------------------------------------------------------------------
# Infrastructure classification
# ---------------------------------------------------------------------------

class TestInfraClassification:

    def test_end_step_is_infra(self):
        r = run(_lua(_gripper("open")))
        assert r.success
        for c in r.calls:
            if c.method == "end_step":
                assert c.is_infra

    def test_get_state_is_infra(self):
        r = run(_lua(_gripper("open")))
        for c in r.calls:
            if c.method == "get_state":
                assert c.is_infra

    def test_gripper_standby_is_infra(self):
        r = run(_lua(_gripper("open")))
        standby_calls = [c for c in r.calls if c.method == "gripper" and '"standby"' in c.args_str]
        assert len(standby_calls) >= 1
        for c in standby_calls:
            assert c.is_infra

    def test_gripper_open_is_not_infra(self):
        r = run(_lua(_gripper("open")))
        open_calls = [c for c in r.calls if c.method == "gripper" and '"open"' in c.args_str]
        assert len(open_calls) >= 1
        for c in open_calls:
            assert not c.is_infra

    def test_move_to_pose_is_not_infra(self):
        r = run(_lua(_cart()))
        motion = [c for c in r.calls if c.method == "move_to_pose"]
        for c in motion:
            assert not c.is_infra

    def test_user_calls_property_excludes_infra(self):
        r = run(_lua(_gripper("open"), _cart()))
        user = r.user_calls
        for c in user:
            assert not c.is_infra
        # Must include the open and move_to_pose
        methods = {c.method for c in user}
        assert "gripper" in methods
        assert "move_to_pose" in methods


# ---------------------------------------------------------------------------
# Monitoring triple terminates
# ---------------------------------------------------------------------------

class TestMonitoringTriple:

    def test_monitoring_triple_terminates(self):
        """The repeat/until monitoring loop must exit after one iteration."""
        lua = """
robot.move_to_pose(0.3, 0.1, 0.5, 0.0, 0.0, 0.0)
repeat
    robot.end_step()
until robot.get_state("target_position_reached") == 1.0
robot.standby()
"""
        r = run(lua)
        assert r.success
        assert not r.limit_reached
        # Should have exactly 1 end_step and 1 get_state call
        end_steps = [c for c in r.calls if c.method == "end_step"]
        get_states = [c for c in r.calls if c.method == "get_state"]
        assert len(end_steps) == 1
        assert len(get_states) == 1


# ---------------------------------------------------------------------------
# Loop limit guard
# ---------------------------------------------------------------------------

class TestLoopLimit:

    def test_infinite_while_hits_limit(self):
        """A while loop whose condition is always true must be caught by the guard."""
        lua = """
while robot.get_gripper_force() < 9999.0 do
    robot.end_step()
end
"""
        r = run(lua)
        assert r.limit_reached
        # It's a structural issue, not a syntax error — success may be True
        assert r.error is None

    def test_normal_script_does_not_hit_limit(self):
        cmd = RepeatCommand(
            command_type="repeat",
            iterations=5,
            body=[_gripper("open"), _cart()],
        )
        r = run(_lua(cmd))
        assert r.success
        assert not r.limit_reached


# ---------------------------------------------------------------------------
# Unknown global (call_script) handling
# ---------------------------------------------------------------------------

class TestUnknownGlobal:

    def test_call_script_does_not_crash(self):
        """call_script invocations must be logged, not crash."""
        r = run('smoke_grasp({gripper_force = 10.0})')
        assert r.success
        script_calls = [c for c in r.calls if "<script>" in c.method]
        assert len(script_calls) == 1
        assert "smoke_grasp" in script_calls[0].method

    def test_call_script_args_formatted(self):
        r = run('pick_and_place({height = 0.3, speed = 0.1})')
        assert r.success
        sc = [c for c in r.calls if "<script>" in c.method][0]
        assert "height" in sc.args_str or "0.3" in sc.args_str


# ---------------------------------------------------------------------------
# Control flow
# ---------------------------------------------------------------------------

class TestControlFlow:

    def test_if_command_executes(self):
        cmd = IfCommand(
            command_type="if",
            condition=_condition("gripper_force", "<", 10.0),
            then_body=[_gripper("close")],
            else_body=[_gripper("open")],
        )
        r = run(_lua(cmd))
        assert r.success

    def test_nested_repeat_if(self):
        inner_if = IfCommand(
            command_type="if",
            condition=_condition("gripper_force", "<", 10.0),
            then_body=[_gripper("close")],
            else_body=[_gripper("open")],
        )
        outer = RepeatCommand(command_type="repeat", iterations=2, body=[inner_if])
        r = run(_lua(outer))
        assert r.success
        # 2 iterations × (close or open) = 2 gripper user calls
        user_grippers = [c for c in r.user_calls if c.method == "gripper"]
        assert len(user_grippers) == 2


# ---------------------------------------------------------------------------
# Real serialiser integration
# ---------------------------------------------------------------------------

class TestSerialiserIntegration:

    def test_all_primitive_commands_pass(self):
        """Every primitive command type should round-trip through the sandbox."""
        cmds = [
            _gripper("open"),
            _gripper("close"),
            _cart(0.3, 0.1, 0.5),
            JointPositionCommand(
                command_type="joint_position",
                joints=[0.0, 0.785, -1.571, 0.0, 0.785, 0.0],
            ),
            TipRateLimitCommand(command_type="tip_rate_limit", velocity=0.1),
            JointRateLimitCommand(
                command_type="joint_rate_limit", velocity=0.5, joint_index=None
            ),
        ]
        for cmd in cmds:
            lua = _lua(cmd)
            r = run(lua)
            assert r.success, f"{type(cmd).__name__} failed: {r.error}"

    def test_complex_nested_script_passes(self):
        """A realistic complex script (repeat with multi-body) passes cleanly."""
        cmd = RepeatCommand(
            command_type="repeat",
            iterations=4,
            body=[
                IfCommand(
                    command_type="if",
                    condition=_condition("gripper_force", "<", 10.0),
                    then_body=[_gripper("close")],
                    else_body=[_gripper("open")],
                ),
                _cart(0.3, 0.1, 0.5),
            ],
        )
        r = run(_lua(cmd))
        assert r.success
        assert not r.limit_reached

    def test_display_property(self):
        r = run(_lua(_gripper("open")))
        user = r.user_calls
        assert len(user) >= 1
        assert user[0].display.startswith("robot.")
