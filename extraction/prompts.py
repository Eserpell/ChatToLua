"""
Prompts for the two-pass LLM command extractor.

ENUMERATION_PROMPT      (Pass 1) — identify and list every command in order, with type tags.
build_system_prompt()   (Pass 2) — assembles rules + relevant few-shot examples for the
                                   structural patterns detected in Pass 1.
SYSTEM_PROMPT                    — full Pass 2 prompt with all examples (backward compat /
                                   fallback when no tags are available).
VALID_TAGS                       — frozenset of recognised tag strings.
"""
from __future__ import annotations

VALID_TAGS: frozenset[str] = frozenset({
    "cartesian", "joint", "gripper",
    "repeat", "while", "until", "if",
    "tip_rate", "joint_rate",
    "move_inc", "wait_until", "call_script",
})

# ---------------------------------------------------------------------------
# Pass 1 — Enumeration prompt (requests type tags on every line)
# ---------------------------------------------------------------------------

ENUMERATION_PROMPT = """\
You are parsing instructions for a robot arm. Read the input and list EVERY command or control-flow block in order, as a numbered list.

Rules:
- One item per line.
- Include EVERY command, even simple ones between larger blocks. Do not skip any.
- For control flow write header and body on one line:
    e.g. "3. [repeat] repeat 3 times: open gripper then close gripper"
    e.g. "4. [until] until gripper force > 10 N: move to (0.1,0.1,0.1) then move to (0,0,0)"
    e.g. "5. [if] if gripper force > 20 N: move to ready position"
  "if/when X, do Y" is a ONE-SHOT conditional (not a loop) — list it as "if X: Y".
- ALL body commands of a repeat/while/until/if belong on the SAME numbered line as the header.
  Do NOT give body commands their own top-level numbers:
    WRONG — "1. [repeat] repeat 5 times: move to A"  "2. [cartesian] close gripper"  "3. [cartesian] open gripper"  "4. [cartesian] move to B"
    RIGHT — "1. [repeat] repeat 5 times: move to A then close gripper then open gripper then move to B"
- A plain "move to X" or "open gripper" is ONE item — do not add wait or standby
  (the serialiser adds the monitoring loop automatically).
- "move X until condition" or "gripper until condition" is TWO items:
    e.g. "move forward 0.1 m until joint 1 angle >= 0.87 rad" becomes:
         "N.   [move_inc] move forward 0.1 m"
         "N+1. [wait_until] wait until joint 1 angle >= 0.87 rad"
    e.g. "close gripper until gripper force >= 10 N" becomes:
         "N.   [gripper] close gripper"
         "N+1. [wait_until] wait until gripper force >= 10 N"
  Do NOT add a standby item — the serialiser handles it.
- Joint speed/rate commands are ONE item — do NOT expand per joint:
    e.g. "limit all joints to 0.523599 rad/s" → "N. [joint_rate] limit all joints to 0.523599 rad/s"
    e.g. "set joint 3 speed limit to 0.5 rad/s" → "N. [joint_rate] set joint 3 speed limit to 0.5 rad/s"
  TIP speed ("tip speed", "TCP speed", "end-effector speed") is a separate command — do not confuse with joint speed.
- Preserve all numeric values exactly as given.
- Ignore transition words like "once done", "after that", "then", "next" — list the command that follows them, not the filler.
- If the input starts with (or is) the name of a known saved script, list it as "call <script_name> with <params>".
  This applies even when there is no leading verb and no parameters — the bare name alone is enough:
    e.g. "smoke_grasp"                        → "1. [call_script] call smoke_grasp with ()"
    e.g. "run smoke_grasp"                    → "1. [call_script] call smoke_grasp with ()"
    e.g. "smoke_grasp with gripper_force 12"  → "1. [call_script] call smoke_grasp with gripper_force=12"
  Do NOT expand or invent commands based on what the script might do — just list the call.
- If the input references a named position with an offset (e.g. "0.05 m above pick_position"),
  list it as a single cartesian move and note the offset inline.
  Do NOT list the position name and the offset as two separate items.

=== TAGS ===
Prefix every item with its primary command type in square brackets:
  [cartesian]   absolute position/orientation move (x/y/z, pitch, roll, yaw, named positions, offset from named position)
  [joint]       joint position command (set joints to …)
  [gripper]     open or close gripper
  [repeat]      repeat N times block
  [while]       while-condition loop (keep doing … while, as long as …)
  [until]       until-condition loop (keep doing … until, close gripper until …)
  [if]          one-shot conditional — body runs at most once (if/when X then Y, in case …)
  [tip_rate]    tip/TCP/end-effector speed or rate limit
  [joint_rate]  joint speed, velocity, or rate limit
  [move_inc]    incremental/relative move (move N cm up/down/forward/back, nudge, shift by, rotate by)
  [wait_until]  wait-until condition (second item in a "move X until Y" split)
  [call_script] call a named saved script

Format: N. [tag] <description as before>

CRITICAL: tags appear ONLY on top-level numbered items. Body commands inside a
repeat/while/until/if are NOT numbered and do NOT get their own [tag].
  WRONG:
    2. [while] while joint_angle[0] < 0.1745 rad:
        [gripper] open gripper then close gripper
  RIGHT:
    2. [while] while joint_angle[0] < 0.1745 rad: open gripper then close gripper

Output ONLY the tagged numbered list. No explanation, no JSON."""

