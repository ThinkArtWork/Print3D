"""Recipe tools: list reviewed starting points and render one to a script."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..errors import InvalidArgument
from ..recipes import list_recipes, render_recipe
from ..runtime import Runtime


def recipe_list(rt: Runtime) -> dict[str, Any]:
    _ = rt
    return list_recipes()


def recipe_render(
    rt: Runtime,
    name: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _ = rt
    return render_recipe(name, params)


def dispatch(
    rt: Runtime,
    action: str = "list",
    name: str = "",
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if action == "list":
        return recipe_list(rt)
    if action == "render":
        return recipe_render(rt, name, params)
    raise InvalidArgument(
        f"unknown recipe action {action!r}",
        hint="Use action=list|render.",
    )


def register(server: FastMCP, rt: Runtime) -> None:
    @server.tool(
        name="recipe_list",
        description=(
            "List built-in parametric recipes (bracket, spacer, enclosure, adapter_bushing, "
            "calibration) with their default parameters. Read-only; start here when the "
            "part is a common functional shape."
        ),
    )
    def recipe_list_tool() -> dict[str, Any]:
        return recipe_list(rt)

    @server.tool(
        name="recipe_render",
        description=(
            "Render a built-in recipe to a build123d script and a suggested spec v2 "
            "(dimensions + hole/wall features), without writing files. Override any "
            "numeric parameter via `params`. Review the script, then call model_write "
            "with it. Read-only; does not execute the script."
        ),
    )
    def recipe_render_tool(name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return recipe_render(rt, name, params)

    @server.tool(
        name="recipe",
        description=(
            "Recipe entry point: action=list|render (read-only). render returns a "
            "build123d script plus a suggested spec; override numbers via params."
        ),
    )
    def recipe(
        action: str = "list",
        name: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return dispatch(rt, action, name, params)
