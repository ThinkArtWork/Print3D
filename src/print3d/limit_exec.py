"""Exec an external modelling engine under the same POSIX rlimits as cad_worker.

Print3D does not control the interpreter of Sculta, FreeCAD or a configured
engine plugin, so their code cannot set its own limits.  This launcher sets them
before ``exec``: the kernel keeps rlimits across exec, so the engine (and
anything it starts) inherits them.  Windows has no rlimit equivalent and never
wraps a command with this script.
"""

from __future__ import annotations

import os
import resource
import sys

_FSIZE_BYTES = 512 * 1024 * 1024
_NOFILE = 256
_CPU_SLACK_S = 5


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[0] != "--cpu-seconds" or argv[2] != "--":
        print(
            "usage: limit_exec.py --cpu-seconds N -- COMMAND [ARG ...]",
            file=sys.stderr,
        )
        return 2
    try:
        cpu_seconds = int(argv[1])
    except ValueError:
        print(f"print3d: invalid --cpu-seconds value {argv[1]!r}", file=sys.stderr)
        return 2
    command = argv[3:]
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + _CPU_SLACK_S))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_NOFILE, (_NOFILE, _NOFILE))
        resource.setrlimit(resource.RLIMIT_FSIZE, (_FSIZE_BYTES, _FSIZE_BYTES))
    except (OSError, ValueError) as exc:
        print(f"print3d: could not set process limits: {exc}", file=sys.stderr)
        return 126
    try:
        os.execvpe(command[0], command, os.environ)
    except OSError as exc:
        print(f"print3d: could not execute {command[0]!r}: {exc}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