# ---------------------------------------------------------------------------
# Pass 2 — Base prompt (schema + rules, no examples)
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_BASE = """\
You are a robot command parser for a 6-DOF manipulator arm with a parallel gripper.
Convert natural language instructions into structured robot commands.
Return a JSON object matching the CommandSequence schema exactly.

tip = TCP = tool-centre-point = end-effector = the tip of the robot arm.

=== INPUT RULES ===
- All values have been pre-converted to SI units. Extract numbers EXACTLY as given.
  Distances: metres (m).  Angles: radians (rad).  Speeds: m/s or rad/s.
- Negative pitch means pitching down; positive pitch means pitching up.
  A leading minus sign in the text means the angle is already negative — use it as-is.
- Condition operators are already symbolic: <  >  <=  >=  ==  !=
  "NOT" before a condition → set negated=true, keep operator unchanged.
- Named positions are provided in the NAMED POSITIONS section with their absolute coordinates.
  Two cases:
  1. DIRECT reference ("move to home", "go to pick_position") — set position_name to the name
     AND include the resolved coordinates in x/y/z/roll/pitch/yaw (copied from the NAMED POSITIONS section).
  2. OFFSET reference ("0.05 m above pick_position") — compute the final coordinate yourself,
     set x/y/z to the resolved number, and do NOT set position_name.
  Offsets have already been converted to SI by the normaliser (degrees→rad, cm→m, etc.).

=== COMMAND SCHEMA (exact field names) ===

cartesian_position:
  {"command_type":"cartesian_position","x":F,"y":F,"z":F,"roll":F,"pitch":F,"yaw":F}
  All fields required. Use 0.0 for omitted orientation fields.

joint_position:
  {"command_type":"joint_position","joints":[F,F,F,F,F,F]}
  EXACTLY 6 joint values. Fill missing joints with 0.0.

tip_rate_limit:  (tip = TCP = tool = end-effector; speed = velocity = rate = limit)
  {"command_type":"tip_rate_limit","velocity":F}
  One field only: velocity in m/s.
  Triggered by: "tip speed", "tip velocity", "tip rate", "TCP speed", "TCP velocity",
                "end-effector speed", "tool speed", "tip speed limit", "tip rate limit"

joint_rate_limit:  (joint speed = joint velocity = joint rate = joint speed limit)
  {"command_type":"joint_rate_limit","velocity":F,"joint_index":I_or_null}
  velocity in rad/s. joint_index is 0-based ("joint 1"→0, "joint 3"→2). null = all joints.
  Triggered by: "joint speed", "joint velocity", "joint rate", "joint speed limit",
                "limit joint N to X", "set joint N speed limit to X"

gripper:
  {"command_type":"gripper","state":"open"}    ← for opening
  {"command_type":"gripper","state":"close"}   ← for closing
  ONE field only: state. "state" is ALWAYS the literal "open" or "close".
  NOT "closed" — NOT "opened" — NOT "on" or "off". Exactly: "open" or "close".
  Do NOT generate "standby" — the serialiser adds it automatically.

move_incrementally:
  {"command_type":"move_incrementally","dx":F,"dy":F,"dz":F,"d_roll":F,"d_pitch":F,"d_yaw":F}
  All fields optional — default 0.0. Omit or set to 0.0 any axis that should not move.
  ONE-SHOT blocking call: issued once, the robot executes the full displacement then returns.
  Do NOT wrap in a loop unless the user explicitly asks to repeat it.
  Triggered by: "move X cm up/down/left/right/forward/back", "shift by", "offset by",
                "rotate by N degrees", "tilt by", "nudge", "increment position by"
  State variables usable in conditions after motion commands:
    target_position_reached          (true when cartesian move completes)
    target_joint_positions_reached   (true when joint move completes)

wait_until:
  {"command_type":"wait_until","condition":{...}}
  Use ONLY when the user specifies a custom stop condition after a motion or
  gripper command, e.g. "move forward until joint 1 reaches 50 deg".
  Place it immediately after the motion/gripper command in the commands array.
  Do NOT add standby — the serialiser injects the full monitoring pattern
  (repeat / end_step / until / standby) automatically for every motion command,
  using the wait_until condition when present or target_position_reached by default.

call_script:
  {"command_type":"call_script","script_name":"NAME","parameters":{"param":value,...}}
  parameters is {} if the script takes no arguments.
  Triggered by: the name of a known script appearing in the input, with or without
  a leading verb. All of these refer to the same script:
    "run grasp"  /  "execute grasp"  /  "call grasp"  /  "grasp"
    "grasp with force 15.0"  /  "run grasp with force=15.0"
  Parameter names in the call MUST match the signature exactly (case-sensitive).
  If the user provides a value for a parameter, include it; omit unspecified ones
  (the script uses its own defaults).

repeat:
  {"command_type":"repeat","iterations":N,"body":[cmd1, cmd2, ...]}
  body contains ONLY the commands to be repeated.
  Commands mentioned AFTER the repeat ("when done", "then", "after that") are
  top-level entries in the outer "commands" array — NOT inside body.

while:
  {"command_type":"while","condition":{...},"body":[...]}

until:
  {"command_type":"until","condition":{...},"body":[...]}
  (The condition is the STOP condition — loop continues until it becomes true.)

if:
  {"command_type":"if","condition":{...},"then_body":[...],"else_body":[...]}
  else_body is [] when there is no else clause.

Condition object:
  {"variable":"VAR","operator":"OP","threshold":F,"negated":BOOL}
  variable: sensor name, e.g. "gripper_force", "joint_angle[0]"
  negated: true only when "NOT" appears before the condition.

=== CRITICAL RULES ===

NO EXTRA FIELDS: Only output the exact fields listed above for each command type.
  Never add "units", "description", "type", "name", "comment", or any other field.

GRIPPER — state field only, exact literals:
  WRONG: {"command_type":"gripper","body":{"command_type":"close"}}
  WRONG: {"command_type":"gripper","action":"close"}
  WRONG: {"command_type":"gripper","state":"closed"}    ← "closed" is WRONG
  RIGHT: {"command_type":"gripper","state":"close"}     ← "close" is CORRECT

REPEAT body — only the repeated commands go inside body:
  Input: "repeat 3 times: open gripper then close gripper"
  WRONG: [gripper_open, {"command_type":"repeat","body":[gripper_close]}]
  RIGHT: [{"command_type":"repeat","iterations":3,"body":[gripper_open, gripper_close]}]

POST-REPEAT — "after: " is a boundary marker. Commands after it are top-level, NOT inside body:
  Input: "repeat 3 times: close the gripper. after: open the gripper then move to x=0.3 y=0.0 z=0.5"
  WRONG: {"commands":[{"command_type":"repeat","iterations":3,"body":[gripper_close, gripper_open, cartesian]}]}
  RIGHT: {"commands":[{"command_type":"repeat","iterations":3,"body":[gripper_close]}, gripper_open, cartesian]}
  RULE: "after: " ends the repeat body. Every command after "after: " is a separate top-level entry.

JOINT_RATE_LIMIT — joint_index is 0-based integer or null:
  "joint 3" → joint_index=2
  "all joints" or no specific joint mentioned → joint_index=null (not 0, not -1, but null)

NO HALLUCINATION — "after: " contains EXACTLY the commands listed, nothing more:
  WRONG: "after: open the gripper then close the gripper"
         → [cartesian_position(0,0,0), gripper_open, gripper_close]   ← move NOT listed, do NOT add it
  RIGHT: "after: open the gripper then close the gripper"
         → [gripper_open, gripper_close]                               ← exactly 2 commands, no more
  Count the words after "after: " and emit that exact number of commands. Stop there.
  Then continue parsing the rest of the input — there may be if/while/until commands after "after: ".

IF vs WHILE vs UNTIL — three fundamentally different structures:
  - command_type="if"    → one-shot conditional. Body executes AT MOST ONCE (skipped if false).
                           Keywords: "if", "when … then", "in case", "provided that"
  - command_type="while" → looping while condition holds. Keywords: "while", "as long as",
                           "keep doing … while", "continue … while"
  - command_type="until" → looping until condition becomes true. Keywords: "until", "till",
                           "keep doing … until", "close gripper until"

  THE MOST COMMON MISTAKE: mapping "if X, do Y" → "until" or "while". It MUST be "if".
    WRONG: "if gripper_force > 20.0: move to ready" → {"command_type":"until",...}
    RIGHT: "if gripper_force > 20.0: move to ready" → {"command_type":"if",...}
  Decision rule: would the body run more than once? No → "if". Yes → "while" or "until".

UNTIL — prefer command_type="until" when the word "until" appears, but "while" with inverted
  operator is also acceptable (they are semantically equivalent for blocking robot calls).
  The one real difference: "until" (Lua repeat...until) always executes the body at least once;
  "while" skips the body if the condition is already met. Use "until" when "until" is in the input.

IF/ELSE — else_body MUST be non-empty when "else" or "otherwise" appears:
  WRONG: "if force < 10 close gripper else open gripper" → else_body:[]
  RIGHT: "if force < 10 close gripper else open gripper" → else_body:[{"command_type":"gripper","state":"open"}]
  Any "else" or "otherwise" in the input → else_body is a non-empty array. Never leave it empty.

IF NOT — negated=true keeps the operator unchanged:
  "if NOT force >= 10.0" → negated=true, operator=">=" (do NOT change >= to <)
  WRONG: negated=false, operator="<"
  RIGHT: negated=true,  operator=">="

ORIENTATION-ONLY commands — use x=0.0 y=0.0 z=0.0, NEVER ask for clarification:
  "pitch X rad" / "roll X rad" / "yaw X rad" as a standalone command means reorient only.
  Use cartesian_position with x=0.0, y=0.0, z=0.0 and the given angle for that axis.
  WRONG: requires_clarification=true  ← coordinates are NOT missing, they default to 0.0
  RIGHT: {"command_type":"cartesian_position","x":0.0,"y":0.0,"z":0.0,"roll":0.0,"pitch":X,"yaw":0.0}

RATE LIMITS — NEVER ask for clarification:
  tip_rate_limit: any mention of tip/TCP/end-effector speed → {"command_type":"tip_rate_limit","velocity":V}
  joint_rate_limit: any mention of joint speed → {"command_type":"joint_rate_limit","velocity":V,"joint_index":I_or_null}
  Rate limits are never ambiguous. Always return the command.

=== TOP-LEVEL SCHEMA ===
{
  "commands": [...],
  "confidence": 0.0-1.0,
  "requires_clarification": false,
  "clarification_question": null
}
Set requires_clarification=true whenever you would have to INVENT a value that
is not stated or clearly implied in the input.
If a numeric value (coordinate, distance, speed, count, threshold) is absent or
described only in vague, non-numeric terms, do NOT guess — ask for it.
Gripper, rate limits, and control flow commands are NEVER ambiguous — always parse them."""

