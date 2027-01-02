"""Concept-image generation and storage.

The ``text -> image -> model`` path starts with a concept image produced by any
OpenAI-compatible ``POST /images/generations`` endpoint.  Generated images live
in the workspace as *references*::

    references/<reference_id>/image.png
    references/<reference_id>/meta.json

A reference is never a model: it is visual context that ``model_write`` copies
next to the script, and that ``model_preview`` can return beside the render so
the client model can compare intent with the real geometry.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import time
import warnings
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image

from .cloud import _REDIRECT_CODES, MAX_REDIRECTS, _checked_url
from .errors import AdapterUnavailable, InvalidArgument, NotFound
from .workspace import Workspace, atomic_write_bytes, atomic_write_text

_LOG = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
REFERENCE_ID_RE = "r_[A-Za-z0-9_]{6,64}"

MIME_SUFFIX = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}
SUFFIX_MIME = {suffix: mime for mime, suffix in MIME_SUFFIX.items()}


def sniff_image_file(path: str | Path) -> str | None:
    """Image MIME type from the first bytes only; ``None`` for non-images."""

    try:
        with open(path, "rb") as handle:
            return sniff_image_mime(handle.read(32))
    except OSError:
        return None


def sniff_image_mime(data: bytes) -> str | None:
    """Return the image MIME type from magic bytes, or ``None``."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image_file(
    path: str | Path,
    *,
    hint: str,
    label: str = "image",
) -> Path:
    """Validate one local image before any decoder allocates its pixels.

    The order matters: existence, byte size, magic bytes, and only then the
    image header for dimensions.  ``Image.open`` reads metadata without
    ``load()``, so a small file that declares a huge bitmap is rejected before
    Pillow decodes it.
    """

    image_path = Path(path)
    if not image_path.is_file():
        raise NotFound(f"Image not found: {image_path}", hint=hint)
    if image_path.suffix.lower() not in IMAGE_SUFFIXES:
        raise InvalidArgument(
            f"{label} must be a PNG, JPEG or WebP image",
            hint=hint,
            details={"path": str(image_path)},
        )
    size = image_path.stat().st_size
    if size > MAX_IMAGE_BYTES:
        raise InvalidArgument(
            f"{label} is too large ({size} bytes, limit {MAX_IMAGE_BYTES})",
            hint="Resize or compress the image first.",
            details={"path": str(image_path), "bytes": size},
        )
    if sniff_image_file(image_path) is None:
        raise InvalidArgument(
            f"{label} is not a valid image file",
            hint=hint,
            details={"path": str(image_path)},
        )
    try:
        with warnings.catch_warnings():
            # The byte and pixel limits below are stricter than Pillow's warning
            # threshold; suppressing the warning keeps the error deterministic.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(image_path) as image:
                width, height = image.size
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidArgument(
            f"{label} is not a decodable image: {image_path.name}",
            hint="Convert the file to a real PNG, JPEG or WebP image first.",
            details={"path": str(image_path)},
        ) from exc
    pixels = width * height
    if pixels > MAX_IMAGE_PIXELS:
        raise InvalidArgument(
            f"{label} is too large ({width}x{height} = {pixels} pixels, limit {MAX_IMAGE_PIXELS})",
            hint="Resize the image first; the pixel limit protects memory.",
            details={"path": str(image_path), "width": width, "height": height},
        )
    return image_path


def validate_workspace_image(
    workspace: Workspace,
    raw: str,
    *,
    hint: str,
    label: str = "image",
) -> Path:
    """Resolve a workspace-relative image, then apply the shared limits."""

    return validate_image_file(workspace.safe_path(raw, must_exist=True), hint=hint, label=label)


def validate_external_image(raw: str, *, hint: str, label: str = "image") -> Path:
    """Validate an explicit filesystem image without changing absolute-path semantics."""

    return validate_image_file(Path(raw).expanduser().resolve(), hint=hint, label=label)


@dataclass(slots=True)
class GeneratedImage:
    """One image returned by a provider."""

    data: bytes
    provider: str
    model: str
    size: str
    prompt: str
    elapsed_s: float = 0.0
    revised_prompt: str | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def mime(self) -> str:
        return sniff_image_mime(self.data) or "image/png"


