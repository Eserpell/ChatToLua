# ChatToLua — Design & Architecture Document

*Modulus Robotics · last updated 2026-03-18*

---

## 1. Scope

Convert natural language text into validated, structured Lua scripts for a 6-DOF robotic manipulator with a parallel gripper.

### Supported Commands

| Category | Commands |
|----------|----------|
| Cartesian motion | Move TCP to absolute pose (x, y, z + roll/pitch/yaw) |
| Incremental motion | Shift TCP by a delta from current pose |
| Joint motion | Move all joints to absolute angles |
| Rate limits | Set TCP velocity limit; set joint velocity limit (one or all) |
| End effector | Open gripper; close gripper |
| Control flow | `repeat N`, `while <cond>`, `until <cond>`, `if <cond> [else]`, `NOT <cond>` |
| Motion monitoring | `wait_until <cond>` — custom stop condition for an active motion |
| Saved scripts | Call a named saved script with optional parameter overrides |

### Execution Model

All motion primitives (cartesian, incremental, joint, gripper) are **non-blocking**: the command is issued to the robot controller and the Lua script continues immediately. The serialiser automatically appends a monitoring loop after every motion command:

```lua
robot.move_to_pose(...)        -- issue command (non-blocking)
repeat
    robot.end_step()           -- yield one controller tick
until robot.get_state("target_position_reached") == 1.0
robot.standby()                -- halt motion
```

If the user specifies a custom stop condition ("move forward until joint 1 reaches 50°"), the LLM emits a `wait_until` command immediately after the motion command and the serialiser uses that condition instead of the default.

### Out of Scope (v1)

- Audio / speech-to-text (add faster-whisper after v1 is stable)
- Trajectory blending
- Multi-robot coordination
- Relative motion ("move 5 cm up from current pose") — requires RobotStateStore

---

## 2. System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        USER INPUT                               │
│     Natural language text typed in the Streamlit chat UI        │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  LAYER 1: TEXT NORMALISER                          [LIGHTWEIGHT] │
│  Converts all numeric values to SI — nothing else               │
│  • Number words  →  digits  ("minus ninety" → "-90")           │
│  • degrees/deg/°  →  radians   (90° → 1.5708 rad)              │
│  • cm/mm/inches   →  metres    (30 cm → 0.3 m)                 │
│  • cm/s, mm/s, deg/s  →  m/s or rad/s                          │
│  • Newlines → spaces (mid-sentence wrapping)                    │
│  • Collapse whitespace                                          │
│  Language understanding is left entirely to the LLM             │
│  Output: same text with all values already in SI units          │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  LAYER 2: LLM COMMAND EXTRACTOR  (two passes)                   │
│                                                                 │
│  Pass 1 — Enumerate                                             │
│  • ENUMERATION_PROMPT: "list every command in order"            │
│  • Output: plain numbered list, one command per line            │
│  • max_tokens=512  (prevents early truncation of the list)      │
│  • Simple reading task → model rarely drops items               │
│                                                                 │
│  Pass 2 — Extract                                               │
│  • SYSTEM_PROMPT + numbered list → schema-constrained JSON      │
│  • Ollama: json_schema format (constrained token generation)    │
│  • Cloud: instructor library (anthropic / openai)               │
│  • Self-correction retry on schema mismatch (×3)               │
│  • max_tokens=2048  (enough for any realistic sequence)         │
│                                                                 │
│  Returns: (CommandSequence, latency_s, enumeration_text)        │
│  Model: qwen2.5:7b (local) → Claude/GPT-4o (prod)              │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  LAYER 3: SCHEMA VALIDATOR                                      │
│  Phase A — Structural (Pydantic, automatic)                     │
│    • Field types correct (float, int, Literal)                  │
│    • Required fields present                                    │
│    • Enum values in allowed set                                 │
│  Phase B — Semantic (robot-specific, config-driven)             │
│    • Joint angle within URDF limits per joint                   │
│    • Cartesian position within workspace envelope               │
│    • Rate limits within hardware-rated maximums                 │
│    • repeat iterations ≥ 1                                      │
│    • Nesting depth ≤ configured max (default 3)                 │
│  Output: PASS  /  FAIL + structured error list                  │
└─────────────────────────────────────────────────────────────────┘
                    │                    │
               [PASS]               [FAIL]
                    │                    │
                    │       ┌────────────▼──────────────┐
                    │       │  ERROR HANDLER             │
                    │       │  Log + return plain-       │
                    │       │  language reason to user   │
                    │       └────────────────────────────┘
                    ▼
