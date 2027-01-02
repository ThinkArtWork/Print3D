"""Subprocess entry point that runs one model script inside FreeCAD's Python.

FreeCADCmd executes this file:

    freecadcmd freecad_worker.py

The request path arrives in ``PRINT3D_FREECAD_REQUEST`` (JSON).  It names the
user script, the work directory, an optional STEP input and where to write
``result.json``.  The worker imports the script, calls ``build_part()``, exports
``model.stl`` / ``model.step`` and writes the result record read by
:mod:`print3d.freecad`.  Only FreeCAD's own Python modules are available here.
"""

from __future__ import annotations

# ruff: noqa: E402 - sys.dont_write_bytecode must be set before the imports below
import sys

# FreeCAD's embedded Python ignores PYTHONDONTWRITEBYTECODE while importing its
# standard library.  Writing .pyc files into the signed .app bundle breaks its
# code signature, after which macOS Gatekeeper refuses to open the app.
sys.dont_write_bytecode = True

import importlib.util
import json
import os
import traceback
from pathlib import Path
from typing import Any

TRACE_LIMIT = 4000

# cad_worker only imports the standard library; its STL statistics are shared
# so FreeCAD builds report the same watertightness fields as build123d builds.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cad_worker import _num, _stl_mesh_stats  # noqa: E402


def _load_module(path: Path, input_step: Path | None) -> Any:
    spec = importlib.util.spec_from_file_location("print3d_user_model", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    module.__dict__["INPUT_STEP"] = str(input_step) if input_step else ""
    module.__dict__["INPUT_NAME"] = input_step.name if input_step else ""
    sys.modules["print3d_user_model"] = module
    spec.loader.exec_module(module)
    return module


def _shape_of(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        if not value:
            raise RuntimeError("build_part() returned an empty list")
        import Part

        return Part.makeCompound(list(value))
    return getattr(value, "Shape", value)


def _measure(shape: Any) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    try:
        box = shape.BoundBox
        checks["bbox_mm"] = [_num(box.XLength), _num(box.YLength), _num(box.ZLength)]
        checks["bbox_min_mm"] = [_num(box.XMin), _num(box.YMin), _num(box.ZMin)]
        checks["bbox_max_mm"] = [_num(box.XMax), _num(box.YMax), _num(box.ZMax)]
    except Exception as exc:  # pragma: no cover - defensive against kernel quirks
        checks["bbox_error"] = f"{type(exc).__name__}: {exc}"
    try:
        checks["volume_mm3"] = _num(shape.Volume)
        if checks["volume_mm3"] is not None:
            checks["volume_cm3"] = _num(checks["volume_mm3"] / 1000.0)
    except Exception as exc:  # pragma: no cover
        checks["volume_error"] = f"{type(exc).__name__}: {exc}"
    try:
        checks["solids"] = len(shape.Solids)
        checks["faces"] = len(shape.Faces)
    except Exception as exc:  # pragma: no cover
        checks["topology_error"] = f"{type(exc).__name__}: {exc}"
    try:
        is_valid = shape.isValid
        checks["is_valid"] = bool(is_valid() if callable(is_valid) else is_valid)
    except Exception:  # pragma: no cover
        checks["is_valid"] = None
    return checks


def _run(request: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": False,
        "checks": {},
        "artifacts": {},
        "error": None,
        "script": request["script"],
        "input": request.get("input_step") or "",
    }
    try:
        script = Path(request["script"])
        workdir = Path(request["workdir"])
        input_step = Path(request["input_step"]) if request.get("input_step") else None
        module = _load_module(script, input_step)
        build_part = getattr(module, "build_part", None)
        if not callable(build_part):
            raise RuntimeError("model script must define build_part()")
        value = build_part()
        if value is None:
            raise RuntimeError("build_part() returned None")
        shape = _shape_of(value)
        result["checks"] = _measure(shape)

        stl = workdir / "model.stl"
        shape.exportStl(str(stl))
        artifacts = {"stl": str(stl)}
        try:
            step = workdir / "model.step"
            shape.exportStep(str(step))
            artifacts["step"] = str(step)
        except Exception as exc:  # a missing STEP export is a warning, not a failed build
            result["step_warning"] = f"{type(exc).__name__}: {exc}"
        mesh = _stl_mesh_stats(stl)
        if mesh:
            result["checks"].update(mesh)
        result["artifacts"] = artifacts
        result["ok"] = True
    except BaseException as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()[-TRACE_LIMIT:]
    return result


def main() -> int:
    request_path = Path(os.environ["PRINT3D_FREECAD_REQUEST"])
    request = json.loads(request_path.read_text(encoding="utf-8"))
    result = _run(request)
    Path(request["result"]).write_text(
        json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return 0 if result["ok"] else 1


# FreeCADCmd executes a script with __name__ set to the file stem, not
# "__main__", so call main() unconditionally.
main()
