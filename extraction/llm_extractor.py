"""
Layer 2 — LLM Command Extractor

Takes normalised text and returns a validated CommandSequence Pydantic object.
Uses the `instructor` library for cloud providers (anthropic, openai) and a
lightweight manual JSON-parse loop for Ollama, to avoid instructor's verbose
schema injection that confuses smaller local models.

Provider is configured via config/llm_config.yaml:
  provider: ollama | anthropic | openai
  model: llama3.2:latest | claude-haiku-4-5 | gpt-4o-mini | ...
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import instructor
import yaml
from openai import OpenAI
from pydantic import ValidationError

from extraction.prompts import (
    ENUMERATION_PROMPT,
    SYSTEM_PROMPT,
    VALID_TAGS,
    build_system_prompt,
)


def _parse_tags(enumeration: str) -> frozenset[str]:
    """Extract the set of valid command-type tags from a Pass 1 enumeration."""
    found = re.findall(r"\[(\w+)\]", enumeration)
    return frozenset(found) & VALID_TAGS


def _strip_tags(enumeration: str) -> str:
    """Remove [tag] prefixes from a tagged enumeration before sending to Pass 2."""
    return re.sub(r"\[(\w+)\]\s*", "", enumeration)
from positions.position_registry import PositionRegistry
from schema.commands import CommandSequence
from scripts.script_library import ScriptLibrary

_DEFAULT_CONFIG = Path(__file__).parent.parent / "config" / "llm_config.yaml"


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _load_llm_config(path: Path = _DEFAULT_CONFIG) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# Extractor
# ---------------------------------------------------------------------------

class LLMExtractor:
    """
    Converts a normalised text string to a CommandSequence.

    Usage:
        extractor = LLMExtractor()
        result, latency = extractor.extract("move to x=0.3 y=0.1 z=0.5")
        print(result.commands)
    """

    def __init__(
        self,
        config_path: Path = _DEFAULT_CONFIG,
        script_library: ScriptLibrary | None = None,
        position_registry: PositionRegistry | None = None,
    ):
        cfg = _load_llm_config(config_path)
        self._cfg = cfg
        self._provider = cfg.get("provider", "ollama")
        self._script_library = script_library or ScriptLibrary()
        self._position_registry = position_registry or PositionRegistry()
        self._model = cfg.get("model", "llama3.2:latest")
        self._temperature = cfg.get("temperature", 0.0)
        self._max_retries = cfg.get("max_retries", 3)
        self._timeout = cfg.get("timeout_s", 30)
        self._no_think = cfg.get("no_think", False)

        # Cloud providers use instructor for schema-enforced extraction.
        # Ollama uses a lightweight manual loop (see _extract_ollama) because
        # instructor injects 8-10k tokens of JSON schema that overwhelms
        # small local models and causes spurious empty-command responses.
        if self._provider == "ollama":
            self._ollama_client = OpenAI(
                base_url="http://localhost:11434/v1", api_key="ollama",
                max_retries=0,  # timeout = Ollama stall; retrying wastes 3×timeout_s
            )
            self._instructor_client = None
        elif self._provider == "openai":
            from openai import OpenAI as _OpenAI
            raw = _OpenAI(api_key=cfg["api_key"])
            self._instructor_client = instructor.from_openai(raw)
            self._ollama_client = None
        elif self._provider == "anthropic":
            import anthropic
            raw = anthropic.Anthropic(api_key=cfg["api_key"])
            self._instructor_client = instructor.from_anthropic(raw)
            self._ollama_client = None
        else:
            raise ValueError(
                f"Unknown provider: {self._provider!r}. "
                "Use 'ollama', 'openai', or 'anthropic'."
            )

    def _build_system_prompt(self, tags: frozenset[str] | None = None) -> str:
        """Return the Pass 2 system prompt with scripts, positions, and relevant examples."""
        parts = [build_system_prompt(tags)]
        scripts_section = self._script_library.signatures_for_prompt()
        if scripts_section:
            parts.append(scripts_section)
        positions_section = self._position_registry.positions_for_prompt()
        if positions_section:
            parts.append(positions_section)
        prompt = "\n".join(parts) + "\n"
        if self._no_think:
            prompt += "/no_think\n"
        return prompt

    def _enumeration_prompt(self) -> str:
        """Return ENUMERATION_PROMPT, optionally with /no_think appended."""
        if self._no_think:
            return ENUMERATION_PROMPT + "/no_think\n"
        return ENUMERATION_PROMPT

    def extract(self, text: str) -> tuple[CommandSequence, float, str]:
        """
        Parse `text` and return (CommandSequence, latency_seconds, enumeration).
        The third value is the Pass-1 enumeration string (useful for debugging).
        Raises on unrecoverable parse failure after max_retries.
        """
        if self._provider == "ollama":
            seq, latency, enum_text = self._extract_ollama(text)
        else:
            seq, latency, enum_text = self._extract_instructor(text)
        seq = self._resolve_named_positions(seq)
        return seq, latency, enum_text

    def _resolve_named_positions(self, seq: CommandSequence) -> CommandSequence:
        """
        Walk the command tree and overwrite coordinates on any
        CartesianPositionCommand whose position_name is set, using the
        actual saved values from the registry.

        The LLM only needs to recognise the name; coordinate values are always
        sourced from the registry so the output is deterministic regardless of
        what the LLM hallucinated.
        """
        from schema.commands import CartesianPositionCommand
        resolved = self._resolve_commands(seq.commands)
        return seq.model_copy(update={"commands": resolved})

    def _resolve_commands(self, commands):
        from schema.commands import (
            CartesianPositionCommand, RepeatCommand, WhileCommand,
            UntilCommand, IfCommand,
        )
        result = []
        for cmd in commands:
            if isinstance(cmd, CartesianPositionCommand) and cmd.position_name:
                pos = self._position_registry.load(cmd.position_name)
                if pos is not None:
                    cmd = cmd.model_copy(update={
                        "x": pos.x, "y": pos.y, "z": pos.z,
                        "roll": pos.roll, "pitch": pos.pitch, "yaw": pos.yaw,
                    })
            elif isinstance(cmd, RepeatCommand):
                cmd = cmd.model_copy(update={"body": self._resolve_commands(cmd.body)})
            elif isinstance(cmd, (WhileCommand, UntilCommand)):
                cmd = cmd.model_copy(update={"body": self._resolve_commands(cmd.body)})
            elif isinstance(cmd, IfCommand):
                cmd = cmd.model_copy(update={
                    "then_body": self._resolve_commands(cmd.then_body),
                    "else_body": self._resolve_commands(cmd.else_body),
                })
            result.append(cmd)
        return result

    # ------------------------------------------------------------------
    # Ollama path — raw JSON-object mode + manual Pydantic validation
    # ------------------------------------------------------------------

    def _extract_ollama(self, text: str) -> tuple[CommandSequence, float]:
        """
        Two-pass extraction:
          Pass 1 — ask the model to enumerate every command as a plain
                   numbered list.  Enumeration is a simple reading task
                   where the model almost never drops items.
          Pass 2 — convert that numbered list to schema-constrained JSON.
                   Each item in the list maps to one command, so nothing
                   gets lost between control-flow blocks.
        """
        t0 = time.perf_counter()

        # ── Pass 1: enumerate ────────────────────────────────────────
        enum_resp = self._ollama_client.chat.completions.create(
            model=self._model,
            temperature=self._temperature,
            timeout=self._timeout,
            max_tokens=512,   # numbered list — never needs more
            messages=[
                {"role": "system", "content": self._enumeration_prompt()},
                {"role": "user",   "content": text},
            ],
        )
        command_list = enum_resp.choices[0].message.content.strip()
        tags = _parse_tags(command_list)
        clean_list = _strip_tags(command_list)

        # ── Pass 2: convert list → JSON ──────────────────────────────
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._build_system_prompt(tags or None)},
            {"role": "user",   "content": clean_list},
        ]
        last_exc: Exception | None = None

        for attempt in range(self._max_retries):
            resp = self._ollama_client.chat.completions.create(
                model=self._model,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "CommandSequence",
                        "schema": CommandSequence.model_json_schema(),
                    },
                },
                temperature=self._temperature,
                timeout=self._timeout,
                max_tokens=2048,  # enough for any realistic command sequence
                messages=messages,
            )
            raw_json = resp.choices[0].message.content

            try:
                data = json.loads(raw_json)
                seq = CommandSequence.model_validate(data)
                return seq, time.perf_counter() - t0, command_list
            except (json.JSONDecodeError, ValidationError) as exc:
                last_exc = exc
                messages = messages + [
                    {"role": "assistant", "content": raw_json},
                    {
                        "role": "user",
                        "content": (
                            f"That response has a JSON/schema error: {exc}\n"
                            "Please fix it and return only the corrected JSON."
                        ),
                    },
                ]

        raise RuntimeError(
            f"Ollama failed after {self._max_retries} attempts. "
            f"Last error: {last_exc}"
        ) from last_exc

    # ------------------------------------------------------------------
    # Cloud provider path — instructor handles schema enforcement
    # ------------------------------------------------------------------

    def _extract_instructor(self, text: str) -> tuple[CommandSequence, float]:
        t0 = time.perf_counter()

        # Pass 1: enumerate commands as a plain numbered list
        enum_resp = self._instructor_client.chat.completions.create(
            model=self._model,
            response_model=None,
            temperature=self._temperature,
            messages=[
                {"role": "system", "content": self._enumeration_prompt()},
                {"role": "user",   "content": text},
            ],
        )
        command_list = enum_resp.choices[0].message.content.strip()
        tags = _parse_tags(command_list)
        clean_list = _strip_tags(command_list)

        # Pass 2: convert list → schema-enforced JSON
        result = self._instructor_client.chat.completions.create(
            model=self._model,
            response_model=CommandSequence,
            max_retries=self._max_retries,
            temperature=self._temperature,
            messages=[
                {"role": "system", "content": self._build_system_prompt(tags or None)},
                {"role": "user",   "content": clean_list},
            ],
        )
        return result, time.perf_counter() - t0, command_list
