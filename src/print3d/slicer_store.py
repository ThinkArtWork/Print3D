"""Persistent slice records and generated G-code artifacts."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .config import TargetSettings
from .errors import NotFound
from .jobs import sha256_file
from .slicer_discovery import SlicerInfo, validate_slice_id

if TYPE_CHECKING:
    from .slicer_execution import SliceResult
from .slicer_profiles import PreparedProfiles, resolve_profiles
from .workspace import Workspace, atomic_write_text


class SliceStore:
    """Store slice records and their G-code under ``<workspace>/slices``."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def directory(self, slice_id: str) -> Path:
        return self.workspace.slices_dir / validate_slice_id(slice_id)

    def record_path(self, slice_id: str) -> Path:
        return self.directory(slice_id) / "slice.json"

    def save(self, record: dict[str, Any]) -> dict[str, Any]:
        slice_id = validate_slice_id(str(record["slice_id"]))
        path = self.record_path(slice_id)
        atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        return record

    def load(self, slice_id: str) -> dict[str, Any]:
        path = self.record_path(slice_id)
        if not path.is_file():
            raise NotFound(
                f"Slice not found: {slice_id}",
                hint="Slices are produced by slice(action='run'); use job_status for a running job.",
            )
        return json.loads(path.read_text(encoding="utf-8-sig"))

    def save_result(
        self,
        *,
        slice_id: str,
        asset_id: str,
        revision: str,
        target_name: str,
        target: TargetSettings,
        result: SliceResult,
        slicer: SlicerInfo,
        source: dict[str, Any],
        prepared: PreparedProfiles | None = None,
        options: dict[str, Any] | None = None,
        effective_options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved = prepared or result.prepared
        if resolved is None:
            machine, process, filaments = resolve_profiles(target)
            resolved = PreparedProfiles(machine=machine, process=process, filament=filaments)
        record = {
            "slice_id": slice_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "asset_id": asset_id,
            "revision": revision,
            "source": dict(source),
            "target": target_name,
            "printer_model": target.printer_model,
            "slicer": slicer.to_dict(),
            "profiles": resolved.to_dict(),
            "options": options,
            "effective_options": effective_options,
            "command": result.command,
            "ok": result.ok,
            "exit_code": result.exit_code,
            "duration_s": round(result.duration_s, 2),
            "timed_out": result.timed_out,
            "error": result.error,
            "gcode": None,
            "metadata": result.metadata,
            "statistics": result.statistics,
            "checks": result.checks,
            "warnings": result.warnings,
            "effective": {
                "complete": False,
                "scope": "prepared_profiles_and_observed_results_not_full_preset_resolution",
                "profiles": resolved.to_dict(),
                "normalised_options": effective_options,
                "gcode_metadata": dict(result.metadata) if result.gcode else None,
                "statistics": result.statistics,
                "warnings": list(result.warnings),
            },
        }
        if result.gcode:
            directory = self.directory(slice_id)
            directory.mkdir(parents=True, exist_ok=True)
            stored = directory / result.gcode.name
            if result.gcode.resolve() != stored.resolve():
                shutil.copyfile(result.gcode, stored)
            record["gcode"] = {
                "file": stored.name,
                "bytes": stored.stat().st_size,
                "sha256": sha256_file(stored),
            }
            statistics_file = result.gcode.with_name(result.gcode.stem + ".statistics.json")
            if statistics_file.is_file():
                stored_statistics = directory / statistics_file.name
                if statistics_file.resolve() != stored_statistics.resolve():
                    shutil.copyfile(statistics_file, stored_statistics)
                record["statistics_file"] = stored_statistics.name
        return self.save(record)
