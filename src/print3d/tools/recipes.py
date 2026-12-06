"""Recipe tools: list reviewed starting points and render one to a script."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from ..errors import InvalidArgument, Print3DError
from ..recipes import list_recipes, render_recipe
from ..runtime import Runtime, tool_error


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
        try:
            return list_recipes()
        except Print3DError as exc:
            return tool_error(exc)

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
        try:
            return render_recipe(name, params)
        except Print3DError as exc:
            return tool_error(exc)

    _ = rt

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
        if action == "list":
            return recipe_list_tool()
        if action == "render":
            return recipe_render_tool(name, params)
        return tool_error(
            InvalidArgument(
                f"unknown recipe action {action!r}",
                hint="Use action=list|render.",
            )
        )
