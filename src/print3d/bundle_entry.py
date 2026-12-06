"""Entry point used inside a .mcpb bundle.

The bundle is a Python server: the host runs this file, and ``PYTHONPATH``
points at the bundled ``src`` directory.  Dependencies (build123d, mcp, ...)
still come from the host's environment; see the bundle README.
"""

from print3d.server import main

if __name__ == "__main__":
    raise SystemExit(main())
