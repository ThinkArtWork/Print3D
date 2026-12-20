"""Modelling engines: the contract between Print3D and a CAD backend.

Print3D owns the workflow — assets, revisions, evidence, slicing, printing — and
delegates *writing geometry* to a modelling engine.  An engine is registered in
the ``cad`` bucket of the adapter registry as a factory taking the loaded
config::

    registry.create("cad", "build123d", cfg=loaded)

An engine exposes:

``info``
    Static :class:`EngineInfo`: name, label, description, outputs, parametric,
    step_input.
``check(source)``
    The static gate that runs before a source is stored or executed.  Returns
    the same shape as :func:`print3d.script_policy.summarise`:
    ``{"ok": bool, "errors": [...], "warnings": [...]}``.
``probe()``
    Read-only availability record (``available``, ``reason``, ``hint``, ...) for
    ``capabilities.engines``.
``build(source_path, workdir, *, input_step=None, timeout_s=...)``
    Execute one stored revision in ``workdir`` and return a
    :class:`print3d.cad.RunResult` whose artifacts point at ``model.stl`` (and
    ``model.step`` when the engine can export it).

build123d is the default engine; ``sculta`` is the second, external engine.
Calls without ``engine=`` behave exactly as they did before engines existed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import cad, script_policy
from .config import LoadedConfig
from .errors import AdapterUnknown
from .registry import Registry

DEFAULT_ENGINE = "build123d"


@dataclass(frozen=True, slots=True)
class EngineInfo:
    """Static, cheap-to-read facts about a modelling engine."""

    name: str
    label: str
    description: str
    outputs: tuple[str, ...] = ("stl", "step")
    parametric: bool = True
    step_input: bool = True


class Engine(Protocol):
    info: EngineInfo

    def check(self, source: str) -> dict[str, Any]: ...

    def probe(self) -> dict[str, Any]: ...

    def build(
        self,
        source_path: Path,
        workdir: Path,
        *,
        input_step: Path | None = None,
        timeout_s: float = cad.DEFAULT_TIMEOUT_S,
    ) -> cad.RunResult: ...


class Build123dEngine:
    """The built-in parametric engine: a build123d script on OpenCascade."""

    info = EngineInfo(
        name="build123d",
        label="build123d parametric script (OpenCascade)",
        description=(
            "Python script with PARAMS (mm) and build_part(); exports STL and STEP. "
            "Only build123d and math are importable."
        ),
    )

    def __init__(self, cfg: LoadedConfig) -> None:
        self._cfg = cfg

    def check(self, source: str) -> dict[str, Any]:
        return script_policy.summarise(script_policy.check_script(source))

    def probe(self) -> dict[str, Any]:
        from .capabilities import probe_cad

        return probe_cad(self._cfg)

    def build(
        self,
        source_path: Path,
        workdir: Path,
        *,
        input_step: Path | None = None,
        timeout_s: float = cad.DEFAULT_TIMEOUT_S,
    ) -> cad.RunResult:
        return cad.run_script(
            source_path,
            workdir=workdir,
            input_step=input_step,
            timeout_s=timeout_s,
            python=self._cfg.config.cad.python,
        )


def create_build123d_engine(cfg: LoadedConfig) -> Engine:
    return Build123dEngine(cfg)


def register_adapters(registry: Registry) -> None:
    """Register the modelling engines that ship in this build."""
    registry.register("cad", DEFAULT_ENGINE, create_build123d_engine)
    from .sculta import create_sculta_engine

    registry.register("cad", "sculta", create_sculta_engine)
    from .freecad import create_freecad_engine

    registry.register("cad", "freecad", create_freecad_engine)


def resolve_engine(registry: Registry, name: str, cfg: LoadedConfig) -> Engine:
    """Create the named engine, or list the choices when the name is unknown."""
    try:
        return registry.create("cad", name, cfg=cfg)
    except AdapterUnknown:
        names = ", ".join(registry.names("cad")) or "(none)"
        raise AdapterUnknown(
            f"Unknown modelling engine: {name!r}",
            hint=(
                f"Pass engine= one of: {names}. capabilities.engines lists each "
                "engine's availability."
            ),
            details={"engine": name, "available": registry.names("cad")},
        ) from None
