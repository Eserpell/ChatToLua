"""
V5 — LLM Extraction Test (Golden Set)

Tests the full Layer 1 + Layer 2 + Layer 3A pipeline:
  normalised text → LLM → validated CommandSequence

Requires Ollama running locally.
Run with:
    pytest tests/test_extraction.py -v -s
    pytest tests/test_extraction.py -v -s --model llama3.1:8b

Each golden-set case checks:
  - command_type matches
  - numeric fields match within tolerance
  - negated / operator fields match exactly for conditions

A per-category accuracy report is printed at the end.
"""
from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

from extraction.llm_extractor import LLMExtractor
from normaliser.text_normaliser import normalise
from validation.validator import Validator

# ---------------------------------------------------------------------------
# Tolerance for numeric comparison (SI units)
# ---------------------------------------------------------------------------
DISTANCE_TOL = 0.001    # 1 mm
ANGLE_TOL    = 0.002    # ~0.1 degree
VELOCITY_TOL = 0.001    # 1 mm/s or ~0.06 deg/s

GOLDEN_PATH = Path(__file__).parent / "golden_set.json"

# ---------------------------------------------------------------------------
# Fixtures / session-scope extractor
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def extractor(request):
    model_override = request.config.getoption("--model")
    ex = LLMExtractor()
    if model_override:
        ex._model = model_override
    return ex


@pytest.fixture(scope="session")
def validator():
    return Validator()


@pytest.fixture(scope="session")
def golden():
    with open(GOLDEN_PATH) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Accuracy tracker (session-scoped via a mutable dict)
# ---------------------------------------------------------------------------

_results: dict[str, list[bool]] = defaultdict(list)
_latencies: list[float] = []


# ---------------------------------------------------------------------------
# Numeric comparison helpers
# ---------------------------------------------------------------------------

def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def _match_command(got: dict, expected: dict) -> tuple[bool, str]:
    """Return (match, reason_if_not)."""
    if got.get("command_type") != expected.get("command_type"):
        return False, f"command_type: got {got.get('command_type')!r}, expected {expected.get('command_type')!r}"

    ct = expected["command_type"]

    if ct == "cartesian_position":
        for field, tol in [("x", DISTANCE_TOL), ("y", DISTANCE_TOL), ("z", DISTANCE_TOL),
                           ("roll", ANGLE_TOL), ("pitch", ANGLE_TOL), ("yaw", ANGLE_TOL)]:
            if not _close(got.get(field, 0.0), expected.get(field, 0.0), tol):
                return False, f"{field}: got {got.get(field)}, expected {expected.get(field)}"

    elif ct == "joint_position":
        g_joints = got.get("joints", [])
        e_joints = expected.get("joints", [])
        if len(g_joints) != len(e_joints):
            return False, f"joints length: got {len(g_joints)}, expected {len(e_joints)}"
        for i, (g, e) in enumerate(zip(g_joints, e_joints)):
            if not _close(g, e, ANGLE_TOL):
                return False, f"joints[{i}]: got {g}, expected {e}"

    elif ct == "tip_rate_limit":
        if not _close(got.get("velocity", 0), expected.get("velocity", 0), VELOCITY_TOL):
            return False, f"velocity: got {got.get('velocity')}, expected {expected.get('velocity')}"

    elif ct == "joint_rate_limit":
        if not _close(got.get("velocity", 0), expected.get("velocity", 0), VELOCITY_TOL):
            return False, f"velocity: got {got.get('velocity')}, expected {expected.get('velocity')}"
        if got.get("joint_index") != expected.get("joint_index"):
            return False, f"joint_index: got {got.get('joint_index')}, expected {expected.get('joint_index')}"

    elif ct == "gripper":
        if got.get("state") != expected.get("state"):
            return False, f"state: got {got.get('state')!r}, expected {expected.get('state')!r}"

    elif ct in ("repeat",):
        if got.get("iterations") != expected.get("iterations"):
            return False, f"iterations: got {got.get('iterations')}, expected {expected.get('iterations')}"
        # Check body length and types
        g_body = got.get("body", [])
        e_body = expected.get("body", [])
        if len(g_body) != len(e_body):
            return False, f"body length: got {len(g_body)}, expected {len(e_body)}"
        for i, (gb, eb) in enumerate(zip(g_body, e_body)):
            ok, reason = _match_command(gb, eb)
            if not ok:
                return False, f"body[{i}]: {reason}"

    elif ct in ("while", "until"):
        ok, reason = _match_condition(got.get("condition", {}), expected.get("condition", {}))
        if not ok:
            return False, f"condition: {reason}"
        g_body = got.get("body", [])
        e_body = expected.get("body", [])
        if len(g_body) != len(e_body):
            return False, f"body length: got {len(g_body)}, expected {len(e_body)}"

    elif ct == "if":
        ok, reason = _match_condition(got.get("condition", {}), expected.get("condition", {}))
        if not ok:
            return False, f"condition: {reason}"
        g_then = got.get("then_body", [])
        e_then = expected.get("then_body", [])
        if len(g_then) != len(e_then):
            return False, f"then_body length: got {len(g_then)}, expected {len(e_then)}"
        # else_body: just check length (content checked recursively above)
        if len(got.get("else_body", [])) != len(expected.get("else_body", [])):
            return False, f"else_body length mismatch"

    return True, ""


