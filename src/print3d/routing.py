"""Which modelling route a request should take, and whether a build took it.

This server can build a part six ways, and they are not interchangeable:

* ``parametric`` — a build123d script.  The shape is a base solid plus named
  features, every dimension is a number you chose, and an edit is a one-line
  change.  The only route that can promise a size, a hole position or a fit.
* ``blender`` — a bpy script built from primitives, sculpting, booleans and
  modifiers.  Handles organic relief that has no feature tree; the script is
  still a real, editable artefact.
* ``cloud`` — a generative mesh from Tripo, Hunyuan 3D or a local command.
  Keeps a surface and nothing else: nothing is editable, nothing is dimensioned.
* ``mesh`` — an existing STL/GLB fitted to size with ``mesh_fit``.  Same
  limitation as a generated mesh, but the shape already exists.
* ``step`` — an imported STEP re-edited in build123d.  The feature tree already
  exists, so redrawing it is the waste.
* ``hybrid`` — a dimensioned body from build123d plus an organic part from
  Blender, joined and checked with ``model_assembly``.

So the question is never "how complex is this part".  It is two questions:
can the shape be stated as a base solid plus named features, and is the
acceptance criterion a measurement or a resemblance.  :func:`decide` answers
from those two signals plus what this installation can actually run;
:func:`route_check` compares a recorded decision with what a revision was
actually built from.  Both are pure: no I/O, no network, no subprocess.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SCHEMA = 1

#: The routes a revision can be built by.
ROUTES: tuple[str, ...] = ("parametric", "blender", "cloud", "mesh", "step", "hybrid")

#: What the user will judge the result by.
ACCEPTANCE: tuple[str, ...] = ("dimensions", "likeness", "both")

#: What the request carries to start from.
REFERENCES: tuple[str, ...] = ("none", "image", "mesh", "step")

#: The signals ``decide`` reads; also the keys kept by :func:`normalise_route`.
SIGNALS: tuple[str, ...] = (
    "acceptance",
    "decomposable",
    "reference",
    "editable",
    "size_known",
)

#: Spec profiles that describe an organic or photographed subject.  Building one
#: of these as a parametric script is the failure this whole module exists for.
ORGANIC_PROFILES = frozenset({"concept", "organic_reference", "photo_replica_planar"})

ROUTE_INFO: dict[str, dict[str, str | bool]] = {
    "parametric": {
        "label": "build123d script",
        "tool": "model_write",
        "confirm": "WRITE <name>",
        "then": "model_build",
        "good": "a base solid plus named features; exact sizes, holes, fits, threads",
        "bad": "organic relief, sculpture, a scanned surface, a shape you cannot decompose",
        "editable": True,
        "profile": "parametric_part",
    },
    "blender": {
        "label": "Blender scene script",
        "tool": "blender_scene",
        "confirm": "BLENDER <name>",
        "then": "printability_check",
        "good": "organic relief and sculpted forms that are still scriptable and editable",
        "bad": "a part whose main claim is a dimension or a fit that must hold",
        "editable": True,
        "profile": "organic_reference",
    },
    "cloud": {
        "label": "generative mesh (Tripo / Hunyuan 3D / local)",
        "tool": "generate",
        "confirm": "CLOUD <name>",
        "then": "mesh_fit",
        "good": "a photographed or described object where resemblance matters and nobody measures it",
        "bad": "anything that must fit, seal, thread, or hold a stated size",
        "editable": False,
        "profile": "photo_replica_planar",
    },
    "mesh": {
        "label": "fit an existing mesh",
        "tool": "mesh_fit",
        "confirm": "FIT <name>",
        "then": "printability_check",
        "good": "an STL/GLB/OBJ you were handed, scaled and seated without redrawing it",
        "bad": "a part whose features you have to change rather than scale",
        "editable": False,
        "profile": "concept",
    },
    "step": {
        "label": "edit an imported STEP",
        "tool": "model_write",
        "confirm": "WRITE <name>",
        "then": "model_build",
        "good": "an existing STEP whose feature tree you can import and edit",
        "bad": "a STEP you only need to scale, or a design you are redesigning anyway",
        "editable": True,
        "profile": "parametric_part",
    },
    "hybrid": {
        "label": "parametric body + organic part",
        "tool": "model_write",
        "confirm": "WRITE <name>",
        "then": "model_assembly",
        "good": "a dimensioned body with one organic or sculpted element attached to it",
        "bad": "a small part where two assets are more work than one approximation",
        "editable": True,
        "profile": "assembly",
    },
}

#: Which built families satisfy a recorded choice.  ``mesh_fit`` stores
#: ``modeler="mesh_fit"`` but ``kind="blender"``, so it is its own family.
_ACCEPTS: dict[str, frozenset[str]] = {
    "parametric": frozenset({"parametric"}),
    "step": frozenset({"parametric", "step"}),
    "blender": frozenset({"blender"}),
    "cloud": frozenset({"cloud", "local"}),
    "mesh": frozenset({"mesh"}),
    "hybrid": frozenset({"parametric", "blender", "hybrid"}),
}

#: The tool each route needs registered before it is runnable at this tier.
_ROUTE_TOOL_TIER: dict[str, str] = {
    "parametric": "core",
    "step": "core",
    "blender": "standard",
    "mesh": "all",
    "hybrid": "standard",
    "cloud": "all",
}


def _normalise_availability(value: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = dict(value or {})
    out: dict[str, Any] = {
        "cad": bool(raw.get("cad")),
        "blender": bool(raw.get("blender")),
        "cloud": [str(item) for item in raw.get("cloud") or []],
        "tier": str(raw.get("tier") or "all"),
    }
    if "engines" in raw:
        out["engines"] = [str(item) for item in raw.get("engines") or []]
    if "step_input" in raw:
        out["step_input"] = [str(item) for item in raw.get("step_input") or []]
    if "parametric" in raw:
        out["parametric"] = [str(item) for item in raw.get("parametric") or []]
    return out


def _readiness(availability: Mapping[str, Any]) -> dict[str, tuple[bool, list[str]]]:
    """Route -> (runnable here, what is missing).  Ordered as :data:`ROUTES`."""

    cad = bool(availability["cad"])
    scripting = cad or bool(availability.get("engines"))
    step_capable = cad or bool(availability.get("step_input"))
    blender = bool(availability["blender"])
    cloud = list(availability["cloud"])
    tier = str(availability["tier"])

    def tier_ok(route: str) -> bool:
        needed = _ROUTE_TOOL_TIER[route]
        if needed == "core":
            return True
        if needed == "standard":
            return tier in {"standard", "all"}
        return tier == "all"

    out: dict[str, tuple[bool, list[str]]] = {}
    for route in ROUTES:
        missing: list[str] = []
        if not tier_ok(route):
            missing.append(f"{ROUTE_INFO[route]['tool']} is not registered in the {tier} tier")
        if route == "parametric" and not scripting:
            missing.append(
                "no modelling engine is available; install build123d or put Sculta on PATH"
            )
        if route in {"step", "hybrid"} and not step_capable:
            missing.append(
                "no STEP-capable modelling engine is available; install build123d or FreeCAD"
            )
        if route in {"blender", "mesh", "hybrid"} and not blender:
            missing.append("Blender 4.2+ was not found")
        if route == "cloud":
            if not cloud:
                missing.append(
                    "no cloud provider has a key; set TRIPO_API_KEY or HUNYUAN3D_API_KEY"
                )
            if not blender:
                missing.append("mesh_fit needs Blender to repair and scale the mesh")
        out[route] = (not missing, missing)
    return out


def _alternative_reasons(
    chosen: str, readiness: Mapping[str, tuple[bool, list[str]]]
) -> list[dict]:
    out = []
    for route in ROUTES:
        if route == chosen:
            continue
        ready, missing = readiness[route]
        out.append(
            {
                "route": route,
                "label": ROUTE_INFO[route]["label"],
                "ready": ready,
                "missing": missing,
                "why_not": "not chosen" if ready else "not runnable here",
                "tradeoff": ROUTE_INFO[route]["bad"],
            }
        )
    return out


def decide(
    *,
    acceptance: str = "",
    decomposable: bool | None = None,
    reference: str = "none",
    editable: bool = False,
    size_known: bool = False,
    availability: Mapping[str, Any] | None = None,
    requirement: str = "",
) -> dict[str, Any]:
    """Recommend one route, with reasons, alternatives and a record to keep.

    ``acceptance`` is what the result will be judged by; ``decomposable`` is
    whether the shape can be stated as a base solid plus named features.
    Raises :class:`ValueError` on an unknown enum so the tool can turn it into a
    structured error instead of guessing.
    """

    acceptance = str(acceptance or "").strip().lower()
    reference = str(reference or "none").strip().lower()
    availability = _normalise_availability(availability)
    if acceptance not in {"", *ACCEPTANCE}:
        raise ValueError(
            f"acceptance must be '', 'dimensions', 'likeness' or 'both', not {acceptance!r}"
        )
    if reference not in REFERENCES:
        raise ValueError(f"reference must be one of {', '.join(REFERENCES)}, not {reference!r}")

    readiness = _readiness(availability)
    reasons: list[str] = []
    warnings: list[str] = []
    chosen = ""
    confidence = "low"

    if reference == "step":
        chosen, confidence = "step", "high"
        reasons.append(
            "reference=step: the feature tree already exists — import it and edit the "
            "feature you need instead of redrawing the part."
        )
    elif reference == "mesh":
        chosen, confidence = "mesh", "high"
        if acceptance == "dimensions":
            warnings.append(
                "a mesh has no feature tree: fitting it can only scale it, so any "
                "measurement you need inside the shape has to be re-modelled."
            )
        reasons.append(
            "reference=mesh: a scanned or generated surface has no feature history; "
            "fit it to size, or rebuild it only where a dimension has to be exact."
        )
    elif acceptance == "both":
        chosen, confidence = "hybrid", "medium"
        reasons.append(
            "Both claims are present: build the dimensioned body parametrically and "
            "the organic part in Blender, then check the join with model_assembly."
        )
    elif acceptance == "dimensions":
        chosen = "parametric"
        if decomposable is False:
            confidence = "medium"
            reasons.append(
                "The acceptance is a measurement, so the shape has to be a script you "
                "can change a number in — even though it does not obviously decompose, "
                "a parametric body plus separate features is still the only route that "
                "can hold the size."
            )
        elif size_known or decomposable:
            confidence = "high"
            reasons.append(
                "The acceptance is a measurement and the shape decomposes: write the "
                "base solid plus named features so every dimension stays a number."
            )
        else:
            confidence = "medium"
            reasons.append(
                "The acceptance is a measurement, so parametric is the only route that "
                "can hold it; state the envelope and the features before writing."
            )
    elif acceptance == "likeness" or decomposable is False:
        if decomposable is False:
            organic = "The shape cannot be stated as a base solid plus named features"
        else:
            organic = "The acceptance is a resemblance"
        if editable and readiness["blender"][0]:
            chosen, confidence = "blender", "high"
            reasons.append(
                f"{organic} and the source has to stay editable: a bpy script is an "
                "editable artefact, a generated mesh is scanned geometry you can only scale."
            )
        elif readiness["cloud"][0]:
            chosen, confidence = "cloud", "high"
            reasons.append(
                f"{organic}: a generative mesh keeps the surface, and nothing here "
                "needs to fit or measure."
            )
        elif readiness["blender"][0]:
            chosen, confidence = "blender", "medium"
            reasons.append(
                f"{organic}, but no cloud provider is ready, so the form has to be "
                "built in Blender instead of generated."
            )
        else:
            chosen, confidence = "parametric", "low"
            warnings.append(
                "No organic route is runnable here (no Blender, no ready cloud "
                "provider): a parametric approximation is the only buildable shape, "
                "and it will not resemble the reference."
            )
    elif decomposable is True:
        chosen, confidence = "parametric", "medium"
        reasons.append(
            "acceptance is not stated, but the shape decomposes: start parametric, "
            "the only route that can be given an exact size later."
        )
    else:
        warnings.append(
            "Nothing is known yet: acceptance and decomposability are both unset, and "
            "defaulting to a parametric script is exactly the mistake this check exists "
            "to prevent. Ask the user, then call route again."
        )

    # Text plus a picture is not one more route: the text states what must be
    # true when the part is done, the picture states what it should look like.
    # Keep those two claims separate, because they pull towards different tools.
    if reference == "image" and acceptance == "both":
        reasons.append(
            "Text plus picture: the text carries the acceptance (fit, size, load) and the "
            "picture carries the appearance. Build the functional body parametrically and "
            "the organic part in Blender or a mesh, then check the join with model_assembly."
        )
    if reference == "image" and acceptance == "dimensions":
        warnings.append(
            "The picture is recorded only as a reference: the acceptance is a measurement, "
            "so only the measured features will match it. If resemblance also matters, call "
            "route again with acceptance='both' and expect a hybrid."
        )
    if acceptance == "likeness" and reference == "none":
        reasons.append(
            "The acceptance is a resemblance and no picture is attached: describe the subject "
            "in words for the generator, or build it in Blender when it has to stay editable."
        )

    ready, missing = readiness.get(chosen, (False, [])) if chosen else (False, [])
    if chosen and not ready:
        confidence = "low"
        warnings.append(f"{chosen} is not runnable here: {'; '.join(missing)}.")

    # A request that needs resemblance but has no runnable organic route ends up
    # on the parametric fallback.  That is allowed, but it must stay visible:
    # the record says ``fallback`` so a later build cannot pass the approximation
    # off as the decision the request actually called for.
    # A measured/hybrid request is not an organic fallback even when the shape
    # is hard to decompose: the measurement, not the surface, drives the route.
    organic_wanted = acceptance == "likeness" or (
        decomposable is False and acceptance not in {"dimensions", "both"}
    )
    intent = ("blender" if editable else "cloud") if organic_wanted else ""
    fallback = bool(chosen in {"", "parametric"} and organic_wanted and intent)
    unblock = list(readiness.get(intent, (False, []))[1]) if fallback else []

    ask_needed = confidence != "high"
    question = "Which way should this be modelled?"
    if requirement.strip():
        question = f"Which way should this be modelled, for {requirement.strip()[:160]}?"
    if not acceptance and reference == "image":
        question = (
            "You attached a picture but did not say what has to be true at the end: should "
            "the result look like it (resemblance), or fit and work like it (measured "
            "features)? Answer that first; it decides between a mesh/Blender and a script."
        )
    if fallback:
        blocker = "; ".join(unblock) or "no runnable organic route"
        subject = requirement.strip()[:160] or "this request"
        question = (
            f"Nothing on this install can build {subject} as asked ({blocker}). "
            "Build a parametric approximation anyway, or unblock one route first?"
        )
    # A short menu for the user: the recommendation first, then only routes that
    # are runnable here and could plausibly apply.  ``step`` and ``mesh`` exist
    # because of what the request carries, so they only appear when it carries it.
    options: list[dict[str, str]] = []
    if chosen:
        good = str(ROUTE_INFO[chosen]["good"])
        if fallback:
            good = "an approximation of the requested shape: exact sizes, no resemblance guarantee"
        options.append(
            {
                "route": chosen,
                "label": str(ROUTE_INFO[chosen]["label"]),
                "best_for": good,
            }
        )
    for route in ROUTES:
        if len(options) >= 4:
            break
        if route == chosen or not readiness[route][0]:
            continue
        if (route == "step" and reference != "step") or (route == "mesh" and reference != "mesh"):
            continue
        options.append(
            {
                "route": route,
                "label": str(ROUTE_INFO[route]["label"]),
                "best_for": str(ROUTE_INFO[route]["good"]),
            }
        )

    next_step: dict[str, Any] = {"tool": "", "confirm": "", "then": "", "hint": ""}
    recommended_engine = ""
    if chosen:
        info = ROUTE_INFO[chosen]
        if info["tool"] == "model_write":
            if chosen == "step":
                candidates = list(availability.get("step_input") or [])
            elif chosen in {"parametric", "hybrid"}:
                candidates = list(availability.get("parametric") or [])
            else:
                candidates = []
            if candidates:
                recommended_engine = candidates[0]
        hint = (
            "Pass this result's record= as route= to "
            f"{info['tool']}; the revision then carries the decision and every later "
            "build result reports whether the geometry still matches it."
        )
        if chosen == "hybrid":
            hint = (
                "Build the dimensioned body with model_write and the organic part with "
                "blender_scene, then pass both to model_assembly to check contact."
            )
        if chosen == "step":
            hint = (
                "Pass the .step path as model_build(input=...) and edit it in the script; "
                "INPUT_STEP is the imported part."
            )
        if reference == "image":
            hint += (
                " Keep the reference attached: pass reference=<image path> to the writer "
                "so the picture stays with the revision."
            )
        if fallback:
            hint = (
                "Only if you accept an approximation: tell the user, keep the reference "
                "attached with reference=<path> when there is one, and pass this result's "
                "record= as route= to the writer."
            )
        next_step = {
            "tool": info["tool"],
            "confirm": info["confirm"],
            "then": info["then"],
            "hint": hint,
        }
        if recommended_engine:
            next_step["arguments"] = {"engine": recommended_engine}

    signals = {
        "acceptance": acceptance or None,
        "decomposable": decomposable,
        "reference": reference,
        "editable": bool(editable),
        "size_known": bool(size_known),
    }
    return {
        "recommended": chosen,
        "confidence": confidence,
        "reasons": reasons,
        "warnings": warnings,
        "alternatives": _alternative_reasons(chosen, readiness),
        "ask_user": {
            "needed": ask_needed,
            "question": question if ask_needed else "",
            "options": options if ask_needed else [],
        },
        "next": next_step,
        "signals": signals,
        "availability": availability,
        "fallback": fallback,
        "unblock": unblock,
        "record": {
            "schema": SCHEMA,
            "chosen": chosen,
            "recommended": chosen,
            "confidence": confidence,
            **({"fallback": True, "intended": intent} if fallback else {}),
            **({"recommended_engine": recommended_engine} if recommended_engine else {}),
            "signals": signals,
        },
    }


def normalise_route(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Validate and compact the record an agent passes on to a writer."""

    if not value:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("route must be an object, ideally the record= field from route")
    chosen = str(value.get("chosen") or "").strip()
    if chosen not in ROUTES:
        raise ValueError(f"route.chosen must be one of {', '.join(ROUTES)}, not {chosen!r}")
    record: dict[str, Any] = {"schema": SCHEMA, "chosen": chosen}
    recommended = str(value.get("recommended") or "").strip()
    if recommended in ROUTES:
        record["recommended"] = recommended
    confidence = str(value.get("confidence") or "").strip()
    if confidence in {"high", "medium", "low"}:
        record["confidence"] = confidence
    signals = value.get("signals")
    if isinstance(signals, Mapping):
        kept: dict[str, Any] = {}
        for key in SIGNALS:
            if key in signals:
                kept[key] = signals[key]
        if kept:
            record["signals"] = kept
    reasons = value.get("reasons")
    if isinstance(reasons, list):
        record["reasons"] = [str(item)[:200] for item in reasons[:4]]
    note = str(value.get("note") or "").strip()
    if note:
        record["note"] = note[:300]
    if value.get("fallback") is True:
        record["fallback"] = True
    intended = str(value.get("intended") or "").strip()
    if intended in ROUTES:
        record["intended"] = intended
    engine = str(value.get("recommended_engine") or "").strip()
    if not engine and isinstance(value.get("next"), Mapping):
        arguments = value["next"].get("arguments")
        if isinstance(arguments, Mapping):
            engine = str(arguments.get("engine") or "").strip()
    if not engine:
        engine = str(value.get("engine") or "").strip()
    if engine and len(engine) <= 64 and all(ch.isalnum() or ch in "_.-" for ch in engine):
        record["recommended_engine"] = engine
    return record