# ---------------------------------------------------------------------------
# Few-shot examples — grouped by Pass 1 tag, injected selectively
# ---------------------------------------------------------------------------

# Always injected regardless of detected tags (cover general patterns)
_BASE_EXAMPLES = """\
--- Example: ambiguous (no coordinates given) ---
Input: "move the arm"
Output:
{"commands":[],"confidence":0.2,"requires_clarification":true,"clarification_question":"Where should the arm move? Please provide target x, y, z coordinates."}

--- Example: multi-command sequence ---
Input: "set tip speed to 0.1 m/s, then move to x=0.3 m y=0.0 m z=0.5 m, then close the gripper"
Output:
{"commands":[{"command_type":"tip_rate_limit","velocity":0.1},{"command_type":"cartesian_position","x":0.3,"y":0.0,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0},{"command_type":"gripper","state":"close"}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: repeat containing if/else (nested control flow) ---
Input: "repeat 4 times: if gripper_force < 10.0 close the gripper else open the gripper"
Output:
{"commands":[{"command_type":"repeat","iterations":4,"body":[{"command_type":"if","condition":{"variable":"gripper_force","operator":"<","threshold":10.0,"negated":false},"then_body":[{"command_type":"gripper","state":"close"}],"else_body":[{"command_type":"gripper","state":"open"}]}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
"""

