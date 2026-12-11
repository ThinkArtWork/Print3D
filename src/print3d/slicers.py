"""Slicer adapters.

Print3D never links against a slicer: it runs the vendor CLI as an external
process (OrcaSlicer and its forks are GPL software).  This module owns the
command line, the profile handling and the G-code inspection.
"""

# ruff: noqa: I001 - a re-export facade reads better grouped by source module.

from __future__ import annotations

import hashlib as hashlib
import json as json
import os as os
import re as re
import shutil as shutil
import subprocess as subprocess
import time as time
from dataclasses import dataclass as dataclass, field as field, fields as fields
from pathlib import Path as Path
from typing import TYPE_CHECKING as TYPE_CHECKING, Any as Any

from . import processes as processes
from .cad import clean_env as clean_env
from .config import TargetSettings as TargetSettings
from .errors import (
    AdapterUnavailable as AdapterUnavailable,
    ConfigError as ConfigError,
    InvalidArgument as InvalidArgument,
    NotFound as NotFound,
)
from .gcode import parse_gcode as parse_gcode, trim_unused_tool_macros as trim_unused_tool_macros
from .mesh import mesh_stats as mesh_stats
from .preview import load_stl as load_stl
from .slicer_discovery import (
    ADAPTER_CANDIDATES as ADAPTER_CANDIDATES,
    ADAPTER_PROGRAM_NAMES as ADAPTER_PROGRAM_NAMES,
    SLICE_ID_RE as SLICE_ID_RE,
    SLICER_ADAPTERS as SLICER_ADAPTERS,
    SLICER_CANDIDATES as SLICER_CANDIDATES,
    SLICER_PROGRAM_NAMES as SLICER_PROGRAM_NAMES,
    SlicerInfo as SlicerInfo,
    find_slicer as find_slicer,
    install_hint as install_hint,
    new_slice_id as new_slice_id,
    normalise_slicer as normalise_slicer,
    probe_slicer as probe_slicer,
    slicer_candidates as slicer_candidates,
    validate_slice_id as validate_slice_id,
    windows_slicer_candidates as windows_slicer_candidates,
)
from .slicer_execution import (
    DEFAULT_TIMEOUT_S as DEFAULT_TIMEOUT_S,
    MAX_OUTPUT_CHARS as MAX_OUTPUT_CHARS,
    STATISTICS_RE as STATISTICS_RE,
    SlicerAdapter as SlicerAdapter,
    SliceResult as SliceResult,
    build_command as build_command,
    register_adapters as register_adapters,
    slice_stl as slice_stl,
)
from .slicer_options import (
    BUILD_PLATE_ALIASES as BUILD_PLATE_ALIASES,
    BUILD_PLATES as BUILD_PLATES,
    INFILL_PATTERNS as INFILL_PATTERNS,
    MATERIAL_TEMPS as MATERIAL_TEMPS,
    STRENGTH_PRESETS as STRENGTH_PRESETS,
    SliceOptions as SliceOptions,
    normalise_build_plate as normalise_build_plate,
)
from .slicer_profiles import (
    PreparedProfiles as PreparedProfiles,
    load_preset as load_preset,
    parse_machine_bed as parse_machine_bed,
    prepare_profiles as prepare_profiles,
    requests_process_material as requests_process_material,
    resolve_profiles as resolve_profiles,
)
from .slicer_store import SliceStore as SliceStore
from .workspace import Workspace as Workspace, atomic_write_text as atomic_write_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .registry import Registry as Registry