def family(record: Mapping[str, Any]) -> str:
    """What a revision was actually built from, as one of :data:`ROUTES`."""

    modeler = str(record.get("modeler") or "")
    kind = str(record.get("kind") or "")
    if modeler.startswith("cloud") or kind == "cloud":
        return "cloud"
    if modeler.startswith("local") or kind == "local":
        return "local"
    if modeler == "mesh_fit" or modeler.startswith("mesh"):
        return "mesh"
    if modeler == "blender" or kind == "blender":
        return "blender"
    if modeler in {"mcp-client", ""}:
        # model_write stores the engine name in ``kind``; every modelling engine
        # builds the script-editable parametric family (build123d, Sculta, ...).
        return "parametric"
    return kind or modeler or "unknown"


def route_check(record: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Advisory consistency report for a revision record.

    Returns ``None`` for an ordinary parametric build with no recorded route:
    that is the normal case, and warning on every build would train the agent to
    ignore the check.  A recorded decision, or an organic spec profile, is what
    makes the comparison meaningful.
    """

    if not record:
        return None
    spec = record.get("spec") if isinstance(record.get("spec"), Mapping) else {}
    profile = str((spec or {}).get("profile") or "")
    route = record.get("route") if isinstance(record.get("route"), Mapping) else {}
    chosen = str((route or {}).get("chosen") or "")
    actual = family(record)
    if not chosen and profile not in ORGANIC_PROFILES:
        return None

    issues: list[dict[str, str]] = []
    intended = str((route or {}).get("intended") or "")
    if (route or {}).get("fallback") is True and actual == "parametric":
        what = intended or "the needed organic route"
        issues.append(
            {
                "code": "fallback_taken",
                "message": (
                    f"this revision is the parametric fallback chosen because {what} was not "
                    "runnable: it is an approximation, not an answer to what the request "
                    "asked for"
                ),
            }
        )
    if chosen and actual not in _ACCEPTS.get(chosen, frozenset()):
        issues.append(
            {
                "code": "route_mismatch",
                "message": (
                    f"the recorded decision was {chosen}, but the geometry was built as "
                    f"{actual}; the revision cannot satisfy what the decision promised"
                ),
            }
        )
    recommended_engine = str((route or {}).get("recommended_engine") or "").strip()
    actual_engine = str(record.get("kind") or "").strip()
    if (
        recommended_engine
        and actual == "parametric"
        and actual_engine
        and actual_engine != recommended_engine
    ):
        issues.append(
            {
                "code": "engine_mismatch",
                "message": (
                    f"the recorded decision recommended engine {recommended_engine}, but the "
                    f"revision was built with {actual_engine}; it may not match what the "
                    "decision assumed about the host"
                ),
            }
        )
    if profile in ORGANIC_PROFILES and actual == "parametric":
        issues.append(
            {
                "code": "organic_built_parametrically",
                "message": (
                    f"spec profile {profile} describes an organic or photographed subject; "
                    "a feature tree cannot reproduce it, so expect the result to look wrong "
                    "even if it validates"
                ),
            }
        )
    if profile == "parametric_part" and actual in {"cloud", "local", "mesh"}:
        issues.append(
            {
                "code": "dimensioned_from_mesh",
                "message": (
                    "spec profile parametric_part but the geometry is mesh-derived: the "
                    "dimensions are scaled onto a surface, not modelled, so a fit may not hold"
                ),
            }
        )

    status = "ok" if not issues else "warn"
    if any(issue["code"] == "fallback_taken" for issue in issues):
        hint = (
            "Advisory, never blocking: this is an approximation of what was asked. Unblock "
            f"{intended or 'the organic route'} and rebuild it that way, or keep it and say "
            "so to the user."
        )
    elif issues:
        hint = (
            f"Advisory, never blocking: the recorded decision was {chosen}; rebuild it that "
            "way, or re-run route and record the override in route.note."
            if chosen
            else "Advisory, never blocking: call route and record the decision before the "
            "next revision."
        )
    else:
        hint = "The recorded route matches how the geometry was built."
    return {
        "status": status,
        "chosen": chosen or None,
        "actual": actual,
        "profile": profile or None,
        "issues": issues,
        "hint": hint,
    }


__all__ = [
    "ACCEPTANCE",
    "ORGANIC_PROFILES",
    "REFERENCES",
    "ROUTE_INFO",
    "ROUTES",
    "SCHEMA",
    "SIGNALS",
    "decide",
    "family",
    "normalise_route",
    "route_check",
]
