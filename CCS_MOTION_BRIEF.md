# Modulus Robotics — CCS & Motion Planning Brief

## 1. Purpose & Scope

This document defines the Coordination Control Software (CCS) layer, the motion planning module, and the external command interface for the Modulus Robotics platform. Together these form the top half of the onboard control stack — everything above the DCC layer defined in `CONTROL_BRIEF.md`.

The CCS is fundamentally different from the JCS and DCC. Those are **fixed-form controllers** — same algorithm every time, parameterized by the robot. The CCS is the **adaptive layer** — its behavior changes based on robot topology, task requirements, and sensor state. It is assembled from pre-validated software modules that match the hardware configuration, much like the hardware itself is assembled from catalog components.

This brief covers:
- **Motion planning module** — offline trajectory generation utilities (`src/motion/`)
- **CCS framework** — modular behavior architecture, sensor bus, multi-chain coordination
- **External command interface** — the API that Lua scripts, the Forge UI, and other external services target
- **Capability manifest** — auto-generated description of what a robot can do (hardware + software)
- **Script validation pipeline** — how generated Lua scripts are verified before execution

### What This Document Is NOT

- Not a replacement for `CONTROL_BRIEF.md` — the JCS, DCC, and bus interfaces are defined there
- Not a Lua language spec — the Lua binding is a thin wrapper over the command API defined here
- Not an RL/policy training framework — policy integration is architecturally accommodated but deferred past the MATLAB demo

---

## 2. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│  External Services                                                   │
│                                                                      │
│  ┌──────────────┐   ┌──────────────┐   ┌──────────────────────────┐ │
│  │ Forge UI     │   │ ROS2 / Joy   │   │ Voice/Chat → LLM → Lua  │ │
│  │ (browser)    │   │ (teleop)     │   │ (script generation)      │ │
│  └──────┬───────┘   └──────┬───────┘   └──────────┬───────────────┘ │
│         │                  │                       │                 │
│         │                  │              ┌────────▼────────┐       │
│         │                  │              │ Script Validator │       │
│         │                  │              │ Lua + kin/dyn sim│       │
│         │                  │              └────────┬────────┘       │
│         │                  │                       │                 │
│  ═══════╧══════════════════╧═══════════════════════╧═════════════   │
│                     Command API                                      │
│           (topology-aware, generated from manifest)                  │
│  ══════════════════════════╤═════════════════════════════════════   │
│                            │                                         │
│  ┌─────────────────────────▼───────────────────────────────────────┐│
│  │  CCS — Coordination Control Software            (~50-250 Hz)    ││
│  │                                                                  ││
│  │  ┌──────────────────────────────────────────────────────────┐   ││
│  │  │  Coordination Layer (multi-chain)                         │   ││
│  │  │  Body-level goals → per-chain targets                     │   ││
│  │  └────────────┬──────────────┬──────────────┬───────────────┘   ││
│  │               │              │              │                    ││
│  │  ┌────────────▼──┐ ┌────────▼────┐ ┌───────▼─────┐             ││
│  │  │ Chain 0       │ │ Chain 1     │ │ Chain N     │             ││
│  │  │ Behavior Mod. │ │ Behavior M. │ │ Behavior M. │             ││
│  │  └────────┬──────┘ └──────┬──────┘ └──────┬──────┘             ││
│  │           │               │               │                     ││
│  │  ┌────────▼───────────────▼───────────────▼──────────────────┐  ││
│  │  │  Sensor Bus (FTS, IMU, LIDAR, AI Camera — modular)        │  ││
│  │  └───────────────────────────────────────────────────────────┘  ││
│  └─────────────────────────────┬───────────────────────────────────┘│
│                                │                                     │
│  ┌─────────────────────────────▼───────────────────────────────────┐│
│  │  DCC — Dynamic Chain Controller               (~500 Hz-1kHz)    ││
│  │  (defined in CONTROL_BRIEF.md)                                   ││
│  └─────────────────────────────┬───────────────────────────────────┘│
│                                │                                     │
│  ┌──────┐┌──────┐┌──────┐┌──────┐┌──────┐┌──────┐  (~1 kHz)       │
│  │ JCS  ││ JCS  ││ JCS  ││ JCS  ││ JCS  ││ JCS  │                 │
│  └──────┘└──────┘└──────┘└──────┘└──────┘└──────┘                  │
│  Onboard — Real-Time / Deterministic                                 │
└─────────────────────────────────────────────────────────────────────┘

Offline / Planning:
┌──────────────────────────────────────┐
│  Motion Planning Module (src/motion/) │
│  IK, trajectory generation, sampling  │
│  → trajectory struct                  │
│  → feeds CCS tracking modes           │
│  → feeds script validation sim        │
│  → feeds Forge trajectory export      │
└──────────────────────────────────────┘
```

### Layer Summary

| Layer | Rate | Nature | Key Characteristic |
|---|---|---|---|
| **Command API** | Event-driven | Interface | Topology-aware, generated from manifest |
| **CCS** | 50–250 Hz | Adaptive framework | Assembled from modules matching hw topology |
| **DCC** | 500 Hz–1 kHz | Fixed-form controller | Impedance control, per-chain (see CONTROL_BRIEF) |
| **JCS** | 1 kHz | Fixed-form controller | Cascaded servo, per-joint (see CONTROL_BRIEF) |
| **Motion Planning** | Offline | Utility library | Trajectory generation, IK, no runtime state |

---

## 3. External Command Interface

### 3.1 Design Principles

The command API is the surface that all external services target — Lua scripts, the Forge UI, ROS2 nodes, and future integrations. It must be:

- **Topology-aware**: available commands are generated from the capability manifest. A 7-DOF arm has different commands than a quadruped.
- **LLM-targetable**: simple, consistent naming. An LLM given the manifest as context should generate correct scripts without examples.
- **Safe**: every command is validated against limits before reaching CCS. Invalid commands are rejected with structured errors.
- **Uniform**: the Forge's "move robot" button and a Lua `move_to_pose()` call hit the same underlying command path.
- **Composable**: commands can be sequenced, parallelized across chains, and conditioned on sensor state.

### 3.2 Command Levels

Commands operate at three levels, reflecting the CCS's two-tier architecture (coordinator + per-chain behaviors). The command API dispatches each command to the appropriate level automatically.

| Level | Routes To | When To Use |
|---|---|---|
| **Body** | Coordinator → decomposes into per-chain targets | Whole-robot goals: locomotion, body positioning, synchronized multi-chain tasks |
| **Chain** | Directly to per-chain behavior | Single-chain tasks: arm motion, gripper control, per-chain compliance |
| **Global** | System-wide (all chains / platform) | Emergency stop, status queries, system state |

A dual-arm robot might use body-level `synchronized_move` for bimanual tasks, plus chain-level `move_to_pose` when arms work independently. A quadruped uses body-level `walk_to` — the gait coordinator handles per-leg decomposition. The capability manifest advertises which level each command belongs to, so the LLM knows whether to specify a chain_id.

### 3.3 Command Categories

Commands are grouped by function. The available set for a given robot depends on which CCS modules are loaded (see §5.3 — SW Builder).

#### Body-Level Motion Commands

| Command | Parameters | Description |
|---|---|---|
| `walk_to` | position (x, y), heading, [speed] | Move body to position via locomotion (legged/wheeled) |
| `move_body` | pose (SE3), [speed_fraction] | Move body frame to target pose (coordinator decomposes) |
| `set_body_height` | height_m | Adjust body height (legged robots) |
| `set_gait` | gait_type | Select gait pattern ('walk', 'trot', 'crawl', ...) |
| `body_cartesian_rate` | twist (6×1), duration | Stream body-frame Cartesian velocity (coordinator decomposes per chain) |
| `synchronized_move` | {chain_id: pose} map, [speed_fraction] | Coordinated multi-chain motion to simultaneous targets |
| `follow_body_trajectory` | trajectory_id | Track a body-level trajectory (coordinator decomposes per chain) |

#### Chain-Level Motion Commands

| Command | Parameters | Description |
|---|---|---|
| `move_to_pose` | chain_id, pose (SE3), [speed_fraction] | Move chain tip to Cartesian pose |
| `move_to_joints` | chain_id, joint_positions, [speed_fraction] | Move to joint configuration |
| `follow_trajectory` | chain_id, trajectory_id | Track a pre-planned trajectory |
| `cartesian_rate` | chain_id, twist (6×1), duration | Stream Cartesian velocity for duration |
| `jog_joint` | chain_id, joint_index, velocity, duration | Jog a single joint at velocity |

#### End-Effector Commands (Chain-Level)

| Command | Parameters | Description |
|---|---|---|
| `grip` | chain_id, [force] | Close gripper with optional force limit |
| `release` | chain_id | Open gripper |
| `set_tool` | chain_id, tool_transform (SE3) | Set tool center point offset |

#### Compliance / Force Commands (Chain-Level)

| Command | Parameters | Description |
|---|---|---|
| `set_compliance` | chain_id, stiffness, damping_ratio | Set impedance parameters (DCC computes D from K, ζ, and current M(q)) |
| `set_force_limit` | chain_id, axis, force_max | Enable admittance force regulation on axis |
| `clear_force_limit` | chain_id | Disable admittance, return to position control |

#### Query Commands

| Command | Level | Returns | Description |
|---|---|---|---|
| `get_tip_pose` | Chain | chain_id → SE3 | Current tip pose |
| `get_joint_positions` | Chain | chain_id → N×1 | Current joint positions |
| `get_body_pose` | Body | → SE3 | Current body frame pose (if defined) |
| `get_force` | Chain | chain_id → 6×1 wrench | FTS reading (if equipped) |
| `get_ee_state` | Chain | chain_id → ee_state struct | End-effector state (type-specific, see below) |
| `is_moving` | Chain/Body | [chain_id] → boolean | Whether chain or body is in motion |
| `get_status` | Global | → status struct | System health, per-chain faults, mode |

**End-effector state structs** (returned by `get_ee_state`, type depends on `ee_type` from manifest):

```
gripper_state:
  .position         : double (0=closed, 1=open, fractional)
  .gripping         : boolean (object detected / force threshold met)
  .grip_force       : double (N, current grip force)

