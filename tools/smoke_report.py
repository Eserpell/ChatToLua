"""
V6 — Detailed Smoke Test Runner for Report

Runs the full pipeline and captures every intermediate step for each input:
  - Layer 1 output  (normalised text)
  - Layer 2 Pass 1  (enumeration from LLM)
  - Layer 2 Pass 2  (extracted CommandSequence as JSON)
  - Layer 3 output  (validation result + any issues)
  - Layer 4 output  (Lua code)
  - Latency, confidence, command types, retry count

Writes results to: output/smoke_report/results.json
Usage:
    python tools/smoke_report.py
"""
import json
import sys
import time
from pathlib import Path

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

# ── Smoke inputs (mirrors smoke_test.py) ─────────────────────────────────────

_SMOKE_INPUTS = [
    "Move to x=0.3m y=0.1m z=0.5m",
    "Move the arm to x=0.3m, y=0.1m, z=0.5m, pitch down 90 degrees",
    "Set joints to 0, 45, -90, 0, 45, 0 degrees",
    "Set the tip speed limit to 0.1 metres per second",
    "Limit all joints to 30 degrees per second",
    "Set joint 3 speed limit to 0.5 rad/s",
    "Open the gripper",
    "Close the gripper",
    "Repeat 3 times: open the gripper then close the gripper",
    "While gripper_force is less than 10.0, close the gripper",
    "Close the gripper until gripper_force exceeds 15.0",
    "If gripper_force < 10.0, close the gripper",
    "If gripper_force < 20.0 close the gripper else open it",
    "Set tip speed to 0.1 m/s, move to x=0.3m y=0.0m z=0.5m, then close the gripper",
    "Move to x=0.4m y=0.0m z=0.6m with roll 45 degrees, pitch 90 degrees, yaw 30 degrees",
    "Repeat 5 times: move to x=0.3m y=0.0m z=0.5m, close the gripper, open the gripper, move to x=0.0m y=0.0m z=0.3m",
    "If joint_angle[0] is not equal to 0, set joints to 0, 0, 0, 0, 0, 0 degrees",
    "While gripper_force < 5.0: if joint_angle[0] < 1.57 rad move to x=0.2m y=0.0m z=0.4m else open the gripper",
    "Repeat 4 times: if gripper_force < 10.0 close the gripper else open the gripper, then move to x=0.3m y=0.1m z=0.5m",
    "While gripper_force < 20.0: close the gripper, set tip speed to 0.05 m/s, move to x=0.1m y=0.0m z=0.3m",
]

_CALL_SCRIPT_NAME = "smoke_grasp"
_CALL_SCRIPT_INPUTS = [
    _CALL_SCRIPT_NAME,
    f"run {_CALL_SCRIPT_NAME}",
    f"{_CALL_SCRIPT_NAME} with gripper_force 12.0",
    f"run {_CALL_SCRIPT_NAME} with gripper_force 8.0",
]


def _seed_call_script() -> None:
    seq = CommandSequence(
        commands=[
            MoveIncrementallyCommand(command_type="move_incrementally", dx=0.05),
            GripperCommand(command_type="gripper", state="close"),
            WaitUntilCommand(
                command_type="wait_until",
                condition=ConditionExpression(
                    variable="gripper_force", operator=">", threshold=10.0,
                )
            ),
        ],
        confidence=1.0,
        requires_clarification=False,
    )
    params = [ScriptParameter(name="gripper_force", default=10.0, field="gripper_force")]
    ScriptLibrary().save(_CALL_SCRIPT_NAME, seq, params)


# ── Category labels ───────────────────────────────────────────────────────────

_CATEGORIES = [
    "Primitive", "Primitive", "Primitive", "Primitive",
    "Primitive", "Primitive", "Primitive", "Primitive",
    "Control flow", "Control flow", "Control flow", "Control flow", "Control flow",
    "Multi-command",
    "Full orientation",
    "Repeat (multi-body)",
    "NOT condition",
    "Nested while/if",
    "Nested repeat/if",
    "While (multi-body)",
    # call_script
    "call_script", "call_script", "call_script", "call_script",
]


# ── Runner ────────────────────────────────────────────────────────────────────

