"""
Lua Execution Sandbox — Verification Layer V7

Executes a serialised Lua script against a mock robot table using lupa (LuaJIT).
Catches three failure classes that semantic validation cannot reach:

  1. Syntax errors — unclosed do/end, malformed literals, etc.
  2. Unknown API calls — typos like robot.moev_to_pose raise a nil-call error.
  3. Control-flow runtime errors — non-integer loop bounds, nil dereferences.

The mock robot table:
  • Logs every robot.* call to a call_log list.
  • robot.get_state(...)      always returns 1.0  — terminates monitoring triples.
  • robot.get_gripper_force() returns 0.0         — enters while(force < N) loops.
  • robot.get_gripper_state() returns 0.0         — neutral.
  • All other methods         return None.

A call-count limit (_MAX_CALLS) guards against infinite while/until loops.
Hitting the limit is reported as a WARNING, not an ERROR — the Lua was
structurally valid, it just contains an indefinite loop.

Unknown global function calls (e.g. saved script names like smoke_grasp)
are caught by a __index metamethod and logged as "call: <name>(...)" so
they don't raise a nil-call error.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

try:
    from lupa import LuaRuntime
    _LUPA_AVAILABLE = True
except ImportError:
    _LUPA_AVAILABLE = False


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Maximum total robot API calls before aborting.
# A typical script makes < 50 calls; complex nested scripts < 500.
# While loops will hit this limit and be reported as a warning.
_MAX_CALLS = 10_000

# Robot API methods known to the mock.  Any method NOT in this list that Lua
# tries to call on `robot` will be silently logged as an unknown call.
_KNOWN_METHODS = [
    "move_to_pose",
    "move_joints",
    "move_incrementally",
    "gripper",
    "set_tip_rate_limit",
    "set_joint_rate_limit",
    "standby",
    "end_step",
    "get_state",
    "get_gripper_force",
    "get_gripper_state",
]

# Return values for sensor/polling methods.
# get_state → 1.0  makes  `repeat ... until get_state() == 1.0`  exit immediately.
# get_gripper_force → 0.0  enters `while force < threshold` loops (MAX_CALLS caps them).
_MOCK_RETURNS: dict[str, float] = {
    "get_state":         1.0,
    "get_gripper_force": 0.0,
    "get_gripper_state": 0.0,
}

# Infrastructure calls that are generated boilerplate, not user commands.
_INFRA_METHODS = {"end_step", "get_state", "get_gripper_force", "get_gripper_state", "standby"}


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

@dataclass
class CallEntry:
    method: str                  # e.g. "move_to_pose"
    args_str: str                # formatted args, e.g. "0.3, 0.1, 0.5, 0.0, 0.0, 0.0"
    is_infra: bool               # True for end_step / get_state / standby / gripper("standby")

    @property
    def display(self) -> str:
        if self.method.startswith("<script>"):
            return f'{self.method.replace("<script> ", "")}({self.args_str})'
        return f"robot.{self.method}({self.args_str})"


@dataclass
class SandboxResult:
    success: bool                          # False only on real errors (syntax, nil-call)
    calls: list[CallEntry] = field(default_factory=list)
    error: Optional[str] = None            # Set on failure
    duration_ms: float = 0.0
    total_call_count: int = 0
    limit_reached: bool = False            # True if MAX_CALLS was hit (warning, not error)

    @property
    def user_calls(self) -> list[CallEntry]:
        """Only the non-infrastructure calls — the 'meaningful' robot actions."""
        return [c for c in self.calls if not c.is_infra]


# ---------------------------------------------------------------------------
# Argument formatter
# ---------------------------------------------------------------------------

def _fmt_lua_value(v) -> str:
    """Format a single Lua-side value for display."""
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return f'"{v}"'
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e9:
            return str(int(v))
        return f"{v:.4g}"
    if isinstance(v, int):
        return str(v)
    # Lua table (e.g. joint array or parameter dict)
    try:
        from lupa import lua_type
        if lua_type(v) == "table":
            pairs = []
            for k, val in v.items():
                if isinstance(k, str):
                    pairs.append(f"{k}={_fmt_lua_value(val)}")
                else:
                    pairs.append(_fmt_lua_value(val))
            return "{" + ", ".join(pairs) + "}"
    except Exception:
        pass
    return repr(v)


def _fmt_args(*args) -> str:
    return ", ".join(_fmt_lua_value(a) for a in args)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

# Lua setup code — builds the mock robot table and a catch-all __index for
# unknown globals (so saved-script calls like smoke_grasp({...}) don't crash).
_LUA_SETUP = """\
robot = {}
local methods = {"""  + ",\n".join(f'"{m}"' for m in _KNOWN_METHODS) + """}
for _, name in ipairs(methods) do
    robot[name] = function(...)
        return py_robot_call(name, ...)
    end
