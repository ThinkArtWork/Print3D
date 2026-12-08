"""Task profiles, revision specs and named dimension checks.

The image-to-model loop already has *eyes* (``model_preview``) and
printability checks, but no machine-readable contract for the two questions
that decide whether a model is usable:

* which dimensions matter, how large they are and how much error is allowed;
* whether a check is blocking, advisory, or merely missing evidence.

This module deliberately stays small.  A spec is normalised JSON stored next to
``model.py``; ``model_validate`` measures the built STL and compares it with the
declared dimensions.  Only axis-aligned bbox extents and volume are supported
in v1.  Holes, wall thickness and assembly clearances need dedicated probes and
must not be inferred from a bbox.

The evidence model and validation workflow were developed with reference to
mfranzon/print3d (MIT), revision 392618250977311771607bb3dd854aa89cdae1bf.
See the repository NOTICE for the upstream copyright and license.
"""

from __future__ import annotations

import hashlib as hashlib
import json as json
import math as math
import re as re
from pathlib import Path as Path
from typing import Any as Any

from .errors import InvalidArgument as InvalidArgument
from .evaluation_report import (
    dimension_report as dimension_report,
)
from .evaluation_report import (
    feature_report as feature_report,
)
from .evaluation_report import (
    measure_model as measure_model,
)
from .evaluation_report import np as np
from .evaluation_report import (
    validation_report as validation_report,
)
from .evaluation_spec import (
    DIMENSION_ID_RE as DIMENSION_ID_RE,
)
from .evaluation_spec import (
    EVIDENCE_SOURCES as EVIDENCE_SOURCES,
)
from .evaluation_spec import (
    FEATURE_TYPES as FEATURE_TYPES,
)
from .evaluation_spec import (
    MASK_FILE as MASK_FILE,
)
from .evaluation_spec import (
    MEASUREMENT_ALIASES as MEASUREMENT_ALIASES,
)
from .evaluation_spec import (
    MEASUREMENTS as MEASUREMENTS,
)
from .evaluation_spec import (
    PROFILE_INFO as PROFILE_INFO,
)
from .evaluation_spec import (
    SPEC_FILE as SPEC_FILE,
)
from .evaluation_spec import (
    SPEC_SCHEMA_VERSION as SPEC_SCHEMA_VERSION,
)
from .evaluation_spec import (
    SUPPORTED_SPEC_VERSIONS as SUPPORTED_SPEC_VERSIONS,
)
from .evaluation_spec import (
    TRUSTED_SOURCES as TRUSTED_SOURCES,
)
from .evaluation_spec import (
    VISUAL_VIEWS as VISUAL_VIEWS,
)
from .evaluation_spec import (
    load_spec_file as load_spec_file,
)
from .evaluation_spec import (
    normalise_spec as normalise_spec,
)
from .evaluation_spec import (
    spec_sha256 as spec_sha256,
)
from .preview import load_stl as load_stl

__all__ = [
    "EVIDENCE_SOURCES",
    "MASK_FILE",
    "MEASUREMENTS",
    "PROFILE_INFO",
    "SPEC_FILE",
    "SPEC_SCHEMA_VERSION",
    "TRUSTED_SOURCES",
    "dimension_report",
    "load_spec_file",
    "measure_model",
    "normalise_spec",
    "spec_sha256",
    "validation_report",
]