def run(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    _seed_call_script()
    print("[setup] seeded smoke_grasp fixture\n")

    all_inputs = _SMOKE_INPUTS + _CALL_SCRIPT_INPUTS

    extractor = LLMExtractor()
    validator = Validator()
    serialiser = LuaSerialiser()

    results = []

    print(f"{'#':<4} {'Status':<8} {'Latency':>8}  Input")
    print("-" * 78)

    for i, raw in enumerate(all_inputs, 1):
        cat = _CATEGORIES[i - 1] if i - 1 < len(_CATEGORIES) else "?"
        record: dict = {
            "index": i,
            "category": cat,
            "raw_input": raw,
            "layer1_normalised": None,
            "layer2_pass1_enumeration": None,
            "layer2_pass2_json": None,
            "layer3_validation_passed": None,
            "layer3_issues": [],
            "layer4_lua": None,
            "command_types": [],
            "confidence": None,
            "requires_clarification": False,
            "clarification_question": None,
            "latency_s": None,
            "status": "FAIL",
            "error": None,
        }

        # Layer 1
        normalised = normalise(raw)
        record["layer1_normalised"] = normalised

        # Layer 2
        t0 = time.perf_counter()
        try:
            seq, latency, enum_text = extractor.extract(normalised)
        except Exception as exc:
            record["latency_s"] = round(time.perf_counter() - t0, 3)
            record["error"] = str(exc)
            record["status"] = "ERROR"
            print(f"{i:<4} {'ERROR':<8} {record['latency_s']:>7.2f}s  {raw}")
            print(f"     {str(exc)[:100]}")
            results.append(record)
            continue

        record["latency_s"] = round(latency, 3)
        record["layer2_pass1_enumeration"] = enum_text
        record["layer2_pass2_json"] = json.loads(seq.model_dump_json())
        record["confidence"] = seq.confidence
        record["requires_clarification"] = seq.requires_clarification
        record["clarification_question"] = seq.clarification_question
        record["command_types"] = [c.command_type for c in seq.commands]

        if seq.requires_clarification:
            record["status"] = "SKIP"
            print(f"{i:<4} {'SKIP':<8} {latency:>7.2f}s  {raw}")
            results.append(record)
            continue

        # Layer 3
        val_result = validator.validate(seq)
        record["layer3_validation_passed"] = val_result.passed
        record["layer3_issues"] = [
            {
                "path": iss.path,
                "message": iss.message,
                "suggestion": iss.suggestion,
                "is_unit_warning": iss.is_unit_warning,
            }
            for iss in val_result.issues
        ]

        errors = [w for w in val_result.issues if not w.is_unit_warning]
        warnings = [w for w in val_result.issues if w.is_unit_warning]

        # Layer 4
        lua_code = serialiser.serialise(seq, raw)
        record["layer4_lua"] = lua_code

        slug = raw[:40].replace(" ", "_").replace("/", "-")
        slug = "".join(c for c in slug if c.isalnum() or c in "_-")
        out_path = output_dir / f"smoke_{i:02d}_{slug}.lua"
        out_path.write_text(lua_code, encoding="utf-8")

        status = "PASS" if not errors else ("WARN" if not errors else "FAIL")
        status = "WARN" if warnings and not errors else status
        record["status"] = status

        print(f"{i:<4} {status:<8} {latency:>7.2f}s  {raw}")
        print(f"     -> {record['command_types']}")
        for w in warnings:
            print(f"     [WARN] {w.message}")
        for e in errors:
            print(f"     [ERR]  {e.message}")

        results.append(record)

    # Summary
    total = len(results)
    passed = sum(1 for r in results if r["status"] in ("PASS", "WARN"))
    failed = sum(1 for r in results if r["status"] in ("FAIL", "ERROR"))
    skipped = sum(1 for r in results if r["status"] == "SKIP")
    latencies = [r["latency_s"] for r in results if r["latency_s"] is not None]
    avg_latency = sum(latencies) / len(latencies) if latencies else 0.0
    total_time = sum(latencies)

    print("-" * 78)
    print(f"\nResult: {passed}/{total} passed ({100*passed/total:.1f}%)")
    print(f"Average latency: {avg_latency:.2f}s   Total: {total_time:.1f}s\n")

    # Write JSON results
    summary = {
        "total": total,
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "avg_latency_s": round(avg_latency, 3),
        "total_time_s": round(total_time, 1),
        "cases": results,
    }
    json_path = output_dir / "results.json"
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Results written to: {json_path.resolve()}")


if __name__ == "__main__":
    run(Path("output/smoke_report"))
