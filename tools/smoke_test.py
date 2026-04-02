"""
V6 — End-to-End Smoke Test

Runs the complete pipeline for a set of diverse inputs:
  natural language  →  normalise  →  LLM extract  →  validate  →  Lua file

Usage:
    python tools/smoke_test.py
    python tools/smoke_test.py --model llama3.1:8b --out output/smoke
    python tools/smoke_test.py --input "Open the gripper"

Output: one .lua file per input in the output directory.
"""
import argparse
import sys
import time
from pathlib import Path

# Allow running from project root
sys.path.insert(0, str(Path(__file__).parent.parent))

from extraction.llm_extractor import LLMExtractor
from normaliser.text_normaliser import normalise
from schema.commands import (
    CommandSequence, GripperCommand, MoveIncrementallyCommand,
    WaitUntilCommand, ConditionExpression,
)
from scripts.script_library import ScriptLibrary, ScriptParameter
from serialisation.lua_serialiser import LuaSerialiser
from validation.validator import Validator

# ---------------------------------------------------------------------------
# Default smoke-test inputs — one per command category
# ---------------------------------------------------------------------------

_SMOKE_INPUTS = [
    # Primitive commands
    "Move to x=0.3m y=0.1m z=0.5m",
    "Move the arm to x=0.3m, y=0.1m, z=0.5m, pitch down 90 degrees",
    "Set joints to 0, 45, -90, 0, 45, 0 degrees",
    "Set the tip speed limit to 0.1 metres per second",
    "Limit all joints to 30 degrees per second",
    "Set joint 3 speed limit to 0.5 rad/s",
    "Open the gripper",
    "Close the gripper",
    # Control flow — basic
    "Repeat 3 times: open the gripper then close the gripper",
    "While gripper_force is less than 10.0, close the gripper",
    "Close the gripper until gripper_force exceeds 15.0",
    "If gripper_force < 10.0, close the gripper",
    "If gripper_force < 20.0 close the gripper else open it",
    # Multi-command
    "Set tip speed to 0.1 m/s, move to x=0.3m y=0.0m z=0.5m, then close the gripper",
    # Full orientation (roll + pitch + yaw together)
    "Move to x=0.4m y=0.0m z=0.6m with roll 45 degrees, pitch 90 degrees, yaw 30 degrees",
    # Repeat with more than two body commands
    "Repeat 5 times: move to x=0.3m y=0.0m z=0.5m, close the gripper, open the gripper, move to x=0.0m y=0.0m z=0.3m",
    # NOT condition
    "If joint_angle[0] is not equal to 0, set joints to 0, 0, 0, 0, 0, 0 degrees",
    # Nested: while containing if/else
    "While gripper_force < 5.0: if joint_angle[0] < 1.57 rad move to x=0.2m y=0.0m z=0.4m else open the gripper",
    # Multi-level nesting: repeat → if → gripper
    "Repeat 4 times: if gripper_force < 10.0 close the gripper else open the gripper, then move to x=0.3m y=0.1m z=0.5m",
    # While with multiple body commands
    "While gripper_force < 20.0: close the gripper, set tip speed to 0.05 m/s, move to x=0.1m y=0.0m z=0.3m",
]


# ---------------------------------------------------------------------------
# call_script seeding and test inputs
# ---------------------------------------------------------------------------

_CALL_SCRIPT_NAME = "smoke_grasp"

_CALL_SCRIPT_INPUTS = [
    # Bare name
    _CALL_SCRIPT_NAME,
    # "run" prefix
    f"run {_CALL_SCRIPT_NAME}",
    # Parameter override
    f"{_CALL_SCRIPT_NAME} with gripper_force 12.0",
    # "run" + parameter override
    f"run {_CALL_SCRIPT_NAME} with gripper_force 8.0",
]


