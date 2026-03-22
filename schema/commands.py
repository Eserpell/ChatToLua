from __future__ import annotations

from typing import Annotated, Dict, List, Literal, Optional, Union
from pydantic import BaseModel, Field, model_validator


# ---------------------------------------------------------------------------
# Condition expression — used by while / until / if
# ---------------------------------------------------------------------------

class ConditionExpression(BaseModel):
    """
    Represents a boolean condition: [not] variable operator threshold
    Examples:
      gripper_force < 10.0
      not (joint_angle[0] == 1.5708)
    """
    variable: str = Field(
        description="Sensor or state variable being tested, e.g. 'gripper_force', 'joint_angle[2]'"
    )
    operator: Literal["<", ">", "<=", ">=", "==", "!="]
    threshold: float = Field(description="Comparison value in SI units (N, rad, m)")
    unit: Optional[str] = Field(
        default=None,
        description="SI unit of the threshold for documentation purposes, e.g. 'N', 'rad', 'm'"
    )
    negated: bool = Field(
        default=False,
        description="True when the condition is prefixed with NOT"
    )


# ---------------------------------------------------------------------------
# Primitive commands
# ---------------------------------------------------------------------------

class CartesianPositionCommand(BaseModel):
    """Move the tool-centre-point to an absolute pose in the robot base frame."""
    command_type: Literal["cartesian_position"]
    x: float = Field(description="Target X position in metres")
    y: float = Field(description="Target Y position in metres")
    z: float = Field(description="Target Z position in metres")
    roll:  float = Field(default=0.0, description="Rotation around X axis in radians")
    pitch: float = Field(default=0.0, description="Rotation around Y axis in radians")
    yaw:   float = Field(default=0.0, description="Rotation around Z axis in radians")
    position_name: Optional[str] = Field(
        default=None,
        description="If set, the serialiser emits table.unpack(<name>) and declares a local variable at the top of the script. Set this when the user refers to a saved named position directly (not an offset)."
    )


class JointPositionCommand(BaseModel):
    """Move all joints simultaneously to absolute angles (radians)."""
    command_type: Literal["joint_position"]
    joints: List[float] = Field(description="Target angle for each joint in radians (J1 … J6)")

    @model_validator(mode="after")
    def check_joint_count(self) -> JointPositionCommand:
        if len(self.joints) != 6:
            raise ValueError(f"Expected 6 joint values, got {len(self.joints)}")
        return self


class TipRateLimitCommand(BaseModel):
    """Set the maximum cartesian velocity of the tool-centre-point."""
    command_type: Literal["tip_rate_limit"]
    velocity: float = Field(description="Maximum tip speed in metres per second (0 < v ≤ 2.0)")


class JointRateLimitCommand(BaseModel):
    """Set the maximum angular velocity for one joint or all joints."""
    command_type: Literal["joint_rate_limit"]
    velocity: float = Field(description="Maximum joint speed in radians per second (0 < v ≤ 6.28)")
    joint_index: Optional[int] = Field(
        default=None,
        description="0-based joint index. None means apply to all joints."
    )


class GripperCommand(BaseModel):
    """Open or close the gripper.

    The serialiser automatically appends repeat/end_step/until/standby after
    every gripper action — do not generate standby from the LLM.
    """
    command_type: Literal["gripper"]
    state: Literal["open", "close"]


class MoveIncrementallyCommand(BaseModel):
    """
    Move the TCP by a delta from its current pose.
    The controller starts executing the displacement immediately and returns
    control to the script (non-blocking), so the script can poll a sensor
    and call standby() to abort the motion early if needed.
    All deltas default to 0.0; specify only the axes that should move.
    """
    command_type: Literal["move_incrementally"]
    dx:      float = Field(default=0.0, description="X displacement in metres")
    dy:      float = Field(default=0.0, description="Y displacement in metres")
    dz:      float = Field(default=0.0, description="Z displacement in metres")
    d_roll:  float = Field(default=0.0, description="Roll delta in radians")
    d_pitch: float = Field(default=0.0, description="Pitch delta in radians")
    d_yaw:   float = Field(default=0.0, description="Yaw delta in radians")