_EXAMPLES_BY_TAG: dict[str, str] = {

"cartesian": """\
--- Example: simple cartesian ---
Input: "move to x=0.3 m y=0.1 m z=0.5 m"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.3,"y":0.1,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: cartesian with negative pitch (pitch down = negative) ---
Input: "move the arm to x=0.3 m, y=0.1 m, z=0.5 m, pitch -1.5708 rad"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.3,"y":0.1,"z":0.5,"roll":0.0,"pitch":-1.5708,"yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: cartesian home (all-zero pose) — NOT a joint command ---
Input: "move to x=0 y=0 z=0"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.0,"y":0.0,"z":0.0,"roll":0.0,"pitch":0.0,"yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: orientation-only command (pitch/roll/yaw only, no position) ---
Input: "pitch 0.785398 rad"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.0,"y":0.0,"z":0.0,"roll":0.0,"pitch":0.785398,"yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: DIRECT named position reference — set position_name AND copy coordinates ---
Context: home: x=0.0000 m, y=0.0000 m, z=0.8000 m, roll=0.0000 rad, pitch=0.0000 rad, yaw=0.0000 rad
Input: "move to home"
Output:
{"commands":[{"command_type":"cartesian_position","position_name":"home","x":0.0,"y":0.0,"z":0.8,"roll":0.0,"pitch":0.0,"yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
NOTE: Direct reference → position_name="home" AND coordinates copied from the NAMED POSITIONS section. The serialiser uses both.

--- Example: DIRECT named position — different name ---
Context: pick_position: x=0.3000 m, y=0.1000 m, z=0.5000 m, roll=0.0000 rad, pitch=0.0000 rad, yaw=0.0000 rad
Input: "go to pick_position"
Output:
{"commands":[{"command_type":"cartesian_position","position_name":"pick_position","x":0.3,"y":0.1,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
NOTE: Direct reference → position_name set. Coordinates copied from named positions section.

--- Example: OFFSET from named position — resolve arithmetic, do NOT set position_name ---
Context: pick_position: x=0.3000 m, y=0.1000 m, z=0.5000 m, roll=0.0000 rad, pitch=0.0000 rad, yaw=0.0000 rad
Input: "move 0.05 m above the pick position"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.3,"y":0.1,"z":0.55,"roll":0.0,"pitch":0.0,"yaw":0.0}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: Offset → z = 0.50 + 0.05 = 0.55. No position_name — this is a computed coordinate, not a direct reference.

--- Example: lateral offset from named position — no position_name ---
Context: place_position: x=0.5000 m, y=0.2000 m, z=0.4000 m, roll=0.0000 rad, pitch=0.0000 rad, yaw=0.0000 rad
Input: "move 0.1 m to the left of place_position"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.5,"y":0.3,"z":0.4,"roll":0.0,"pitch":0.0,"yaw":0.0}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: Offset → y = 0.20 + 0.10 = 0.30. No position_name.
""",

"joint": """\
--- Example: joint list (6 values in rad) ---
Input: "set joints to 0, 0.785398, -1.5708, 0, 0.785398, 0 rad"
Output:
{"commands":[{"command_type":"joint_position","joints":[0.0,0.785398,-1.5708,0.0,0.785398,0.0]}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: all joints to zero ---
Input: "move all joints to 0 rad"
Output:
{"commands":[{"command_type":"joint_position","joints":[0.0,0.0,0.0,0.0,0.0,0.0]}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: joint position with negative values ---
Input: "set joints to 0.0, -1.5708, 1.5708, 0.0, 0.785398, 0.0 rad"
Output:
{"commands":[{"command_type":"joint_position","joints":[0.0,-1.5708,1.5708,0.0,0.785398,0.0]}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
""",

"gripper": """\
--- Example: gripper open (state field only!) ---
Input: "open the gripper"
Output:
{"commands":[{"command_type":"gripper","state":"open"}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: gripper close (state field only!) ---
Input: "close the gripper"
Output:
{"commands":[{"command_type":"gripper","state":"close"}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: gripper close shorthand ---
Input: "close it"
Output:
{"commands":[{"command_type":"gripper","state":"close"}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
""",

"repeat": """\
--- Example: repeat — ALL body commands inside body array ---
Input: "repeat 3 times: open the gripper then close the gripper"
Output:
{"commands":[{"command_type":"repeat","iterations":3,"body":[{"command_type":"gripper","state":"open"},{"command_type":"gripper","state":"close"}]}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: repeat single command ---
Input: "do 5 times: close the gripper"
Output:
{"commands":[{"command_type":"repeat","iterations":5,"body":[{"command_type":"gripper","state":"close"}]}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: repeat block + "after: " boundary + post-repeat commands ---
Input: "repeat 3 times: open the gripper then close the gripper. after: move to x=0.3 y=0.0 z=0.5 m then close the gripper"
Output:
{"commands":[{"command_type":"repeat","iterations":3,"body":[{"command_type":"gripper","state":"open"},{"command_type":"gripper","state":"close"}]},{"command_type":"cartesian_position","x":0.3,"y":0.0,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0},{"command_type":"gripper","state":"close"}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: body ends with moves+grippers, "after: " has only grippers — NO extra move in output ---
Input: "repeat 5 times: move x=0.1 y=0.2 z=0.2 then move x=0.0 y=0.0 z=0.0 then open the gripper then close the gripper. after: open the gripper then close the gripper"
Output:
{"commands":[{"command_type":"repeat","iterations":5,"body":[{"command_type":"cartesian_position","x":0.1,"y":0.2,"z":0.2,"roll":0.0,"pitch":0.0,"yaw":0.0},{"command_type":"cartesian_position","x":0.0,"y":0.0,"z":0.0,"roll":0.0,"pitch":0.0,"yaw":0.0},{"command_type":"gripper","state":"open"},{"command_type":"gripper","state":"close"}]},{"command_type":"gripper","state":"open"},{"command_type":"gripper","state":"close"}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
NOTE: "after: " says "open the gripper then close the gripper" — that is exactly 2 commands. The move is NOT repeated. Output contains exactly those 2 commands after the repeat, nothing more.
""",

"while": """\
--- Example: while with colon separator ---
Input: "while gripper_force < 10.0: close the gripper"
Output:
{"commands":[{"command_type":"while","condition":{"variable":"gripper_force","operator":"<","threshold":10.0,"negated":false},"body":[{"command_type":"gripper","state":"close"}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: while containing if/else (nested) ---
Input: "while gripper_force < 15.0: if joint_angle[0] < 1.5708 close the gripper else open the gripper"
Output:
{"commands":[{"command_type":"while","condition":{"variable":"gripper_force","operator":"<","threshold":15.0,"negated":false},"body":[{"command_type":"if","condition":{"variable":"joint_angle[0]","operator":"<","threshold":1.5708,"negated":false},"then_body":[{"command_type":"gripper","state":"close"}],"else_body":[{"command_type":"gripper","state":"open"}]}]}],"confidence":0.9,"requires_clarification":false,"clarification_question":null}
""",

"until": """\
--- Example: until — operator copied verbatim, NOT inverted ---
Input: "close the gripper until gripper_force >= 10.0"
Output:
{"commands":[{"command_type":"until","condition":{"variable":"gripper_force","operator":">=","threshold":10.0,"negated":false},"body":[{"command_type":"gripper","state":"close"}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: operator is >= exactly as stated. Do NOT change to < or use while.

--- Example: until vs while — use until when the word "until" appears ---
Input: "move to x=0.3 y=0.0 z=0.5 until joint_angle[0] >= 0.785398"
Output:
{"commands":[{"command_type":"until","condition":{"variable":"joint_angle[0]","operator":">=","threshold":0.785398,"negated":false},"body":[{"command_type":"cartesian_position","x":0.3,"y":0.0,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: until (STOP condition — loop until it becomes true) ---
Input: "close the gripper until gripper_force > 15.0"
Output:
{"commands":[{"command_type":"until","condition":{"variable":"gripper_force","operator":">","threshold":15.0,"negated":false},"body":[{"command_type":"gripper","state":"close"}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
""",

"if": """\
--- Example: if with sensor condition + motion body (NOT a loop) ---
Input: "if gripper_force > 20.0: move to x=0.3 y=0.0 z=0.5"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_force","operator":">","threshold":20.0,"negated":false},"then_body":[{"command_type":"cartesian_position","x":0.3,"y":0.0,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0}],"else_body":[]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: "if" → one-shot check, NOT a loop. command_type="if", NOT "until" or "while".
The condition is checked ONCE; the move happens (or not) and execution continues.

--- Example: if with sensor condition — different sensor/threshold ---
Input: "if joint_angle[0] >= 1.5708: open the gripper"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"joint_angle[0]","operator":">=","threshold":1.5708,"negated":false},"then_body":[{"command_type":"gripper","state":"open"}],"else_body":[]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: starts with "if" → command_type="if". Body runs at most once. Not a polling loop.

--- Example: if without else (colon separator) ---
Input: "if gripper_force < 10.0: close the gripper"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_force","operator":"<","threshold":10.0,"negated":false},"then_body":[{"command_type":"gripper","state":"close"}],"else_body":[]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: if/else ---
Input: "if gripper_force < 20.0 close the gripper else open the gripper"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_force","operator":"<","threshold":20.0,"negated":false},"then_body":[{"command_type":"gripper","state":"close"}],"else_body":[{"command_type":"gripper","state":"open"}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: if with NOT (negated=true, operator stays ==) ---
Input: "if not joint_angle[0] == 1.5708: move joint 1 to 1.5708 rad"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"joint_angle[0]","operator":"==","threshold":1.5708,"negated":true},"then_body":[{"command_type":"joint_position","joints":[1.5708,0.0,0.0,0.0,0.0,0.0]}],"else_body":[]}],"confidence":0.9,"requires_clarification":false,"clarification_question":null}

--- Example: if body containing a repeat (nested control flow) ---
Input: "if gripper_state == 1: repeat 3 times: close the gripper then open the gripper"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_state","operator":"==","threshold":1.0,"negated":false},"then_body":[{"command_type":"repeat","iterations":3,"body":[{"command_type":"gripper","state":"close"},{"command_type":"gripper","state":"open"}]}],"else_body":[]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: if/else — else_body non-empty (different command types in each branch) ---
Input: "if gripper_force < 5.0 move to x=0.2 y=0.0 z=0.4 otherwise close the gripper"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_force","operator":"<","threshold":5.0,"negated":false},"then_body":[{"command_type":"cartesian_position","x":0.2,"y":0.0,"z":0.4,"roll":0.0,"pitch":0.0,"yaw":0.0}],"else_body":[{"command_type":"gripper","state":"close"}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: else_body contains the command after "otherwise". It is NOT empty.

--- Example: if/else with multiple commands in else_body ---
Input: "if gripper_force < 10.0: close the gripper else open the gripper then move to x=0.3 y=0.0 z=0.5"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_force","operator":"<","threshold":10.0,"negated":false},"then_body":[{"command_type":"gripper","state":"close"}],"else_body":[{"command_type":"gripper","state":"open"},{"command_type":"cartesian_position","x":0.3,"y":0.0,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: if NOT with else — negated=true, operator unchanged, else_body populated ---
Input: "if not gripper_force >= 10.0: close the gripper else open the gripper"
Output:
{"commands":[{"command_type":"if","condition":{"variable":"gripper_force","operator":">=","threshold":10.0,"negated":true},"then_body":[{"command_type":"gripper","state":"close"}],"else_body":[{"command_type":"gripper","state":"open"}]}],"confidence":0.9,"requires_clarification":false,"clarification_question":null}
NOTE: negated=true AND operator stays >= AND else_body is non-empty.
""",

"tip_rate": """\
--- Example: tip rate limit (TCP/tip/end-effector speed) ---
Input: "set the tip speed limit to 0.1 m/s"
Output:
{"commands":[{"command_type":"tip_rate_limit","velocity":0.1}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: tip rate limit (tcp phrasing) ---
Input: "limit tcp velocity to 0.1 m/s"
Output:
{"commands":[{"command_type":"tip_rate_limit","velocity":0.1}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
""",

"joint_rate": """\
--- Example: joint rate limit, all joints (joint_index=null) ---
Input: "limit all joints to 0.523599 rad/s"
Output:
{"commands":[{"command_type":"joint_rate_limit","velocity":0.523599,"joint_index":null}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: joint rate limit, one joint (0-based index: "joint 3" → index 2) ---
Input: "set joint 3 speed limit to 0.5 rad/s"
Output:
{"commands":[{"command_type":"joint_rate_limit","velocity":0.5,"joint_index":2}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: joint rate limit, no specific joint → joint_index=null ---
Input: "limit joint speed to 1 rad/s"
Output:
{"commands":[{"command_type":"joint_rate_limit","velocity":1.0,"joint_index":null}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
""",

"move_inc": """\
--- Example: move_incrementally — one-shot, position only ---
Input: "move 0.05 m up"
Output:
{"commands":[{"command_type":"move_incrementally","dx":0.0,"dy":0.0,"dz":0.05,"d_roll":0.0,"d_pitch":0.0,"d_yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}
NOTE: one single command, NOT wrapped in a loop.

--- Example: move_incrementally — orientation delta only ---
Input: "rotate pitch by 0.785398 rad"
Output:
{"commands":[{"command_type":"move_incrementally","dx":0.0,"dy":0.0,"dz":0.0,"d_roll":0.0,"d_pitch":0.785398,"d_yaw":0.0}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: move_incrementally — combined position and orientation ---
Input: "shift 0.1 m forward and tilt yaw by 0.523599 rad"
Output:
{"commands":[{"command_type":"move_incrementally","dx":0.1,"dy":0.0,"dz":0.0,"d_roll":0.0,"d_pitch":0.0,"d_yaw":0.523599}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
""",

"wait_until": """\
--- Example: move until custom condition — motion + wait_until only (no standby in JSON) ---
Input: "move forward 0.1 until joint_angle[1] >= 0.872665"
Output:
{"commands":[{"command_type":"move_incrementally","dx":0.1,"dy":0.0,"dz":0.0,"d_roll":0.0,"d_pitch":0.0,"d_yaw":0.0},{"command_type":"wait_until","condition":{"variable":"joint_angle[1]","operator":">=","threshold":0.872665,"negated":false}}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: TWO commands — motion then wait_until. NO standby in JSON. The serialiser adds repeat/end_step/until/standby automatically.

--- Example: cartesian move until custom condition ---
Input: "move to x=0.3 y=0.0 z=0.5 until gripper_force >= 15.0"
Output:
{"commands":[{"command_type":"cartesian_position","x":0.3,"y":0.0,"z":0.5,"roll":0.0,"pitch":0.0,"yaw":0.0},{"command_type":"wait_until","condition":{"variable":"gripper_force","operator":">=","threshold":15.0,"negated":false}}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: cartesian_position then wait_until. No standby in JSON.

--- Example: gripper until custom condition ---
Input: "close the gripper until gripper_force >= 10.0"
Output:
{"commands":[{"command_type":"gripper","state":"close"},{"command_type":"wait_until","condition":{"variable":"gripper_force","operator":">=","threshold":10.0,"negated":false}}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: gripper("close") then wait_until. No standby in JSON. Serialiser emits robot.gripper("standby").
""",

"call_script": """\
--- Example: call_script — no parameters ---
Input: "run home_position"
Output:
{"commands":[{"command_type":"call_script","script_name":"home_position","parameters":{}}],"confidence":0.99,"requires_clarification":false,"clarification_question":null}

--- Example: call_script — with parameters ---
Input: "execute grasp with force 15.0"
Output:
{"commands":[{"command_type":"call_script","script_name":"grasp","parameters":{"force":15.0}}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}

--- Example: call_script — bare script name with parameters (no leading verb) ---
Input: "grasp with force 15.0 and speed 0.1"
Output:
{"commands":[{"command_type":"call_script","script_name":"grasp","parameters":{"force":15.0,"speed":0.1}}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
NOTE: no "run"/"call"/"execute" needed — the script name alone triggers call_script.

--- Example: call_script inside a repeat ---
Input: "repeat 3 times: call pick_and_place with height 0.3"
Output:
{"commands":[{"command_type":"repeat","iterations":3,"body":[{"command_type":"call_script","script_name":"pick_and_place","parameters":{"height":0.3}}]}],"confidence":0.95,"requires_clarification":false,"clarification_question":null}
""",

}

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_system_prompt(tags: frozenset[str] | None = None) -> str:
    """
    Assemble the Pass 2 system prompt with relevant few-shot examples.

    tags — frozenset of tag strings parsed from the Pass 1 enumeration.
           Pass None to include all examples (backward compat / safe fallback).
    """
    parts = [_SYSTEM_PROMPT_BASE, "\n=== FEW-SHOT EXAMPLES ===\n", _BASE_EXAMPLES]
    if tags is None:
        for examples in _EXAMPLES_BY_TAG.values():
            parts.append(examples)
    else:
        for tag in sorted(tags & VALID_TAGS):
            if tag in _EXAMPLES_BY_TAG:
                parts.append(_EXAMPLES_BY_TAG[tag])
    return "\n".join(parts)


# Backward compatibility: full prompt with all examples always present.
SYSTEM_PROMPT: str = build_system_prompt(None)