wheel_state:
  .speed            : double (rad/s, current wheel speed)
  .odometry         : double (rad, cumulative rotation)

tool_state:
  .active           : boolean (tool powered on)
  .spindle_speed    : double (rad/s, if applicable)
```

#### Global Commands

| Command | Parameters | Description |
|---|---|---|
| `stop` | [chain_id] | Controlled stop (decelerate). All chains if chain_id omitted. |
| `abort` | — | Emergency stop (immediate zero torque, all chains) |
| `set_mode` | mode_name | Switch CCS operating mode (e.g., 'manual', 'script', 'teleop') |

#### Lua Scripting: Procedural Motion & Sensor Response

Lua scripts can generate motion procedurally — computing rate commands from math or sensor data each cycle. The scripting model is **rate-space first**: tell the tip where to go *next*, not where to be across a whole path. The robot's impedance controller handles compliance naturally.

**Design philosophy:**
- Prefer rate-space commands over pre-planned position trajectories
- Use sensor triggers to switch behaviors (e.g., enable admittance on contact)
- Best-effort tracking — if the robot can't follow perfectly, impedance degrades gracefully rather than faulting
- If no solution is evident (workspace limit, obstacle), stop motion and wait for input
- Pre-planned trajectories (from external planning) for known validated motions; tracked compliantly, not rigidly

**Example — sine wave tracing (best-effort, rate-space):**
```lua
-- Trace a sine wave in rate space — DCC impedance handles compliance
local t0 = get_time()
local freq = 0.5   -- Hz
local amp = 0.02   -- 20mm amplitude in Y

while get_time() - t0 < 10.0 do
    local t = get_time() - t0
    local vx = 0.01                                     -- 10mm/s forward in X
    local vy = amp * 2 * math.pi * freq * math.cos(2 * math.pi * freq * t)
    cartesian_rate(1, {vx, vy, 0, 0, 0, 0}, 0.01)      -- 10ms burst
end
stop(1)
```

**Example — contact detection → admittance automation:**
```lua
-- Descend until contact, then switch to force-regulated surface following
cartesian_rate(1, {0, 0, -0.02, 0, 0, 0}, 10.0)   -- slow descent
wait_until_contact(1, 5.0)                           -- 5N threshold
stop(1)

-- Enable admittance to maintain contact force while sweeping laterally
set_force_limit(1, 'z', 10.0)    -- 10N normal force regulation
cartesian_rate(1, {0.01, 0, 0, 0, 0, 0}, 5.0)  -- 10mm/s lateral sweep
wait_time(5.0)
stop(1)
clear_force_limit(1)
```

**Example — reactive obstacle avoidance (future, with proximity sensor):**
```lua
-- Move toward target, redirect if obstacle detected
local target_twist = {0.02, 0, 0, 0, 0, 0}   -- 20mm/s forward

while not is_settled(1) do
    local prox = get_proximity(1)
    if prox.distance < 0.05 then
        -- Deflect perpendicular to obstacle normal
        local deflect = cross(prox.normal, {0, 0, 1})
        cartesian_rate(1, scale(deflect, 0.01), 0.01)
    else
        cartesian_rate(1, target_twist, 0.01)
    end
end
```

#### Flow Control (Lua Script Level)

| Command | Parameters | Description |
|---|---|---|
| `wait_until_settled` | [chain_id] | Block until tracking error below threshold. All chains if omitted. |
| `wait_until_contact` | chain_id, force_threshold | Block until FTS exceeds threshold |
| `wait_time` | duration_s | Block for duration |
| `parallel` | {command_list} | Execute commands on different chains/body simultaneously |

### 3.4 Command Validation

Every command passes through validation before reaching CCS:

1. **Manifest check** — is this command available for this robot? (correct chain_id, sensor present, module loaded)
2. **Cartesian capability check** (for Cartesian commands) — does this chain support Cartesian commands? If SE3 command but chain is not `se3_capable`, validate that the commanded DOFs fall within the chain's `cartesian_dof` mask. Uncontrollable DOF components in the command are treated as "don't care" — the DCC will weight them to zero.
3. **Limit check** — are parameters within joint/velocity/torque limits from the hw manifest?
4. **Reachability check** (for pose commands) — can the chain reach this pose? (quick IK feasibility, not full trajectory validation)
5. **State check** — is the robot in a state where this command is safe? (not faulted, not in emergency stop)

Failed validation returns a structured error with the failing check, expected bounds, and a human-readable message (for LLM iteration).

**Cartesian DOF handling**: Cartesian commands always use SE3 format at the API level — no reduced command variants. The chain's `cartesian_dof` mask (from hw manifest) determines which components are actively controlled vs. free. The DCC applies zero weight to uncontrollable DOFs. This keeps the command API uniform while correctly handling chains from 3-DOF to full SE3. The LLM sees the DOF mask in the manifest and can generate appropriate commands (e.g., *"Chain 1: 5-DOF, controllable: [rx, ry, x, y, z], rz free"*).

### 3.5 Script Validation Pipeline

Generated Lua scripts are verified before the robot ever receives them:

```
LLM generates Lua script
  → Standalone Lua interpreter (no hardware)
    → Command API (validation layer)
      → Kinematic or dynamic simulation
        → Success: script approved for execution
        → Failure: structured error returned to LLM for iteration
  → Iterate until validation passes
  → Approved script sent to onboard Lua interpreter for real execution
