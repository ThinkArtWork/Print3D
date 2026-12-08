"""Slicer adapters.

Print3D never links against a slicer: it runs the vendor CLI as an external
process (OrcaSlicer and its forks are GPL software).  This module owns the
command line, the profile handling and the G-code inspection.
"""

from __future__ import annotations

import hashlib as hashlib
import json as json
import os as os
import re as re
import shutil as shutil
import subprocess as subprocess
import time as time
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from dataclasses import fields as fields
from pathlib import Path as Path
from typing import TYPE_CHECKING as TYPE_CHECKING
from typing import Any as Any

from . import processes as processes
from .cad import clean_env as clean_env
from .config import TargetSettings as TargetSettings
from .errors import AdapterUnavailable as AdapterUnavailable
from .errors import ConfigError as ConfigError
from .errors import InvalidArgument as InvalidArgument
from .errors import NotFound as NotFound
from .gcode import parse_gcode as parse_gcode
from .gcode import trim_unused_tool_macros as trim_unused_tool_macros
from .mesh import mesh_stats as mesh_stats
from .preview import load_stl as load_stl
from .slicer_discovery import (
    ADAPTER_CANDIDATES as ADAPTER_CANDIDATES,
)
from .slicer_discovery import (
    ADAPTER_PROGRAM_NAMES as ADAPTER_PROGRAM_NAMES,
)
from .slicer_discovery import (
    SLICE_ID_RE as SLICE_ID_RE,
)
from .slicer_discovery import (
    SLICER_ADAPTERS as SLICER_ADAPTERS,
)
from .slicer_discovery import (
    SLICER_CANDIDATES as SLICER_CANDIDATES,
)
from .slicer_discovery import (
    SLICER_PROGRAM_NAMES as SLICER_PROGRAM_NAMES,
)
from .slicer_discovery import (
    SlicerInfo as SlicerInfo,
)
from .slicer_discovery import (
    find_slicer as find_slicer,
)
from .slicer_discovery import (
    install_hint as install_hint,
)
from .slicer_discovery import (
    new_slice_id as new_slice_id,
)
from .slicer_discovery import (
    normalise_slicer as normalise_slicer,
)
from .slicer_discovery import (
    probe_slicer as probe_slicer,
)
from .slicer_discovery import (
    slicer_candidates as slicer_candidates,
)
from .slicer_discovery import (
    validate_slice_id as validate_slice_id,
)
from .slicer_discovery import (
    windows_slicer_candidates as windows_slicer_candidates,
)
from .slicer_execution import (
    DEFAULT_TIMEOUT_S as DEFAULT_TIMEOUT_S,
)
from .slicer_execution import (
    MAX_OUTPUT_CHARS as MAX_OUTPUT_CHARS,
)
from .slicer_execution import (
    STATISTICS_RE as STATISTICS_RE,
)
from .slicer_execution import (
    SlicerAdapter as SlicerAdapter,
)
from .slicer_execution import (
    SliceResult as SliceResult,
)
from .slicer_execution import (
    build_command as build_command,
)
from .slicer_execution import (
    register_adapters as register_adapters,
)
from .slicer_execution import (
    slice_stl as slice_stl,
)
from .slicer_options import (
    BUILD_PLATE_ALIASES as BUILD_PLATE_ALIASES,
)
from .slicer_options import (
    BUILD_PLATES as BUILD_PLATES,
)
from .slicer_options import (
    INFILL_PATTERNS as INFILL_PATTERNS,
)
from .slicer_options import (
    MATERIAL_TEMPS as MATERIAL_TEMPS,
)
from .slicer_options import (
    STRENGTH_PRESETS as STRENGTH_PRESETS,
)
from .slicer_options import (
    SliceOptions as SliceOptions,
)
from .slicer_options import (
    normalise_build_plate as normalise_build_plate,
)
from .slicer_profiles import (
    PreparedProfiles as PreparedProfiles,
)
from .slicer_profiles import (
    load_preset as load_preset,
)
from .slicer_profiles import (
    parse_machine_bed as parse_machine_bed,
)
from .slicer_profiles import (
    prepare_profiles as prepare_profiles,
)
from .slicer_profiles import (
    requests_process_material as requests_process_material,
)
from .slicer_profiles import (
    resolve_profiles as resolve_profiles,
)
from .slicer_store import (
    SliceStore as SliceStore,
)
from .workspace import Workspace as Workspace
from .workspace import atomic_write_text as atomic_write_text

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .registry import Registry as Registry