┌─────────────────────────────────────────────────────────────────┐
│  LAYER 4: LUA SERIALISER                                        │
│  • Walks the CommandSequence tree recursively                   │
│  • Emits indented, human-readable Lua source code               │
│  • After every motion primitive: auto-injects monitoring triple │
│      repeat / end_step() / until <condition> / standby()        │
│    Default condition: target_position_reached == 1.0            │
│    Custom condition: taken from adjacent WaitUntilCommand       │
│  • Control flow maps 1-to-1 with Lua syntax                    │
│  • Header comment with timestamp and original user input        │
│  Output: .lua string returned to UI and script library          │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│  LAYER 5: SCRIPT LIBRARY  (optional save)                       │
│  • User names and saves a CommandSequence as a reusable script  │
│  • Infers parameters from the command tree (non-zero values,    │
│    condition thresholds, repeat counts)                         │
│  • Sanitizes parameter names to valid Lua identifiers           │
│    (e.g. joint_angle[1] → joint_angle_1)                        │
│  • Generates a Lua function with local vars for each parameter  │
│  • Persists: scripts/definitions/<name>.json                    │
│              scripts/lua/<name>.lua                             │
│  • Injects saved script signatures into LLM prompt so future    │
│    inputs can invoke them: "run grasp" or "grasp with force 15" │
└─────────────────────────────────────────────────────────────────┘
```

---

## 3. Pipeline Flow Diagram

```mermaid
flowchart TD
    A([User types command]) --> B[Layer 1: Text Normaliser\nunit conversion only\ndegrees→rad  cm→m  etc.]
    B --> P1[Layer 2 — Pass 1: Enumerate\nList every command in order\nplain numbered text · max_tokens=512]
    P1 --> P2[Layer 2 — Pass 2: Extract\nNumbered list → JSON\nschema-constrained · max_tokens=2048]
    P2 -->|Structured Pydantic object| D[Layer 3A: Structural Validator\nPydantic auto-checks]
    P2 -->|Schema mismatch| R1[self-correction retry ×3]
    R1 -->|still failing| E1([Return error to user:\nCould not parse command])
    R1 --> P2
    D -->|Types valid| E[Layer 3B: Semantic Validator\nworkspace + joint limits]
    D -->|Type / field error| Err1([Error to user:\nInvalid command structure])
    E -->|PASS| F[Layer 4: Lua Serialiser\nCommandSequence → Lua\nauto-injects monitoring triple]
    E -->|out of range| Err2([Error to user:\nValue outside safe limits])
    E -->|ambiguous| Err3([Clarification question to user])
    F --> G{Save as script?}
    G -->|Yes| H[Layer 5: Script Library\nInfer params · sanitize names\nWrite JSON + Lua function]
    G -->|No| I([Display Lua in UI])
    H --> I