end

-- Catch-all: any unknown global function returns a no-op logger so that
-- call_script invocations (e.g. smoke_grasp({...})) don't cause nil-call errors.
setmetatable(_G, {
    __index = function(t, k)
        return function(...)
            py_unknown_call(k, ...)
        end
    end
})
"""


def run(lua_code: str) -> SandboxResult:
    """
    Execute *lua_code* inside a LuaJIT sandbox and return a SandboxResult.

    Usage::

        from sandbox.lua_sandbox import run
        result = run(lua_source)
        if result.success:
            for entry in result.calls:
                print(entry.display)
        else:
            print("ERROR:", result.error)
    """
    if not _LUPA_AVAILABLE:
        return SandboxResult(
            success=False,
            error="lupa is not installed. Run: pip install lupa",
        )

    calls: list[CallEntry] = []
    total_calls = [0]
    limit_hit = [False]

    # ------------------------------------------------------------------
    # Python callbacks injected into Lua
    # ------------------------------------------------------------------

    def py_robot_call(name, *args):
        """Called by the mock robot table for every robot.* invocation."""
        total_calls[0] += 1
        if total_calls[0] > _MAX_CALLS:
            limit_hit[0] = True
            # Raising here will propagate through Lua as an error;
            # we catch it below and treat limit_hit as a warning.
            raise RuntimeError(
                f"Sandbox call limit reached ({_MAX_CALLS} calls). "
                "The script likely contains an indefinite while/until loop."
            )
        args_str = _fmt_args(*args)
        # gripper("standby") is serialiser boilerplate, not a user action
        is_infra = name in _INFRA_METHODS or (name == "gripper" and '"standby"' in args_str)
        calls.append(CallEntry(method=name, args_str=args_str, is_infra=is_infra))
        return _MOCK_RETURNS.get(name)

    def py_unknown_call(name, *args):
        """Called when Lua invokes an unknown global (e.g. a saved script)."""
        total_calls[0] += 1
        calls.append(CallEntry(
            method=f"<script> {name}",
            args_str=_fmt_args(*args),
            is_infra=False,
        ))

    # ------------------------------------------------------------------
    # Execute
    # ------------------------------------------------------------------

    t0 = time.perf_counter()
    try:
        L = LuaRuntime(unpack_returned_tuples=True)
        L.globals().py_robot_call   = py_robot_call
        L.globals().py_unknown_call = py_unknown_call
        L.execute(_LUA_SETUP)
        L.execute(lua_code)

        duration_ms = (time.perf_counter() - t0) * 1000
        return SandboxResult(
            success=True,
            calls=calls,
            duration_ms=duration_ms,
            total_call_count=total_calls[0],
            limit_reached=limit_hit[0],
        )

    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000
        # If the limit was hit, the structure was still valid — report as warning
        return SandboxResult(
            success=limit_hit[0],      # True if only the limit caused the exception
            calls=calls,
            error=None if limit_hit[0] else _clean_error(str(exc)),
            duration_ms=duration_ms,
            total_call_count=total_calls[0],
            limit_reached=limit_hit[0],
        )


def _clean_error(msg: str) -> str:
    """Strip lupa/Lua internal noise from error messages."""
    # lupa wraps errors as: "[string \"<python>\"]:5: attempt to call a nil value ..."
    # Keep only the first meaningful line, and strip leading line-number prefix.
    first_line = msg.splitlines()[0] if msg else msg
    # Strip "[string ...]:N: " prefix
    if "]:" in first_line:
        try:
            after_bracket = first_line[first_line.rindex("]:") + 2:].strip()
            # Strip leading "N: " line number
            if after_bracket and after_bracket[0].isdigit():
                colon = after_bracket.index(":")
                after_bracket = after_bracket[colon + 1:].strip()
            return after_bracket
        except (ValueError, IndexError):
            pass
    return first_line
