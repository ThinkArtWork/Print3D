"""Built-in parametric recipes.

A recipe is a small, reviewed build123d script plus a suggested spec.  It is
not a generator that writes assets: ``recipe_render`` returns the script and
the host decides whether to store it with ``model_write``.  That keeps the
recipe surface deterministic and auditable.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .errors import InvalidArgument
from .script_policy import check_script, summarise


@dataclass(frozen=True)
class Recipe:
    name: str
    title: str
    description: str
    params: dict[str, float]
    build: Callable[[dict[str, float]], tuple[str, dict[str, Any]]]


def _script(params: dict[str, float], body: str) -> str:
    rendered = ",\n".join(f'    "{key}": {value!r}' for key, value in params.items())
    return (
        "from build123d import *\n\n"
        f"PARAMS = {{\n{rendered},\n}}\n\n\n"
        "def build_part():\n"
        + "\n".join(
            f"    {line}" if line else ""
            for line in textwrap.dedent(body).strip().splitlines()
        )
        + "\n"
    )


def _bracket(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    part = Box(PARAMS["length"], PARAMS["width"], PARAMS["thickness"],
               align=(Align.CENTER, Align.CENTER, Align.MIN))
    x = PARAMS["length"] / 2 - PARAMS["hole_inset"]
    y = PARAMS["width"] / 2 - PARAMS["hole_inset"]
    for cx in (-x, x):
        for cy in (-y, y):
            part -= Location((cx, cy, -1.0)) * Cylinder(
                PARAMS["hole_d"] / 2, PARAMS["thickness"] + 2,
                align=(Align.CENTER, Align.CENTER, Align.MIN))
    return part
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {"id": "thickness", "measure": "bbox_z", "nominal_mm": p["thickness"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": f"hole_{index}",
                "type": "hole",
                "diameter_mm": p["hole_d"],
                "count": 1,
                "position_mm": [cx, cy],
                "position_tolerance_mm": 0.4,
                "tolerance_mm": 0.15,
            }
            for index, (cx, cy) in enumerate(
                [
                    (-(p["length"] / 2 - p["hole_inset"]), -(p["width"] / 2 - p["hole_inset"])),
                    ((p["length"] / 2 - p["hole_inset"]), -(p["width"] / 2 - p["hole_inset"])),
                    (-(p["length"] / 2 - p["hole_inset"]), (p["width"] / 2 - p["hole_inset"])),
                    ((p["length"] / 2 - p["hole_inset"]), (p["width"] / 2 - p["hole_inset"])),
                ],
                start=1,
            )
        ],
    }
    return _script(p, body), spec


def _spacer(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    part = Cylinder(PARAMS["outer_d"] / 2, PARAMS["height"],
                    align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Location((0, 0, -1.0)) * Cylinder(
        PARAMS["inner_d"] / 2, PARAMS["height"] + 2,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return part
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "outer_d", "measure": "bbox_x", "nominal_mm": p["outer_d"], "tolerance_mm": 0.2},
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "bore",
                "type": "hole",
                "diameter_mm": p["inner_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.2,
                "tolerance_mm": 0.2,
            }
        ],
    }
    return _script(p, body), spec


def _enclosure(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    outer = Box(PARAMS["length"], PARAMS["width"], PARAMS["height"],
                align=(Align.CENTER, Align.CENTER, Align.MIN))
    cavity = Location((0, 0, PARAMS["floor"])) * Box(
        PARAMS["length"] - 2 * PARAMS["wall"],
        PARAMS["width"] - 2 * PARAMS["wall"],
        PARAMS["height"] - PARAMS["floor"] + 1,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return outer - cavity
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {"id": "height", "measure": "bbox_z", "nominal_mm": p["height"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "wall",
                "type": "wall",
                "min_mm": p["wall"],
                "tolerance_mm": 0.2,
            }
        ],
    }
    return _script(p, body), spec


def _adapter(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    part = Cylinder(PARAMS["outer_d"] / 2, PARAMS["length"],
                    align=(Align.CENTER, Align.CENTER, Align.MIN))
    part += Cylinder(PARAMS["flange_d"] / 2, PARAMS["flange_t"],
                     align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Location((0, 0, -1.0)) * Cylinder(
        PARAMS["bore_d"] / 2, PARAMS["length"] + 2,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Location((0, 0, PARAMS["length"] - PARAMS["counterbore_depth"])) * Cylinder(
        PARAMS["counterbore_d"] / 2, PARAMS["counterbore_depth"] + 1,
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return part
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "flange_d", "measure": "bbox_x", "nominal_mm": p["flange_d"], "tolerance_mm": 0.2},
            {"id": "length", "measure": "bbox_z", "nominal_mm": p["length"], "tolerance_mm": 0.2},
        ],
        "features": [
            {
                "id": "bore",
                "type": "hole",
                "diameter_mm": p["bore_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.2,
                "tolerance_mm": 0.15,
            },
            {
                "id": "counterbore",
                "type": "hole",
                "diameter_mm": p["counterbore_d"],
                "count": 1,
                "position_mm": [0.0, 0.0],
                "position_tolerance_mm": 0.3,
                "tolerance_mm": 0.2,
            },
        ],
    }
    return _script(p, body), spec


def _calibration(p: dict[str, float]) -> tuple[str, dict[str, Any]]:
    body = """
    base = Box(PARAMS["length"], PARAMS["width"], PARAMS["base"],
               align=(Align.CENTER, Align.CENTER, Align.MIN))
    tower = Location((0, 0, PARAMS["base"])) * Box(
        PARAMS["tower_length"], PARAMS["tower_width"], PARAMS["tower"],
        align=(Align.CENTER, Align.CENTER, Align.MIN))
    return base + tower