```

---

## 4. Layer Details

---

### Layer 1 — Text Normaliser

#### Design Philosophy: Unit Conversion Only

Layer 1 does one thing: convert all numeric values to SI units so the LLM
receives consistent numbers regardless of how the user expressed them.

Language understanding — gripper shorthands, operator words, control flow
structure, transition phrases — is left entirely to the LLM.

#### What Layer 1 Does

| Transform | Input example | Output example |
|-----------|--------------|----------------|
| Number words → digits | `"minus ninety"` | `"-90"` |
| Degrees → radians | `"90 degrees"` | `"1.5708 rad"` |
| cm → metres | `"30 cm"` | `"0.3 m"` |
| mm → metres | `"500 mm"` | `"0.5 m"` |
| inches → metres | `"2 inches"` | `"0.0508 m"` |
| cm/s → m/s | `"10 cm/s"` | `"0.1 m/s"` |
| deg/s → rad/s | `"30 deg/s"` | `"0.5236 rad/s"` |
| Newlines → spaces | `"pitch 45\ndeg"` | `"pitch 0.785398 rad"` |
| Collapse whitespace | `"move  to  x"` | `"move to x"` |

#### What Layer 1 Does NOT Do

- Interpret language ("close it", "once done", "is larger than") — the LLM handles this
- Reorder or restructure sentences — the LLM handles this
- Expand joint aliases or gripper shorthands — the LLM handles this

---

### Layer 2 — LLM Command Extractor

#### Role

The intelligence layer. Takes SI-normalised text and returns a typed
`CommandSequence` Pydantic object plus the Pass 1 enumeration text (useful
for debugging truncation issues).

#### Why Two Passes

A single-pass approach ("text → JSON") fails on complex inputs because the
model tries to enumerate commands and produce JSON simultaneously, often
dropping items sandwiched between control-flow blocks.

- **Pass 1** is a pure reading task: list every command. Models almost never
  drop list items when enumeration is the only goal.
- **Pass 2** receives a clean ordered list and converts each item to JSON.
  No structural confusion remains.

#### Pass 1 — Enumeration Rules (key ones)

- One item per line, numbered.
- Control flow on one line: `"4. until joint 1 angle >= 0.87 rad: move forward 0.1 m"`
- A plain `"move to X"` is **one** item — the serialiser adds the monitoring loop.
- `"move X until condition"` is **two** items: motion + `"wait until <condition>"`.
  Do not add a standby item — the serialiser handles it.
- If the input contains a known script name, list it as `"call <name> with <params>"`.

#### Pass 2 — Extraction

```
System: SYSTEM_PROMPT (command schema + 37 few-shot examples)
User:   <numbered list from Pass 1>
Output: { "commands": [...], "confidence": 0.99, ... }
```

For Ollama, `response_format={"type":"json_schema","schema":...}` with
`max_tokens=2048` prevents truncated JSON on complex sequences.

For cloud providers, the `instructor` library handles schema enforcement.

#### Return Value

```python
seq, latency, enumeration = extractor.extract(normalised_text)
# enumeration is the Pass 1 output — displayed in the UI debug expander
```

#### LLM Choice

| Phase | Provider | Model |
|-------|----------|-------|
| Development | Ollama (local) | `qwen2.5:7b` or `qwen3:8b` |
| Production | Anthropic | `claude-haiku-4-5` |
| Production (complex) | Anthropic | `claude-sonnet-4-6` |

`temperature = 0.0` for both passes. Deterministic output is essential for
a safety-relevant system.

---

### Layer 3 — Schema Validator

#### Two-Phase Design

**Phase A (Pydantic structural)** runs automatically on deserialisation.

**Phase B (semantic / robot-specific)** checks physical safety:

| Check | Rule | Source |
|-------|------|--------|
| Joint angle limits | `min[i] ≤ joints[i] ≤ max[i]` | `robot_config.yaml` |
| Workspace envelope | `x_min ≤ x ≤ x_max`, same for y, z | `robot_config.yaml` |
| Tip velocity | `0 < v ≤ tip_velocity_max` | `robot_config.yaml` |
| Joint velocity | `0 < v ≤ joint_velocity_max` | `robot_config.yaml` |
| Repeat count | `iterations ≥ 1` | hard-coded |
| Nesting depth | depth ≤ `max_nesting_depth` | `robot_config.yaml` |
| Unit sanity: joint angles | `abs(angle) ≤ 2π` | hard-coded |
| Unit sanity: distances | `abs(coord) ≤ 10.0 m` | hard-coded |

The unit sanity checks catch LLM failures where degrees were not converted
(e.g. joint angle 90 instead of 1.5708).

---

### Layer 4 — Lua Serialiser

#### Monitoring Triple — Automatic Injection

Every motion primitive emits a **three-part monitoring pattern** automatically.
The LLM is never asked to generate `standby` — the serialiser owns it.

```
_serialise_commands() processes commands with look-ahead:

  For each CartesianPositionCommand, JointPositionCommand,
         MoveIncrementallyCommand, or GripperCommand:

    1. Emit the motion command
    2. If next command is WaitUntilCommand → consume it, use its condition
    3. If next command is StandbyCommand → consume it (serialiser emits its own)
    4. If no condition was consumed → use default:
         JointPositionCommand  →  target_joint_positions_reached == 1.0
         everything else       →  target_position_reached == 1.0
    5. Emit:
         repeat
             robot.end_step()
         until <condition>
    6. Emit:
         robot.standby()            (motion commands)
         robot.gripper("standby")   (gripper commands)
