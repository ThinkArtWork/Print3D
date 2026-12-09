"""Tool-surface consistency: registry, hint tables, source strings and docs agree.

Five surfaces describe the same tools and they drift independently:

* ``tools/__init__.py`` registers the tools;
* ``tools/tool_hints.py`` classifies them for the MCP host;
* tool descriptions and error hints are written inline across ``src/``;
* ``skills/*/SKILL.md`` tells an agent how to call them;
* ``docs/MANUAL*.md`` tells a user how to call them.

A renamed tool leaves a stale name in one of the others and nothing fails: the
server still starts, the docs still read well, and the model calls a tool that
does not exist.  These checks turn that silence into a failed command.

Severity: an ``error`` fails ``print3d tools --check``; a ``warning`` is
reported and ignored.  Retired names are allowed in *migration notes* (a line
that also says the name was removed), because those are the one place where
naming a dead tool is the point.

The idea is borrowed from a Blender-side project that cross-checks a word table
against an operation registry; the checks and the code here are separate.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .recipes import RECIPES
from .skills import SKILLS, skill_dir
from .tiers import LEGACY
from .tools import tool_hints

#: ``foo(...)`` or ``foo(action=...)`` inside backticks — a call, not prose.
_CALL = re.compile(r"`([a-z][a-z0-9_]+)\s*[(（]")
#: Any backticked lowercase identifier.
_MENTION = re.compile(r"`([a-z][a-z0-9_]+)`")

#: Backticked names that look like tools but are not: helpers defined inside a
#: generated script, and host-side verbs the skill tells the model to use.
NON_TOOL_NAMES = frozenset({"build_part", "present"})

#: A line containing one of these is a migration note, not stale guidance.
RETIREMENT_MARKERS = (
    "已移除",
    "旧名",
    "弃用",
    "removed in 0.5.0",
    "not registered",
    "pre-0.4.0",
    "0.4.0 之前",
)

#: Release-note bullets are a record of what shipped then; the tool they name
#: may legitimately be gone now, so they are exempt the same way a migration
#: note is.
RELEASE_NOTE_PREFIXES = ("> - 0.", "> - Version 0.")

#: Manuals are repository docs, not package data: a wheel install has no
#: ``docs/`` and the doc checks are skipped rather than failing.
DOCS_DIR = Path(__file__).resolve().parents[2] / "docs"
MANUALS = ("MANUAL.md", "MANUAL.en.md")

#: Source files whose own purpose is to name retired tools.
SOURCE_EXEMPT = frozenset({"tiers.py", "tool_surface.py"})


@dataclass(frozen=True)
class Issue:
    severity: str
    kind: str
    subject: str
    message: str
    where: str
    line: int | None = None

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "severity": self.severity,
            "kind": self.kind,
            "subject": self.subject,
            "message": self.message,
            "where": self.where,
        }
        if self.line is not None:
            data["line"] = self.line
        return data


def _error(kind: str, subject: str, message: str, where: str, line: int | None = None) -> Issue:
    return Issue("error", kind, subject, message, where, line)


def _retirement_note(line: str) -> bool:
    stripped = line.lstrip()
    if stripped.startswith(RELEASE_NOTE_PREFIXES):
        return True
    return any(marker in line for marker in RETIREMENT_MARKERS)


# ---------------------------------------------------------------------------
# the registry and the hint tables
# ---------------------------------------------------------------------------


def classification_issues(
    registered: Iterable[str],
    hinted: Iterable[str] | None = None,
) -> list[Issue]:
    """Every registered tool classified, no stale name, no retired name anywhere.

    ``hinted`` defaults to the live table; it is injectable so a test can prove
    the check fires on a table that still carries a retired name.
    """

    names = set(registered)
    table = set(hinted if hinted is not None else tool_hints.hinted())
    issues: list[Issue] = []
    for name in sorted(names & set(LEGACY)):
        issues.append(
            _error(
                "retired_tool_registered",
                name,
                (
                    f"{name} is in tiers.LEGACY and must never be registered; the "
                    "registrar filter is the only thing keeping it hidden"
                ),
                "src/print3d/tools/",
            )
        )
    for name in sorted(table & set(LEGACY)):
        issues.append(
            _error(
                "retired_tool_classified",
                name,
                (
                    f"{name} is retired but still sits in a tool_hints table; it can "
                    "never be annotated, and its presence hides table drift"
                ),
                "src/print3d/tools/tool_hints.py",
            )
        )
    for name in sorted(names - table):
        issues.append(
            _error(
                "unclassified_tool",
                name,
                (
                    f"{name} is registered but absent from tool_hints, so the host "
                    "gets no read-only/destructive annotation for it"
                ),
                "src/print3d/tools/tool_hints.py",
            )
        )
    for name in sorted(table - names - set(LEGACY)):
        issues.append(
            _error(
                "stale_tool",
                name,
                (
                    f"{name} is classified in tool_hints but never registered and is "
                    "not in tiers.LEGACY: either the registration or the table is wrong"
                ),
                "src/print3d/tools/tool_hints.py",
            )
        )
    return issues


# ---------------------------------------------------------------------------
# strings a client model reads
# ---------------------------------------------------------------------------


def text_issues(
    text: str,
    where: str,
    registered: Iterable[str],
    *,
    check_calls: bool = True,
) -> list[Issue]:
    """Retired names and unknown tool calls in one document, line by line."""

    names = set(registered)
    issues: list[Issue] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if _retirement_note(line):
            continue
        for retired in sorted(LEGACY):
            if re.search(rf"\b{retired}\b", line):
                issues.append(
                    _error(
                        "retired_tool_named",
                        retired,
                        f"{retired} is retired; name the grouped tool instead",
                        where,
                        lineno,
                    )
                )
        if check_calls:
            for call in sorted(set(_CALL.findall(line)) - NON_TOOL_NAMES):
                # A retired name was already reported above; reporting it twice
                # would just make the output noisier.
                if call in names or call in LEGACY:
                    continue
                issues.append(
                    _error(
                        "unknown_tool_call",
                        call,
                        f"{call}(…) is not a registered tool",
                        where,
                        lineno,
                    )
                )
    return issues


def skill_issues(registered: Iterable[str]) -> list[Issue]:
    """Agent-facing skills must name live tools only."""

    names = set(registered)
    issues: list[Issue] = []
    for skill in SKILLS:
        text = (skill_dir(skill) / "SKILL.md").read_text(encoding="utf-8")
        where = f"src/print3d/skills/{skill}/SKILL.md"
        issues.extend(text_issues(text, where, names))
        for mention in sorted(set(_MENTION.findall(text)) - names - NON_TOOL_NAMES):
            if mention in LEGACY or mention not in tool_hints.known():
                continue
            # A backticked name the hint tables know but the registry does not.
            issues.append(
                _error(
                    "unregistered_tool_in_skill",
                    mention,
                    f"{skill} names {mention}, a tool name that is not registered",
                    where,
                )
            )
    return issues


def description_issues(descriptions: Mapping[str, str]) -> list[Issue]:
    """Tool descriptions are the first text a model reads; keep them true."""

    issues: list[Issue] = []
    for name, description in descriptions.items():
        where = f"tool description: {name}"
        for line in (description or "").splitlines() or [""]:
            for retired in sorted(LEGACY):
                if re.search(rf"\b{retired}\b", line):
                    issues.append(
                        _error(
                            "retired_tool_in_description",
                            retired,
                            f"the {name} description points at retired tool {retired}",
                            where,
                        )
                    )
    return issues


def _docstring_ids(tree: ast.Module) -> set[int]:
    """Ids of string constants that are docstrings, not values."""

    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _all_ids(tree: ast.Module) -> set[int]:
    """Ids of string constants inside ``__all__`` (internal function names)."""

    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets
        ):
            for inner in ast.walk(node.value):
                if isinstance(inner, ast.Constant):
                    ids.add(id(inner))
    return ids


def source_issues(package: Path | None = None) -> list[Issue]:
    """Retired names inside the strings a tool returns to a model.

    Docstrings are internal prose and ``__all__`` holds internal function names,
    so both are skipped; everything else is text the model or the user can be
    shown.  This is what catches a stale ``hint=`` after a rename.
    """

    root = package or Path(__file__).resolve().parent
    issues: list[Issue] = []
    for path in sorted(root.rglob("*.py")):
        if path.name in SOURCE_EXEMPT:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover - a broken tree fails elsewhere
            continue
        skip = _docstring_ids(tree) | _all_ids(tree)
        rel = path.relative_to(root)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in skip:
                continue
            for retired in sorted(LEGACY):
                if re.search(rf"\b{retired}\b", node.value):
                    issues.append(
                        _error(
                            "retired_tool_in_source",
                            retired,
                            f"a model-facing string still names retired tool {retired}",
                            f"src/print3d/{rel}",
                            node.lineno,
                        )
                    )
    return issues


# ---------------------------------------------------------------------------
# documentation
# ---------------------------------------------------------------------------


def recipe_doc_issues(registered: Iterable[str] = ()) -> list[Issue]:
    """Every recipe documented in both manuals, and no manual naming a dead tool."""

    issues: list[Issue] = []
    for manual in MANUALS:
        path = DOCS_DIR / manual
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        where = f"docs/{manual}"
        for name in RECIPES:
            if not re.search(rf"\b{re.escape(name)}\b", text):
                issues.append(
                    _error(
                        "recipe_not_documented",
                        name,
                        f"recipe {name} is missing from {manual}",
                        where,
                    )
                )
        # Manuals carry build123d snippets, so only retired names are checked
        # here; unknown call names would flag legitimate CAD API examples.
        issues.extend(text_issues(text, where, registered, check_calls=False))
    return issues


def check_surface(
    registered: Iterable[str],
    descriptions: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run every check and return a JSON-able verdict."""

    names = sorted(set(registered))
    issues = (
        classification_issues(names)
        + description_issues(descriptions or {})
        + source_issues()
        + skill_issues(names)
        + recipe_doc_issues(names)
    )
    errors = [issue for issue in issues if issue.severity == "error"]
    return {
        "ok": not errors,
        "tool_count": len(names),
        "recipe_count": len(RECIPES),
        "manuals_checked": bool(DOCS_DIR.is_dir()),
        "error_count": len(errors),
        "warning_count": len(issues) - len(errors),
        "issues": [issue.as_dict() for issue in issues],
        "hint": (
            "Fix the named file, or register/retire the tool name, then rerun."
            if errors
            else "Registry, hint tables, source strings, skills and docs agree."
        ),
    }


__all__ = [
    "DOCS_DIR",
    "Issue",
    "MANUALS",
    "NON_TOOL_NAMES",
    "RETIREMENT_MARKERS",
    "SOURCE_EXEMPT",
    "check_surface",
    "classification_issues",
    "description_issues",
    "recipe_doc_issues",
    "skill_issues",
    "source_issues",
    "text_issues",
]