"""
    spec = {
        "schema_version": 2,
        "profile": "functional",
        "dimensions": [
            {"id": "length", "measure": "bbox_x", "nominal_mm": p["length"], "tolerance_mm": 0.2},
            {"id": "width", "measure": "bbox_y", "nominal_mm": p["width"], "tolerance_mm": 0.2},
            {
                "id": "height",
                "measure": "bbox_z",
                "nominal_mm": p["base"] + p["tower"],
                "tolerance_mm": 0.2,
            },
        ],
    }
    return _script(p, body), spec


RECIPES: dict[str, Recipe] = {
    "bracket": Recipe(
        name="bracket",
        title="Four-hole mounting bracket",
        description="Flat rectangular bracket with four through holes inset from the corners.",
        params={
            "length": 60.0,
            "width": 40.0,
            "thickness": 5.0,
            "hole_d": 3.4,
            "hole_inset": 10.0,
        },
        build=_bracket,
    ),
    "spacer": Recipe(
        name="spacer",
        title="Round spacer / bushing",
        description="Plain cylindrical spacer with a concentric through bore.",
        params={"outer_d": 30.0, "inner_d": 10.0, "height": 12.0},
        build=_spacer,
    ),
    "enclosure": Recipe(
        name="enclosure",
        title="Open-top enclosure",
        description="Rectangular box with a floor and constant wall, open at the top.",
        params={"length": 60.0, "width": 40.0, "height": 25.0, "wall": 2.5, "floor": 3.0},
        build=_enclosure,
    ),
    "adapter_bushing": Recipe(
        name="adapter_bushing",
        title="Flanged adapter bushing",
        description="Flanged bushing with a through bore and a counterbore at the top.",
        params={
            "outer_d": 25.0,
            "flange_d": 35.0,
            "flange_t": 4.0,
            "length": 20.0,
            "bore_d": 10.0,
            "counterbore_d": 16.0,
            "counterbore_depth": 5.0,
        },
        build=_adapter,
    ),
    "calibration": Recipe(
        name="calibration",
        title="Two-step calibration block",
        description="Base plate with a centred tower; measures XY scale and Z steps.",
        params={
            "length": 40.0,
            "width": 30.0,
            "base": 6.0,
            "tower_length": 20.0,
            "tower_width": 15.0,
            "tower": 14.0,
        },
        build=_calibration,
    ),
}


def _validate(name: str, overrides: dict[str, Any] | None) -> dict[str, float]:
    try:
        recipe = RECIPES[name]
    except KeyError:
        raise InvalidArgument(
            f"Unknown recipe: {name!r}",
            hint=f"Available recipes: {', '.join(sorted(RECIPES))}.",
            details={"recipes": sorted(RECIPES)},
        ) from None
    params = dict(recipe.params)
    if overrides:
        unknown = sorted(set(overrides) - set(params))
        if unknown:
            raise InvalidArgument(
                f"Unknown recipe parameter(s): {', '.join(unknown)}",
                hint=f"{name} accepts: {', '.join(sorted(params))}.",
            )
        for key, value in overrides.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidArgument(
                    f"Recipe parameter {key!r} must be a number",
                    details={"parameter": key, "value": value},
                )
            if value <= 0:
                raise InvalidArgument(
                    f"Recipe parameter {key!r} must be positive",
                    details={"parameter": key, "value": value},
                )
            params[key] = float(value)
    return params


def _constraints(name: str, p: dict[str, float]) -> None:
    if name == "bracket":
        if p["hole_d"] * 3 >= min(p["length"], p["width"]):
            raise InvalidArgument("hole_d is too large for this bracket")
        if 2 * p["hole_inset"] >= min(p["length"], p["width"]):
            raise InvalidArgument("hole_inset must leave room for the holes")
    elif name == "spacer":
        if p["inner_d"] >= p["outer_d"]:
            raise InvalidArgument("inner_d must be smaller than outer_d")
    elif name == "enclosure":
        if 2 * p["wall"] >= min(p["length"], p["width"]):
            raise InvalidArgument("wall is too thick for this enclosure")
        if p["floor"] >= p["height"]:
            raise InvalidArgument("floor must be lower than height")
    elif name == "adapter_bushing":
        if p["bore_d"] >= p["outer_d"]:
            raise InvalidArgument("bore_d must be smaller than outer_d")
        if p["counterbore_d"] >= p["flange_d"] or p["counterbore_d"] <= p["bore_d"]:
            raise InvalidArgument("counterbore_d must be between bore_d and flange_d")
        if p["counterbore_depth"] >= p["length"]:
            raise InvalidArgument("counterbore_depth must be shorter than length")
    elif name == "calibration" and (
        p["tower_length"] > p["length"] or p["tower_width"] > p["width"]
    ):
        raise InvalidArgument("tower must fit on the base")


def list_recipes() -> dict[str, Any]:
    return {
        "ok": True,
        "writes_performed": False,
        "recipes": [
            {
                "name": recipe.name,
                "title": recipe.title,
                "description": recipe.description,
                "params": recipe.params,
            }
            for recipe in RECIPES.values()
        ],
        "hint": "Call recipe_render(name, params) to get a build123d script and a suggested spec.",
    }


def render_recipe(name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise InvalidArgument("recipe name must be a non-empty string")
    merged = _validate(name.strip().lower(), params)
    _constraints(name.strip().lower(), merged)
    recipe = RECIPES[name.strip().lower()]
    script, spec = recipe.build(merged)
    report = summarise(check_script(script))
    if not report["ok"]:
        raise InvalidArgument(
            f"Recipe {name!r} generated a script that fails policy checks",
            details={"checks": report},
        )
    return {
        "ok": True,
        "writes_performed": False,
        "name": recipe.name,
        "params": merged,
        "script": script,
        "spec": spec,
        "checks": report,
        "hint": (
            "Review the script, then call model_write(script=..., spec=...) and model_build. "
            "The spec is a starting point: adjust tolerances to the real requirement."
        ),
    }


__all__ = ["RECIPES", "Recipe", "list_recipes", "render_recipe"]