```

The motion planning module (`src/motion/`) and the control stack (CCS → DCC → JCS → plant) serve as the simulation backend for script validation. The same code that plans trajectories and runs the robot also validates scripts — no separate validation model to drift out of sync.

---

## 4. Capability Manifest

The manifest is the auto-generated description of what a specific robot can do. It is produced in two phases and serves three consumers.

### 4.1 Phase 1: Hardware Manifest

Generated from `build_robot` output. Describes physical capability.

```matlab
hw_manifest:
  .robot_id         : string (unique build identifier)
  .chains           : struct array, one per kinematic chain
    .chain_id       : integer
    .tip_body       : string
    .n_joints       : integer
    .joint_names    : cell array of strings
    .joint_limits   : N×2 (position limits, rad)
    .velocity_limits: N×1 (max speed, rad/s)
    .torque_limits  : N×1 (max torque, Nm)
    .workspace      : struct (bounding box or reach radius — approximate)
    .cartesian_dof  : 6×1 boolean [rx ry rz x y z] — independently controllable Cartesian DOFs
    .cartesian_capable : boolean — true if chain can execute Cartesian commands (n_joints >= 3 AND kinematic geometry spans >= 3 independent Cartesian DOFs)
    .se3_capable    : boolean — true if chain spans full SE3 (all 6 Cartesian DOFs independently controllable). Determined by kinematic geometry analysis, NOT by joint count alone — 6+ joints is necessary but not sufficient.
    .impedance_bounds : struct — stable impedance limits for this chain
      .K_max_rot      : double (Nm/rad) — max rotational stiffness per DOF
      .K_max_pos      : double (N/m) — max translational stiffness per DOF
      .zeta_min       : double — min damping ratio (dimensionless, typically 0.5–0.7)
      .zeta_max       : double — max damping ratio (dimensionless, typically 1.5–2.0)
  .sensors          : struct array, one per sensor
    .sensor_id      : integer
    .type           : string ('fts' | 'imu' | 'lidar' | 'camera_pose')
    .chain_id       : integer (which chain it's attached to, 0 = body)
    .frame          : string (body name in rigidBodyTree)
    .specs          : struct (type-specific: range, resolution, etc.)
  .end_effectors    : struct array
    .chain_id       : integer
    .ee_type        : string ('gripper' | 'wheel' | 'tool' | ...)
    .capabilities   : cell array ('grip', 'release', 'spin', ...)
  .payload_ratings  : struct array (per chain)
    .chain_id       : integer
    .max_payload_kg : double
    .at_reach_m     : double (reach at which rating applies)
```

### 4.2 Phase 2: Full Capability Manifest

Generated after CCS software assembly. The SW builder takes the hardware manifest, presents compatible CCS modules to the user, and after selection generates the full manifest.

```
Hardware manifest
  → SW builder presents compatible CCS modules
  → User selects modules
  → SW builder assembles CCS configuration
  → Full capability manifest generated
```

```matlab
capability_manifest:
  .hw               : hw_manifest (Phase 1, unchanged)
  .sw_modules       : cell array of loaded module names
  .commands         : struct array — available command primitives
    .name           : string ('move_to_pose', 'grip', ...)
    .category       : string ('motion', 'end_effector', 'compliance', 'query', 'flow')
    .parameters     : struct array describing each parameter
      .name         : string
      .type         : string ('SE3', 'vector', 'scalar', 'chain_id', ...)
      .required     : boolean
      .limits       : struct (min/max, valid values — from hw manifest)
      .description  : string
    .requires       : struct (what hw/sw this command needs)
      .sensor_type  : string or '' (e.g., 'fts' for force commands)
      .ee_type      : string or '' (e.g., 'gripper' for grip/release)
      .module       : string (CCS module that provides this command)
  .modes            : cell array of available CCS modes
  .description      : string (human-readable summary for LLM context)
```

### 4.3 Consumers

| Consumer | What It Uses | How |
|---|---|---|
| **LLM** | Full manifest as context prompt | Generates Lua scripts targeting available commands with correct parameters |
| **Script validator** | Command list + parameter limits | Checks scripts reference valid commands, chains, sensors before sim |
| **Forge UI** | Command list + modes | Populates available actions, sliders, buttons in browser interface |

---

## 5. CCS Framework

### 5.1 Core Architecture: Modular Behaviors

The CCS is not a monolithic controller. It is a **framework** that hosts pluggable behavior modules selected at configuration time. Each behavior module implements a specific control strategy for a chain or group of chains.

```
CCS Framework
├── Coordination Layer (body-level goals → per-chain targets)
│   └── Active coordinator module (e.g., gait, dual-arm sync, or passthrough)
├── Per-Chain Behavior Slots
│   ├── Chain 0: [selected behavior module]
│   ├── Chain 1: [selected behavior module]
│   └── Chain N: [selected behavior module]
├── Sensor Bus (modular sensor inputs)
└── Command Dispatcher (maps API commands → coordinator/behavior calls)
```

#### Behavior Module Interface

Every behavior module implements the same interface:

```matlab
function behavior = behavior_init(chain_config, behavior_params, sensors)
    % Initialize behavior state for one chain.
    %
    % Inputs:
    %   chain_config    - chain hardware config (from hw manifest)
    %   behavior_params - module-specific parameters
    %   sensors         - available sensor handles for this chain
    %
    % Outputs:
    %   behavior        - behavior state struct

function [behavior, dcc_command] = behavior_update(behavior, chain_target, ...
                                                    dcc_feedback, sensor_data, dt)
    % Run one behavior cycle for one chain.
    %
    % Inputs:
    %   behavior     - behavior state (from init or previous cycle)
    %   chain_target - from coordination layer (pose target, velocity, etc.)
    %   dcc_feedback - DCC→CCS feedback for this chain
    %   sensor_data  - current sensor readings for this chain
    %   dt           - time step (s)
    %
    % Outputs:
    %   behavior     - updated state
    %   dcc_command  - CCS→DCC command struct for this chain
```

#### Coordination Layer Interface

For multi-chain robots, a coordinator decomposes body-level goals into per-chain targets:

```matlab
function coordinator = coordinator_init(chain_configs, coordinator_params)
    % Initialize coordination state.

function [coordinator, chain_targets] = coordinator_update(coordinator, ...
                                            body_command, all_dcc_feedbacks, ...
                                            sensor_data, dt)
    % Decompose body-level command into per-chain targets.
    %
    % Inputs:
    %   body_command      - body-level goal (e.g., body trajectory sample,
    %                       or passthrough per-chain commands)
    %   all_dcc_feedbacks - array of DCC→CCS feedbacks (all chains)
    %   sensor_data       - all sensor readings
    %   dt                - time step (s)
    %
    % Outputs:
    %   coordinator       - updated state
    %   chain_targets     - struct array (one per chain), behavior-specific
```

For single-chain robots or robots where chains operate independently, the coordinator is a **passthrough** — it forwards per-chain commands directly as chain targets.

### 5.2 CCS Behavior Modules (Demo + Future)

| Module | Type | Space | Description | Demo Scope |
|---|---|---|---|---|
| `cartesian_tracking` | Per-chain | tip | Track Cartesian trajectory from motion planner | **Yes** |
| `joint_tracking` | Per-chain | joint | Track joint-space trajectory from motion planner | **Yes** |
| `cartesian_rate` | Per-chain | tip | Stream Cartesian velocity commands | **Yes** |
| `passthrough` | Per-chain | any | Forward DCC commands directly (testing, manual) | **Yes** |
| `admittance_fts` | Per-chain | tip | FTS-driven admittance overlay on position tracking | **Yes** |
| `joint_jog` | Per-chain | joint | Single-joint velocity streaming | **Yes** |
| `gait_controller` | Coordinator | — | Gait sequencing for legged robots | Future |
| `dual_arm_sync` | Coordinator | — | Synchronized bimanual coordination | Future |
| `body_leveling` | Coordinator | — | IMU-driven body pose regulation | Future |
| `policy_executor` | Per-chain or Coordinator | any | Run pre-trained policy: `action = policy(obs)` | Future (post-MATLAB) |

### 5.3 Deployment Model

The CCS is **not recompiled per robot configuration.** The CCS framework and the full library of behavior/coordinator modules ship as fixed code on every robot. What changes per configuration is a **config file** that tells the framework which modules to activate and how to wire them.

This is the same pattern as the rest of the stack:
- JCS: identical firmware on every joint, parameterized by `.mcd` metadata
- DCC: identical code, parameterized by chain config from `build_robot`
- CCS: identical framework + module library, parameterized by `ccs_config.json`

```
Ships on every robot (fixed code):
  ├── CCS framework
  │     init/update loop, output filter, collision safety, sensor bus, command dispatcher
  ├── Behavior module library
  │     cartesian_tracking, joint_tracking, cartesian_rate, passthrough,
  │     admittance_fts, joint_jog, policy_executor, ...
  └── Coordinator module library
        passthrough, gait_controller, dual_arm_sync, body_leveling, ...

Deployed per robot configuration (from SW builder):
  ├── ccs_config.json          — which modules are active, wiring, parameters
  └── capability_manifest.json — available commands (for LLM / Forge UI / validator)
```

#### Boot Sequence

```
Robot powers on
  → CCS framework reads ccs_config.json
  → Resolves module names to function handles from the on-board library
  → Initializes coordinator with coordinator_params
  → Initializes per-chain behaviors with behavior_params
  → Registers sensors from sensor_config
  → Ready to receive commands via Command API
```

No compilation, no code generation. The framework calls `behavior_init` and `behavior_update` on whichever modules the config names — identical to how `sim_runner` dispatches to `'jcs'` or `'dcc+jcs'` via a string switch today.

### 5.4 Module Catalog

The module catalog is the software equivalent of the hardware `.mcd` files. Each module declares what it is, what hardware it requires, and what commands it provides. The catalog is a static registry — adding a new module means adding an entry, not modifying the framework.

```matlab
module_catalog_entry:
  .name             : string — unique module identifier (e.g., 'cartesian_tracking')
  .type             : 'behavior' | 'coordinator'
  .description      : string — human-readable purpose

  % Hardware requirements
  .requires         : struct
    .min_dof        : integer (minimum chain DOF, 0 = any)
    .cartesian_capable : boolean (true if module needs Cartesian commands)
    .se3_capable    : boolean (true if module needs full SE3)
    .sensor_types   : cell array of required sensor types (e.g., {'fts'})
    .ee_types       : cell array of required EE types (e.g., {'gripper'})

  % Commands provided
  .commands         : cell array of command names this module handles
                      (e.g., {'move_to_pose', 'cartesian_rate', 'set_compliance'})

  % Default parameters
  .default_params   : struct — module-specific defaults (overridable in ccs_config)

  % Function handles (MATLAB demo) / plugin paths (production)
  .init_fn          : function handle — @module_init
  .update_fn        : function handle — @module_update
```

**Example entries:**

```matlab
% Cartesian tracking behavior
cartesian_tracking_entry:
  .name               = 'cartesian_tracking'
  .type               = 'behavior'
  .description        = 'Track Cartesian trajectory or single pose target'
  .requires.min_dof   = 3
  .requires.cartesian_capable = true
  .requires.se3_capable = false
  .requires.sensor_types = {}
  .requires.ee_types = {}
  .commands           = {'move_to_pose', 'follow_trajectory', 'cartesian_rate'}
  .default_params     = struct('settling_tolerance', 0.001)

% FTS admittance behavior
admittance_fts_entry:
  .name               = 'admittance_fts'
  .type               = 'behavior'
  .description        = 'FTS-driven admittance overlay on position tracking'
  .requires.min_dof   = 3
  .requires.cartesian_capable = true
  .requires.se3_capable = false
  .requires.sensor_types = {'fts'}
  .requires.ee_types = {}
  .commands           = {'set_force_limit', 'clear_force_limit'}
  .default_params     = struct('mass_virtual', 5.0, 'damping_virtual', 50.0)

% Gait coordinator (future)
gait_controller_entry:
  .name               = 'gait_controller'
  .type               = 'coordinator'
  .description        = 'Gait sequencing for legged robots'
  .requires.min_dof   = 3
  .requires.cartesian_capable = true
  .requires.se3_capable = false
  .requires.sensor_types = {'imu'}
  .requires.ee_types = {}
  .commands           = {'walk_to', 'set_gait', 'set_body_height'}
  .default_params     = struct('default_gait', 'walk')
```

### 5.5 SW Builder

The SW builder is the software analogue of the hardware assembly pipeline. It reads the hardware manifest, filters the module catalog for compatible modules, and produces the deployment config.

#### SW Builder Flow

```
Inputs:
  Hardware manifest (from build_robot)
  Module catalog (static registry of all available modules)

Process:
  1. Read hw manifest → extract chain topology, sensors, end-effectors
  2. For each chain: filter module catalog for compatible behaviors
     - Check min_dof, cartesian_capable, se3_capable against chain
     - Check sensor_types against available sensors on this chain
     - Check ee_types against end-effector on this chain
  3. Filter coordinator catalog for compatible coordinators
     - Check requirements against full robot topology
  4. Present compatible modules to user (Forge UI)
  5. User selects: one coordinator + one behavior per chain
  6. Validate combination (no conflicting commands, all required sensors present)

Outputs:
  ccs_config.json          — deployment config for CCS framework
  capability_manifest.json — full manifest including available commands
```

#### ccs_config.json

```json
{
  "coordinator": {
    "module": "passthrough",
    "params": {}
  },
  "chains": [
    {
      "chain_id": 1,
      "behavior": "cartesian_tracking",
      "params": {
        "settling_tolerance": 0.001
      }
    }
  ],
  "sensors": [
    {
      "sensor_id": 1,
      "type": "fts",
      "chain_id": 1,
      "params": {}
    }
  ],
  "rate_hz": 100,
  "output_filter": {
    "velocity_scale": 0.9,
    "acceleration_scale": 0.8,
    "position_margin": 0.05
  }
}
```

This file is the **complete specification** of a CCS instance. The CCS framework reads it at boot, resolves module names against the on-board library, and initializes. No code generation, no compilation, no custom builds.

#### Multiple Behaviors Per Chain

A chain may need more than one behavior — e.g., `cartesian_tracking` for trajectory following plus `admittance_fts` for force overlay. The config supports **behavior stacking**: an ordered list of behaviors per chain, where each behavior can augment the output of the previous one.

```json
{
  "chain_id": 1,
  "behaviors": [
    {"module": "cartesian_tracking", "role": "primary", "params": {}},
    {"module": "admittance_fts", "role": "overlay", "params": {"mass_virtual": 5.0}}
  ]
}
```

The CCS framework calls primary behaviors first, then overlay behaviors which can modify the DCC command (e.g., adding admittance corrections to the tracking reference). The output filter runs after all behaviors have contributed.

### 5.4 Sensor Bus

The sensor bus is the CCS's input channel for non-control data. It is modular — sensors are registered at init time based on the hardware manifest.

#### Sensor Bus Interface

```matlab
sensor_bus:
  .sensors          : struct array (one per sensor, from hw manifest)
  .data             : struct array (current readings, updated each cycle)
    .sensor_id      : integer
    .type           : string
    .timestamp      : double (s)
    .valid          : boolean
    .reading        : struct (type-specific)
```

#### Sensor Reading Structs

```matlab
% Force/Torque Sensor
fts_reading:
  .wrench           : 6×1 double [Fx Fy Fz Tx Ty Tz] (N, Nm)
  .frame            : string (reference frame)

% IMU (future)
imu_reading:
  .orientation      : 4×1 quaternion [w x y z]
  .angular_velocity : 3×1 (rad/s)
  .linear_accel     : 3×1 (m/s²)

% Contact/Proximity (future)
contact_reading:
  .in_contact       : boolean
  .distance         : double (m, NaN if not proximity-capable)
  .normal_force     : double (N, NaN if not force-capable)
```

**Demo scope**: FTS only. The bus architecture accommodates future sensors without structural changes — adding a sensor type means adding a reading struct and registering it at init.

### 5.5 Command Rate & Limit Enforcement

The CCS is responsible for ensuring that every command stream it sends to DCC is smooth and within achievable limits — **regardless of source**. Pre-planned trajectories, reactive rate commands, sensor-driven augmentations, and Lua procedural motion all pass through the same output filter before reaching DCC.

#### Why CCS Owns This

Pre-planned trajectories are planned within limits, but the CCS may augment any trajectory at runtime in response to sensor events (admittance correction, obstacle deflection, force regulation). These augmentations are not pre-validated and could violate rate or acceleration limits. Rather than requiring every behavior module and sensor callback to independently enforce limits, the CCS applies a single output filter on the final DCC command stream.

#### Layered Protection Model

Each control layer protects the one below it:

```
CCS (command quality)
│  Slew/rate filter on DCC command stream
│  Ensures smooth, trackable references
│  Active on ALL command sources — planned, reactive, augmented
│
├── DCC (physical protection + impedance realization)
│    Computes D = 2·ζ·√(K·M_eff(q)) from commanded (K, ζ) and current mass matrix
│    Stiffness realizability check: scales K down if commanded stiffness
│      exceeds what actuators can render at current configuration
│      (Jacobian + torque limits → max realizable Cartesian stiffness)
│    Reports realized (K, ζ) in DCC→CCS feedback for script/behavior awareness
│    Torque saturation (per-joint max_torque)
│    Soft joint limit damping (ramp near limits)
│    Singularity damping (condition number threshold)
│
└── JCS (last line of defense)
     Hard position limits (clamp to joint range)
     Hard velocity limits (clamp to max speed)
     Torque/current limits (clamp + continuous-current conditioning)
     Fault detection (overcurrent, following error)
```

#### CCS Output Filter

Applied after behavior output, before DCC command dispatch:

```
Behavior module output (raw dcc_command)
  + sensor augmentations (admittance, obstacle deflection)
  = augmented command
  → CCS output filter:
    1. Rate limiting: commanded velocity clamped to chain velocity limits
    2. Slew limiting: commanded velocity rate-of-change clamped to acceleration limits
    3. Position bounding: commanded position clamped to joint range (soft, with margin)
    4. Impedance validation: stiffness clamped to [0, K_max], damping_ratio clamped to [zeta_min, zeta_max]
    5. Collision safety (see §5.6)
  → Filtered DCC command (guaranteed smooth, within limits, collision-safe, and stable)
```

The filter is a **no-op in the nominal case** for pre-planned trajectories (they were planned within limits). It only activates when runtime augmentations push commands beyond limits. This means pre-planned trajectories execute at full planned performance — no unnecessary conservatism from the filter.

#### Filter Parameters

Sourced from the hardware manifest (joint velocity/acceleration limits) and `ccs_defaults.json`:

```
ccs_output_filter:
  .velocity_scale     : fraction of hw max velocity (default: 0.9 — 10% margin)
  .acceleration_scale : fraction of hw max accel (default: 0.8 — 20% margin)
  .position_margin    : rad from hard limit where soft clamp activates (default: 0.05)
  .impedance          : from hw manifest .impedance_bounds per chain:
    .K_max_rot        : max rotational stiffness (Nm/rad)
    .K_max_pos        : max translational stiffness (N/m)
    .zeta_min         : min damping ratio (default: 0.5)
    .zeta_max         : max damping ratio (default: 2.0)
```

### 5.6 Runtime Collision Safety

The motion planner checks trajectories at planning time against a static environment model, but the robot's actual runtime configuration may differ from the plan — admittance corrections, compliant tracking deviations, or objects that moved since planning. The CCS must perform its own collision checks every cycle.

#### Runtime Collision Checks

| Check | Data Source | Method |
|---|---|---|
| **Self-collision** | Current joint positions → FK → link poses | Pairwise distance between non-adjacent link bounding volumes |
| **Static environment (sensed)** | Sensor data (LIDAR, depth camera) + known environment model | Distance from link bounding volumes to sensed/known obstacle geometry |

Both checks run as part of the CCS output filter (step 5). They operate on the **predicted next configuration** — the configuration the robot will reach if the current DCC command executes — not just the current configuration. This gives one cycle of lead time for response.

#### Collision Response

When a collision is predicted:

```
Predicted clearance falling:
  → clearance > warning_zone:  no action (nominal)
  → clearance ≤ warning_zone:  scale velocity toward zero proportional to remaining clearance
  → clearance ≤ stop_zone:     zero velocity command, hold position
  → clearance ≤ 0:             should never reach here — stop_zone catches it
```

This is a **velocity scaling** approach, not a hard stop — the robot decelerates smoothly as it approaches an obstacle, rather than slamming to a halt. The deceleration profile is consistent with the rate/slew limits already enforced by the output filter.

#### Collision Parameters

```
ccs_collision:
  .self_collision_enabled  : boolean (default: true)
  .env_collision_enabled   : boolean (default: true if sensors available)
  .warning_zone            : double (m, default: 0.05) — begin velocity scaling
  .stop_zone               : double (m, default: 0.01) — full stop
  .check_interval          : integer (default: 1) — check every N CCS cycles (1 = every cycle)
  .bounding_volume_type    : 'capsule' | 'sphere' — per-link collision geometry (capsule preferred)
```

#### Relationship to Motion Planner Collision Checking

| Aspect | Motion Planner (§6.4) | CCS Runtime (§5.6) |
|---|---|---|
| **When** | Planning time (external) | Every CCS cycle (on-robot) |
| **Environment** | Static model provided at planning time | Sensed + known model, updated by sensors |
| **Self-collision** | Full trajectory sampled | Predicted next configuration |
| **Response to violation** | Reject trajectory, report details | Scale velocity → stop, hold position |
| **Computational cost** | Unconstrained (external compute) | Must fit within CCS cycle budget |

The planner provides the first line of defense — trajectories are checked before the robot moves. The CCS provides the runtime safety net — catching deviations from plan and environment changes.

---

## 6. Motion Planning Module

### 6.1 Purpose & Deployment

The motion planning module (`src/motion/`) is an **offline planning library** that produces trajectory structs. It has no controller state and is **not part of the onboard real-time control loop**.

#### Deployment Boundary

The motion planning module runs **exclusively in the external toolchain** — the Forge backend, the script validation environment, and development tools. The robot does not run the full planning stack. This is a deliberate architectural boundary:

| Environment | What Runs | What Doesn't |
|---|---|---|
| **External** (Forge, validator, dev) | `solve_ik_waypoints`, `plan_joint_trajectory`, `plan_cartesian_trajectory`, `sample_trajectory` | — |
| **On-robot** (CCS) | `sample_trajectory` (lightweight interpolation of pre-computed data) | `solve_ik_waypoints`, `plan_*_trajectory` |

**Rationale**: Trajectory planning and IK solving run externally where compute is unconstrained and results can be validated before the robot moves. The on-robot CCS operates primarily in **rate space** — commanding velocities reactively — or plays back pre-computed trajectories via `sample_trajectory`. This keeps the onboard compute lean and the real-time loop deterministic.

#### On-Robot Motion: Rate-Space First

The primary on-robot motion model is **rate-space commands**, not pre-planned position trajectories. The DCC's impedance controller makes this natural — command a twist, and the robot compliantly moves in that direction. If it can't (workspace limit, obstacle, overload), impedance degrades gracefully rather than faulting.

On-robot motion capabilities:
- `cartesian_rate` → CCS streams twist commands to DCC tip-space, no trajectory needed
- `jog_joint` → CCS streams joint velocity to DCC joint-space, no trajectory needed
- `move_to_pose` → CCS behavior generates a simple ramp from current pose to target (two-point, trapezoidal — computed internally, not via motion module)
- `move_to_joints` → same, in joint space
- `follow_trajectory` → CCS plays back pre-computed trajectory via `sample_trajectory`
- **Lua procedural motion** → scripts compute rate commands each cycle from math or sensor data (see §3.3 — Lua Scripting)

Sensor-reactive behaviors (admittance on contact, obstacle deflection, force regulation) are composed from rate-space commands and behavior triggers — not from re-planning trajectories.

#### Pre-Planned Trajectories (Off-Robot)

When a validated, repeatable path is needed (known pick-and-place, scripted demo, calibration sequence), trajectories are computed and validated externally, then delivered to the robot:

```
Off-robot (Forge / validator):
  LLM or user defines task
  → Motion planning module: IK + trajectory generation
  → Trajectory struct (pre-computed)
  → Validated via sim (full CCS+DCC+JCS+plant)
  → Bundled with Lua script

On-robot:
  Lua script calls follow_trajectory(trajectory_id)
  → CCS loads pre-computed trajectory from bundle
  → CCS tracking behavior calls sample_trajectory(traj, t) each cycle
  → Sampled reference → DCC command (tracked compliantly, not rigidly)
```

Even pre-planned trajectories are tracked through the DCC impedance controller — the robot follows the reference compliantly. If disturbances push it off-path, impedance provides natural recovery rather than hard faulting.

#### Trajectory Registry

Pre-computed trajectories are stored in a **trajectory registry** — a simple keyed store accessible to the command API and CCS behaviors:

```matlab
trajectory_registry:
  .trajectories     : containers.Map (trajectory_id → trajectory struct)
  .add(traj)        : register a trajectory, returns trajectory_id
  .get(id)          : retrieve trajectory by id
  .remove(id)       : remove trajectory (after execution or discard)
  .list()           : list registered trajectory ids
```

The registry is populated:
- **Off-robot**: by the script validation pipeline, which bundles computed trajectories with the validated script
- **On-robot**: loaded from the script bundle at script start; cleared after script completion
- **Demo/dev**: directly from MATLAB workspace for testing

#### Consumers

| Consumer | What It Uses | Where |
|---|---|---|
| **Script validator** | Full planning stack — plans trajectories, runs sim to verify | External |
| **Forge** | Planning stack + trajectory JSON export for browser playback | External |
| **Validation** | `solve_ik_waypoints` for path-aware reachability checking | External |
| **CCS** | `sample_trajectory` only — interpolates pre-computed data | On-robot |

### 6.2 Trajectory Struct

The trajectory struct is the shared currency between motion planning and trajectory tracking. It is a **plan**, not a command stream — it encodes the intended path and timing, and is sampled at runtime by CCS behaviors.

```matlab
trajectory:
  .id               : string (unique identifier, for follow_trajectory command)
  .type             : 'joint' | 'cartesian'
  .chain_id         : integer (which chain this trajectory is for)
  .n_dof            : integer (number of joints in chain)
  .n_waypoints      : integer

  % Timing
  .t_via            : K×1 double — arrival time at each waypoint (s)
  .t_total          : double — total trajectory duration (s)

  % Waypoint data (joint-space)
  .q_via            : K×N double — waypoint joint positions (rad)
  .qdot_via         : K×N double — waypoint joint velocities (rad/s, typically 0 at endpoints)

  % Waypoint data (Cartesian)
  .T_via            : K×1 cell of 4×4 SE3 — waypoint tip poses
  .twist_via        : K×6 double — waypoint tip twists (rad/s, m/s)

  % Interpolation parameters
  .method           : 'trapezoidal' | 'cubic' | 'quintic'
  .vel_limits       : N×1 double — max joint velocities (rad/s)
  .accel_limits     : N×1 double — max joint accelerations (rad/s²)
  .twist_limit      : double or 6×1 — max tip speed (for Cartesian)

  % Impedance schedule (optional — per-segment overrides)
  .impedance        : K×1 struct array (optional)
    .stiffness      : matrix (6×6 or N×N)
    .damping_ratio  : scalar or matrix (6×6 or N×N) — DCC computes D from K, ζ, M(q)

  % Metadata
  .source           : string ('ik_planned' | 'user_defined' | 'recorded')
  .created          : string (ISO timestamp)
```

### 6.3 Function Signatures

> **Deployment note**: `solve_ik_waypoints`, `plan_joint_trajectory`, and `plan_cartesian_trajectory` run in the external toolchain only. `sample_trajectory` deploys both externally (for validation) and on-robot (for CCS trajectory playback).

#### solve_ik_waypoints.m — *External only*

Converts tip-space pose waypoints to joint-space configurations using RST `inverseKinematics`. Each solution seeds the next for configuration continuity.

```matlab
function [q_waypoints, ik_report] = solve_ik_waypoints(robot_tree, chain_config, T_waypoints, options)
    % Solve IK for a sequence of tip-space poses.
    %
    % Inputs:
    %   robot_tree    - rigidBodyTree
    %   chain_config  - chain config struct (joint_names, tip_body, joint limits)
    %   T_waypoints   - K×1 cell of 4×4 SE3 target poses
    %   options       - struct (optional):
    %     .q_seed       : N×1 initial seed (default: home config)
    %     .weights      : 6×1 IK solver weights [orient; position] (default: [1 1 1 1 1 1])
    %     .tolerance    : scalar position tolerance (m, default: 1e-4)
    %
    % Outputs:
    %   q_waypoints   - K×N joint configurations (rad)
    %   ik_report     - struct:
    %     .success      : K×1 boolean — IK converged at each waypoint
    %     .residuals    : K×1 double — position error norm at each solution
    %     .iterations   : K×1 integer — solver iterations per waypoint
```

#### plan_joint_trajectory.m — *External only*

Generates a time-parameterized joint-space trajectory through waypoints, respecting velocity and acceleration limits.

```matlab
function traj = plan_joint_trajectory(q_waypoints, options)
    % Plan a joint-space trajectory through waypoints.
    %
    % Inputs:
    %   q_waypoints   - K×N joint positions at waypoints (rad)
    %   options       - struct:
    %     .vel_limits   : N×1 max joint velocities (rad/s)
    %     .accel_limits : N×1 max joint accelerations (rad/s²)
    %     .method       : 'trapezoidal' (default) | 'cubic' | 'quintic'
    %     .t_dwell      : K×1 dwell times at each waypoint (s, default: 0)
    %     .chain_id     : integer (for trajectory struct metadata)
    %
    % Outputs:
    %   traj          - trajectory struct (see §6.2)
```

#### plan_cartesian_trajectory.m — *External only*

Generates a time-parameterized Cartesian trajectory through tip-space pose waypoints. Position interpolation is linear; orientation interpolation is SLERP.

```matlab
function traj = plan_cartesian_trajectory(T_waypoints, options)
    % Plan a Cartesian trajectory through tip-space poses.
    %
    % Inputs:
    %   T_waypoints   - K×1 cell of 4×4 SE3 waypoint poses
    %   options       - struct:
    %     .twist_limit  : scalar or 6×1 max tip speed (m/s, rad/s)
    %     .method       : 'trapezoidal' (default) | 'cubic'
    %     .t_dwell      : K×1 dwell times at each waypoint (s, default: 0)
    %     .chain_id     : integer
    %     .n_dof        : integer (for trajectory struct)
    %
    % Outputs:
    %   traj          - trajectory struct (see §6.2), type = 'cartesian'
```

#### sample_trajectory.m — *External + On-robot*

Evaluates a trajectory struct at an arbitrary time. This is the function CCS behavior modules call each cycle. Lightweight — pure interpolation math, no IK or optimization.

```matlab
function [ref, status] = sample_trajectory(traj, t)
    % Sample trajectory at time t.
    %
    % Inputs:
    %   traj    - trajectory struct
    %   t       - query time (s). Clamped to [0, t_total].
    %
    % Outputs:
    %   ref     - reference struct:
    %     For joint trajectories:
    %       .q        : N×1 position (rad)
    %       .qdot     : N×1 velocity (rad/s)
    %     For Cartesian trajectories:
    %       .T        : 4×4 SE3 pose
    %       .twist    : 6×1 twist (rad/s, m/s)
    %     Both:
    %       .impedance : struct (stiffness, damping_ratio) if scheduled, else empty
    %
    %   status  - struct:
    %     .phase      : 'active' | 'complete' | 'dwelling'
    %     .progress   : double 0–1 (fraction of total duration)
    %     .segment    : integer (current segment index)
```

### 6.4 Collision Avoidance

The motion planning module handles collision avoidance for **known, static** geometry. Dynamic obstacles sensed at runtime are handled by CCS behaviors (see note below).

#### Collision Scope

| Collision Type | Handled By | When | Source |
|---|---|---|---|
| **Self-collision** | Motion planner (external) | Planning time | Robot geometry from `rigidBodyTree` |
| **Static environment** | Motion planner (external) | Planning time | Environment model (workspace geometry) |
| **Dynamic obstacles** | CCS behavior (runtime) | Execution time | Proximity / LIDAR / vision sensors |

**Dynamic obstacle avoidance is NOT a planning module concern.** The environment changes, objects move, sensor data updates. Runtime collision avoidance is a reactive, sensor-driven CCS behavior — same pattern as admittance. A proximity sensor detects an obstacle, the CCS behavior deflects the rate command or stops motion. The planning module assumes the static environment model is accurate at planning time.

#### Environment Model

The planner accepts an optional environment model describing static collision geometry in the workspace:

```matlab
environment:
  .bodies           : struct array — collision bodies in world frame
    .name           : string (identifier, e.g., 'table', 'fixture_1')
    .type           : 'box' | 'cylinder' | 'sphere' | 'mesh'
    .pose           : 4×4 SE3 (body frame in world)
    .params         : struct (type-specific):
      box:      .size [x y z] (m)
      cylinder: .radius (m), .height (m)
      sphere:   .radius (m)
      mesh:     .vertices (Mx3), .faces (Fx3)
  .safety_margin    : double (m) — minimum clearance from all obstacles (default: 0.02)
```

The environment model is provided by the Forge (workspace editor), loaded from a config file, or constructed programmatically. It is static — updating it requires re-planning.

#### Collision-Free Planning

The motion planner produces **collision-free trajectories**. It takes a task (start, goal, waypoints), the robot model, and the environment, and returns a trajectory that avoids both self-collision and static obstacles — or reports failure if no collision-free path can be found.

This is one integrated responsibility, not a split between "path planning" and "trajectory planning." Whether the planner internally uses straight-line interpolation with collision checking, RRT-based search, or optimization is an implementation detail. The contract is: give me a collision-free, time-parameterized, limit-respecting trajectory.

The planner validates the **full interpolated path** — not just waypoints. Collision can occur between waypoints, so the trajectory is sampled at regular intervals and checked at each sample:

1. **Forward kinematics** at each sample → body poses for all links
2. **Self-collision**: pairwise distances between non-adjacent link bounding volumes
3. **Environment collision**: distances between all link bounding volumes and environment bodies
4. If violation detected: attempt re-routing or report failure

For joint-space trajectories, FK at each sample gives body poses directly. For Cartesian trajectories, the planner needs the robot model to resolve full-body geometry (tip pose alone isn't sufficient for collision checking).

#### Planning Output

The collision report is part of every trajectory:

```matlab
traj.collision_report:
  .checked          : boolean — true if collision checking was performed
  .clear            : boolean — true if trajectory is collision-free
  .n_samples        : integer — number of configurations checked
  .min_clearance    : double (m) — smallest distance to any obstacle along path
  .closest_pair     : struct — {body_a, body_b, distance, sample_index}
```

#### Planning Function Parameters

`plan_joint_trajectory` and `plan_cartesian_trajectory` accept environment and collision options:

```matlab
options.robot_tree   : rigidBodyTree (required for collision checking)
options.environment  : environment struct (optional — if omitted, no environment collision check)
options.check_self_collision : boolean (default: true if robot_tree provided)
options.collision_samples_per_seg : integer (default: 10 — samples per segment for collision check)
options.safety_margin : double (m, default: from environment struct or 0.02)
```

### 6.5 Relationship to Existing Code

The motion module is new code, but it connects to existing infrastructure:

| Existing | Connection |
|---|---|
| `validate_config.m` reachability check | Could use `solve_ik_waypoints` for path-aware validation (external, future enhancement) |
| `sim_logger('export')` trajectory JSON | Trajectory struct can be exported in the same JSON format for Forge playback |
| `sim_runner` command_fn | CCS trajectory tracking (via `sample_trajectory`) replaces hand-coded command_fn closures |
| RST `inverseKinematics` | Used by `solve_ik_waypoints` (external only) — no custom IK solver needed |
| RST `trapveltraj` / `rottraj` | May be used internally by trajectory planners (external only) where appropriate |
| CCS behavior modules | Simple reactive motions (current → target) computed internally, not via motion module |

---

## 7. CCS Controller

### 7.1 Public API

The CCS follows the same action-dispatched pattern as JCS and DCC:

```matlab
function ccs = ccs_init(robot_struct, chain_configs, ccs_config)
    % Initialize CCS state.
    %
    % Inputs:
    %   robot_struct  - struct from build_robot()
    %   chain_configs - array of chain config structs (same as DCC input)
    %   ccs_config    - CCS configuration struct:
    %     .coordinator      : string — coordinator module name ('passthrough', ...)
    %     .coordinator_params : struct — coordinator-specific params
    %     .behaviors        : cell array of behavior module names (one per chain)
    %     .behavior_params  : cell array of behavior param structs (one per chain)
    %     .sensor_config    : struct array — sensor bus configuration
    %     .rate_hz          : CCS update rate (Hz, default: 100)
    %
    % Outputs:
    %   ccs           - CCS state struct:
    %     .coordinator  — coordinator state
    %     .behaviors    — cell array of per-chain behavior states
    %     .sensor_bus   — sensor bus state
    %     .config       — immutable CCS config
    %     .manifest     — full capability manifest

function [ccs, dcc_commands] = ccs_update(ccs, dcc_feedbacks, external_input, dt)
    % Run one CCS cycle.
    %
    % Inputs:
    %   ccs             - CCS state struct
    %   dcc_feedbacks   - array of DCC→CCS feedback structs (one per chain)
    %   external_input  - struct:
    %     .command        : current command from Command API (or empty)
    %     .sensor_data    : struct array of current sensor readings
    %   dt              - time step (s)
    %
    % Outputs:
    %   ccs             - updated CCS state
    %   dcc_commands    - array of CCS→DCC command structs (one per chain)
```

### 7.2 CCS Update Flow

```
ccs_update(ccs, dcc_feedbacks, external_input, dt)
  │
  ├── 1. Update sensor bus with new readings
  │
  ├── 2. Process command (if new command from API)
  │      → Validate against manifest
  │      → Dispatch to coordinator or behavior (load trajectory, set mode, etc.)
  │
  ├── 3. Coordinator update
  │      coordinator_update(body_command, all_dcc_feedbacks, sensor_data, dt)
  │      → chain_targets (one per chain)
  │
  ├── 4. Per-chain behavior update
  │      for each chain:
  │        behavior_update(chain_target, chain_dcc_feedback, chain_sensors, dt)
  │        → raw dcc_command for this chain
  │
  ├── 5. Output filter (§5.5) + collision safety (§5.6)
  │      for each chain:
  │        Apply rate/slew/position/impedance limits to dcc_command
  │        Predict next configuration, check self-collision + environment collision
  │        Scale velocity if approaching collision boundary
  │        → filtered dcc_command (guaranteed smooth, within limits, collision-safe)
  │
  └── 6. Return updated ccs + filtered dcc_commands array
```

### 7.3 CCS Configuration

`src/control/config/ccs_defaults.json`:

```json
{
  "rate_hz": 100,
  "rate_hz_desc": "CCS update rate in Hz. Determines sim_runner CCS rate divider.",

  "default_coordinator": "passthrough",
  "default_coordinator_desc": "Coordinator module when no multi-chain coordination is needed.",

  "cartesian_tracking": {
    "settling_tolerance": 0.001,
    "settling_tolerance_unit": "m",
    "settling_tolerance_desc": "Position error norm below which chain is considered settled.",
    "default_stiffness_rot": 50,
    "default_stiffness_rot_unit": "Nm/rad",
    "default_stiffness_pos": 2000,
    "default_stiffness_pos_unit": "N/m",
    "default_damping_ratio": 0.7,
    "default_damping_ratio_unit": "dimensionless",
    "default_damping_ratio_desc": "Default damping ratio (zeta). DCC computes D = 2*zeta*sqrt(K*M_eff(q)) each cycle from current configuration."
  },

  "joint_tracking": {
    "settling_tolerance": 0.005,
    "settling_tolerance_unit": "rad",
    "settling_tolerance_desc": "Joint error norm below which chain is considered settled."
  },

  "admittance_fts": {
    "mass_virtual": 5.0,
    "mass_virtual_unit": "kg",
    "mass_virtual_desc": "Virtual mass for admittance controller. Larger = slower response to force.",
    "damping_virtual": 50.0,
    "damping_virtual_unit": "N*s/m",
    "damping_virtual_desc": "Virtual damping for admittance controller.",
    "force_deadband": 2.0,
    "force_deadband_unit": "N",
    "force_deadband_desc": "Force below which admittance controller does not respond."
  }
}
```

---

## 8. sim_runner Integration

### 8.1 New Controller Tier: `'ccs+dcc+jcs'`

`sim_runner` gains a fourth controller tier that includes the CCS in the multi-rate loop:

```matlab
scenario.controller = 'ccs+dcc+jcs'
scenario.ccs_params = struct(...)   % CCS configuration
  .ccs_config       — CCS config struct (§7.1)
  .robot_struct     — build_robot output
scenario.ccs_rate_div = 10          % CCS rate divider (default: 10 → 100 Hz at dt=0.001)
```

### 8.2 Updated Time Loop

```
every cycle (1 kHz):
  - JCS update: all joints
  - Plant update: dynamics integration

every dcc_rate_div cycles (500 Hz–1 kHz):
  - DCC update: all chains → JCS commands

every ccs_rate_div cycles (50–250 Hz):
  - Read sensors
  - CCS update: coordinator + behaviors → DCC commands
```

### 8.3 CCS Telemetry

CCS signals flow through `sim_logger` via the same signal-packing path as JCS/DCC:

| Signal Group | Signals | Per-Chain |
|---|---|---|
| `ccs` | `ccs_mode`, `traj_progress`, `traj_phase` | Yes |
| `ccs_tracking` | `tracking_error_pos`, `tracking_error_rot` | Yes |
| `ccs_force` | `fts_wrench` (6 components), `admittance_correction` (6) | Yes (if FTS) |

---

## 9. Implementation Phases

### Phase M1: Motion Planning Module (`src/motion/`)

**Scope**: Core trajectory generation utilities.

- `solve_ik_waypoints.m` — RST-based, seeded, limit-aware
- `plan_joint_trajectory.m` — trapezoidal velocity profile, vel/accel limited, collision-aware
- `plan_cartesian_trajectory.m` — linear + SLERP, twist limited, collision-aware
- `sample_trajectory.m` — trajectory evaluation at arbitrary time
- `export_trajectory.m` — export trajectory struct to JSON (compatible with Forge playback tab and `sim_logger('export')` format)
- `plot_trajectory.m` — MATLAB visualization: joint profiles (q, qdot vs time), 3D tip path, collision clearance profile, waypoint markers
- `src/motion/config/motion_defaults.json` — default vel/accel limits, collision safety margin
- Tests: IK waypoint solving, joint trajectory generation + limit compliance, Cartesian trajectory, sampling accuracy, collision checking, export round-trip, edge cases (single waypoint, zero dwell, at-limit velocities)

**Visualization**: Planned trajectories must be reviewable before execution. `plot_trajectory` provides MATLAB-side visualization during development. `export_trajectory` produces JSON that the Forge playback tab can load directly — same format, same viewer, but showing the *planned* path rather than a *recorded* simulation. This lets users preview trajectories in 3D in the browser before deploying to the robot.

**Environment in viewer**: The exported trajectory JSON should include an optional `environment` section containing the static collision bodies (boxes, cylinders, spheres with pose, dimensions, and display color). The Three.js viewer already has the primitives needed (`BoxGeometry`, `CylinderGeometry`, `SphereGeometry`) — rendering collision bodies as semi-transparent overlays in the scene is a minor viewer enhancement. This gives users a clear picture of the planned path relative to obstacles.

**Environment round-trip**: The Forge viewer should also support the reverse — users place and arrange collision bodies in the 3D scene (drag, resize, position primitives), then export the environment as JSON matching the environment model struct (§6.4). This exported environment feeds directly into the motion planner for collision-free trajectory planning. The full workflow: design workspace in Forge → export environment → plan trajectory → export trajectory + environment back to Forge for preview. One shared format, both directions.

**No CCS dependency** — motion module is standalone and testable in isolation.

### Phase M2: CCS Framework + Tracking Modes

**Scope**: CCS controller with trajectory tracking.

- `ccs_controller.m` — framework: init/update, coordinator dispatch, behavior dispatch
- `passthrough` coordinator (single-chain, no coordination logic)
- `cartesian_tracking` behavior module
- `joint_tracking` behavior module
- `cartesian_rate` behavior module
- `passthrough` behavior module (direct DCC command forwarding)
- `joint_jog` behavior module
- `ccs_defaults.json`
- `sim_runner` updated with `'ccs+dcc+jcs'` tier + CCS rate divider
- CCS telemetry signals in `sim_logger`
- Tests: each behavior mode, CCS+DCC+JCS end-to-end sim, multi-rate timing, mode switching

### Phase M3: FTS Admittance

**Scope**: Force-sensor-driven compliance overlay.

- Sensor bus implementation (FTS only)
- `admittance_fts` behavior module — virtual mass-damper driven by FTS wrench, overlays position correction on tracking reference
- Simulated FTS in plant (contact force estimation or injected wrench)
- Tests: admittance response to applied force, force regulation to setpoint, interaction with trajectory tracking
- Demo: arm contacts surface, regulates to force setpoint while tracking lateral motion

### Phase M4: Command API + Hardware Manifest

**Scope**: External command interface and manifest generation.

- Hardware manifest generation from `build_robot` output
- Command API validation layer
- Command dispatch to CCS (command → mode/trajectory loading → behavior activation)
- Full capability manifest generation (hw manifest + loaded CCS modules)
- Tests: manifest generation for known configs, command validation (accept valid, reject invalid), command execution through full stack

**Note**: The Lua interpreter and SW builder are separate efforts that consume these interfaces. Phase M4 defines the MATLAB-side contract they target.

### Phase M5: Multi-Chain Coordination (Future)

- Coordinator module interface (beyond passthrough)
- Gait controller prototype
- Body-level trajectory decomposition
- Multi-chain synchronization primitives

### Phase M6: Policy Framework (Future — Post-MATLAB)

- Policy executor behavior module
- Observation/action space definitions
- Pre-trained policy loading and execution
- Training pipeline integration

---

## 10. Forge Interface Notes

The motion module and CCS are designed to be wrappable for the Forge:

| MATLAB Component | Forge Integration Path |
|---|---|
| `solve_ik_waypoints` | Python wrapper or port → Forge "plan motion" endpoint |
| `plan_*_trajectory` | Python wrapper → Forge trajectory editor |
| Trajectory struct | JSON export (same format as `sim_logger('export')`) → Forge playback |
| Capability manifest | JSON → Forge UI populates available commands/modes |
| Command API | REST/WebSocket endpoints wrapping the same command semantics |
| CCS config | Forge SW builder UI selects modules, generates CCS config JSON |

The key principle: **the Forge wraps the same interfaces, it does not implement parallel logic.** Kinematics, trajectory math, and control live in one place. The Forge is a UI layer.

---

## 11. Relationship to Production Architecture

| MATLAB Demo | Production Equivalent |
|---|---|
| `src/motion/*.m` | Python motion planning service (MoveIt 2 or custom) |
| `ccs_controller.m` (framework) | C++/Python on main compute (non-RT partition) |
| Behavior modules (`.m` files) | Dynamically loaded behavior plugins (shared libraries or Python modules) |
| Sensor bus (struct-based) | Shared memory / internal bus (onboard, not ROS2 — ROS2 is external services only) |
| Command API (function calls) | Onboard API (Lua interpreter calls directly); external services (Forge, teleoperation) via gRPC or similar — not ROS2 |
| Capability manifest (struct) | JSON/protobuf served by Forge backend |
| Lua interpreter | Embedded Lua (LuaJIT) on main compute |
| Script validation pipeline | Cloud-based or Forge-hosted simulation service |
| SW builder (config assembly) | Forge backend service |

---

## 12. DCC Bus Interface Changes Implied by This Brief

This brief implies several changes to the CCS↔DCC bus interface defined in `CONTROL_BRIEF.md`. These should be formalized as an ADR when implementation begins.

### CCS → DCC Command Bus Changes

| Field | Current (CONTROL_BRIEF) | Proposed | Reason |
|---|---|---|---|
| `stiffness` | 6×6 or N×N matrix | No change | — |
| `damping` | 6×6 or N×N matrix | **Replace with `damping_ratio`**: scalar or 6×6 or N×N | DCC computes D = 2·ζ·√(K·M_eff(q)) from current configuration. Guarantees physical consistency across all arm poses. |

### DCC → CCS Feedback Bus Changes

| Field | Current (CONTROL_BRIEF) | Proposed | Reason |
|---|---|---|---|
| (new) `realized_stiffness` | — | 6×6 or N×N matrix | Actual stiffness DCC can render at current configuration. May be less than commanded K if actuator torque limits prevent full realization. |

| (new) `stiffness_limited` | — | boolean | True if commanded K was scaled down due to realizability. Allows CCS/Lua to detect and react. |
| `status` bit 4 | reserved | `impedance_limited` | Status bit indicating stiffness realizability limit active. |

### Design Note: Stiffness Realizability

Commanded Cartesian stiffness K may not be realizable in all configurations. Realizability is bounded by three limits; the most restrictive one applies:

**1. System bandwidth limit (the realizability constraint)**: The closed-loop natural frequency implied by K must stay below the system's achievable bandwidth. This bandwidth is limited by whichever is lower:

- **Discrete update rate** — the DCC/JCS control loop can't track dynamics faster than a fraction of its sample rate
- **Mechanical resonance** — compliant actuators (HD spring-damper, MR clutch dynamics) have their own natural frequencies. Commanding stiffness near or above the actuator's mechanical resonance excites it rather than controlling through it. Structural modes of the assembled robot contribute similarly.

```
ω_limit = min(ω_discrete, ω_mechanical)
K_max_bandwidth = ω_limit² · M_eff(q)
```

This is **configuration-dependent** (M_eff changes with pose) and **actuator-type-dependent** (rigid actuators have high ω_mechanical; HD actuators are limited by torsional spring resonance; MR clutches by clutch engagement dynamics). The per-joint bandwidth ceiling comes from the actuator metadata (`.mcd`) and the JCS tuning results.

**2. Torque saturation (NOT a stiffness scaling concern)**: If the commanded K requires more torque than the actuators can produce at a given deflection, the torque command simply saturates at the existing DCC/JCS clamp limits. The effective stiffness degrades gracefully under large deflections — the robot does its best. K is not preemptively scaled for torque — the physics handles it naturally.

**3. Configuration-dependent effective mass**: A stiffness that is safe near the base (high M_eff, low ω_n) may be unstable at full extension (low M_eff, high ω_n) for the same K. This is captured by the bandwidth check since `K_max_bandwidth = ω_limit² · M_eff(q)`.

**DCC enforcement**: The DCC evaluates the bandwidth limit each cycle using the current M(q) and per-joint bandwidth ceilings. If commanded K exceeds K_max_bandwidth at the current configuration, K is scaled down to the bandwidth-safe value. The realized K and a `stiffness_limited` flag are reported in DCC→CCS feedback. Torque saturation is handled separately by existing clamp logic — it does not trigger stiffness scaling.

```lua
-- Example: warn operator if stiffness can't be maintained
if get_status(1).stiffness_limited then
    log_warning("Stiffness reduced at current configuration")
end
```

**Layered enforcement**: The CCS output filter's static K_max (from manifest, based on worst-case system bandwidth) provides a coarse first pass. The DCC's runtime check provides the configuration-accurate second pass. Both are always active.

---

## Appendix A: Admittance Control Overview

The `admittance_fts` behavior module implements admittance as a low-pass filter on the FTS wrench, producing a velocity correction in rate space:

```
F_ext (from FTS)  →  deadband  →  LP filter (τ)  →  ẋ_correction = F_filtered / D_v
                     twist_cmd = twist_trajectory + ẋ_correction
                     → DCC tip-space rate command
```

- `D_v` (virtual damping): sets the compliance — steady-state velocity per unit force. `ẋ_ss = F / D_v`.
- `τ` (filter time constant): controls how quickly the velocity correction responds to force changes. Larger τ = slower, smoother response.
- `F_deadband`: force threshold below which the filter input is zero (noise rejection).

The admittance correction overlays on whatever the underlying tracking mode provides via the rate command path. A trajectory can be in progress while the admittance filter adds a velocity correction based on contact forces — consistent with the rate-space-first philosophy (§6.1).

---

## Appendix B: Trajectory Method Comparison

| Method | Continuity | Velocity Profile | Best For |
|---|---|---|---|
| **Trapezoidal** | C⁰ velocity (C¹ position) | Accel → cruise → decel | Industrial point-to-point, simple, predictable timing |
| **Cubic** | C¹ velocity (C² position) | Smooth bell-shaped | Smoother motion, moderate compute |
| **Quintic** | C² velocity (C³ position) | Very smooth, zero accel at endpoints | Low-jerk applications, delicate tasks |

Default: **trapezoidal** — simplest, most predictable, sufficient for demo scope. Higher-order methods available for tasks requiring smoother motion.

---

## Appendix C: RL Policy Integration (Future — Post-MATLAB)

This appendix captures how reinforcement learning policies would integrate with the CCS architecture. No implementation is planned for the MATLAB demo, but the architecture should not preclude it.

### C.1 Environment Interface

An RL training loop needs a Gym-style `reset()` / `step(action)` interface. Our stack already has this shape — the sim_runner + plant + control stack IS the environment. Training wraps it:

```
Training Environment (wraps our stack):

  reset():
    → Initialize sim_runner (plant + CCS + DCC + JCS)
    → Return initial observation

  step(action):
    → Map action to DCC commands (or CCS-level commands)
    → Run N sim steps (CCS → DCC → JCS → plant)
    → Pack observation from DCC feedbacks + sensor bus
    → Compute reward (task-specific)
    → Check termination conditions
    → Return (observation, reward, done, info)
```

No architectural changes needed — just a wrapper around the existing simulation loop.

### C.2 Policy Placement in the CCS

A trained policy is a behavior module or coordinator — it produces DCC commands from observations, exactly like any other CCS module.

#### Per-Chain Policy (behavior module)

For single-chain skills (manipulation, reaching, contact tasks):

```
policy_executor.behavior_update(state, chain_target, dcc_feedback, sensor_data, dt):
    observation = pack_observation(dcc_feedback, sensor_data, chain_target)
    action = policy_fn(observation)           ← neural net inference
    dcc_command = unpack_action(action)        ← map to DCC command struct
    return dcc_command
```

#### Multi-Chain Policy (coordinator)

For whole-body skills (gait, balance, coordinated manipulation):

```
policy_coordinator.coordinator_update(state, body_command, all_dcc_feedbacks, sensor_data, dt):
    observation = pack_observation(all_dcc_feedbacks, sensor_data, body_command)
    action = policy_fn(observation)           ← neural net inference
    chain_targets = unpack_action(action)      ← map to per-chain targets
    return chain_targets
```

Both paths produce outputs that flow through the CCS output filter (§5.5) — so even a poorly trained or adversarial policy cannot command beyond physical limits. This is critical for safe sim-to-real transfer.

### C.3 Observation & Action Spaces

The observation and action spaces are composed from existing bus structs:

**Observation space** (input to policy):

| Source | Signals | Typical Dimension |
|---|---|---|
| DCC feedback (per chain) | tip_pos, tip_vel, joint_pos, joint_vel, torque, tracking_error | 6+6+N+N+N+1 |
| Sensor bus | FTS wrench, IMU orientation/rate, contact flags | Varies by sensor config |
| Command reference | Current trajectory sample or body target | 6 (tip) or N (joint) |
| Internal state | CCS mode, trajectory progress, fault flags | Small |

**Action space** (output of policy):

| Policy Level | Action | Typical Dimension |
|---|---|---|
| Per-chain behavior | DCC command: space, pos/vel cmd, impedance | Variable (depends on command space) |
| Coordinator | Per-chain targets (decomposed by per-chain behaviors) | N_chains × target_dim |

The observation/action serialization (vector layout, normalization, clipping) must be identical between training and deployment. This is defined in a **policy manifest** that ships with the trained policy — not hardcoded in the CCS framework.

```
policy_manifest:
  .name               : string (policy identifier)
  .type               : 'behavior' | 'coordinator'
  .observation_spec   : struct array — ordered list of observation components
    .source           : string ('dcc_feedback', 'sensor', 'reference', ...)
    .field            : string ('joint_pos', 'wrench', ...)
    .dimension        : integer
    .normalization    : struct (offset, scale)
  .action_spec        : struct array — ordered list of action components
    .target           : string ('dcc_command', 'chain_target')
    .field            : string ('joint_pos_cmd', 'twist', ...)
    .dimension        : integer
    .limits           : struct (min, max — action clipping before unpack)
  .required_sensors   : cell array of sensor types
  .required_chains    : struct (min_dof, ee_type, etc. — compatibility requirements)
  .training_info      : struct (algorithm, reward, sim config — provenance metadata)
```

### C.4 Training vs. Deployment Pipeline

| Phase | Environment | Policy Runtime | Speed | Safety |
|---|---|---|---|---|
| **Training** | Sim (plant + control stack) | External (Python, PyTorch/JAX) | Faster than real-time, parallelized | None needed — sim only |
| **Sim validation** | Same sim, full fidelity | Loaded into CCS `policy_executor` | Real-time equivalent | CCS output filter active |
| **Hardware validation** | Real robot, constrained workspace | CCS `policy_executor` | Real-time | CCS output filter + conservative limits |
| **Deployment** | Real robot | CCS `policy_executor` | Real-time | CCS output filter + normal limits |

Training runs in Python wrapping the simulation environment (MATLAB for now, C++ port in production). The trained policy exports as a portable artifact (ONNX, TorchScript, or MATLAB `.mat` for demo). The `policy_executor` module loads the artifact and runs inference each CCS cycle.

### C.5 Compatibility with SW Builder

Trained policies are **topology-specific** — a policy trained on a 7-DOF arm won't work on a quadruped. The SW builder handles this:

1. Hardware manifest describes the robot topology
2. SW builder checks policy manifest's `required_chains` and `required_sensors` against hardware manifest
3. Compatible policies are presented as selectable CCS modules (same as any other behavior/coordinator)
4. Incompatible policies are filtered out

Policies trained post-assembly (on a specific robot configuration) register their policy manifest with the SW builder's module catalog. Pre-trained policies (shipped with the platform for common topologies) are part of the standard module library.

### C.6 What the Architecture Provides for Free

The existing CCS architecture already accommodates RL policies without modification:

- **Behavior module interface** (`behavior_update` → `dcc_command`) matches a policy's action output
- **Observation space** (DCC feedbacks + sensor bus) is structured and available to all behaviors
- **CCS output filter** (§5.5) protects against unsafe actions — always active, no bypass
- **Coordinator interface** handles multi-chain policies the same way as any coordinator
- **sim_runner + plant** is already a step-able environment for training
- **Manifest system** enables compatibility checking between policies and robot configurations

### C.7 Future Work Required

| Item | Description |
|---|---|
| `policy_executor` behavior module | Loads policy artifact, packs observation, runs inference, unpacks action |
| `policy_coordinator` coordinator module | Same, but at coordinator level for multi-chain policies |
| Gym wrapper for sim_runner | `reset()` / `step()` interface for training frameworks |
| Observation/action serialization | Canonical vector packing matching policy manifest spec |
| Policy manifest schema | Formal spec for policy compatibility and provenance |
| Reward function library | Task-specific reward definitions (live outside control stack) |
| Training infrastructure | Parallelized sim environments, hyperparameter management (separate system) |