class ImageGenerator:
    """Minimal client for OpenAI-compatible image generation endpoints."""

    adapter = "openai"

    def __init__(
        self,
        api_key: str | None,
        *,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-image-1",
        size: str = "1024x1024",
        timeout_s: float = 120.0,
        provider_id: str = "openai",
        transport: httpx.BaseTransport | None = None,
        allow_private: bool = False,
    ) -> None:
        if not api_key:
            raise AdapterUnavailable(
                "No API key for the image provider",
                hint=(
                    "Set OPENAI_API_KEY (or the variable named by images.<id>.api_key_env), "
                    "or add the key to secrets.json under providers."
                ),
            )
        self.api_key = api_key
        self.base_url = base_url.rstrip("/") or "https://api.openai.com/v1"
        self.model = model
        self.size = size
        self.timeout_s = timeout_s
        self.provider_id = provider_id
        self.transport = transport
        self.allow_private = allow_private

    # -- HTTP ------------------------------------------------------------
    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(self.timeout_s, connect=min(15.0, self.timeout_s)),
            transport=self.transport,
            # Redirects are followed by hand so every hop is re-validated.
            follow_redirects=False,
        )

    def generate(self, prompt: str, *, size: str | None = None) -> GeneratedImage:
        if not isinstance(prompt, str) or not prompt.strip():
            raise InvalidArgument(
                "prompt must not be empty",
                hint="Describe the product, its style and the material in a sentence or two.",
            )
        wanted_size = (size or self.size or "").strip() or "1024x1024"
        payload = {
            "model": self.model,
            "prompt": prompt.strip(),
            "size": wanted_size,
            "n": 1,
            "response_format": "b64_json",
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        started = time.monotonic()
        with self._client() as client:
            try:
                response = client.post(
                    f"{self.base_url}/images/generations",
                    json=payload,
                    headers=headers,
                )
            except httpx.TimeoutException:
                raise AdapterUnavailable(
                    f"Image generation timed out after {self.timeout_s:g}s",
                    hint="Retry, or raise images.<id>.timeout_s in config.json.",
                ) from None
            except httpx.HTTPError as exc:
                raise AdapterUnavailable(
                    "Could not reach the image provider",
                    details={"error": str(exc)},
                ) from None

            data = self._decode(response)
            items = data.get("data")
            if not isinstance(items, list) or not items:
                raise AdapterUnavailable(
                    "The image provider returned no images",
                    details={"response": response.text[:600]},
                )
            item = items[0] if isinstance(items[0], dict) else {}
            raw = self._fetch_bytes(client, item)

        if not raw:
            raise AdapterUnavailable("The image provider returned an empty image")
        if len(raw) > MAX_IMAGE_BYTES:
            raise AdapterUnavailable(
                f"The generated image is too large ({len(raw)} bytes)",
                hint="Ask for a smaller size, e.g. size='1024x1024'.",
            )
        if sniff_image_mime(raw) is None:
            raise AdapterUnavailable(
                "The image provider returned data that is not PNG/JPEG/WebP",
            )
        return GeneratedImage(
            data=raw,
            provider=self.provider_id,
            model=str(data.get("model") or self.model),
            size=wanted_size,
            prompt=prompt.strip(),
            elapsed_s=round(time.monotonic() - started, 2),
            revised_prompt=item.get("revised_prompt"),
        )

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        if response.status_code in (401, 403):
            raise AdapterUnavailable(
                "The image provider rejected the API key",
                hint="Check images.<id>.api_key_env and the key value; nothing was stored.",
                details={"status": response.status_code},
            )
        if response.status_code == 429:
            raise AdapterUnavailable(
                "The image provider rate limit was reached",
                hint="Wait a moment and retry.",
                details={"status": 429},
            )
        if response.status_code >= 400:
            raise AdapterUnavailable(
                f"Image generation failed (HTTP {response.status_code})",
                details={"status": response.status_code, "body": response.text[:600]},
            )
        try:
            data = response.json()
        except ValueError:
            raise AdapterUnavailable(
                "The image provider returned non-JSON output",
                details={"body": response.text[:600]},
            ) from None
        if not isinstance(data, dict):
            raise AdapterUnavailable(
                "The image provider returned an unexpected payload",
                details={"body": response.text[:600]},
            )
        return data

    def _fetch_bytes(self, client: httpx.Client, item: dict[str, Any]) -> bytes:
        encoded = item.get("b64_json")
        if isinstance(encoded, str) and encoded.strip():
            try:
                return base64.b64decode(encoded, validate=False)
            except (ValueError, TypeError):
                raise AdapterUnavailable(
                    "The image provider returned invalid base64 data"
                ) from None
        url = item.get("url")
        if isinstance(url, str) and url.strip():
            url = url.strip()
            parsed = urlparse(url)
            if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
                raise AdapterUnavailable(
                    "The image provider returned a non-HTTP image URL",
                    details={"scheme": parsed.scheme},
                )
            return self._fetch_url(client, url)
        raise AdapterUnavailable(
            "The image provider returned neither b64_json nor url",
            details={"keys": sorted(item)},
        )

    def _fetch_url(self, client: httpx.Client, url: str) -> bytes:
        """Download one provider-returned image URL with SSRF and size guards.

        Same rules as :func:`print3d.cloud.download_model`: only http(s), never
        a private, loopback or metadata address (as written and after DNS),
        redirects followed by hand and re-validated on every hop, and the body
        is read in chunks against :data:`MAX_IMAGE_BYTES`.
        """

        current = self._checked_image_url(url)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                # Never forward the provider key to a third-party CDN.
                with client.stream("GET", current) as download:
                    if download.status_code in _REDIRECT_CODES:
                        location = download.headers.get("location", "")
                        if not location:
                            raise AdapterUnavailable(
                                "The image provider redirect did not include a Location header"
                            )
                        current = self._checked_image_url(urljoin(str(download.url), location))
                        continue
                    if download.status_code >= 400:
                        raise AdapterUnavailable(
                            f"Could not download the generated image (HTTP {download.status_code})"
                        )
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in download.iter_bytes():
                        total += len(chunk)
                        if total > MAX_IMAGE_BYTES:
                            raise AdapterUnavailable(
                                f"The generated image is larger than {MAX_IMAGE_BYTES} bytes"
                            )
                        chunks.append(chunk)
                    return b"".join(chunks)
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(
                "Could not download the generated image",
                details={"error": str(exc)},
            ) from None
        raise AdapterUnavailable("The image URL redirected too many times")

    def _checked_image_url(self, url: str) -> str:
        try:
            return _checked_url(
                url,
                allow_private=self.allow_private,
                subject="image URL",
                hint=(
                    "Use a public image URL, have the provider return b64_json, or "
                    "set images.<id>.allow_private=true for a local provider."
                ),
            )
        except InvalidArgument as exc:
            raise AdapterUnavailable(exc.message, hint=exc.hint, details=exc.details) from None


def generator_from_config(
    settings: dict[str, Any],
    *,
    api_key: str | None,
    provider_id: str = "openai",
    transport: httpx.BaseTransport | None = None,
) -> ImageGenerator:
    """Registry factory: build an :class:`ImageGenerator` from config."""

    return ImageGenerator(
        api_key,
        base_url=str(settings.get("base_url") or "https://api.openai.com/v1"),
        model=str(settings.get("model") or "gpt-image-1"),
        size=str(settings.get("size") or "1024x1024"),
        timeout_s=float(settings.get("timeout_s") or 120.0),
        provider_id=provider_id,
        transport=transport,
        allow_private=bool(settings.get("allow_private")),
    )


def new_reference_id(now: datetime | None = None) -> str:
    moment = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"r_{moment}_{secrets.token_hex(3)}"


def validate_reference_id(reference_id: str) -> str:
    if not isinstance(reference_id, str) or not re.match(f"^{REFERENCE_ID_RE}$", reference_id):
        raise InvalidArgument(
            f"Invalid reference id: {reference_id!r}",
            hint="Reference ids look like r_20260101T000000Z_ab12cd.",
        )
    return reference_id


class ReferenceStore:
    """Versioned concept images inside the workspace."""

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def directory(self, reference_id: str) -> Path:
        return self.workspace.references_dir / validate_reference_id(reference_id)

    def create(
        self,
        image: GeneratedImage,
        *,
        prompt: str,
        provider: str,
        model: str,
    ) -> dict[str, Any]:
        reference_id = new_reference_id()
        directory = self.directory(reference_id)
        directory.mkdir(parents=True, exist_ok=False)
        suffix = MIME_SUFFIX.get(image.mime, ".png")
        file_name = f"image{suffix}"
        atomic_write_bytes(directory / file_name, image.data, mode=0o644)
        meta = {
            "reference_id": reference_id,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "prompt": prompt,
            "provider": provider,
            "model": model,
            "size": image.size,
            "file": file_name,
            "bytes": len(image.data),
            "sha256": image.sha256,
            "elapsed_s": image.elapsed_s,
            "revised_prompt": image.revised_prompt,
        }
        atomic_write_text(
            directory / "meta.json",
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
            mode=0o644,
        )
        self._sync_catalog(meta)
        return meta

    def _sync_catalog(self, meta: dict[str, Any]) -> None:
        """Best-effort index sync; a failed sync still leaves the files and a rebuild recovers it."""
        try:
            from .catalog import Catalog

            with Catalog(self.workspace) as catalog:
                catalog.upsert_reference(meta)
        except Exception:
            _LOG.exception("catalog sync failed for reference %s", meta.get("reference_id"))

    def load(self, reference_id: str) -> dict[str, Any]:
        path = self.directory(reference_id) / "meta.json"
        if not path.is_file():
            raise NotFound(
                f"Unknown reference image: {reference_id}",
                hint="Call image(action='generate') first, or pass a path under references/.",
            )
        return json.loads(path.read_text(encoding="utf-8"))

    def image_path(self, reference_id: str) -> Path:
        meta = self.load(reference_id)
        path = self.directory(reference_id) / str(meta.get("file") or "image.png")
        if not path.is_file():
            raise NotFound(
                f"Reference {reference_id} has no image file",
                hint="Regenerate it with image(action='generate').",
            )
        return path


__all__ = [
    "GeneratedImage",
    "ImageGenerator",
    "MAX_IMAGE_BYTES",
    "MIME_SUFFIX",
    "ReferenceStore",
    "SUFFIX_MIME",
    "generator_from_config",
    "new_reference_id",
    "sniff_image_file",
    "sniff_image_mime",
    "validate_reference_id",
]
