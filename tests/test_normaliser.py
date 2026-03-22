"""
V2 — Text Normaliser Tests

Verifies number words and unit conversion to SI.
Language-understanding behaviour (control flow, gripper shorthands,
operator words, etc.) is handled by the LLM and not tested here.
"""
import math
import pytest
from normaliser.text_normaliser import normalise

_DEG_TO_RAD = math.pi / 180


def _fmt(v: float) -> str:
    return f"{v:.6g}"


# ---------------------------------------------------------------------------
# Whitespace and basic cleaning
# ---------------------------------------------------------------------------

def test_strips_leading_trailing_whitespace():
    assert normalise("  move to x=0.3  ") == "move to x=0.3"

def test_collapses_internal_whitespace():
    assert normalise("move   to   x=0.3") == "move to x=0.3"

def test_lowercases():
    assert normalise("MOVE TO X=0.3") == "move to x=0.3"

def test_strips_trailing_comma():
    assert normalise("open the gripper,") == "open the gripper"

def test_normalises_newlines_to_space():
    result = normalise("move to x=0.1\ny=0.2 z=0.3")
    assert "\n" not in result
    assert "move to x=0.1 y=0.2 z=0.3" == result


# ---------------------------------------------------------------------------
# Number word → digit
# ---------------------------------------------------------------------------

def test_word_zero():
    assert normalise("zero") == "0"

def test_word_half():
    assert normalise("half a metre") == "0.5 a metre"

def test_word_minus():
    result = normalise("minus 90 degrees")
    assert _fmt(-90 * _DEG_TO_RAD) in result
    assert "rad" in result

def test_word_negative():
    result = normalise("negative 45 degrees")
    assert _fmt(-45 * _DEG_TO_RAD) in result
    assert "rad" in result

def test_word_numbers_in_list():
    result = normalise("set joints to zero, minus 90, 90")
    assert "0" in result
    assert "-90" in result


# ---------------------------------------------------------------------------
# Unit conversion — angular
# ---------------------------------------------------------------------------

def test_convert_degrees_word():
    assert normalise("90 degrees") == _fmt(90 * _DEG_TO_RAD) + " rad"

def test_convert_degrees_abbreviation():
    assert normalise("90 deg") == _fmt(90 * _DEG_TO_RAD) + " rad"

def test_convert_degrees_symbol():
    assert normalise("90\u00b0") == _fmt(90 * _DEG_TO_RAD) + " rad"

def test_convert_radians_word():
    assert normalise("1.5708 radians") == "1.5708 rad"

def test_convert_radians_abbreviation():
    assert normalise("1.5708 rad") == "1.5708 rad"

def test_convert_negative_degrees():
    assert normalise("-90 degrees") == _fmt(-90 * _DEG_TO_RAD) + " rad"

def test_convert_degrees_in_list():
    result = normalise("joints 0, 45, -90, 0, 45, 0 degrees")
    assert "rad" in result
    assert _fmt(45 * _DEG_TO_RAD) in result
    assert _fmt(-90 * _DEG_TO_RAD) in result


# ---------------------------------------------------------------------------
# Unit conversion — distance
# ---------------------------------------------------------------------------

def test_convert_centimetres():
    assert normalise("30 cm") == "0.3 m"

def test_convert_centimetres_full_word():
    assert normalise("30 centimetres") == "0.3 m"

def test_convert_millimetres():
    assert normalise("500 mm") == "0.5 m"

def test_convert_metres_full_word():
    assert normalise("0.5 metres") == "0.5 m"

def test_convert_metres_word_with_space():
    assert normalise("0.5 m") == "0.5 m"

def test_convert_inches():
    assert normalise("2 inches") == _fmt(2 * 0.0254) + " m"

def test_convert_mixed_distance_units():
    result = normalise("x=30cm, y=0.1 metres, z=500mm")
    assert "0.3 m" in result
    assert "0.1 m" in result
    assert "0.5 m" in result


# ---------------------------------------------------------------------------
# Unit conversion — velocity
# ---------------------------------------------------------------------------

def test_convert_cm_per_second():
    assert normalise("10 cm per second") == "0.1 m/s"

def test_convert_cm_slash_s():
    assert normalise("10 cm/s") == "0.1 m/s"

def test_convert_mm_per_second():
    assert normalise("50 mm/s") == "0.05 m/s"

def test_convert_deg_per_second():
    assert normalise("30 degrees per second") == _fmt(30 * _DEG_TO_RAD) + " rad/s"

def test_convert_deg_slash_s():
    assert normalise("30 deg/s") == _fmt(30 * _DEG_TO_RAD) + " rad/s"

def test_convert_rad_per_second():
    assert normalise("0.5 rad/s") == "0.5 rad/s"

def test_convert_metres_per_second():
    assert normalise("0.1 metres per second") == "0.1 m/s"


# ---------------------------------------------------------------------------
# No double conversion
# ---------------------------------------------------------------------------

def test_no_double_conversion():
    assert normalise("90 degrees").count("rad") == 1

def test_already_in_si_no_unit_tag():
    assert "[unit:" not in normalise("move to x=0.3")


# ---------------------------------------------------------------------------
# Combined realistic inputs
# ---------------------------------------------------------------------------

def test_realistic_cartesian():
    result = normalise("Move the arm to x=30cm, y=0.1m, z=500mm, pitch minus 90 degrees")
    assert "0.3 m" in result
    assert "0.1 m" in result
    assert "0.5 m" in result
    assert _fmt(-90 * _DEG_TO_RAD) in result
    assert "rad" in result

def test_realistic_joints_with_list():
    result = normalise("Set joints to 0, 45, minus 90, 0, 45, 0 degrees")
    assert _fmt(-90 * _DEG_TO_RAD) in result
    assert "rad" in result

def test_realistic_rate_limit():
    assert "0.1 m/s" in normalise("Set the tip speed to 10 cm per second")

def test_multiline_input_flattened():
    # Mid-sentence line wraps should become spaces; values still convert
    result = normalise("move to x=0.1 y=0.2\nz=30cm with pitch 45\ndegrees")
    assert "\n" not in result
    assert "0.3 m" in result
    assert _fmt(45 * _DEG_TO_RAD) in result