```

#### Command → Lua Mapping

| Command type | Lua output |
|---|---|
| `cartesian_position` | `robot.move_to_pose(x, y, z, roll, pitch, yaw)` + triple |
| `joint_position` | `robot.move_joints({j1…j6})` + triple (uses `target_joint_positions_reached`) |
| `move_incrementally` | `robot.move_incrementally(dx, dy, dz, d_roll, d_pitch, d_yaw)` + triple |
| `gripper "open"/"close"` | `robot.gripper("open"/"close")` + triple (uses `robot.gripper("standby")`) |
| `tip_rate_limit` | `robot.set_tip_rate_limit(v)` — no triple (instantaneous config) |
| `joint_rate_limit` (all) | `robot.set_joint_rate_limit(v)` — no triple |
| `joint_rate_limit` (one) | `robot.set_joint_rate_limit(v, index)` — no triple |
| `call_script` | `script_name({param=value, …})` — no triple |
| `repeat` | `for i = 1, N do … end` |
| `while` | `while <cond> do … end` |
| `until` | `repeat … until <cond>` |
| `if` / `if-else` | `if <cond> then … [else …] end` |
| `wait_until` | consumed by look-ahead; standalone: `repeat\nuntil <cond>` |
| `standby` | consumed by look-ahead; standalone: `robot.standby()` |

#### Condition → Lua Mapping

| `variable` field | Lua expression |
|---|---|
| `gripper_force` | `robot.get_gripper_force()` |
| `gripper_state` | `robot.get_gripper_state()` |
| `joint_angle[N]` | `robot.get_joint_angle(N)` |
| `tcp_x` / `tcp_y` / `tcp_z` | `robot.get_tcp_position().x` etc. |
| `target_position_reached` | `robot.get_state("target_position_reached")` |
| `target_joint_positions_reached` | `robot.get_state("target_joint_positions_reached")` |
| anything else | `robot.get_state("<variable>")` |

`negated = true` wraps the expression: `not (robot.get_gripper_force() < 10.0)`

#### Full Example

**Input:** `"move to (0,-0.2,0). Open the gripper, then move forward 0.1 until joint 1 reaches 50 degrees"`

**Normalised:** `"move to (0,-0.2,0). open the gripper, then move forward 0.1 m until joint 1 reaches 0.872665 rad"`

**LLM JSON (4 commands):**
```json
[
  {"command_type": "cartesian_position", "x": 0.0, "y": -0.2, "z": 0.0, ...},
  {"command_type": "gripper", "state": "open"},
  {"command_type": "move_incrementally", "dx": 0.1, ...},
  {"command_type": "wait_until", "condition": {"variable": "joint_angle[1]", "operator": ">=", "threshold": 0.872665}}
]
```

**Generated Lua:**
```lua
robot.move_to_pose(0.0, -0.2, 0.0, 0.0, 0.0, 0.0)
repeat
    robot.end_step()
until robot.get_state("target_position_reached") == 1.0
robot.standby()
robot.gripper("open")
repeat
    robot.end_step()
until robot.get_state("target_position_reached") == 1.0
robot.gripper("standby")
robot.move_incrementally(0.1, 0.0, 0.0, 0.0, 0.0, 0.0)
repeat
    robot.end_step()
until robot.get_joint_angle(1) >= 0.872665
robot.standby()
```

#### Robot API Contract

The serialiser calls a fixed set of functions the controller must implement:

```lua
-- Motion (non-blocking — returns immediately, controller executes async)
robot.move_to_pose(x, y, z, roll, pitch, yaw)      -- Cartesian pose (m, rad)
robot.move_joints({j1, j2, j3, j4, j5, j6})        -- Joint angles (rad)
robot.move_incrementally(dx, dy, dz, d_roll, d_pitch, d_yaw)  -- Delta pose

-- End effector
robot.gripper("open")
robot.gripper("close")
robot.gripper("standby")    -- halt gripper motion

-- Rate limits (blocking configuration, takes effect immediately)
robot.set_tip_rate_limit(v_m_per_s)
robot.set_joint_rate_limit(v_rad_per_s)              -- all joints
robot.set_joint_rate_limit(v_rad_per_s, index)       -- one joint (0-based)

-- Motion monitoring
robot.end_step()                                    -- yield one controller tick
robot.standby()                                     -- halt active motion

