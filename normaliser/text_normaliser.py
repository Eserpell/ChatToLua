"""
Layer 1 — Text Normaliser

Converts all numeric values to SI units. Language understanding (control
flow, gripper shorthands, operator words, sequence structure, etc.) is
left entirely to the LLM.

SI conversions applied:
  Angles   : degrees / ° → radians
  Distance : cm → m, mm → m, inches → m
  Velocity : cm/s → m/s, mm/s → m/s, deg/s → rad/s
  Already-SI units (m, rad, rad/s, m/s) are normalised in format only.
"""
import math
import re

_DEG_TO_RAD = math.pi / 180


def _fmt(v: float) -> str:
    """Format a float with up to 6 significant figures, no trailing zeros."""
    return f"{v:.6g}"


# ---------------------------------------------------------------------------
# Number word → digit replacements
# Ordered so longer phrases ("point five") are matched before single words.
# ---------------------------------------------------------------------------

_WORD_NUMBER_PATTERNS: list[tuple[str, str]] = [
    (r'\bpoint\s+five\b',       '.5'),
    (r'\bpoint\s+two\s+five\b', '.25'),
    (r'\bzero\b',    '0'),
    (r'\bone\b',     '1'),
    (r'\btwo\b',     '2'),
    (r'\bthree\b',   '3'),
    (r'\bfour\b',    '4'),
    (r'\bfive\b',    '5'),
    (r'\bsix\b',     '6'),
    (r'\bseven\b',   '7'),
    (r'\beight\b',   '8'),
    (r'\bnine\b',    '9'),
    (r'\bten\b',     '10'),
    (r'\bhalf\b',    '0.5'),
    (r'\bquarter\b', '0.25'),
    (r'\bminus\b',   '-'),
    (r'\bnegative\b','-'),
    (r'\bplus\b',    '+'),
]


def _replace_word_numbers(text: str) -> str:
    for pattern, replacement in _WORD_NUMBER_PATTERNS:
        text = re.sub(pattern, replacement, text)
    # Collapse "- 90" → "-90" (minus/negative word leaves a space before the digit)
    text = re.sub(r'-\s+(\d)', r'-\1', text)
    return text


# Pattern that matches a comma-separated list (or single value) of numbers.
_NUM_LIST = r'((?:-?\d+\.?\d*\s*,\s*)*-?\d+\.?\d*)'


def _apply_unit_conversions(text: str) -> str:
    """Convert all unit-bearing numbers to SI in-place."""

    # ----------------------------------------------------------------
    # VELOCITY — must be applied before angular/distance to prevent
    #            "deg" in "deg/s" from being caught by the angle rule.
    # ----------------------------------------------------------------

    # cm/s → m/s
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:centimetres?|centimeters?|cm)\s*(?:per\s+second|/s)',
        lambda m: _fmt(float(m.group(1)) * 0.01) + ' m/s',
        text, flags=re.IGNORECASE,
    )
    # mm/s → m/s
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:millimetres?|millimeters?|mm)\s*(?:per\s+second|/s)',
        lambda m: _fmt(float(m.group(1)) * 0.001) + ' m/s',
        text, flags=re.IGNORECASE,
    )
    # deg/s → rad/s  (list-aware)
    text = re.sub(
        _NUM_LIST + r'\s*(?:degrees?|deg)\s*(?:per\s+second|/s)',
        lambda m: _convert_each_number(m.group(1), _DEG_TO_RAD) + ' rad/s',
        text, flags=re.IGNORECASE,
    )
    # m/s — already SI, normalise format
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:metres?|meters?|m)\s*(?:per\s+second|/s)',
        lambda m: _fmt(float(m.group(1))) + ' m/s',
        text, flags=re.IGNORECASE,
    )
    # rad/s — already SI, normalise format
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:radians?|rad)\s*(?:per\s+second|/s)',
        lambda m: _fmt(float(m.group(1))) + ' rad/s',
        text, flags=re.IGNORECASE,
    )

    # ----------------------------------------------------------------
    # ANGLES
    # ----------------------------------------------------------------

    # degrees (word / abbreviation) — list-aware
    text = re.sub(
        _NUM_LIST + r'\s*(?:degrees?|deg)\b',
        lambda m: _convert_each_number(m.group(1), _DEG_TO_RAD) + ' rad',
        text, flags=re.IGNORECASE,
    )
    # ° symbol
    text = re.sub(
        r'(-?\d+\.?\d*)' + '\u00b0',
        lambda m: _fmt(float(m.group(1)) * _DEG_TO_RAD) + ' rad',
        text,
    )
    # radians — already SI, normalise to "rad"
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:radians?|rad)\b',
        lambda m: _fmt(float(m.group(1))) + ' rad',
        text, flags=re.IGNORECASE,
    )

    # ----------------------------------------------------------------
    # DISTANCE
    # ----------------------------------------------------------------

    # mm → m
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:millimetres?|millimeters?|mm)\b',
        lambda m: _fmt(float(m.group(1)) * 0.001) + ' m',
        text, flags=re.IGNORECASE,
    )
    # cm → m
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:centimetres?|centimeters?|cm)\b',
        lambda m: _fmt(float(m.group(1)) * 0.01) + ' m',
        text, flags=re.IGNORECASE,
    )
    # inches → m
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:inches?|inch|in)\b(?!")',
        lambda m: _fmt(float(m.group(1)) * 0.0254) + ' m',
        text, flags=re.IGNORECASE,
    )
    # metres (full word) — already SI, normalise format + abbreviate
    text = re.sub(
        r'(-?\d+\.?\d*)\s*(?:metres?|meters?)\b',
        lambda m: _fmt(float(m.group(1))) + ' m',
        text, flags=re.IGNORECASE,
    )
    # bare "m" — digit immediately adjacent or space-separated, not followed by /
    text = re.sub(
        r'(-?\d+\.?\d*)\s*m\b(?!\s*/)',
        lambda m: _fmt(float(m.group(1))) + ' m',
        text, flags=re.IGNORECASE,
    )

    return text


def _convert_each_number(nums_text: str, factor: float) -> str:
    """Apply factor to every number in a comma/space-separated string."""
    return re.sub(
        r'-?\d+\.?\d*',
        lambda m: _fmt(float(m.group()) * factor),
        nums_text,
    )


def _collapse_whitespace(text: str) -> str:
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\s*,\s*$', '', text)   # trailing comma
    return text.strip()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def normalise(text: str) -> str:
    """
    Convert a natural language robot command string to SI units.
    Language understanding is left entirely to the LLM.

    Transformations (in order):
      1. Lowercase + strip
      2. Newline normalisation  (line-wrap newlines → single space)
      3. Number words  (minus, half, five → -, 0.5, 5)
      4. Unit conversion  (90 degrees → 1.5708 rad, 10 cm/s → 0.1 m/s, …)
      5. Whitespace collapse
    """
    text = text.strip().lower()
    text = re.sub(r'\s*\n\s*', ' ', text)
    text = _replace_word_numbers(text)
    text = _apply_unit_conversions(text)
    text = _collapse_whitespace(text)
    return text
