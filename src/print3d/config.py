"""Configuration and secret loading.

Layering (highest wins):

1. CLI flags (``--workspace``, ``--config``, ``--host``, ``--port``)
2. environment variables (``PRINT3D_WORKSPACE``, ``PRINT3D_CONFIG``, ...)
3. ``<workspace>/config.json``
4. built-in defaults

API keys are never stored in ``config.json``.  They come from the environment
(variable named by the provider entry's ``api_key_env``, else
``PRINT3D_<ID>_API_KEY``, else ``<ID>_API_KEY``) or from ``secrets.json`` with
mode ``0600``.  Only ``has_key`` ever leaves this module.
"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .errors import ConfigError
from .filelock import exclusive
from .winacl import wide_readers
from .workspace import DEFAULT_WORKSPACE, Workspace, atomic_write_text

ENV_PREFIX = "PRINT3D_"


class ServerSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    token_env: str = "PRINT3D_TOKEN"
    # core / standard / all; see print3d.tiers.  "all" keeps the old surface.
    tool_tier: str = "all"
    # JSON text blocks returned to the host: "compact" re-serialises the same
    # JSON without indentation (smaller model context, identical parsed value);
    # "full" is the historical pretty-printed form.  Tool results no longer
    # include a duplicate structuredContent block.
    payload_mode: Literal["full", "compact"] = "compact"


class ProvidersSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    cloud: dict[str, dict[str, Any]] = Field(default_factory=dict)
    local: dict[str, dict[str, Any]] = Field(default_factory=dict)
    default: str | None = None


class ImageProviderSettings(BaseModel):
    """An OpenAI-compatible text-to-image endpoint used for concept art.

    The concept image is the visual reference of the ``text -> image -> model``
    path; any endpoint that speaks ``POST /images/generations`` works.
    """

    model_config = ConfigDict(extra="allow")

    adapter: str = "openai"
    enabled: bool = True
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-image-1"
    size: str = "1024x1024"
    timeout_s: float = Field(default=120.0, gt=1, le=600)
    api_key_env: str = "OPENAI_API_KEY"
    allow_private: bool = False


class EngineSettings(BaseModel):
    """An external modelling engine: one command speaking the engine JSON protocol."""

    model_config = ConfigDict(extra="allow")

    command: list[str] = Field(min_length=1)
    parametric: bool = True
    step_input: bool = False


class CadSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    backend: str = "text2cad"
    python: str | None = None
    sculta_path: str | None = None
    freecad_path: str | None = None
    timeout_s: float = Field(default=120.0, gt=1, le=600)
    engines: dict[str, EngineSettings] = Field(default_factory=dict)


class RenderSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    backend: str = "blender_cli"
    blender_path: str | None = None
    timeout_s: float = Field(300.0, gt=1, le=1800)


class TargetSettings(BaseModel):
    """A slicing target: which slicer, which profiles, which machine."""

    model_config = ConfigDict(extra="allow")

    printer_model: str
    slicer: str = "orca"
    slicer_path: str | None = None
    datadir: str | None = None
    machine: str | None = None
    process: str | None = None
    filament: str | list[str] = Field(default_factory=list)
    profiles_root: str | None = None
    drop_profile_keys: list[str] = Field(default_factory=list)
    overrides: dict[str, Any] = Field(default_factory=dict)
    timeout_s: float = Field(900.0, gt=1, le=3600)


class PrinterSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    model: str | None = None
    adapter: str
    base_url: str | None = None
    toolheads: int = Field(default=1, ge=1, le=9)  # X3D-style printers ship up to 9
    # Material/colour per filament slot.  Multi-tool machines index by
    # toolhead; single-nozzle AMS machines index by AMS slot (G-code Tn).
    slots: list[dict[str, Any]] = Field(default_factory=list)
    # textured_pei / smooth_pei / cool_plate / engineering_plate / ...
    build_plate: str = ""
    # Optional per-printer restrictions/capabilities.  Empty build_plates means
    # "accept whatever the slicer profile knows".
    build_plates: list[str] = Field(default_factory=list)
    # JSON fields a Moonraker-style printer exposes for plate detection.
    plate_keys: list[str] = Field(default_factory=list)
    # Vendor-specific flow/pressure-advance calibration.  All keys optional:
    # enable_gcode/disable_gcode, factors_url, factors_key, extruder_keys.
    flow_calibration: dict[str, Any] = Field(default_factory=dict)
    serial: str | None = None
    # Deprecated: printer credentials come from the printer-only namespace
    # (PRINT3D_PRINTER_<ID>_<ROLE> env vars or secrets.json "printers.<id>"),
    # see Secrets.printer_secret.  These legacy fields are ignored so a tool
    # call can never name an arbitrary environment variable.
    access_code_env: str | None = None
    username: str | None = None
    password_env: str | None = None
    storage: str = "local"
    http: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    api_key_env: str | None = None
    # Bambu LAN TLS is verified by default.  An operator can point at a CA file
    # for a self-signed printer certificate; disabling verification is an
    # explicit opt-in for a trusted LAN only and is never accepted from a tool.
    tls_ca_file: str | None = None
    tls_insecure: bool = False
    timeout_s: float = Field(default=30.0, gt=1, le=300)


class Config(BaseModel):
    model_config = ConfigDict(extra="allow")

    server: ServerSettings = Field(default_factory=ServerSettings)
    workspace: str = DEFAULT_WORKSPACE
    providers: ProvidersSettings = Field(default_factory=ProvidersSettings)
    images: dict[str, ImageProviderSettings] = Field(
        default_factory=lambda: {"openai": ImageProviderSettings()}
    )
    cad: CadSettings = Field(default_factory=CadSettings)
    render: RenderSettings = Field(default_factory=RenderSettings)
    targets: dict[str, TargetSettings] = Field(default_factory=dict)
    printers: list[PrinterSettings] = Field(default_factory=list)

    def target(self, name: str) -> TargetSettings:
        try:
            return self.targets[name]
        except KeyError:
            raise ConfigError(
                f"Unknown slicing target: {name}",
                hint=f"Configured targets: {', '.join(sorted(self.targets)) or '(none)'}",
            ) from None


class LoadedConfig:
    """A validated config plus provenance for ``system_status``."""

    def __init__(
        self,
        config: Config,
        *,
        path: Path | None,
        exists: bool,
        warnings: list[str] | None = None,
    ) -> None:
        self.config = config
        self.path = path
        self.exists = exists
        self.warnings = list(warnings or [])


def default_config_dict(workspace: str = DEFAULT_WORKSPACE) -> dict[str, Any]:
    """The config written by ``print3d init`` — no secrets, no machine paths."""
    return {
        "server": {"host": "127.0.0.1", "port": 8765, "token_env": "PRINT3D_TOKEN"},
        "workspace": workspace,
        "providers": {
            "cloud": {
                "tripo": {
                    "adapter": "tripo",
                    "enabled": True,
                    "base_url": "https://openapi.tripo3d.com/v3",
                    "model": "v3.1-20260211",
                    "api_key_env": "TRIPO_API_KEY",
                    "scale": 1000,
                    "timeout_s": 600,
                    "poll_interval_s": 3,
                },
                "hunyuan": {
                    "adapter": "hunyuan_openai",
                    "enabled": True,
                    "base_url": "https://api.ai3d.cloud.tencent.com",
                    "model": "3.0",
                    "api_key_env": "HUNYUAN3D_API_KEY",
                    "scale": 1000,
                    "face_count": 200000,
                    "timeout_s": 600,
                    "poll_interval_s": 3,
                },
            },
            "local": {},
            "default": None,
        },
        "images": {
            "openai": {
                "adapter": "openai",
                "enabled": True,
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-image-1",
                "size": "1024x1024",
                "timeout_s": 120,
                "api_key_env": "OPENAI_API_KEY",
            },
        },
        "cad": {
            "backend": "text2cad",
            "python": None,
            "timeout_s": 120,
        },
        "render": {"backend": "blender_cli", "blender_path": None, "timeout_s": 300},
        "targets": {},
        "printers": [],
    }


def _read_json(path: Path) -> Any:
    try:
        # utf-8-sig: third-party tools sometimes write a BOM.
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"Cannot read {path}: {exc}", details={"path": str(path)}) from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"Invalid JSON in {path} at line {exc.lineno} column {exc.colno}: {exc.msg}",
            hint="Fix the JSON syntax, or delete the file and run `print3d init`.",
            details={"path": str(path)},
        ) from exc


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(
            f"{name} must be an integer, got {raw!r}", details={"variable": name}
        ) from None


def _unknown_config_fields(model: BaseModel, prefix: str = "") -> list[str]:
    """List unknown keys in known model sections without probing provider dicts."""

    unknown = [f"{prefix}{name}" for name in (model.model_extra or {})]
    for name in type(model).model_fields:
        value = getattr(model, name)
        if isinstance(value, BaseModel):
            unknown.extend(_unknown_config_fields(value, f"{prefix}{name}."))
        elif isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, BaseModel):
                    unknown.extend(_unknown_config_fields(item, f"{prefix}{name}.{key}."))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, BaseModel):
                    unknown.extend(_unknown_config_fields(item, f"{prefix}{name}[{index}]."))
    return unknown


def load_config(
    *,
    path: str | os.PathLike[str] | None = None,
    workspace: str | os.PathLike[str] | None = None,
) -> LoadedConfig:
    """Load and validate configuration, applying environment overrides."""
    warnings: list[str] = []

    env_workspace = os.environ.get(f"{ENV_PREFIX}WORKSPACE") or None
    base_workspace = str(workspace or env_workspace or DEFAULT_WORKSPACE)
    base = Workspace(base_workspace)

    explicit = Path(str(path)).expanduser() if path else None
    env_config = os.environ.get(f"{ENV_PREFIX}CONFIG") or None
    config_path = explicit or (Path(env_config).expanduser() if env_config else None)
    config_path = config_path or base.config_path

    if config_path.exists() and config_path.is_file():
        raw = _read_json(config_path)
        try:
            cfg = Config.model_validate(raw)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first.get("loc", ())) or "<root>"
            raise ConfigError(
                f"Invalid config at {where}: {first.get('msg')}",
                hint=f"Fix {config_path} or run `print3d init --force`.",
                details={"path": str(config_path), "errors": exc.errors()[:5]},
            ) from exc
        exists = True
    else:
        cfg = Config.model_validate(default_config_dict(base_workspace))
        exists = False
        warnings.append(
            f"No config at {config_path}; using defaults (run `print3d init` to write one)."
        )

    unknown_fields = _unknown_config_fields(cfg)
    if unknown_fields:
        warnings.append(
            "Unknown config key(s) not recognized by typed settings (values are retained): "
            + ", ".join(sorted(unknown_fields))
            + "; check spelling or extension-specific fields."
        )

    # Environment overrides (flags are applied by the CLI on top).
    if env_workspace:
        cfg.workspace = env_workspace
    host = os.environ.get(f"{ENV_PREFIX}HOST")
    if host:
        cfg.server.host = host
    cfg.server.port = _env_int(f"{ENV_PREFIX}PORT", cfg.server.port)

    return LoadedConfig(cfg, path=config_path, exists=exists, warnings=warnings)


def write_config(loaded: LoadedConfig, *, force: bool = False) -> Path:
    """Write the current config back to disk (used by ``print3d init``)."""
    target = loaded.path or Path(loaded.config.workspace).expanduser() / "config.json"
    if target.exists() and not force:
        raise ConfigError(
            f"Config already exists: {target}",
            hint="Pass --force to overwrite (a .bak copy is kept).",
        )
    payload = loaded.config.model_dump(mode="json")
    _write_config_payload(target, payload)
    return target


def _write_config_payload(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        backup = target.with_suffix(".json.bak")
        backup.write_text(target.read_text(encoding="utf-8-sig"), encoding="utf-8")
    atomic_write_text(target, json.dumps(payload, indent=2, ensure_ascii=False) + "\n", mode=0o644)


def _config_target(loaded: LoadedConfig) -> Path:
    workspace = loaded.config.workspace or str(DEFAULT_WORKSPACE)
    return loaded.path or Path(workspace).expanduser() / "config.json"


def _fresh_payload(target: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    """Read the current on-disk payload; fall back to the caller's snapshot."""
    if not target.is_file():
        return dict(fallback)
    try:
        return _read_json(target)
    except ConfigError:
        return dict(fallback)


