"""
Layer 4 — Lua Serialiser

Walks a CommandSequence tree and emits a human-readable Lua script
that calls a fixed robot API (robot.*).

All motion primitives (cartesian_position, joint_position, move_incrementally,
gripper open/close) are non-blocking: the controller starts executing and the
script polls for completion.  The serialiser therefore wraps every such command
in a monitoring triple automatically:

    robot.<cmd>(...)          ← issue the command
    repeat
        robot.end_step()      ← yield one control-loop tick
    until <condition>         ← default: target_position_reached
    robot.standby()           ← halt  (robot.gripper("standby") for gripper)

If a WaitUntilCommand immediately follows the motion command in the schema,
its condition is used instead of the default.

Control-flow constructs map 1-to-1 with native Lua syntax:
  repeat N        →  for i = 1, N do ... end
  while cond      →  while cond do ... end
  until cond      →  repeat ... until cond
  if [/else] cond →  if cond then ... [else ...] end
  NOT cond        →  not (cond)
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass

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
    StandbyCommand,
    TipRateLimitCommand,
    UntilCommand,
    WaitUntilCommand,
    WhileCommand,
)

_INDENT = "    "  # 4 spaces per nesting level


class LuaSerialiser:
    """
    Converts a validated CommandSequence into a Lua source file string.

    Usage:
        lua_code = LuaSerialiser().serialise(sequence, source_input="open gripper")

    param_map (optional): maps condition variable names to Lua local variable names.
        Used when generating script function bodies so threshold literals are
        replaced by parameter variables.
        e.g. {"gripper_force": "gripper_force"} turns
             robot.get_gripper_force() < 10.0
          into
             robot.get_gripper_force() < gripper_force
    """

    def __init__(self, param_map: dict[tuple[str, float], str] | None = None):
        self._param_map: dict[tuple[str, float], str] = param_map or {}

    def serialise(self, seq: CommandSequence, source_input: str = "") -> str:
        """Return a complete Lua script as a string."""
        lines: list[str] = []

        # Header comment
        lines.append("-- ChatToLua generated script")
        if source_input:
            input_lines = source_input.strip().splitlines()
            if len(input_lines) == 1:
                lines.append(f"-- Input: {input_lines[0]}")
            else:
                lines.append("-- Input:")
                for ln in input_lines:
                    lines.append(f"--   {ln}")
        lines.append(f"-- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append("")

        # Declare named-position local variables used anywhere in this script
        named = self._collect_named_positions(seq.commands)
        if named:
            lines.append("-- Named positions")
            for name, (x, y, z, roll, pitch, yaw) in sorted(named.items()):
                lines.append(f"local {name} = {{{x}, {y}, {z}, {roll}, {pitch}, {yaw}}}")
            lines.append("")

        lines.extend(self._serialise_commands(seq.commands, depth=0))
        return "\n".join(lines) + "\n"

    def _collect_named_positions(self, commands) -> dict[str, tuple]:
        """
        Walk the command tree and return {name: (x, y, z, roll, pitch, yaw)}
        for every CartesianPositionCommand that has position_name set.
        """
        result: dict[str, tuple] = {}
        for cmd in commands:
            if isinstance(cmd, CartesianPositionCommand) and cmd.position_name:
                result[cmd.position_name] = (
                    cmd.x, cmd.y, cmd.z, cmd.roll, cmd.pitch, cmd.yaw
                )
            for attr in ("body", "then_body", "else_body"):
                if hasattr(cmd, attr):
                    result.update(self._collect_named_positions(getattr(cmd, attr)))
        return result

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    # Commands that require the monitoring triple
    _MOTION_TYPES = (CartesianPositionCommand, JointPositionCommand, MoveIncrementallyCommand)

    def _has_motion_in_body(self, commands) -> bool:
        """Return True if any top-level command in commands is a motion or gripper command.

        Used to determine whether a loop body already advances the control-loop frame
        (via the monitoring triple's end_step()) so we don't need to inject one ourselves.
        """
        return any(isinstance(cmd, (*self._MOTION_TYPES, GripperCommand)) for cmd in commands)

    def _command_comment(self, cmd) -> str | None:
        """Return a short ``-- ...`` comment describing cmd, or None."""
        if isinstance(cmd, CartesianPositionCommand):
            if cmd.position_name:
                return f"-- move to {cmd.position_name}"
            return f"-- move to pose  ({cmd.x}, {cmd.y}, {cmd.z})"
        if isinstance(cmd, JointPositionCommand):
            return "-- set joint positions"
        if isinstance(cmd, MoveIncrementallyCommand):
            pairs = [("dx", cmd.dx), ("dy", cmd.dy), ("dz", cmd.dz),
                     ("d_roll", cmd.d_roll), ("d_pitch", cmd.d_pitch), ("d_yaw", cmd.d_yaw)]
            deltas = ", ".join(f"{n}={v}" for n, v in pairs if v != 0.0)
            return f"-- move incrementally  ({deltas or 'no motion'})"
        if isinstance(cmd, GripperCommand):
            return f"-- gripper: {cmd.state}"
        if isinstance(cmd, TipRateLimitCommand):
            return f"-- tip rate limit: {cmd.velocity} m/s"
        if isinstance(cmd, JointRateLimitCommand):
            idx = f" joint {cmd.joint_index}" if cmd.joint_index is not None else " all joints"
            return f"-- joint rate limit:{idx}  {cmd.velocity} rad/s"
        if isinstance(cmd, RepeatCommand):
            return f"-- repeat {cmd.iterations} time{'s' if cmd.iterations != 1 else ''}"
        if isinstance(cmd, WhileCommand):
            return f"-- while {self._serialise_condition(cmd.condition)}"
        if isinstance(cmd, UntilCommand):
            return f"-- until {self._serialise_condition(cmd.condition)}"
        if isinstance(cmd, IfCommand):
            return f"-- if {self._serialise_condition(cmd.condition)}"
        if isinstance(cmd, CallScriptCommand):
            return f"-- call: {cmd.script_name}"
        if isinstance(cmd, WaitUntilCommand):
            return f"-- wait until {self._serialise_condition(cmd.condition)}"
        return None

    def _serialise_commands(self, commands, depth: int) -> list[str]:
        lines: list[str] = []
        i = 0
        first_block = True
        while i < len(commands):
            cmd = commands[i]
            is_motion  = isinstance(cmd, self._MOTION_TYPES)
            is_gripper = isinstance(cmd, GripperCommand)  # always open or close now

            block: list[str] = []

            if is_motion or is_gripper:
                # 1. Emit the command itself
                block.extend(self._serialise_command(cmd, depth))
                pad = _INDENT * depth

                # 2. Look ahead: consume explicit WaitUntilCommand if present
                condition_str: str | None = None
                if i + 1 < len(commands) and isinstance(commands[i + 1], WaitUntilCommand):
                    i += 1
                    condition_str = self._serialise_condition(commands[i].condition)

                # 3. Look ahead: consume explicit StandbyCommand if present
                #    (serialiser emits its own — avoid duplication)
                if i + 1 < len(commands) and isinstance(commands[i + 1], StandbyCommand):
                    i += 1

                # 4. Default condition when none provided
                if condition_str is None:
                    if isinstance(cmd, JointPositionCommand):
                        condition_str = 'robot.get_state("target_joint_positions_reached") == 1.0'
                    else:
                        condition_str = 'robot.get_state("target_position_reached") == 1.0'

                # 5. Monitoring loop
                block += [
                    f"{pad}repeat",
                    f"{pad}{_INDENT}robot.end_step()",
                    f"{pad}until {condition_str}",
                ]

                # 6. Appropriate standby
                if is_gripper:
                    block.append(f'{pad}robot.gripper("standby")')
                else:
                    block.append(f"{pad}robot.standby()")
            else:
                block.extend(self._serialise_command(cmd, depth))

            # At top level: blank-line separator + descriptive comment before each block
            if depth == 0:
                if not first_block:
                    lines.append("")
                comment = self._command_comment(cmd)
                if comment:
                    lines.append(comment)
                first_block = False

            lines.extend(block)
            i += 1
        return lines

    def _serialise_command(self, cmd, depth: int) -> list[str]:
        pad = _INDENT * depth

        if isinstance(cmd, CartesianPositionCommand):
            if cmd.position_name:
                return [f"{pad}robot.move_to_pose(table.unpack({cmd.position_name}))"]
            return [
                f"{pad}robot.move_to_pose("
                f"{self._r('x', cmd.x)}, {self._r('y', cmd.y)}, {self._r('z', cmd.z)}, "
                f"{self._r('roll', cmd.roll)}, {self._r('pitch', cmd.pitch)}, {self._r('yaw', cmd.yaw)})"
            ]

        if isinstance(cmd, JointPositionCommand):
            joints_lua = "{" + ", ".join(str(j) for j in cmd.joints) + "}"
            return [f"{pad}robot.move_joints({joints_lua})"]

        if isinstance(cmd, TipRateLimitCommand):
            return [f"{pad}robot.set_tip_rate_limit({self._r('tip_velocity', cmd.velocity)})"]

        if isinstance(cmd, JointRateLimitCommand):
            vel = self._r("joint_velocity", cmd.velocity)
            if cmd.joint_index is None:
                return [f"{pad}robot.set_joint_rate_limit({vel})"]
            return [f"{pad}robot.set_joint_rate_limit({vel}, {cmd.joint_index})"]

        if isinstance(cmd, GripperCommand):
            return [f'{pad}robot.gripper("{cmd.state}")']

        if isinstance(cmd, StandbyCommand):
            return [f"{pad}robot.standby()"]

        if isinstance(cmd, WaitUntilCommand):
            cond = self._serialise_condition(cmd.condition)
            return [f"{pad}repeat", f"{pad}{_INDENT}robot.end_step()", f"{pad}until {cond}"]

        if isinstance(cmd, MoveIncrementallyCommand):
            return [
                f"{pad}robot.move_incrementally("
                f"{self._r('dx', cmd.dx)}, {self._r('dy', cmd.dy)}, {self._r('dz', cmd.dz)}, "
                f"{self._r('d_roll', cmd.d_roll)}, {self._r('d_pitch', cmd.d_pitch)}, {self._r('d_yaw', cmd.d_yaw)})"
            ]

        if isinstance(cmd, CallScriptCommand):
            if cmd.parameters:
                params_lua = "{" + ", ".join(
                    f"{k} = {v}" for k, v in cmd.parameters.items()
                ) + "}"
                return [f"{pad}{cmd.script_name}({params_lua})"]
            return [f"{pad}{cmd.script_name}()"]

        if isinstance(cmd, RepeatCommand):
            lines = [f"{pad}for i = 1, {cmd.iterations} do"]
            lines.extend(self._serialise_commands(cmd.body, depth + 1))
            lines.append(f"{pad}end")
            return lines

        if isinstance(cmd, WhileCommand):
            cond = self._serialise_condition(cmd.condition)
            lines = [f"{pad}while {cond} do"]
            # Inject end_step() when the body has no motion/gripper commands — otherwise
            # the control-loop frame never advances and the script hangs.
            if not self._has_motion_in_body(cmd.body):
                lines.append(f"{pad}{_INDENT}robot.end_step()")
            lines.extend(self._serialise_commands(cmd.body, depth + 1))
            lines.append(f"{pad}end")
            return lines

        if isinstance(cmd, UntilCommand):
            # Lua: repeat ... until <condition>
            # Note: body comes BEFORE the condition line
            cond = self._serialise_condition(cmd.condition)
            lines = [f"{pad}repeat"]
            # Inject end_step() when the body has no motion/gripper commands — otherwise
            # the control-loop frame never advances and the script hangs.
            if not self._has_motion_in_body(cmd.body):
                lines.append(f"{pad}{_INDENT}robot.end_step()")
            lines.extend(self._serialise_commands(cmd.body, depth + 1))
            lines.append(f"{pad}until {cond}")
            return lines

        if isinstance(cmd, IfCommand):
            cond = self._serialise_condition(cmd.condition)
            lines = [f"{pad}if {cond} then"]
            lines.extend(self._serialise_commands(cmd.then_body, depth + 1))
            if cmd.else_body:
                lines.append(f"{pad}else")
                lines.extend(self._serialise_commands(cmd.else_body, depth + 1))
            lines.append(f"{pad}end")
            return lines

        raise NotImplementedError(f"No Lua serialiser for command type: {type(cmd)}")

    def _r(self, name: str, value: float) -> str:
        """Return param name if (name, value) is in param_map, else the literal."""
        return self._param_map.get((name, value), str(value))

    def _serialise_condition(self, cond: ConditionExpression) -> str:
        """
        Convert a ConditionExpression to a Lua boolean expression string.

        Examples:
          gripper_force < 10.0            →  robot.get_gripper_force() < 10.0
          NOT joint_angle[0] == 1.5708   →  not (robot.get_joint_angle(0) == 1.5708)

        If cond.variable is in param_map, the threshold literal is replaced by
        the corresponding Lua local variable name (for script function bodies).
        """
        lhs = self._variable_to_lua(cond.variable)
        rhs = self._r(cond.variable, cond.threshold)
        expr = f"{lhs} {cond.operator} {rhs}"
        if cond.negated:
            return f"not ({expr})"
        return expr

    def _variable_to_lua(self, variable: str) -> str:
        """
        Map a condition variable name to its Lua robot API call.

        Supported variables:
          gripper_force          →  robot.get_gripper_force()
          joint_angle[N]         →  robot.get_joint_angle(N)
          tcp_x / tcp_y / tcp_z  →  robot.get_tcp_position().x  etc.

        Unknown variables are passed through as-is (forward-compatible).
        """
        if variable == "gripper_force":
            return "robot.get_gripper_force()"
        if variable == "gripper_state":
            return "robot.get_gripper_state()"
        if variable == "target_position_reached":
            return 'robot.get_state("target_position_reached")'
        if variable == "target_joint_positions_reached":
            return 'robot.get_state("target_joint_positions_reached")'

        # joint_angle[N] or joint_angle_N
        import re
        m = re.match(r'joint_angle\[(\d+)\]', variable)
        if m:
            return f"robot.get_joint_angle({m.group(1)})"
        m = re.match(r'joint_angle_(\d+)', variable)
        if m:
            return f"robot.get_joint_angle({m.group(1)})"

        if variable in ("tcp_x", "tcp_y", "tcp_z"):
            axis = variable[-1]
            return f"robot.get_tcp_position().{axis}"

        # Unknown variable — call robot.get_state() as a safe fallback
        return f'robot.get_state("{variable}")'
