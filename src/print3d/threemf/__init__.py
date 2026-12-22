"""3MF mesh reading, hole resizing and repair.

Ported from the CLI-Anything 3MF harness (https://github.com/HKUDS/CLI-Anything),
which declares the 3MF harness under the MIT licence and ships the repository
under Apache-2.0.  Attribution and the licence text are in NOTICE.
"""

from .inspector import DetectedHole, InspectParams, compare_meshes, get_mesh_info, inspect_mesh
from .modifier import resize_holes
from .parser import MeshData, ThreeMFData, parse_3mf, write_3mf
from .repair import fix_normals, repair_mesh

__all__ = [
    "DetectedHole",
    "InspectParams",
    "MeshData",
    "ThreeMFData",
    "compare_meshes",
    "fix_normals",
    "get_mesh_info",
    "inspect_mesh",
    "parse_3mf",
    "repair_mesh",
    "resize_holes",
    "write_3mf",
]