-- Sensor reads (used in conditions)
robot.get_gripper_force()                           -- Newtons
robot.get_gripper_state()                           -- 0=open, 1=closed
robot.get_joint_angle(index)                        -- rad, 0-based
robot.get_tcp_position()                            -- returns {x, y, z}
robot.get_state("target_position_reached")          -- 1.0 when reached
robot.get_state("target_joint_positions_reached")   -- 1.0 when reached
```

---

### Layer 5 — Script Library

#### Purpose

Allow frequently-used command sequences to be saved as named, callable scripts
with overridable parameters.

#### Save Flow

1. User runs a command sequence and sees the Lua output.
2. User clicks **Save as script**, names it, reviews/edits inferred parameters.
3. `ScriptLibrary.save(name, seq, params)` writes:
   - `scripts/definitions/<name>.json` — stores the raw command tree + parameter metadata
   - `scripts/lua/<name>.lua` — standalone Lua function with local variables

#### Parameter Inference

`ScriptLibrary.infer_parameters(seq)` walks the command tree and collects:

| Source | Parameter name |
|---|---|
| `CartesianPositionCommand` non-zero fields | `x`, `y`, `z`, `roll`, `pitch`, `yaw` |
| `MoveIncrementallyCommand` non-zero fields | `dx`, `dy`, `dz`, `d_roll`, `d_pitch`, `d_yaw` |
| `TipRateLimitCommand.velocity` | `tip_velocity` |
| `JointRateLimitCommand.velocity` | `joint_velocity` |
| `ConditionExpression.threshold` | named after `condition.variable` |
| `RepeatCommand.iterations` | `iterations` |

If the same parameter name appears with different values, a counter suffix is
added (`x`, `x_2`, `x_3`, …).

#### Parameter Name Sanitization

Condition variable names like `joint_angle[1]` are not valid Lua identifiers.
`_sanitize_lua_name()` converts them before creating `ScriptParameter.name`:

```
joint_angle[1]  →  joint_angle_1
gripper_force   →  gripper_force   (unchanged)
```

The original variable name is kept in `ScriptParameter.field` so the serialiser's
`param_map` lookup `(field, default_value) → lua_name` still works correctly.

#### Generated Lua Function

```lua
-- ChatToLua script: grasp
-- Parameters: gripper_force_1 (default: 10.0), dx (default: 0.05)

function grasp(params)
    params = params or {}
    local gripper_force_1 = params.gripper_force_1 or 10.0
    local dx = params.dx or 0.05

    robot.move_incrementally(dx, 0.0, 0.0, 0.0, 0.0, 0.0)
    repeat
        robot.end_step()
    until robot.get_state("target_position_reached") == 1.0
    robot.standby()
    robot.gripper("close")
    repeat
        robot.end_step()
    until robot.get_gripper_force() >= gripper_force_1
    robot.gripper("standby")
end
```

Callers can override any parameter:
```lua
grasp()                              -- uses defaults
grasp({gripper_force_1 = 15.0})      -- override force threshold
grasp({dx = 0.02, gripper_force_1 = 8.0})
```

#### Prompt Injection

When any scripts are saved, `signatures_for_prompt()` appends a section to the
LLM system prompt listing all available scripts:

```
=== SAVED SCRIPTS (callable with call_script) ===
  grasp(gripper_force_1=10.0, dx=0.05)
  home_position()
  test_script(y=-0.2, dx=0.1, joint_angle_1=0.872665)
```

The LLM can then recognise inputs like `"grasp with force 15"` or bare
`"test_script with y 0.4 dx 0.2"` and emit a `call_script` command.

---

## 5. Command Schema

All values stored in SI units internally. Layer 1 converts before the LLM sees input.

### 5.1 CartesianPositionCommand

```python
class CartesianPositionCommand(BaseModel):
    command_type: Literal["cartesian_position"]
    x: float            # metres
    y: float            # metres
    z: float            # metres
    roll:  float = 0.0  # radians
    pitch: float = 0.0  # radians
    yaw:   float = 0.0  # radians
```

Serialises to `robot.move_to_pose(x, y, z, roll, pitch, yaw)` + monitoring triple.

---

### 5.2 JointPositionCommand

```python
class JointPositionCommand(BaseModel):
    command_type: Literal["joint_position"]
    joints: List[float]   # radians, exactly 6 values (J1…J6)
```

Serialises to `robot.move_joints({j1, …, j6})` + triple using `target_joint_positions_reached`.

---

### 5.3 MoveIncrementallyCommand

```python
class MoveIncrementallyCommand(BaseModel):
    command_type: Literal["move_incrementally"]
    dx:      float = 0.0   # metres
    dy:      float = 0.0
    dz:      float = 0.0
    d_roll:  float = 0.0   # radians
    d_pitch: float = 0.0
    d_yaw:   float = 0.0
