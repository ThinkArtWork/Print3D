"""Asset store: versioned model scripts and their provenance.

Layout (inside the workspace)::

    assets/<asset_id>/asset.json          # manifest, one per asset
    assets/<asset_id>/v001/model.py       # the CAD script
    assets/<asset_id>/v001/params.json    # prompt, model, checks, usage
    assets/<asset_id>/v001/spec.json      # optional task/dimension contract
    assets/<asset_id>/v001/mask.png       # optional reference silhouette

Revisions are append-only: ``v001``, ``v002`` … so a prompt tweak never
destroys the version that was printed.

Every manifest write is mirrored into the SQLite catalog on a best-effort
basis: a failed sync is logged and ``Catalog.rebuild`` stays the recovery
path, so the index can never block the write flow.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import secrets
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from typing import Any, Concatenate, ParamSpec, TypeVar

from ._infra import write_json
from .errors import InvalidArgument, NotFound
from .filelock import exclusive
from .jobs import sha256_file
from .workspace import Workspace, atomic_write_text

_LOG = logging.getLogger(__name__)

ASSET_ID_RE = re.compile(r"^a_[A-Za-z0-9_]{6,64}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")
MANIFEST = "asset.json"
SCRIPT = "model.py"
PARAMS = "params.json"
TRACE = "agent_trace.json"
FACTS = "facts.json"
INPUT_STEP = "input.step"
STEP_SUFFIXES = frozenset({".step", ".stp"})
MAX_INPUT_BYTES = 64 * 1024 * 1024
OUTPUT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,24}$")
_REFERENCE_HINT = "Call image(action='generate') first, then pass the returned image_path."
_MASK_HINT = "Pass a PNG/JPEG/WebP mask inside the workspace."
P = ParamSpec("P")
R = TypeVar("R")


def _serialised(
    method: Callable[Concatenate[Any, str, P], R],
) -> Callable[Concatenate[Any, str, P], R]:
    """Serialise manifest read-modify-write across threads and processes."""

    @wraps(method)
    def locked(self: Any, asset_id: str, *args: P.args, **kwargs: P.kwargs) -> R:
        # ``exclusive`` appends ``.lock`` itself; pass the manifest path so the
        # on-disk lock stays ``manifest.json.lock`` rather than ``.lock.lock``.
        with exclusive(self.manifest_path(asset_id)):
            return method(self, asset_id, *args, **kwargs)

    return locked


def new_asset_id(now: datetime | None = None) -> str:
    moment = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"a_{moment}_{secrets.token_hex(3)}"


def validate_asset_id(asset_id: str) -> str:
    if not isinstance(asset_id, str) or not ASSET_ID_RE.match(asset_id):
        raise InvalidArgument(
            f"Invalid asset id: {asset_id!r}",
            hint="Asset ids look like a_20260101T000000Z_ab12cd.",
        )
    return asset_id


def validate_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise InvalidArgument(
            f"Invalid asset name: {name!r}",
            hint="Names are 2-41 chars of lowercase letters, digits, '-' or '_'.",
        )
    return name


def _iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _iso_from_mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds")


def _unknown_revision(revision: str) -> NotFound:
    return NotFound(
        f"Unknown revision: {revision}",
        hint="Revisions are listed in the asset manifest.",
    )


def _read_params(directory: Path) -> dict[str, Any]:
    try:
        return json.loads((directory / PARAMS).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _referenced_attachments(params: dict[str, Any]) -> set[str]:
    """Stored files that belong to a revision but are not build outputs.

    Reference views, masks and specs live next to ``model.stl``/``model.step``.
    ``record_build`` replaces the previous build's artifacts, so it must keep
    these entries instead of treating them as stale outputs.
    """

    names: set[str] = set()
    reference = params.get("reference")
    if isinstance(reference, dict):
        if reference.get("file"):
            names.add(str(reference["file"]))
        meta = reference.get("meta")
        views = meta.get("views") if isinstance(meta, dict) else None
        for view in views or []:
            if isinstance(view, dict) and view.get("file"):
                names.add(str(view["file"]))
    for key in ("mask", "spec"):
        record = params.get(key)
        if isinstance(record, dict) and record.get("file"):
            names.add(str(record["file"]))
    return names


def _require_image(source: Path | str, label: str, hint: str) -> Path:
    path = Path(source)
    if not path.is_file():
        raise NotFound(f"Reference {label} not found: {path}", hint=hint)
    return path


class GeometryRef:
    """Request-scoped identity for one STL file.

    The content digest stays the cache and verification key; this object only
    avoids reading the same bytes again inside one synchronous request. A caller
    creates one empty reference, passes it through the manifest check, the
    print-gate cache key and the slice source record, and binds it once to the
    revision's ``model.stl``; those three consumers then share one hash.

    The digest is trusted only while the file's size and mtime stay unchanged,
    so an in-place replacement is re-hashed instead of silently reused. Callers
    that cross an asynchronous boundary (prepare now, slice later) must not rely
    on this reference: ``slicer_execution.slice_stl`` still re-hashes the file
    right before execution and compares it with the recorded digest.
    """

    __slots__ = ("path", "size", "mtime_ns", "_digest")

    def __init__(self, path: str | Path | None = None) -> None:
        self.path: Path | None = None
        self.size = -1
        self.mtime_ns = -1
        self._digest: str | None = None
        if path is not None:
            self.bind(path)

    def bind(self, path: str | Path) -> None:
        """Point the reference at a file and forget any digest from another file."""
        self.path = Path(path)
        stat = self.path.stat()
        self.size = stat.st_size
        self.mtime_ns = stat.st_mtime_ns
        self._digest = None

    def _unchanged(self) -> bool:
        if self.path is None:
            return False
        try:
            stat = self.path.stat()
        except OSError:
            return False
        return stat.st_size == self.size and stat.st_mtime_ns == self.mtime_ns

    def sha256(self) -> str:
        """Digest of the bytes on disk, hashed once per unchanged file."""
        if self.path is None:
            raise ValueError("GeometryRef is not bound to a file")
        if self._digest is not None and self._unchanged():
            return self._digest
        stat = self.path.stat()
        digest = sha256_file(self.path)
        self.size = stat.st_size
        self.mtime_ns = stat.st_mtime_ns
        self._digest = digest
        return digest


class AssetStore:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    # -- paths -----------------------------------------------------------
    def asset_dir(self, asset_id: str) -> Path:
        return self.workspace.asset_dir(validate_asset_id(asset_id))

    def manifest_path(self, asset_id: str) -> Path:
        return self.asset_dir(asset_id) / MANIFEST

    def revision_dir(self, asset_id: str, revision: str) -> Path:
        if not re.match(r"^v\d{3,}$", revision):
            raise InvalidArgument(
                f"Invalid revision: {revision!r}", hint="Revisions look like v001."
            )
        return self.asset_dir(asset_id) / revision

    def _revision_dir_checked(self, asset_id: str, revision: str) -> Path:
        directory = self.revision_dir(asset_id, revision)
        if not directory.is_dir():
            raise _unknown_revision(revision)
        return directory

    # -- lifecycle -------------------------------------------------------
    def create(self, name: str, *, kind: str = "build123d") -> dict[str, Any]:
        name = validate_name(name)
        asset_id = new_asset_id()
        directory = self.asset_dir(asset_id)
        directory.mkdir(parents=True, exist_ok=False)
        manifest = {
            "asset_id": asset_id,
            "name": name,
            "kind": kind,
            "created_at": _iso(),
            "updated_at": _iso(),
            "revisions": [],
        }
        self._write_manifest(asset_id, manifest)
        return manifest

    def load(self, asset_id: str) -> dict[str, Any]:
        path = self.manifest_path(asset_id)
        if not path.is_file():
            raise NotFound(
                f"Unknown asset: {asset_id}",
                hint="Run `print3d asset list` to see available assets.",
            )
        return json.loads(path.read_text(encoding="utf-8"))

    def next_revision(self, manifest: dict[str, Any]) -> str:
        revisions = manifest.get("revisions") or []
        number = len(revisions) + 1
        asset_id = str(manifest.get("asset_id") or "")
        # A crashed or failed write can leave a revision directory without a
        # manifest row.  Skip occupied names so a retry can still make progress
        # without deleting a directory we cannot prove belongs to this store.
        while asset_id and self.revision_dir(asset_id, f"v{number:03d}").exists():
            number += 1
        return f"v{number:03d}"

    def latest_written(self, manifest: dict[str, Any]) -> str | None:
        """Newest revision on disk, including failed attempts."""

        revisions = manifest.get("revisions") or []
        return revisions[-1].get("revision") if revisions else None

    def revision_record(self, manifest: dict[str, Any], revision: str) -> dict[str, Any]:
        """Return one revision row or raise a consistent not-found error."""

        item = next(
            (row for row in manifest.get("revisions") or [] if row.get("revision") == revision),
            None,
        )
        if item is None:
            raise NotFound(
                f"Revision {revision} not found on {manifest.get('asset_id')}",
                hint="Call model_show to list revisions.",
            )
        return item

    def require_readable(self, manifest: dict[str, Any], revision: str) -> dict[str, Any]:
        """Reject failed revisions for script/diagnostic reads.

        This deliberately does **not** require geometry: a pending revision
        still has a script worth inspecting.  Use :meth:`require_geometry` for
        preview, measurement, export of built files and slicing.
        """

        item = self.revision_record(manifest, revision)
        if item.get("status") == "failed":
            raise InvalidArgument(
                f"Revision {revision} failed; there is no model to read",
                hint="Use model_show to pick an earlier built revision, or rebuild it.",
                details={"status": "failed", "error": item.get("error")},
            )
        return item

    def has_geometry(self, manifest: dict[str, Any], revision: str) -> bool:
        """Whether a revision currently has a non-empty ``model.stl`` on disk."""

        try:
            item = self.revision_record(manifest, revision)
        except NotFound:
            return False
        if item.get("status") not in {None, "built"}:
            return False
        artifacts = item.get("artifacts") or {}
        if artifacts and "model.stl" not in artifacts:
            return False
        path = self.revision_dir(str(manifest.get("asset_id") or ""), revision) / "model.stl"
        return path.is_file() and path.stat().st_size > 84

    def require_geometry(
        self,
        manifest: dict[str, Any],
        revision: str,
        *,
        not_found: bool = False,
        geometry: GeometryRef | None = None,
    ) -> dict[str, Any]:
        """Require a built revision with a verified ``model.stl``.

        Unlike :meth:`require_readable` this is the gate for every path that
        consumes geometry.  A pending/rolled-back revision, a missing or empty
        STL, or a manifest checksum mismatch is refused up front instead of
        failing later inside a renderer or slicer.

        When a request-scoped :class:`GeometryRef` is given it is bound to the
        verified file here, so the digest computed for the manifest check is
        reused by the print gate and the slice source record instead of hashing
        the same bytes again.  Without a reference the behaviour (including
        hashing only when the manifest records a checksum) is unchanged.
        """

        item = self.revision_record(manifest, revision)
        status = item.get("status")
        missing_error = NotFound if not_found else InvalidArgument
        if status in {"failed", "rolled_back"}:
            raise InvalidArgument(
                f"Revision {revision} has no usable geometry ({status})",
                hint="Pick a built revision from model_show, or rebuild it.",
                details={"status": status, "error": item.get("error")},
            )
        if status not in {None, "built"}:
            raise missing_error(
                f"Revision {revision} has no built model yet",
                hint="Call model_build first.",
                details={"status": status, "error": item.get("error")},
            )
        path = self.revision_dir(str(manifest.get("asset_id") or ""), revision) / "model.stl"
        if not path.is_file():
            raise missing_error(
                f"Revision {revision} has no built model yet",
                hint="Call model_build first.",
                details={"status": status},
            )
        if path.stat().st_size <= 84:
            raise InvalidArgument(
                f"Revision {revision} has an empty model.stl",
                hint="Rebuild the revision; the STL contains no triangles.",
                details={"status": status, "bytes": path.stat().st_size},
            )
        if geometry is not None:
            geometry.bind(path)
        expected = (item.get("artifacts") or {}).get("model.stl")
        if isinstance(expected, str) and expected:
            digest = geometry.sha256() if geometry is not None else sha256_file(path)
            if digest != expected:
                raise InvalidArgument(
                    f"Revision {revision} model.stl does not match the manifest checksum",
                    hint="Rebuild it; the file may have been replaced outside Print3D.",
                    details={"status": status},
                )
        return item

    def is_usable(self, manifest: dict[str, Any], revision: str) -> bool:
        """Whether ``revision`` may be selected implicitly for geometry reads."""

        return self.has_geometry(manifest, revision)

    def latest_usable(self, manifest: dict[str, Any]) -> str | None:
        """Newest revision with usable geometry; pending/failed are skipped.

        When nothing is usable, the last revision is still returned so callers
        report its concrete error instead of "no revisions".
        """

        revisions = manifest.get("revisions") or []
        for item in reversed(revisions):
            revision = str(item.get("revision") or "")
            if revision and self.has_geometry(manifest, revision):
                return revision
        return revisions[-1].get("revision") if revisions else None

    def latest_revision(self, manifest: dict[str, Any]) -> str | None:
        """Alias for :meth:`latest_usable` kept for existing call sites."""

        return self.latest_usable(manifest)

    @_serialised
    def rollback(self, asset_id: str, revision: str) -> dict[str, Any]:
        """Re-open ``revision`` and close every later built revision.

        Rolled-back revisions keep their files for diagnosis, but ``latest``
        stops at the restored one so every later tool call sees a consistent
        asset.  A target that never built cannot be restored.
        """

        manifest = self.load(asset_id)
        rows = manifest.get("revisions") or []
        index = next(
            (pos for pos, row in enumerate(rows) if row.get("revision") == revision),
            None,
        )
        if index is None:
            raise NotFound(f"Unknown revision: {revision}")
        target = rows[index]
        if target.get("status") != "built":
            raise InvalidArgument(
                f"Revision {revision} is not built; nothing to restore",
                details={"status": target.get("status")},
            )

        rolled_back: list[str] = []
        for row in rows[index + 1 :]:
            if row.get("status") == "built":
                self._commit(
                    asset_id,
                    str(row["revision"]),
                    {"status": "rolled_back", "rolled_back_at": _iso()},
                )
                rolled_back.append(str(row["revision"]))
        self._commit(asset_id, revision, {"restored_at": _iso(), "status": "built"})
        manifest = self.load(asset_id)
        return {
            "asset_id": asset_id,
            "revision": revision,
            "rolled_back": rolled_back,
            "latest_revision": self.latest_revision(manifest),
        }

    def read_script(self, asset_id: str, revision: str) -> tuple[Path, str]:
        path = self.revision_dir(asset_id, revision) / SCRIPT
        if not path.is_file():
            raise NotFound(
                f"Revision {revision} of {asset_id} has no script",
                hint="Use `model_write` to add a revision, or check the revision id.",
            )
        return path, path.read_text(encoding="utf-8")

    def _commit(
        self,
        asset_id: str,
        revision: str,
        payload: dict[str, Any],
        *,
        updated_at: str | None = None,
        clear: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Merge ``payload`` into params.json and the manifest revision.

        ``artifacts`` is replaced rather than merged: each build owns the
        complete artifact set for its revision. ``clear`` drops keys that no
        longer apply (for example a superseded ``last_failure``).
        """

        manifest = self.load(asset_id)
        directory = self._revision_dir_checked(asset_id, revision)
        item = next(
            (row for row in manifest.get("revisions", []) if row.get("revision") == revision),
            None,
        )
        if item is None:
            raise _unknown_revision(revision)

        params = _read_params(directory)
        if "artifacts" in payload:
            incoming = payload["artifacts"]
            payload = {
                **payload,
                "artifacts": {} if incoming is None else dict(incoming),
            }
        for key in clear:
            params.pop(key, None)
            item.pop(key, None)
        params.update(payload)
        write_json(directory / PARAMS, params, mode=0o644)
        item.update(payload)
        stamp = payload.get("built_at") or payload.get("failed_at")
        manifest["updated_at"] = str(stamp or updated_at or _iso())
        self._write_manifest(asset_id, manifest)
        return item

    @_serialised
    def record_build(
        self,
        asset_id: str,
        revision: str,
        *,
        build: dict[str, Any],
        artifacts: dict[str, Path] | None = None,
        status: str = "built",
    ) -> dict[str, Any]:
        """Attach a build result (and its files) to an existing revision."""

        manifest = self.load(asset_id)
        directory = self._revision_dir_checked(asset_id, revision)
        old_artifacts = dict(self.revision_record(manifest, revision).get("artifacts") or {})
        attachments = _referenced_attachments(_read_params(directory))
        stored = self._store_files(directory, artifacts or {})
        # A successful build replaces the previous build's artifact set. Input
        # images recorded at write time are attachments, not build outputs.
        kept = {name: digest for name, digest in old_artifacts.items() if name in attachments}
        payload: dict[str, Any] = {}
        facts = build.get("facts")
        if isinstance(facts, dict) and facts:
            write_json(directory / FACTS, facts, sort_keys=True)
            payload["facts"] = FACTS
        item = self._commit(
            asset_id,
            revision,
            {
                **payload,
                "build": build,
                "artifacts": {**kept, **stored},
                "built_at": _iso(),
                "status": status,
            },
            clear=("last_failure", "last_failure_at"),
        )
        # Drop files from the previous build that this build did not produce,
        # so path-based consumers (measure, features) cannot read a stale model.
        for name in old_artifacts:
            if name in kept or name in stored:
                continue
            stale = directory / Path(name).name
            with contextlib.suppress(OSError):
                stale.unlink()
        return item

    @_serialised
    def fail_revision(
        self,
        asset_id: str,
        revision: str,
        *,
        error: str,
        hint: str | None = None,
        build: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Mark a revision failed; it stays listed but ``latest_revision`` skips it.

        A revision that is already built keeps its last good build, status and
        artifacts: the failed rebuild is recorded under ``last_failure`` instead
        of throwing away the usable revision. A fresh/pending revision still
        becomes ``failed`` and drops its artifact references.
        """

        manifest = self.load(asset_id)
        current = self.revision_record(manifest, revision)
        now = _iso()
        if current.get("status") == "built":
            failure: dict[str, Any] = {"error": error, "failed_at": now}
            if hint:
                failure["hint"] = hint
            if build is not None:
                failure["build"] = build
            return self._commit(
                asset_id,
                revision,
                {"last_failure": failure, "last_failure_at": now},
                updated_at=now,
            )
        payload: dict[str, Any] = {
            "status": "failed",
            "error": error,
            "failed_at": now,
            # A failed build must not keep pointing at the previous attempt's
            # files: exporters and previews would read a model the script no
            # longer produces. Files stay on disk for diagnosis.
            "artifacts": None,
            "drawing": {},
        }
        if hint:
            payload["hint"] = hint
        if build is not None:
            payload["build"] = build
        return self._commit(asset_id, revision, payload)

    @staticmethod
    def _check_input(source: str | Path) -> Path:
        path = Path(source).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        path = path.resolve()
        if not path.is_file():
            raise NotFound(
                f"input file not found: {source}",
                hint="Paths are resolved against the server's working directory.",
            )
        if path.suffix.lower() not in STEP_SUFFIXES:
            raise InvalidArgument(
                "input must be a .step or .stp file",
                details={"suffix": path.suffix, "accepted": sorted(STEP_SUFFIXES)},
            )
        size = path.stat().st_size
        if size <= 0:
            raise InvalidArgument("input file is empty", details={"path": str(path)})
        if size > MAX_INPUT_BYTES:
            raise InvalidArgument(
                f"input file is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MiB",
                details={"bytes": size, "limit_bytes": MAX_INPUT_BYTES},
            )
        with path.open("rb") as handle:
            head = handle.read(4096)
        if b"ISO-10303-21" not in head:
            raise InvalidArgument(
                "input does not look like a STEP file",
                hint="STEP files start with an ISO-10303-21 header; export STEP AP214/AP242.",
            )
        return path

    def stage_input(
        self,
        asset_id: str,
        revision: str,
        source: str | Path,
    ) -> tuple[dict[str, Any], Path]:
        """Copy a STEP file to a hidden staging directory beside the revision.

        Nothing is promoted until the build that reads it succeeds. The staged
        file keeps the canonical ``input.step`` name so scripts reading
        ``INPUT_NAME`` see the same name as before.
        """

        directory = self._revision_dir_checked(asset_id, revision)
        path = self._check_input(source)
        staging_dir = directory / f".input-{secrets.token_hex(4)}"
        staging_dir.mkdir(parents=True, exist_ok=False)
        target = staging_dir / INPUT_STEP
        try:
            shutil.copyfile(path, target)
            target.chmod(0o644)
            record = {
                "file": INPUT_STEP,
                "original_name": path.name,
                "bytes": target.stat().st_size,
                "sha256": sha256_file(target),
                "stored_at": _iso(),
            }
        except BaseException:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
        return record, target

    def commit_input(
        self,
        asset_id: str,
        revision: str,
        staged: str | Path,
        record: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically promote a staged STEP file to the revision's ``input.step``."""

        directory = self._revision_dir_checked(asset_id, revision)
        staged_path = Path(staged)
        if not staged_path.is_file():
            raise NotFound(
                f"staged input not found: {staged_path}",
                hint="Call stage_input before commit_input.",
            )
        target = directory / INPUT_STEP
        staged_path.replace(target)
        target.chmod(0o644)
        with contextlib.suppress(OSError):
            staged_path.parent.rmdir()
        committed = dict(record or {})
        committed.update(
            {
                "file": INPUT_STEP,
                "bytes": target.stat().st_size,
                "sha256": sha256_file(target),
            }
        )
        committed.setdefault("original_name", INPUT_STEP)
        committed.setdefault("stored_at", _iso())
        return committed

    def discard_input(self, staged: str | Path) -> None:
        """Remove a staged INPUT that a failed build never promoted."""

        path = Path(staged)
        parent = path.parent
        if not parent.name.startswith(".input-"):
            return
        shutil.rmtree(parent, ignore_errors=True)

    def store_input(
        self,
        asset_id: str,
        revision: str,
        source: str | Path,
    ) -> dict[str, Any]:
        """Copy a STEP file into the revision so later builds stay reproducible."""

        record, staged = self.stage_input(asset_id, revision, source)
        return self.commit_input(asset_id, revision, staged, record)

    def stored_input(self, asset_id: str, revision: str) -> dict[str, Any] | None:
        """Describe the STEP file already stored on this revision, if any.

        The file on disk is authoritative: ``sha256`` and ``bytes`` always
        describe its current contents. Recorded provenance (original filename,
        stored_at) is used only while its digest still matches that file.
        """

        target = self.revision_dir(asset_id, revision) / INPUT_STEP
        if not target.is_file():
            return None
        stat = target.stat()
        digest = sha256_file(target)
        meta: dict[str, Any] = {
            "file": INPUT_STEP,
            "original_name": INPUT_STEP,
            "bytes": stat.st_size,
            "sha256": digest,
            "stored_at": _iso_from_mtime(target),
        }
        item = next(
            (
                row
                for row in self.load(asset_id).get("revisions", [])
                if row.get("revision") == revision
            ),
            None,
        )
        recorded = ((item or {}).get("build") or {}).get("input") or {}
        if isinstance(recorded, dict) and (
            not recorded.get("sha256") or recorded.get("sha256") == digest
        ):
            meta.update({key: value for key, value in recorded.items() if value})
        # Measured facts come last: a stale recorded digest must never mask the
        # file that is actually on disk.
        meta.update({"file": INPUT_STEP, "bytes": stat.st_size, "sha256": digest})
        return meta

    @_serialised
    def record_output(
        self,
        asset_id: str,
        revision: str,
        *,
        key: str,
        meta: dict[str, Any] | None = None,
        files: dict[str, Path] | None = None,
    ) -> dict[str, Any]:
        """Attach derived files (a drawing, a render …) to a revision under ``key``."""

        if not OUTPUT_KEY_RE.fullmatch(key):
            raise InvalidArgument(
                "output key must be a short lower-case identifier",
                details={"key": key},
            )
        # Keep the original error precedence: an unknown asset fails before the
        # revision directory or its files are inspected.
        self.load(asset_id)
        directory = self._revision_dir_checked(asset_id, revision)
        stored = self._store_files(directory, files or {})
        payload = {**(meta or {}), "files": stored, "created_at": _iso()}
        return self._commit(asset_id, revision, {key: payload}, updated_at=payload["created_at"])

    @_serialised
    def record_validation(
        self, asset_id: str, revision: str, *, report: dict[str, Any]
    ) -> dict[str, Any]:
        """Store a validation checkpoint next to the build result.

        The checkpoint carries the spec hash it was measured against, so a later
        spec edit makes it stale without touching the old revision.
        """

        params = _read_params(self.revision_dir(asset_id, revision))
        spec = params.get("spec") or {}
        checkpoint = {
            "spec_sha256": str(spec.get("sha256") or ""),
            "validated_at": _iso(),
            "status": report.get("status"),
            "blocking": bool(report.get("blocking")),
            "complete": bool(report.get("complete")),
            "summary": report.get("summary"),
            "dimensions": [
                {"id": row.get("id"), "status": row.get("status")}
                for row in report.get("dimensions") or []
                if isinstance(row, dict)
            ],
            "remaining_evidence": list(report.get("remaining_evidence") or []),
        }
        return self._commit(asset_id, revision, {"validation": checkpoint})

    def validation_state(self, asset_id: str, revision: str) -> dict[str, Any]:
        """Return the stored checkpoint and whether it still matches the spec."""

        params = _read_params(self.revision_dir(asset_id, revision))
        checkpoint = params.get("validation")
        if not isinstance(checkpoint, dict) or not checkpoint:
            return {"checkpoint": None, "stale": True, "reason": "no validation checkpoint"}
        current = str((params.get("spec") or {}).get("sha256") or "")
        recorded = str(checkpoint.get("spec_sha256") or "")
        if current and recorded and current != recorded:
            return {
                "checkpoint": checkpoint,
                "stale": True,
                "reason": "the spec changed after this checkpoint",
            }
        return {"checkpoint": checkpoint, "stale": False, "reason": ""}

    @_serialised
    def add_revision(
        self,
        asset_id: str,
        script: str,
        *,
        prompt: str,
        model: str,
        modeler: str,
        usage: dict[str, Any] | None = None,
        checks: dict[str, Any] | None = None,
        build: dict[str, Any] | None = None,
        agent: dict[str, Any] | None = None,
        artifacts: dict[str, Path] | None = None,
        reference: Path | None = None,
        reference_meta: dict[str, Any] | None = None,
        spec: dict[str, Any] | None = None,
        mask: Path | None = None,
        kind: str = "build123d",
        status: str = "pending",
        route: dict[str, Any] | None = None,
        source_tool: str = "model_write",
    ) -> dict[str, Any]:
        """Write the script, provenance and build artifacts; return the revision.

        ``artifacts`` maps a stored file name (e.g. ``model.stl``) to a path in a
        scratch directory; each file is copied in so the revision is
        self-contained.  ``agent`` carries the tool-call trace of the modelling
        loop and is written as ``agent_trace.json``.  ``reference`` is a concept
        image (``text -> image -> model`` path): it is copied next to the script
        as ``reference.<ext>`` and its provenance is kept in ``params.json``.
        ``spec`` is normalised JSON copied to ``spec.json``; ``mask`` is an
        optional reference silhouette copied into the revision.  ``route`` is the
        decision the agent recorded with ``route`` (chosen route, acceptance and
        the reasons): it stays in ``params.json`` and is projected into the
        manifest so a later build can report whether the geometry kept it.
        ``source_tool`` labels the originating MCP tool in catalog provenance.
        """

        manifest = self.load(asset_id)
        self._preflight_revision(reference, mask, spec)
        source_stl_sha = self._require_built_model(kind, status, artifacts or {})
        revision = self.next_revision(manifest)
        directory = self.revision_dir(asset_id, revision)
        directory.mkdir(parents=True, exist_ok=False)

        try:
            script_path = directory / SCRIPT
            atomic_write_text(script_path, script, mode=0o644)
            digest = sha256_file(script_path)
            stored = self._store_files(directory, artifacts or {})
            if source_stl_sha is not None and stored.get("model.stl") != source_stl_sha:
                raise InvalidArgument(
                    "Generated model.stl could not be verified after copying",
                    hint="Retry generation; do not record an incomplete model as built.",
                )
            reference_record = self._store_reference(directory, reference, reference_meta)
            spec_record = self._store_spec(directory, spec)
            mask_record = self._store_mask(directory, mask)

            if agent and agent.get("trace"):
                write_json(directory / TRACE, agent, mode=0o644)

            params = {
                "asset_id": asset_id,
                "revision": revision,
                "prompt": prompt,
                "model": model,
                "modeler": modeler,
                "kind": kind,
                "created_at": _iso(),
                "script_sha256": digest,
                "usage": usage or {},
                "checks": checks or {},
                "build": build or {},
                "agent": {k: v for k, v in (agent or {}).items() if k != "trace"},
                "artifacts": stored,
                "reference": reference_record,
                "spec": spec_record,
                "mask": mask_record,
                "status": status,
                "route": route or {},
            }
            write_json(directory / PARAMS, params, mode=0o644)

            record = self._build_revision_record(params)
            manifest.setdefault("revisions", []).append(record)
            manifest["updated_at"] = record["created_at"]
            self._write_manifest(
                asset_id,
                manifest,
                provenance={"source_tool": source_tool, "prompt": prompt, "model": model},
            )
            return record
        except BaseException:
            # The manifest normally was not updated, so this directory is
            # unowned.  A write that raised *after* committing the manifest is
            # different: the revision is already visible and must be kept.
            # When the manifest cannot be read at all, keep the directory too;
            # deleting a possibly-committed revision is worse than an orphan.
            committed = True
            try:
                committed_manifest = self.load(asset_id)
            except Exception:
                committed_manifest = None
            if committed_manifest is not None:
                committed = any(
                    row.get("revision") == revision
                    for row in committed_manifest.get("revisions", [])
                )
            if not committed:
                shutil.rmtree(directory, ignore_errors=True)
            raise

    @staticmethod
    def _require_built_model(kind: str, status: str, artifacts: dict[str, Path]) -> str | None:
        """Verify direct cloud/local geometry before creating a built revision.

        Other kinds may legitimately produce only GLB/STEP diagnostics, so this
        requirement is deliberately limited to imports whose completion means
        "a printable STL was generated".
        """

        if status != "built" or kind not in {"cloud", "local"}:
            return None
        source = next(
            (Path(path) for name, path in artifacts.items() if Path(name).name == "model.stl"),
            None,
        )
        if source is None:
            raise InvalidArgument(
                "A built generated revision requires a model.stl artifact",
                hint="Pass artifacts={'model.stl': path} or leave the status pending.",
                details={"status": "built", "kind": kind, "artifacts": sorted(artifacts)},
            )
        try:
            size = source.stat().st_size
        except OSError as exc:
            raise InvalidArgument(
                "A built generated revision requires a readable model.stl artifact",
                hint="Copy the generated model.stl into the revision before marking it built.",
                details={"status": "built", "kind": kind, "artifact": str(source)},
            ) from exc
        if not source.is_file() or size <= 84:
            raise InvalidArgument(
                "A built generated revision requires a non-empty model.stl artifact",
                hint="Rebuild the model or leave the revision pending.",
                details={
                    "status": "built",
                    "kind": kind,
                    "artifact": str(source),
                    "bytes": size,
                },
            )
        return sha256_file(source)

    def _preflight_revision(
        self,
        reference: Path | None,
        mask: Path | None,
        spec: dict[str, Any] | None,
    ) -> None:
        """Validate inputs that would otherwise fail after the directory exists."""

        if reference is not None:
            _require_image(reference, "image", _REFERENCE_HINT)
        if mask is not None:
            _require_image(mask, "mask", _MASK_HINT)
        if spec is not None:
            # Keep the existing TypeError for a non-serialisable spec, but
            # raise it before creating vNNN so a retry is not blocked.
            json.dumps(spec, indent=2, ensure_ascii=False)

    def recover_generated_revisions(self) -> dict[str, list[dict[str, Any]]]:
        """Promote legacy generated revisions with intact model artifacts.

        Early cloud/local generation wrote ``status="pending"`` even after
        ``model.stl`` was stored.  This explicit migration only touches those
        two kinds, verifies the file size and manifest checksum, and records
        every skipped asset or revision with a reason.  It is idempotent: built
        revisions are never rewritten.
        """

        migrated: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        if not self.workspace.assets_dir.is_dir():
            return {"migrated": migrated, "skipped": skipped}
        for path in sorted(self.workspace.assets_dir.iterdir()):
            if not path.is_dir():
                continue
            if not (path / MANIFEST).is_file():
                skipped.append(
                    {"asset_id": path.name, "revision": "", "reason": "missing_manifest"}
                )
                continue
            try:
                result = self._recover_generated_asset(path.name)
            except OSError:
                skipped.append(
                    {"asset_id": path.name, "revision": "", "reason": "unreadable_manifest"}
                )
                continue
            except (json.JSONDecodeError, NotFound, InvalidArgument):
                skipped.append(
                    {"asset_id": path.name, "revision": "", "reason": "invalid_manifest"}
                )
                continue
            migrated.extend(result["migrated"])
            skipped.extend(result["skipped"])
        return {"migrated": migrated, "skipped": skipped}

    @_serialised
    def _recover_generated_asset(self, asset_id: str) -> dict[str, list[dict[str, Any]]]:
        """Recover one asset under the same lock as normal build commits."""

        migrated: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        manifest = self.load(asset_id)
        for item in list(manifest.get("revisions", [])):
            if item.get("status") != "pending":
                continue
            kind = str(item.get("kind") or manifest.get("kind") or "")
            if kind not in {"cloud", "local"}:
                continue
            revision = str(item.get("revision") or "")
            if not revision:
                continue
            try:
                reason = self._artifact_integrity_problem(asset_id, item)
            except OSError:
                reason = "unreadable_model"
            if reason:
                skipped.append({"asset_id": asset_id, "revision": revision, "reason": reason})
                continue
            self._commit(asset_id, revision, {"status": "built", "built_at": _iso()})
            migrated.append({"asset_id": asset_id, "revision": revision})
        return {"migrated": migrated, "skipped": skipped}

    def _artifact_integrity_problem(self, asset_id: str, item: dict[str, Any]) -> str | None:
        """Return why a revision's stored STL fails the artifact checks, or ``None``.

        This is intentionally a size/checksum check, not mesh validation: a
        matching checksum proves the recorded bytes are present, not that the
        STL is watertight or printable.
        """

        revision = str(item.get("revision") or "")
        expected = (item.get("artifacts") or {}).get("model.stl")
        if not isinstance(expected, str) or not expected:
            return "missing_artifact"
        path = self.revision_dir(asset_id, revision) / "model.stl"
        if not path.is_file():
            return "missing_model"
        if path.stat().st_size <= 84:
            return "empty_model"
        if sha256_file(path) != expected:
            return "checksum_mismatch"
        return None

    def _store_image(
        self,
        directory: Path,
        source: Path | None,
        prefix: str,
        hint: str,
        label: str,
    ) -> dict[str, Any]:
        if source is None:
            return {}
        path = _require_image(source, label, hint)
        name = f"{prefix}{path.suffix.lower() or '.png'}"
        stored = self._store_files(directory, {name: path})
        return {"file": name, "sha256": stored[name]}

    def _store_reference(
        self, directory: Path, reference: Path | None, meta: dict[str, Any] | None
    ) -> dict[str, Any]:
        record = self._store_image(directory, reference, "reference", _REFERENCE_HINT, "image")
        return {**record, "meta": meta or {}} if record else {}

    def _store_mask(self, directory: Path, mask: Path | None) -> dict[str, Any]:
        return self._store_image(directory, mask, "mask", _MASK_HINT, "mask")

    def _store_spec(self, directory: Path, spec: dict[str, Any] | None) -> dict[str, Any]:
        if spec is None:
            return {}
        spec_path = directory / "spec.json"
        write_json(spec_path, spec, mode=0o644)
        return {
            "file": spec_path.name,
            "sha256": sha256_file(spec_path),
            "schema_version": spec.get("schema_version"),
            "profile": spec.get("profile"),
        }

    @staticmethod
    def _build_revision_record(params: dict[str, Any]) -> dict[str, Any]:
        """Project one params payload into the manifest record shape."""

        return {
            "revision": params["revision"],
            "created_at": params["created_at"],
            "model": params["model"],
            "modeler": params["modeler"],
            "kind": params["kind"],
            "script": f"{params['revision']}/{SCRIPT}",
            "sha256": params["script_sha256"],
            "prompt": params["prompt"],
            "usage": params["usage"],
            "checks": params["checks"],
            "build": params["build"],
            "artifacts": params["artifacts"],
            "reference": params["reference"],
            "spec": params["spec"],
            "mask": params["mask"],
            "status": params["status"],
            # Older params.json files predate the routing decision; they project
            # to an empty route rather than failing to load.
            "route": params.get("route") or {},
        }

    def list(self, *, limit: int = 50) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if not self.workspace.assets_dir.is_dir():
            return items
        for path in sorted(self.workspace.assets_dir.iterdir(), reverse=True):
            if not path.is_dir() or not (path / MANIFEST).is_file():
                continue
            try:
                manifest = json.loads((path / MANIFEST).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            revisions = manifest.get("revisions", [])
            known = {str(row.get("revision")) for row in revisions}
            try:
                orphaned = sorted(
                    child.name
                    for child in path.iterdir()
                    if child.is_dir()
                    and re.fullmatch(r"v\d{3,}", child.name)
                    and child.name not in known
                )
            except OSError:
                orphaned = []
            items.append(
                {
                    "asset_id": manifest.get("asset_id", path.name),
                    "name": manifest.get("name"),
                    "kind": manifest.get("kind", "build123d"),
                    "revisions": len(revisions),
                    "built": sum(1 for row in revisions if row.get("status") in {None, "built"}),
                    "failed": sum(1 for row in revisions if row.get("status") == "failed"),
                    "latest_revision": self.latest_revision(manifest),
                    "updated_at": manifest.get("updated_at"),
                    "orphaned_revisions": orphaned,
                }
            )
            if len(items) >= limit:
                break
        return items

    def _store_files(self, directory: Path, files: dict[str, Path]) -> dict[str, str]:
        """Copy files into a revision and return ``{name: sha256}``."""

        stored: dict[str, str] = {}
        for stored_name, source in files.items():
            source_path = Path(source)
            if not source_path.is_file():
                continue
            target = directory / Path(stored_name).name
            if source_path.resolve() != target.resolve():
                shutil.copyfile(source_path, target)
            target.chmod(0o644)
            stored[target.name] = sha256_file(target)
        return stored

    def _write_manifest(
        self,
        asset_id: str,
        manifest: dict[str, Any],
        *,
        provenance: dict[str, Any] | None = None,
    ) -> None:
        write_json(self.manifest_path(asset_id), manifest, mode=0o644)
        self._sync_catalog(asset_id, manifest, provenance=provenance)

    def _sync_catalog(
        self,
        asset_id: str,
        manifest: dict[str, Any],
        *,
        provenance: dict[str, Any] | None = None,
    ) -> None:
        """Best-effort catalog sync after a manifest write; never raises.

        Opens a short-lived :class:`~print3d.catalog.Catalog` per call and
        closes it again; ``rebuild()`` is the fallback if a sync is lost.
        The import is deferred to keep ``catalog`` off the module-level import graph.
        """
        try:
            from .catalog import Catalog

            with Catalog(self.workspace) as catalog:
                catalog.upsert_entity(manifest, provenance=provenance)
        except Exception:
            _LOG.exception("catalog sync failed for %s", asset_id)


__all__ = [
    "ASSET_ID_RE",
    "INPUT_STEP",
    "MAX_INPUT_BYTES",
    "NAME_RE",
    "OUTPUT_KEY_RE",
    "STEP_SUFFIXES",
    "AssetStore",
    "new_asset_id",
    "validate_asset_id",
    "validate_name",
]