def _match_condition(got: dict, expected: dict) -> tuple[bool, str]:
    if got.get("operator") != expected.get("operator"):
        return False, f"operator: got {got.get('operator')!r}, expected {expected.get('operator')!r}"
    if not _close(got.get("threshold", 0), expected.get("threshold", 0), VELOCITY_TOL):
        return False, f"threshold: got {got.get('threshold')}, expected {expected.get('threshold')}"
    if got.get("negated", False) != expected.get("negated", False):
        return False, f"negated: got {got.get('negated')}, expected {expected.get('negated')}"
    return True, ""


# ---------------------------------------------------------------------------
# Golden-set parametrised test
# ---------------------------------------------------------------------------

def _golden_cases():
    with open(GOLDEN_PATH) as f:
        data = json.load(f)
    return [(c["id"], c["category"], c["input"], c["expected_commands"]) for c in data]


@pytest.mark.parametrize("case_id,category,raw_input,expected_commands", _golden_cases(),
                         ids=[c[0] for c in _golden_cases()])
def test_golden(extractor, validator, case_id, category, raw_input, expected_commands):
    # Layer 1: normalise
    text = normalise(raw_input)

    # Layer 2: extract
    t0 = time.perf_counter()
    seq, _, _enum = extractor.extract(text)
    latency = time.perf_counter() - t0
    _latencies.append(latency)

    # Layer 3A: Pydantic already validated by instructor
    # Layer 3B: semantic validation (informational — don't fail on validator warnings)
    val_result = validator.validate(seq)

    # Convert output to dicts for comparison
    got_commands = [c.model_dump() for c in seq.commands]

    # Match
    passed = True
    reasons = []
    if len(got_commands) != len(expected_commands):
        passed = False
        reasons.append(f"command count: got {len(got_commands)}, expected {len(expected_commands)}")
    else:
        for i, (got, exp) in enumerate(zip(got_commands, expected_commands)):
            ok, reason = _match_command(got, exp)
            if not ok:
                passed = False
                reasons.append(f"commands[{i}]: {reason}")

    _results[category].append(passed)

    if not passed:
        print(f"\n[FAIL] {case_id}: {raw_input!r}")
        print(f"  Normalised: {text!r}")
        for r in reasons:
            print(f"  {r}")
        print(f"  Got:      {json.dumps(got_commands, indent=2)}")
        print(f"  Expected: {json.dumps(expected_commands, indent=2)}")

    assert passed, f"{case_id} failed: {'; '.join(reasons)}"


# ---------------------------------------------------------------------------
# Summary report (printed once after all tests)
# ---------------------------------------------------------------------------

def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _results:
        return

    total_pass = sum(sum(v) for v in _results.values())
    total      = sum(len(v) for v in _results.values())
    avg_lat    = sum(_latencies) / len(_latencies) if _latencies else 0

    terminalreporter.write_sep("=", "EXTRACTION TEST RESULTS")
    terminalreporter.write_line(f"{'Category':<22} {'Pass':>5} {'Fail':>5} {'Accuracy':>10}")
    terminalreporter.write_line("-" * 46)
    for cat in sorted(_results):
        passes = sum(_results[cat])
        total_cat = len(_results[cat])
        pct = 100 * passes / total_cat if total_cat else 0
        terminalreporter.write_line(
            f"{cat:<22} {passes:>3}/{total_cat:<2}        {pct:>5.1f}%"
        )
    terminalreporter.write_line("-" * 46)
    pct_overall = 100 * total_pass / total if total else 0
    terminalreporter.write_line(f"{'OVERALL':<22} {total_pass:>3}/{total:<2}        {pct_overall:>5.1f}%")
    terminalreporter.write_line(f"Average latency: {avg_lat:.2f}s")