```

Issues a delta motion from the current TCP pose. Non-blocking.
Serialises to `robot.move_incrementally(dx, dy, dz, d_roll, d_pitch, d_yaw)` + triple.

---

### 5.4 TipRateLimitCommand

```python
class TipRateLimitCommand(BaseModel):
    command_type: Literal["tip_rate_limit"]
    velocity: float   # m/s, range (0, 2.0]
```

No monitoring triple — instantaneous configuration change.

---

### 5.5 JointRateLimitCommand

```python
class JointRateLimitCommand(BaseModel):
    command_type: Literal["joint_rate_limit"]
    velocity:    float        # rad/s, range (0, 6.28]
    joint_index: Optional[int]  # None = all joints; 0-based index otherwise
```

`"joint 1"` → `joint_index=0`.  `"all joints"` → `joint_index=None`.

---

### 5.6 GripperCommand

```python
class GripperCommand(BaseModel):
    command_type: Literal["gripper"]
    state: Literal["open", "close"]
```

Serialises to `robot.gripper("open"/"close")` + triple (uses `robot.gripper("standby")`).
The LLM never generates `"standby"` — the serialiser adds it automatically.

---

### 5.7 WaitUntilCommand

```python
class WaitUntilCommand(BaseModel):
    command_type: Literal["wait_until"]
    condition: ConditionExpression
```

Custom stop condition for the preceding motion command. Placed immediately
after the motion command in the `commands` array. Consumed by the serialiser's
look-ahead; it replaces the default `target_position_reached` condition.

Standalone (not following a motion command), serialises to:
```lua
repeat
until <condition>
```

The LLM only emits this when the user explicitly names a stop condition.

---

### 5.8 StandbyCommand

```python
class StandbyCommand(BaseModel):
    command_type: Literal["standby"]
```

Halts active motion. Normally emitted by the serialiser automatically.
If the LLM generates it after a motion command, the serialiser consumes it
and emits its own (to avoid duplication).

---

### 5.9 CallScriptCommand

```python
class CallScriptCommand(BaseModel):
    command_type: Literal["call_script"]
    script_name: str
    parameters:  Dict[str, float] = {}
```

Triggers when the user invokes a known saved script, with or without a leading
verb. All of these are equivalent:

```
"run grasp"
"grasp"
"grasp with force 15.0"
"execute test_script with y 0.4 dx 0.2 and joint_angle_1 0.59 rad"
```

Parameter names must match the script's signature exactly (case-sensitive).
Omitted parameters use the script's own defaults.

Serialises to:
```lua
grasp()                               -- no parameters
grasp({gripper_force_1 = 15.0})       -- with parameters
```

No monitoring triple — the script function handles its own execution internally.

---

### 5.10 Control Flow

```python
class RepeatCommand(BaseModel):
    command_type: Literal["repeat"]
    iterations: int              # ≥ 1
    body: List[RobotCommand]

class WhileCommand(BaseModel):
    command_type: Literal["while"]
    condition: ConditionExpression
    body: List[RobotCommand]

class UntilCommand(BaseModel):
    command_type: Literal["until"]
    condition: ConditionExpression   # loop runs UNTIL condition is TRUE
    body: List[RobotCommand]

class IfCommand(BaseModel):
    command_type: Literal["if"]
    condition: ConditionExpression
    then_body: List[RobotCommand]
    else_body: List[RobotCommand] = []
```

Motion commands inside `body` / `then_body` / `else_body` also receive the
monitoring triple, since `_serialise_commands` is called recursively.

---

### 5.11 ConditionExpression

```python
class ConditionExpression(BaseModel):
    variable:  str                                      # sensor name
    operator:  Literal["<", ">", "<=", ">=", "==", "!="]
    threshold: float                                    # SI units
    unit:      Optional[str] = None                     # documentation only
    negated:   bool = False                             # NOT prefix
```

`negated=True` wraps the Lua expression: `not (robot.get_gripper_force() < 10.0)`

---

### 5.12 CommandSequence (top-level container)

```python
class CommandSequence(BaseModel):
    commands:               List[RobotCommand]
    confidence:             float          # 0.0–1.0, LLM self-assessed
    requires_clarification: bool
    clarification_question: Optional[str]