def save_printer(
    loaded: LoadedConfig,
    printer: PrinterSettings | None = None,
    *,
    patch: dict[str, Any] | None = None,
) -> Path:
    """Upsert one printer into ``config.json`` and refresh ``loaded``.

    Pass ``printer`` for a full replacement, or ``patch`` to merge only the
    provided fields into the printer that is on disk *inside the lock*. Merging
    from a caller snapshot silently reverted concurrent edits.
    """

    if (printer is None) == (patch is None):
        raise ValueError("pass exactly one of printer or patch")
    target = _config_target(loaded)
    fallback = loaded.config.model_dump(mode="json")
    with exclusive(target):
        data = _fresh_payload(target, fallback)
        printers = data.get("printers", [])
        if printer is not None:
            entry = printer.model_dump(mode="json", exclude_none=True)
        else:
            assert patch is not None
            printer_id = str(patch.get("id") or "").strip()
            if not printer_id:
                raise ConfigError("A printer patch needs an id")
            fresh = next((p for p in printers if p.get("id") == printer_id), {})
            merged = dict(fresh)
            for key, value in patch.items():
                if value is None or value == "":
                    continue
                merged[key] = value
            merged.setdefault("id", printer_id)
            merged.setdefault("adapter", "moonraker")
            try:
                entry = PrinterSettings.model_validate(merged).model_dump(
                    mode="json", exclude_none=True
                )
            except ValidationError as exc:
                first = exc.errors()[0]
                raise ConfigError(
                    f"Invalid printer {printer_id!r}: {first.get('msg')}",
                    hint="Check the adapter fields (base_url, serial, http, slots).",
                    details={"printer_id": printer_id, "errors": exc.errors()[:3]},
                ) from exc
        printers = [p for p in printers if p.get("id") != entry["id"]]
        printers.append(entry)
        data["printers"] = printers
        config = Config.model_validate(data)
        _write_config_payload(target, data)
    loaded.config = config
    loaded.path = target
    loaded.exists = True
    return target