class StandbyCommand(BaseModel):
    """
    Stop any active motion and put the robot into standby (safe idle) mode.

    Use after a WaitUntilCommand that monitors a motion command:
        move_incrementally(...)       ← non-blocking: controller starts moving
        repeat until <condition>      ← WaitUntilCommand polls the sensor
        robot.standby()               ← halts the motion
    """
    command_type: Literal["standby"]


class WaitUntilCommand(BaseModel):
    """
    Busy-poll until a sensor condition becomes true.
    Serialised as Lua's  repeat  until <condition>  with an empty body.

    Always paired with a preceding motion command and a following standby:
        move_incrementally / cartesian_position / joint_position  (starts motion)
        wait_until{condition}                                      (polls)
        standby / gripper("standby")                              (halts)
    """
    command_type: Literal["wait_until"]
    condition: ConditionExpression


class CallScriptCommand(BaseModel):
    """
    Call a named saved script, optionally passing parameters.
    Serialised as a plain Lua function call: script_name({param=value, ...})
    The robot controller must have the script loaded in its environment.
    """
    command_type: Literal["call_script"]
    script_name: str = Field(description="Name of the saved script to call")
    parameters:  Dict[str, float] = Field(
        default_factory=dict,
        description="Named parameters to pass to the script (empty dict if none)"
    )


# ---------------------------------------------------------------------------
# Control flow
# Forward reference needed because bodies contain RobotCommand which is
# defined after these classes.  Resolved by model_rebuild() at the bottom.
# ---------------------------------------------------------------------------

class RepeatCommand(BaseModel):
    """Execute a sequence of commands N times."""
    command_type: Literal["repeat"]
    iterations: int = Field(ge=1, description="Number of repetitions (must be ≥ 1)")
    body: List[RobotCommand] = Field(description="Commands to repeat")


class WhileCommand(BaseModel):
    """Execute body repeatedly while the condition is true."""
    command_type: Literal["while"]
    condition: ConditionExpression
    body: List[RobotCommand]


class UntilCommand(BaseModel):
    """
    Execute body repeatedly until the condition becomes true.
    Maps directly to Lua's  repeat ... until <condition>.
    """
    command_type: Literal["until"]
    condition: ConditionExpression
    body: List[RobotCommand]


class IfCommand(BaseModel):
    """Execute then_body if condition is true, else_body otherwise."""
    command_type: Literal["if"]
    condition: ConditionExpression
    then_body: List[RobotCommand]
    else_body: List[RobotCommand] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Union type — every place that accepts "any command" uses this
# ---------------------------------------------------------------------------

RobotCommand = Annotated[
    Union[
        CartesianPositionCommand,
        JointPositionCommand,
        MoveIncrementallyCommand,
        TipRateLimitCommand,
        JointRateLimitCommand,
        GripperCommand,
        StandbyCommand,
        WaitUntilCommand,
        CallScriptCommand,
        RepeatCommand,
        WhileCommand,
        UntilCommand,
        IfCommand,
    ],
    Field(discriminator="command_type"),
]

# Resolve forward references now that RobotCommand is defined
RepeatCommand.model_rebuild()
WhileCommand.model_rebuild()
UntilCommand.model_rebuild()
IfCommand.model_rebuild()


# ---------------------------------------------------------------------------
# Top-level container returned by the LLM for every user input
# ---------------------------------------------------------------------------

class CommandSequence(BaseModel):
    """
    The full response for one user input.
    Contains an ordered list of commands plus metadata from the LLM.
    """
    commands: List[RobotCommand] = Field(default_factory=list)
    confidence: float = Field(
        default=1.0,
        description="LLM self-assessed confidence 0.0–1.0"
    )
    requires_clarification: bool = Field(
        default=False,
        description="True when the LLM cannot safely parse the input without more information"
    )
    clarification_question: Optional[str] = Field(
        default=None,
        description="Question to ask the user when requires_clarification is True"
    )