```

If `requires_clarification` is `True`, no Lua is generated and the
clarification question is shown to the user.

---

## 6. Verification Plan

Run in order. A failure in an earlier layer means later layers cannot be trusted.

---

### V1 — Schema Self-Test (29 tests)

```bash
python -m pytest tests/test_schema.py -v
```

Checks every Pydantic model round-trips: instantiate → JSON → deserialise → identical.
Covers all 13 command types including MoveIncrementallyCommand, WaitUntilCommand, StandbyCommand, CallScriptCommand.

---

### V2 — Text Normaliser Test (37 tests)

```bash
python -m pytest tests/test_normaliser.py -v
```

| Input | Expected output |
|-------|----------------|
| `"90 degrees"` | `"1.5708 rad"` |
| `"30 cm"` | `"0.3 m"` |
| `"34 deg"` | `"0.593412 rad"` |
| `"10 cm/s"` | `"0.1 m/s"` |
| `"30 deg/s"` | `"0.5236 rad/s"` |
| `"minus 90 degrees"` | `"-1.5708 rad"` |

---

### V3 — Lua Serialiser Test (35 tests)

```bash
python -m pytest tests/test_serialiser.py -v
```

Key cases to cover with the monitoring triple:

| Input | Expected Lua |
|---|---|
| `CartesianPositionCommand(x=0.3, y=0.1, z=0.5)` | `robot.move_to_pose(...)` + `repeat/end_step/until target_position_reached/standby()` |
| `GripperCommand(state="open")` | `robot.gripper("open")` + `repeat/end_step/until target_position_reached/robot.gripper("standby")` |
| `[MoveIncrementallyCommand(dx=0.1), WaitUntilCommand(condition=joint_angle[1]>=0.87)]` | incremental move + `repeat/end_step/until get_joint_angle(1) >= 0.87/standby()` |
| `TipRateLimitCommand(velocity=0.1)` | `robot.set_tip_rate_limit(0.1)` — **no triple** |
| `CallScriptCommand(script_name="grasp")` | `grasp()` — **no triple** |

---

### V4 — Validation Boundary Test (30 tests)

```bash
python -m pytest tests/test_validator.py -v
```

---

### V5 — LLM Extraction Test (Golden Set)

```bash
python -m pytest tests/test_extraction.py -v
```

Golden set at `tests/golden_set.json`. Key categories to include:

- `cartesian_position`, `joint_position`, `move_incrementally`
- `gripper` (open/close, with and without custom condition)
- `tip_rate_limit`, `joint_rate_limit`
- `repeat`, `while`, `until`, `if`, `if-else`, NOT conditions
- motion + `wait_until` (custom stop condition)
- multi-command sequences (the truncation regression case)
- `call_script` with and without parameters, bare script name

Accuracy thresholds: ≥ 95% ready, 85–94% acceptable, < 85% investigate.

---

### V6 — End-to-End Smoke Test (28 inputs)

```bash
python tools/smoke_test.py
```

Runs 24 general inputs + 4 call_script inputs. Inspect generated `.lua` files in `output/smoke/`. Key things to verify:

- Every motion command is followed by `repeat / end_step / until / standby`
- `robot.gripper("standby")` after gripper commands, `robot.standby()` after motion
- Custom `wait_until` condition used instead of `target_position_reached` where given
- Correct indentation inside `for`, `while`, `repeat`, `if` blocks
- Script calls produce plain Lua function call syntax with no extra monitoring loop

---

## 7. File / Module Structure

```
ChatToLua/
│
├── PLAN.md                           ← this document
│
├── schema/
│   └── commands.py                   ← all Pydantic models
│
├── normaliser/
│   └── text_normaliser.py            ← unit conversion only
│
├── extraction/
│   ├── llm_extractor.py              ← two-pass extractor (Ollama + cloud)
│   └── prompts.py                    ← ENUMERATION_PROMPT + SYSTEM_PROMPT
│
├── validation/
│   └── validator.py                  ← semantic range/limit checks
│
├── serialisation/
│   └── lua_serialiser.py             ← CommandSequence → Lua
│                                       auto-injects monitoring triple
│
├── scripts/
│   ├── script_library.py             ← save/load/list named scripts; parameter inference
│   ├── definitions/                  ← <name>.json per saved script
│   └── lua/                          ← <name>.lua per saved script
│
├── positions/
│   ├── position_registry.py          ← named position save/load; multi-set; Lua variable file
│   ├── definitions/<set>/            ← <name>.json per saved position
│   └── lua/                          ← <set_name>.lua per position set
│
├── history/
│   ├── history_store.py              ← on-demand run persistence to JSON
│   └── runs/                         ← <timestamp>.json per saved run
│
├── ui/
│   ├── app.py                        ← Streamlit UI (Modulus Robotics dark theme)
│   └── editor_component/
│       ├── __init__.py
│       └── frontend/
│           └── index.html            ← custom ACE-style editor component
│
├── tests/
│   ├── test_schema.py                ← V1 (29 tests)
│   ├── test_normaliser.py            ← V2 (37 tests)
│   ├── test_serialiser.py            ← V3 (35 tests)
│   ├── test_validator.py             ← V4 (30 tests)
│   ├── test_extraction.py            ← V5 (needs Ollama running)
│   └── golden_set.json               ← reference inputs + expected outputs
│
├── tools/
│   └── smoke_test.py                 ← V6 end-to-end runner (28 inputs)
│
├── output/
│   └── smoke/                        ← smoke test .lua output files
│
└── config/
    ├── robot_config.yaml             ← joint limits, workspace, v_max
    └── llm_config.yaml               ← provider, model, temperature, retries
