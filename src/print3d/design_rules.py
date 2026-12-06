"""Design rules with provenance.

The rule set is deliberately small and honest: every rule returned by default
carries a published source. Conservative internal defaults exist but stay
hidden unless the caller explicitly asks for them, so an agent never mistakes
a guess for a manufacturer specification.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RULES_PATH = Path(__file__).with_name("design-rules.json")
PROCESSES = ("fdm", "resin")
DEFAULT_NOTE = (
    "Only rules with a published source are returned by default; pass "
    "include_defaults=true to add conservative internal defaults."
)


def load_rules() -> list[dict[str, Any]]:
    """Read and validate the bundled rule file."""

    payload = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    rules = payload.get("rules", [])
    for rule in rules:
        if rule.get("value_source") not in {"source", "default"}:
            raise ValueError(f"rule {rule.get('id')!r} has an unsupported value_source")
        if rule["value_source"] == "source" and not (rule.get("source") or {}).get("url"):
            raise ValueError(f"rule {rule.get('id')!r} claims a source without a URL")
    return rules


def rules_for(process: str, *, include_defaults: bool = False) -> dict[str, Any]:
    """Sourced (and optionally default) rules for one printing process."""

    key = process.strip().lower()
    if key not in PROCESSES:
        raise ValueError(f"unknown process {process!r}; use {' or '.join(PROCESSES)}")
    every = [rule for rule in load_rules() if rule["process"] == key]
    sourced = [rule for rule in every if rule["value_source"] == "source"]
    defaults = [rule for rule in every if rule["value_source"] == "default"]
    return {
        "process": key,
        "rules": [*sourced, *defaults] if include_defaults else sourced,
        "sourced": len(sourced),
        "withheld": {
            "count": 0 if include_defaults else len(defaults),
            "ids": [] if include_defaults else [rule["id"] for rule in defaults],
        },
        "note": DEFAULT_NOTE,
    }
