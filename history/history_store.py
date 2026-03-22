"""
Run History Store

Persists pipeline run entries to disk so they survive across sessions.
Each entry is a single JSON file under history/runs/<timestamp>.json.

Stored fields per entry:
    timestamp      ISO string
    input          raw user text
    command_count  int
    latency        float (seconds)
    enumeration    Pass-1 enumeration text
    lua            generated Lua source
    seq            CommandSequence serialised via model_dump()
    val_issues     list of {path, message, suggestion, is_unit_warning}
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

_DEFAULT_RUNS_DIR = Path(__file__).parent / "runs"


class HistoryStore:

    def __init__(self, runs_dir: Path = _DEFAULT_RUNS_DIR):
        self._dir = runs_dir
        self._dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def save(self, entry: dict[str, Any]) -> Path:
        """Persist a history entry dict to disk.  Returns the file path."""
        # Build a safe filename from the timestamp
        ts = entry["timestamp"].replace(":", "-").replace(" ", "_")
        path = self._dir / f"{ts}.json"

        from schema.commands import CommandSequence
        from validation.validator import ValidationResult

        seq: CommandSequence = entry["result"]["seq"]
        val_result: ValidationResult = entry["result"]["val_result"]

        record = {
            "timestamp":     entry["timestamp"],
            "input":         entry["input"],
            "command_count": entry["command_count"],
            "latency":       entry["latency"],
            "enumeration":   entry["result"]["enumeration"],
            "lua":           entry["result"]["lua"],
            "seq":           seq.model_dump(),
            "val_issues":    [asdict(i) for i in val_result.issues],
        }
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        return path

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def load_all(self) -> list[dict[str, Any]]:
        """Return all saved entries, newest first, in the same shape that
        app.py stores in st.session_state.chat_history."""
        from schema.commands import CommandSequence
        from validation.validator import ValidationIssue, ValidationResult

        entries = []
        for path in sorted(self._dir.glob("*.json"), reverse=True):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                seq = CommandSequence.model_validate(record["seq"])
                issues = [
                    ValidationIssue(
                        path=i["path"],
                        message=i["message"],
                        suggestion=i.get("suggestion"),
                        is_unit_warning=i.get("is_unit_warning", False),
                    )
                    for i in record.get("val_issues", [])
                ]
                val_result = ValidationResult(
                    passed=not any(not i.is_unit_warning for i in issues),
                    issues=issues,
                )
                entries.append({
                    "timestamp":     record["timestamp"],
                    "input":         record["input"],
                    "command_count": record["command_count"],
                    "latency":       record["latency"],
                    "result": {
                        "seq":         seq,
                        "latency":     record["latency"],
                        "enumeration": record.get("enumeration", ""),
                        "lua":         record["lua"],
                        "val_result":  val_result,
                        "input":       record["input"],
                    },
                })
            except Exception:
                pass  # skip corrupt files silently
        return entries