```

---

## 8. Configuration Reference

**`config/robot_config.yaml`**
```yaml
robot:
  joint_count: 6
  joint_names: [J1, J2, J3, J4, J5, J6]
  joint_limits_rad:
    min: [-3.14, -2.09, -2.79, -3.14, -1.92, -3.14]
    max: [ 3.14,  2.09,  2.79,  3.14,  1.92,  3.14]

workspace:
  x_min: -0.85
  x_max:  0.85
  y_min: -0.85
  y_max:  0.85
  z_min:  0.0
  z_max:  1.2

limits:
  tip_velocity_max:   2.0    # m/s
  joint_velocity_max: 6.28   # rad/s
  max_nesting_depth:  3
```

**`config/llm_config.yaml`**
```yaml
provider: ollama          # switch to 'anthropic' or 'openai' for production
model: qwen2.5:7b         # local default; alt: qwen3:8b for stronger reasoning
temperature: 0.0
max_retries: 3
timeout_s: 30
```

---

## 9. Known Limitations and Future Work

| Limitation | Status | Planned fix |
|------------|--------|-------------|
| No audio input | out of scope v1 | Add faster-whisper STT after v1 is stable |
| Incremental/relative motion ("5 cm above current") | **complete** | `MoveIncrementallyCommand` — delta sent directly to controller; no RobotStateStore needed |
| Gripper force/position control | v1 gripper is state-only | Add in v2 |
| Trajectory blending | out of scope | v3+ |
| Multi-robot coordination | out of scope | v3+ |
| `robot.end_step()` tick rate not configurable | hard-coded | Add `tick_rate_ms` to robot_config |
| Script parameter names inferred, not user-defined at extraction time | post-hoc rename in UI | Auto-name from semantic content in v2 |
| Named positions (go home) | **complete** | `positions/position_registry.py`, multi-set, prompt injection |
| Script library | **complete** | `scripts/script_library.py`, param inference, Lua functions |
| Run history persistence | **complete** | `history/history_store.py`, on-demand save, session reload |

---

## 10. Fine-Tuning Decision Framework

Short answer: **not for v1**. Use the prompting approach first.

Modern instruction-tuned LLMs already know how to fill structured schemas.
The 37 few-shot examples in the prompt replace what fine-tuning did in older approaches.

### Decision Tree

```
Run V5 golden set test
        │
        ├── Overall ≥ 90%  →  No fine-tuning needed. Improve prompt for weak categories.
        │
        ├── Overall 80–89% →  1. Add targeted few-shot examples for failing categories.
        │                     2. Try qwen3:8b instead of qwen2.5:7b.
        │                     3. If still < 90% → consider fine-tuning.
        │
        └── Overall < 80%  →  Model too small or prompt fundamentally wrong.
                               Fix prompt first. If qwen3:8b still fails → fine-tune.
```

### If Fine-Tuning Is Needed

Use the LLM outputs as training data ("teacher-student"):
1. Run Claude Sonnet on 500+ inputs to generate correct (command + Lua) pairs
2. Fine-tune a small model (Llama 3.2 1B, Phi-3 mini) on those pairs
3. Use the small model as fast path, large model as fallback

What fine-tuning cannot fix: a bad schema, a bad prompt, or structural bugs —
fix those first.
