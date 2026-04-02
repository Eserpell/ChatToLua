"""
LLM Self-Verification — Verification Layer V8

A lightweight third LLM pass that checks whether a CommandSequence extraction
correctly captures the user's original intent.  Only invoked when the
extraction confidence falls below the operator-configured threshold.

The verifier asks the same model (same provider/config as extraction) to read
its own output and identify any concerns.  The result is shown to the operator
alongside the confidence-gate approval button so they can make an informed
decision rather than approving blindly.

No external services beyond the configured LLM provider are required.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from schema.commands import CommandSequence

_DEFAULT_CONFIG = Path(__file__).parent.parent / "config" / "llm_config.yaml"

# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are a verification assistant for a robot arm programming system.
Your task is to check whether a command extraction correctly and completely
captures the user's original instruction.

You will receive:
  1. The original user instruction (INPUT)
  2. The extracted command list as JSON (EXTRACTION)

Reply ONLY with a JSON object in this exact format:
{
  "verdict": "ok" | "uncertain" | "likely_wrong",
  "concerns": ["concern 1", "concern 2"]
}

Definitions:
  "ok"           — the extraction faithfully represents the full instruction.
  "uncertain"    — some parts are ambiguous, inferred, or might be misinterpreted.
  "likely_wrong" — the extraction clearly misses, reorders, or misinterprets intent.

The "concerns" list must be empty when verdict is "ok".
Each concern should be one short sentence naming the specific step or value.
Do not repeat yourself across concerns.
Output only the JSON object — no explanation outside it.
"""


def _build_user_message(original_input: str, seq: CommandSequence) -> str:
    commands_json = json.dumps(
        [c.model_dump() for c in seq.commands],
        indent=2,
    )
    return (
        f"INPUT:\n{original_input}\n\n"
        f"EXTRACTION (confidence={seq.confidence:.2f}):\n{commands_json}"
    )


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

class SelfVerificationResult(BaseModel):
    verdict: Literal["ok", "uncertain", "likely_wrong"]
    concerns: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.verdict == "ok"

    @property
    def verdict_label(self) -> str:
        return {
            "ok":           "OK",
            "uncertain":    "Uncertain",
            "likely_wrong": "Likely wrong",
        }[self.verdict]


# ---------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------

class SelfVerifier:
    """
    Runs a single LLM call to self-verify a CommandSequence extraction.

    Usage::

        verifier = SelfVerifier()
        result = verifier.verify("open gripper then move to home", seq)
        print(result.verdict, result.concerns)
    """

    def __init__(self, config_path: Path = _DEFAULT_CONFIG):
        with open(config_path) as f:
            cfg = yaml.safe_load(f)
        self._provider   = cfg.get("provider", "ollama")
        self._model      = cfg.get("model", "llama3.2:latest")
        self._temperature = cfg.get("temperature", 0.0)
        self._timeout    = cfg.get("timeout_s", 30)
        self._no_think   = cfg.get("no_think", False)

        if self._provider == "ollama":
            from openai import OpenAI
            self._client = OpenAI(
                base_url="http://localhost:11434/v1",
                api_key="ollama",
                max_retries=0,
            )
        elif self._provider == "openai":
            from openai import OpenAI
            self._client = OpenAI(api_key=cfg["api_key"])
        elif self._provider == "anthropic":
            import anthropic
            self._client = anthropic.Anthropic(api_key=cfg["api_key"])
        else:
            raise ValueError(f"Unknown provider: {self._provider!r}")

    def verify(
        self,
        original_input: str,
        seq: CommandSequence,
    ) -> SelfVerificationResult:
        """
        Ask the LLM whether *seq* correctly captures *original_input*.
        Returns a SelfVerificationResult regardless of LLM or network errors
        (errors are surfaced in result.error rather than raised).
        """
        system = _SYSTEM_PROMPT
        if self._no_think:
            system += "/no_think\n"
        user_msg = _build_user_message(original_input, seq)

        t0 = time.perf_counter()
        try:
            raw = self._call_llm(system, user_msg)
            latency_ms = (time.perf_counter() - t0) * 1000
            return self._parse(raw, latency_ms)
        except Exception as exc:
            latency_ms = (time.perf_counter() - t0) * 1000
            return SelfVerificationResult(
                verdict="uncertain",
                concerns=[],
                latency_ms=latency_ms,
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # Provider dispatch
    # ------------------------------------------------------------------

    def _call_llm(self, system: str, user_msg: str) -> str:
        if self._provider == "anthropic":
            return self._call_anthropic(system, user_msg)
        # Ollama and OpenAI both speak the OpenAI chat-completions API
        resp = self._client.chat.completions.create(
            model=self._model,
            temperature=self._temperature,
            timeout=self._timeout,
            max_tokens=512,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {"role": "user",   "content": user_msg},
            ],
        )
        return resp.choices[0].message.content.strip()

    def _call_anthropic(self, system: str, user_msg: str) -> str:
        resp = self._client.messages.create(
            model=self._model,
            max_tokens=512,
            temperature=self._temperature,
            system=system,
            messages=[{"role": "user", "content": user_msg}],
        )
        return resp.content[0].text.strip()

    # ------------------------------------------------------------------
    # Parse LLM response
    # ------------------------------------------------------------------

    def _parse(self, raw: str, latency_ms: float) -> SelfVerificationResult:
        # Strip markdown code fences if the model wrapped its JSON
        text = raw.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            text = "\n".join(
                l for l in lines
                if not l.startswith("```")
            ).strip()

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return SelfVerificationResult(
                verdict="uncertain",
                concerns=["Self-check could not parse the model response."],
                latency_ms=latency_ms,
                error=f"JSON parse error: {exc} — raw: {raw[:200]}",
            )

        verdict = data.get("verdict", "uncertain")
        if verdict not in ("ok", "uncertain", "likely_wrong"):
            verdict = "uncertain"
        concerns = data.get("concerns", [])
        if not isinstance(concerns, list):
            concerns = [str(concerns)]

        return SelfVerificationResult(
            verdict=verdict,
            concerns=[str(c) for c in concerns],
            latency_ms=latency_ms,
        )