def remove_printer(loaded: LoadedConfig, printer_id: str) -> Path:
    """Remove one printer from ``config.json``; unknown ids are an error."""
    target = _config_target(loaded)
    fallback = loaded.config.model_dump(mode="json")
    with exclusive(target):
        data = _fresh_payload(target, fallback)
        printers = data.get("printers", [])
        kept = [p for p in printers if p.get("id") != printer_id]
        if len(kept) == len(printers):
            raise ConfigError(
                f"Unknown printer: {printer_id}",
                hint=(
                    "Configured printers: "
                    f"{', '.join(p.get('id', '?') for p in printers) or '(none)'}"
                ),
            )
        data["printers"] = kept
        config = Config.model_validate(data)
        _write_config_payload(target, data)
    loaded.config = config
    loaded.path = target
    loaded.exists = True
    return target


def _provider_env_names(provider_id: str) -> list[str]:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", provider_id).upper()
    return [f"{ENV_PREFIX}{slug}_API_KEY", f"{slug}_API_KEY"]


PRINTER_SECRET_ROLES = ("api_key", "access_code", "password")


def _printer_env_name(printer_id: str, role: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", printer_id).upper()
    return f"{ENV_PREFIX}PRINTER_{slug}_{role.upper()}"


class Secrets:
    """API keys from ``secrets.json`` (never logged, never echoed).

    Provider keys live under ``providers.<id>``.  Printer credentials use
    their own namespace, ``printers.<id>.<role>`` (``api_key``, ``access_code``
    or ``password``), or ``PRINT3D_PRINTER_<ID>_<ROLE>`` in the environment;
    see :meth:`printer_secret`.
    """

    def __init__(
        self,
        data: dict[str, Any] | None = None,
        *,
        path: Path | None = None,
        warnings: list[str] | None = None,
    ) -> None:
        self._data = data or {}
        self.path = path
        self.warnings = list(warnings or [])

    @classmethod
    def load(cls, path: Path) -> Secrets:
        warnings: list[str] = []
        if not path.exists():
            return cls({}, path=path, warnings=warnings)
        if os.name == "posix":
            # Unix mode bits are the cheap check here.
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o077:
                warnings.append(
                    f"secrets.json is accessible by other users (mode {mode:o}); chmod 600."
                )
        else:
            # Windows has no mode bits (every file reports 0o666), so ask the
            # DACL instead.  It inherits from wherever the workspace lives: a
            # folder under the profile is owner-only, a data drive usually lets
            # every local user read.
            wide = wide_readers(path)
            if wide:
                warnings.append(
                    "secrets.json is readable by "
                    + ", ".join(wide)
                    + '; restrict it with: icacls "<path>" /inheritance:r '
                    '/grant:r "%USERNAME%:(F)"'
                )
        data = _read_json(path)
        if not isinstance(data, dict):
            raise ConfigError(
                f"{path} must contain a JSON object",
                hint='Expected {"providers": {"hunyuan": "..."}}.',
            )
        return cls(data, path=path, warnings=warnings)

    def raw_provider_key(self, provider_id: str) -> str | None:
        providers = self._data.get("providers")
        if isinstance(providers, dict):
            value = providers.get(provider_id)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def section(self, name: str) -> dict[str, Any]:
        """Return one top-level secrets section as a dict (empty when absent)."""
        value = self._data.get(name)
        return value if isinstance(value, dict) else {}

    def provider_field(self, provider_id: str, field_name: str) -> str | None:
        """Read one named field from ``providers.<id>`` (e.g. a SecretId)."""
        providers = self._data.get("providers")
        if not isinstance(providers, dict):
            return None
        value = providers.get(provider_id)
        if not isinstance(value, dict):
            return None
        field_value = value.get(field_name)
        return field_value.strip() if isinstance(field_value, str) and field_value.strip() else None

    def provider_key(self, provider_id: str, *, api_key_env: str | None = None) -> str | None:
        """Resolve a key from env first, then secrets.json."""
        names = [api_key_env] if api_key_env else []
        names.extend(_provider_env_names(provider_id))
        for name in names:
            if not name:
                continue
            value = os.environ.get(name)
            if value and value.strip():
                return value.strip()
        return self.raw_provider_key(provider_id)

    def has_key(self, provider_id: str, *, api_key_env: str | None = None) -> bool:
        return self.provider_key(provider_id, api_key_env=api_key_env) is not None

    def key_source(self, provider_id: str, *, api_key_env: str | None = None) -> str | None:
        names = [api_key_env] if api_key_env else []
        names.extend(_provider_env_names(provider_id))
        for name in names:
            if name and os.environ.get(name):
                return "env"
        return "secrets" if self.raw_provider_key(provider_id) else None

    def _printer_secret_source(self, printer_id: str, role: str) -> tuple[str | None, str | None]:
        """Look up one printer credential in the printer-only namespace.

        Only two places are consulted: ``PRINT3D_PRINTER_<SLUG>_<ROLE>`` in the
        environment and ``secrets.json``'s ``printers.<id>.<role>`` object.
        There is deliberately no fallback to ``providers`` or to a generic
        ``<NAME>_API_KEY`` variable: those belong to cloud providers and must
        never become reachable from a printer URL.
        """
        if role not in PRINTER_SECRET_ROLES:
            raise ValueError(f"unknown printer secret role: {role!r}")
        name = _printer_env_name(printer_id, role)
        value = os.environ.get(name)
        if value and value.strip():
            return "env", value.strip()
        printers = self._data.get("printers")
        if isinstance(printers, dict):
            entry = printers.get(printer_id)
            if isinstance(entry, dict):
                value = entry.get(role)
                if isinstance(value, str) and value.strip():
                    return "secrets", value.strip()
        return None, None

    def printer_secret(self, printer_id: str, role: str) -> str | None:
        """Return one printer credential, or ``None`` (see ``_printer_secret_source``)."""
        return self._printer_secret_source(printer_id, role)[1]

    def printer_secret_source(self, printer_id: str, role: str) -> str | None:
        """Return ``"env"``, ``"secrets"`` or ``None`` for one printer credential."""
        return self._printer_secret_source(printer_id, role)[0]

    def printer_has_any_secret(self, printer_id: str) -> bool:
        """Whether any printer credential is stored for *printer_id*."""
        return any(
            self._printer_secret_source(printer_id, role)[0] for role in PRINTER_SECRET_ROLES
        )

    def set_printer_secret(self, printer_id: str, role: str, value: str) -> None:
        """Store — or, with an empty *value*, remove — one printer credential.

        This is the local-operator write path (the dashboard).  It merges into
        the file *on disk* under the same lock config saves use, so concurrent
        edits of other printers or providers survive.  A credential that
        currently resolves from the environment is managed there and is never
        silently shadowed by a secrets.json entry.
        """
        if role not in PRINTER_SECRET_ROLES:
            raise ValueError(f"unknown printer secret role: {role!r}")
        if self._printer_secret_source(printer_id, role)[0] == "env":
            raise ConfigError(
                f"Printer {printer_id} credential {role!r} comes from the environment",
                hint=(
                    f"Change or unset {_printer_env_name(printer_id, role)} in the environment; "
                    "a secrets.json entry would be shadowed by it."
                ),
            )
        target = self.path
        if target is None:
            raise ConfigError(
                "These secrets have no file path to write to",
                hint="Load secrets from a workspace path (Secrets.load) before writing.",
            )
        cleaned = str(value or "").strip()
        with exclusive(target):
            data = _read_json(target) if target.exists() else {}
            if not isinstance(data, dict):
                raise ConfigError(
                    f"{target} must contain a JSON object",
                    hint='Expected {"printers": {"<id>": {"<role>": "..."}}}.',
                )
            printers = data.get("printers")
            printers = dict(printers) if isinstance(printers, dict) else {}
            entry = printers.get(printer_id)
            entry = dict(entry) if isinstance(entry, dict) else {}
            if cleaned:
                entry[role] = cleaned
            else:
                entry.pop(role, None)
            if entry:
                printers[printer_id] = entry
            else:
                printers.pop(printer_id, None)
            data["printers"] = printers
            atomic_write_text(
                target, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode=0o600
            )
        self._data = data

    def clear_printer_secrets(self, printer_id: str) -> None:
        """Remove ``printers.<id>`` from the secrets file, ignoring env shadowing."""
        target = self.path
        if target is None or not target.is_file():
            return
        with exclusive(target):
            data = _read_json(target)
            if not isinstance(data, dict):
                raise ConfigError(
                    f"{target} must contain a JSON object",
                    hint='Expected {"printers": {"<id>": {"<role>": "..."}}}.',
                )
            printers = data.get("printers")
            if not isinstance(printers, dict) or printer_id not in printers:
                self._data = data
                return
            remaining = dict(printers)
            remaining.pop(printer_id, None)
            data["printers"] = remaining
            atomic_write_text(
                target, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode=0o600
            )
        self._data = data


def redact(text: str, secrets: list[str | None]) -> str:
    """Mask every known secret inside ``text`` (for logs and errors)."""
    out = text
    for secret in secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, mask_secret(secret))
    return out


def mask_secret(secret: str) -> str:
    if len(secret) <= 8:
        return "***"
    return f"{secret[:2]}***{secret[-2:]}"


def load_all(
    *,
    path: str | os.PathLike[str] | None = None,
    workspace: str | os.PathLike[str] | None = None,
) -> tuple[LoadedConfig, Secrets]:
    loaded = load_config(path=path, workspace=workspace)
    ws = Workspace(loaded.config.workspace)
    secrets = Secrets.load(ws.secrets_path)
    loaded.warnings.extend(secrets.warnings)
    return loaded, secrets


__all__ = [
    "Config",
    "ImageProviderSettings",
    "LoadedConfig",
    "PRINTER_SECRET_ROLES",
    "Secrets",
    "default_config_dict",
    "load_all",
    "load_config",
    "mask_secret",
    "redact",
    "write_config",
]