def _seed_call_script() -> None:
    """
    Write a minimal 'smoke_grasp' script to the script library so the extractor
    can recognise it in call_script inputs.  Idempotent — safe to call every run.
    """
    seq = CommandSequence(
        commands=[
            MoveIncrementallyCommand(command_type="move_incrementally", dx=0.05),
            GripperCommand(command_type="gripper", state="close"),
            WaitUntilCommand(
                command_type="wait_until",
                condition=ConditionExpression(
                    variable="gripper_force",
                    operator=">",
                    threshold=10.0,
                )
            ),
        ],
        confidence=1.0,
        requires_clarification=False,
    )
    params = [ScriptParameter(name="gripper_force", default=10.0, field="gripper_force")]
    ScriptLibrary().save(_CALL_SCRIPT_NAME, seq, params)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run_smoke_test(
    inputs: list[str],
    model_override: str | None,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    # Seed the call_script test fixture before creating the extractor so the
    # script appears in the system prompt from the very first extraction call.
    if any(_CALL_SCRIPT_NAME in s for s in inputs):
        _seed_call_script()
        print(f"[setup] seeded '{_CALL_SCRIPT_NAME}' script for call_script tests\n")

    extractor = LLMExtractor()
    if model_override:
        extractor._model = model_override

    validator = Validator()
    serialiser = LuaSerialiser()

    total = len(inputs)
    passed = 0
    failed_cases: list[tuple[str, str]] = []

    print(f"\nRunning {total} smoke-test inputs  ->  {output_dir}/\n")
    print(f"{'#':<4} {'Status':<8} {'Latency':>8}  Input")
    print("-" * 78)

    for i, raw_input in enumerate(inputs, start=1):
        # --- Layer 1 ---
        normalised = normalise(raw_input)

        # --- Layer 2 ---
        t0 = time.perf_counter()
        try:
            seq, latency, _enum = extractor.extract(normalised)
        except Exception as exc:
            latency = time.perf_counter() - t0
            reason = f"Extraction error: {exc!s:.120}"
            print(f"{i:<4} {'FAIL':<8} {latency:>7.2f}s  {raw_input}")
            print(f"     {reason}")
            failed_cases.append((raw_input, reason))
            continue

        if seq.requires_clarification:
            reason = f"Needs clarification: {seq.clarification_question}"
            print(f"{i:<4} {'SKIP':<8} {latency:>7.2f}s  {raw_input}")
            print(f"     {reason}")
            failed_cases.append((raw_input, reason))
            continue

        # --- Layer 3 ---
        val_result = validator.validate(seq)

        # --- Layer 4 ---
        lua_code = serialiser.serialise(seq, raw_input)

        # Write .lua file
        slug = raw_input[:40].replace(" ", "_").replace("/", "-")
        slug = "".join(c for c in slug if c.isalnum() or c in "_-")
        out_path = output_dir / f"smoke_{i:02d}_{slug}.lua"
        out_path.write_text(lua_code, encoding="utf-8")

        # Print summary
        cmd_types = [c.command_type for c in seq.commands]
        warnings = [w for w in val_result.issues if w.is_unit_warning]
        errors = [w for w in val_result.issues if not w.is_unit_warning]
        status = "PASS" if not errors else "WARN"
        print(f"{i:<4} {status:<8} {latency:>7.2f}s  {raw_input}")
        print(f"     ->{cmd_types}  [{out_path.name}]")
        if warnings:
            for w in warnings:
                print(f"     [WARN] {w.message}")
        if errors:
            for e in errors:
                print(f"     [ERR]  {e.message}")

        if not errors:
            passed += 1

    # --- Summary ---
    print("-" * 78)
    pct = 100 * passed / total if total else 0
    print(f"\nResult: {passed}/{total} passed ({pct:.1f}%)")
    if failed_cases:
        print("\nFailed/skipped inputs:")
        for raw, reason in failed_cases:
            print(f"  • {raw!r}")
            print(f"    {reason}")

    print(f"\nLua files written to: {output_dir.resolve()}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="ChatToLua end-to-end smoke test")
    parser.add_argument("--model", default=None, help="Override LLM model")
    parser.add_argument(
        "--out", default="output/smoke", help="Output directory for Lua files"
    )
    parser.add_argument(
        "--input", default=None, help="Single input string to test (instead of default set)"
    )
    args = parser.parse_args()

    inputs = [args.input] if args.input else _SMOKE_INPUTS + _CALL_SCRIPT_INPUTS
    run_smoke_test(
        inputs=inputs,
        model_override=args.model,
        output_dir=Path(args.out),
    )


if __name__ == "__main__":
    main()
