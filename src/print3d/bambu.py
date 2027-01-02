"""Bambu Lab LAN adapter: MQTT reports/commands + implicit FTPS upload.

Bambu printers in LAN mode expose two services:

* MQTT over TLS on port 8883 (user ``bblp``, password = LAN access code);
  commands are JSON on ``device/<serial>/request`` and reports arrive on
  ``device/<serial>/report``.
* An implicit-TLS FTP server on port 990 used to upload print projects
  (``.3mf`` archives whose ``Metadata/plate_1.gcode`` is the sliced plate).

This module is deliberately self-contained and does not import any vendor
code.  It implements only the small, documented-by-community subset Print3D
needs: read state, upload a 3MF, start a project, stop a print.

The protocol is reverse engineered from community clients and verified with
unit tests only; a real Bambu printer was not available while writing it.
"""

from __future__ import annotations

import base64
import contextlib
import ftplib
import hashlib
import io
import json
import math
import random
import re
import socket
import ssl
import string
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _xml_escape_text

from .errors import AdapterUnavailable, InvalidArgument
from .printer_state import PrinterState

#: Upload chunk for the printer's implicit-FTPS data connection.
_STOR_CHUNK = 256 * 1024
#: How long to wait for the data connection to confirm its shutdown.
_DATA_CLOSE_TIMEOUT_S = 2.0
BAMBU_MQTT_PORT = 8883
BAMBU_FTP_PORT = 990
BAMBU_MQTT_USER = "bblp"
DEFAULT_TIMEOUT_S = 30.0


def _tls_context(*, tls_ca_file: str | None = None, tls_insecure: bool = False) -> ssl.SSLContext:
    """Build the TLS context for one Bambu LAN connection.

    Verification and hostname checking stay on by default.  Operators can trust
    a self-signed printer certificate with ``tls_ca_file``, or opt out entirely
    with ``tls_insecure`` for a trusted LAN.  Neither setting is accepted from
    the printer tool; they exist only in operator-edited config.json.
    """
    try:
        context = ssl.create_default_context(cafile=tls_ca_file or None)
    except (OSError, ssl.SSLError) as exc:
        raise InvalidArgument(
            f"Cannot load printer TLS CA file: {tls_ca_file}",
            hint="Set printers[].tls_ca_file to a readable PEM file, or leave it empty.",
        ) from exc
    if tls_insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


#: ``gcode_state`` values reported by the printer.
_STATE_MAP = {
    "IDLE": "idle",
    "RUNNING": "printing",
    "PAUSE": "paused",
    "PAUSED": "paused",
    "FINISH": "complete",
    "FINISHED": "complete",
    "FAILED": "error",
    "PREPARE": "preparing",
    "SLICING": "preparing",
    "UNKNOWN": "unknown",
}

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
  <Default Extension="gcode" ContentType="text/x.gcode"/>
  <Default Extension="json" ContentType="application/json"/>
  <Default Extension="config" ContentType="text/xml"/>
  <Default Extension="png" ContentType="image/png"/>
</Types>
"""

#: Package relationships mirroring what Bambu Studio writes: the 3D model plus
#: the plate thumbnail / cover thumbnails Connect's import page dereferences.
_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
  <Relationship Target="/Metadata/plate_1.png" Id="rel-2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>
  <Relationship Target="/Metadata/plate_1.png" Id="rel-4" Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-middle"/>
  <Relationship Target="/Metadata/plate_1_small.png" Id="rel-5" Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-small"/>
</Relationships>
"""

_MODEL = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices/>
        <triangles/>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1"/>
  </build>
</model>
"""

#: Placeholder plate thumbnail.  Bambu Connect's import parser reads
#: ``thumbnail_file`` out of model_settings.config and dereferences it without a
#: null guard, so the handoff 3MF must ship a real PNG there.  Print3D has no
#: renderer in the send path, so a tiny neutral image is embedded instead.
_THUMBNAIL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAIAAABt+uBvAAAChUlEQVR42u3dy42DMBAG4ORXCqEG+q+BGjimjD0gsbskGGPPe+xLpBw/"
    "8fLMb83z/X4/xjpfGATl9dp+1nVdlmVw7Gue52mafq+gZVnmeR4uu85+ubz2fzejjS3zOtxM/55B0zSt65pc53CJHB/SmY0+db6/xXIafdU5fc1nMzrTKX0H5TEq6Fx8KGYwKutcf0nHNrrUqdpqRDWq0andi8UzqtS5sVmNZFSvc283H8Pols7tcod3o7s6LfUgv0YNOo0FM49GbTrtFUVfRs06XSVXL0Y9Or01aftGnToERXvLRv06NF0Nm0YkOmRtH2tGVDqUfTE7RoQ6xI1DC0a0OvSdVV0jch2W1rOWEYcOV29e3ohJhzG8IGnEp8Ob7pAxYtVhj79wG3HrSOSD+IwEdIQCVBxGMjpyCTNaIzEd0QgelZGkjnRGsd9IWEchxNljJK+jk3JtM1LRUYsB3zXS0tHMSdcbKeooB8lrjHR19JP2ZSN1HRNHEc6MLOhYOavxaWREx9Bhlr9GdnQef48i2DEydRxiHIfyA7TdWdZ6kDDYCzVlBJu9UDtGMNspNmIEy51iC0Yw3kdXN4L9PrquEVykDBSN4CVloGUERxkMFSP4ymDIG8FdQkXYCB4TKpJGcJrfETOC3/yOjBFcp5sEjOA63SRgBNc6AkbwrsNthAA6rEaIocNnhDA6TEaIpMNhhGA65EaIp0NrhJA6hEaIqkNlhMA6JEaIrdNvhPA6nUbIoNNjhCQ6zUbIo9NmhFQ6DUbIpnPXCAl1bhkhp069EdLqVBohs06NEZLrXBph6JSNMHTKRhg6ZaPXYdrGmM9yGDzy3IYfjdE1Z6NrnmM61DgO1bV+AHzQLUCtPqisAAAAAElFTkSuQmCC"
)

_NOZZLE_DIAMETER_RE = re.compile(r"^;\s*extruder_nozzle_diameter\s*=\s*([0-9.]+)", re.MULTILINE)
_FILAMENT_COLOUR_RE = re.compile(r"^;\s*filament_colour\s*=\s*(#\w+)", re.MULTILINE)
_FILAMENT_TYPE_RE = re.compile(r"^;\s*filament_type\s*=\s*(.+?)\s*$", re.MULTILINE)
_VOLUME_TYPE_RE = re.compile(r"^;\s*extruder_nozzle_volume_type\s*=\s*(.+?)\s*$", re.MULTILINE)
_FILAMENT_LENGTH_RE = re.compile(r"^;\s*total filament length \[mm\]\s*:\s*([0-9.]+)", re.MULTILINE)
_MODEL_TIME_RE = re.compile(
    r"^;\s*model printing time:\s*(?:(\d+)h\s*)?(?:(\d+)m\s*)?(?:(\d+)s)?", re.MULTILINE
)
_TOTAL_LAYERS_RE = re.compile(r"^;\s*total layer number:\s*(\d+)", re.MULTILINE)
#: Bambu Connect maps these strings to its volume-type enum (0 = standard flow).
_VOLUME_TYPE_CODES = {"Standard": "0", "High Flow": "1", "TPU High Flow": "2"}


def _gcode_slice_meta(gcode: bytes) -> dict[str, Any]:
    """Parse nozzle/filament metadata out of a Bambu Studio G-code header.

    Only feeds the handoff 3MF's config files; every field falls back to a safe
    default, so a header-less G-code still yields a parseable package.
    """
    text = gcode[:200_000].decode("utf-8", errors="ignore")

    def _search(pattern: re.Pattern[str], default: str) -> str:
        match = pattern.search(text)
        return match.group(1).strip() if match else default

    try:
        length_mm = float(_search(_FILAMENT_LENGTH_RE, "0"))
    except ValueError:
        length_mm = 0.0
    # Bambu Studio's CLI writes weight 0.00 and a mislabelled volume, so derive
    # grams from the (reliable) extruded length with PLA's density instead.
    used_g = round(length_mm * math.pi * 0.875**2 / 1000 * 1.24, 2)
    volume_type = _search(_VOLUME_TYPE_RE, "Standard")
    nozzle = _search(_NOZZLE_DIAMETER_RE, "0.4")
    try:
        if not math.isfinite(float(nozzle)) or float(nozzle) <= 0:
            nozzle = "0.4"
    except ValueError:
        nozzle = "0.4"
    prediction = 0
    if (time_match := _MODEL_TIME_RE.search(text)) is not None:
        hours, minutes, seconds = time_match.groups()
        prediction = int(hours or 0) * 3600 + int(minutes or 0) * 60 + int(seconds or 0)
    return {
        "nozzle_diameter": nozzle,
        "filament_colour": _search(_FILAMENT_COLOUR_RE, "#000000"),
        "filament_type": _search(_FILAMENT_TYPE_RE, "PLA"),
        "volume_type": volume_type,
        "volume_code": _VOLUME_TYPE_CODES.get(volume_type, "0"),
        "used_m": f"{length_mm / 1000:.2f}",
        "used_g": f"{used_g:.2f}",
        "prediction": str(prediction),
        "total_layers": _search(_TOTAL_LAYERS_RE, "100"),
    }


_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_XML_ATTR_ENTITIES = {'"': "&quot;", "'": "&apos;"}


def _xml_escape(value: str) -> str:
    return _xml_escape_text(_XML_INVALID.sub("", str(value)), _XML_ATTR_ENTITIES)


def _slice_info_config(meta: dict[str, Any], name: str) -> str:
    """``Metadata/slice_info.config``: per-plate metadata + filament (XML).

    Mirrors the field set Bambu Studio writes into a sliced project 3MF.  Bambu
    Connect's renderer reads ``printer_model_id``/``weight``/``prediction`` off
    this plate, and ``nozzle_diameters`` is split on commas — a missing key
    white-screens the import page even when the config trio parses fine.
    """
    nozzle = f"{float(meta['nozzle_diameter']):.2f}"
    diameter = _xml_escape(meta["nozzle_diameter"])
    filament_type = _xml_escape(meta["filament_type"])
    colour = _xml_escape(meta["filament_colour"])
    volume_type = _xml_escape(meta["volume_type"])
    volume_code = _xml_escape(meta["volume_code"])
    used_m = _xml_escape(meta["used_m"])
    used_g = _xml_escape(meta["used_g"])
    prediction = _xml_escape(meta["prediction"])
    total_layers = _xml_escape(meta["total_layers"])
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<config>\n"
        "  <header>\n"
        '    <header_item key="X-BBL-Client-Type" value="slicer"/>\n'
        "  </header>\n"
        "  <plate>\n"
        '    <metadata key="index" value="1"/>\n'
        '    <metadata key="extruder_type" value="0"/>\n'
        f'    <metadata key="nozzle_volume_type" value="{volume_code}"/>\n'
        '    <metadata key="printer_model_id" value="N2S"/>\n'
        f'    <metadata key="nozzle_diameters" value="{diameter}"/>\n'
        '    <metadata key="timelapse_type" value="0"/>\n'
        f'    <metadata key="prediction" value="{prediction}"/>\n'
        f'    <metadata key="weight" value="{used_g}"/>\n'
        '    <metadata key="pause_count" value="0"/>\n'
        '    <metadata key="first_layer_time" value="0"/>\n'
        '    <metadata key="outside" value="false"/>\n'
        '    <metadata key="support_used" value="false"/>\n'
        '    <metadata key="label_object_enabled" value="true"/>\n'
        '    <metadata key="support_material_on_wipe_tower" value="false"/>\n'
        '    <metadata key="enable_filament_dynamic_map" value="false"/>\n'
        '    <metadata key="has_filament_switcher" value="false"/>\n'
        '    <metadata key="multi_nozzle_diameter_mode" value="0"/>\n'
        '    <metadata key="filament_maps" value="1"/>\n'
        '    <metadata key="limit_filament_maps" value="0"/>\n'
        f'    <object identify_id="1" name="{_xml_escape(name)}" skipped="false" />\n'
        f'    <filament id="1" tray_info_idx="GFA00"'
        f' type="{filament_type}" color="{colour}"'
        f' used_m="{used_m}" used_g="{used_g}"'
        f' group_id="0" nozzle_diameter="{nozzle}" volume_type="{volume_type}"'
        ' used_for_object="true" used_for_support="false" directly_used="true"'
        ' total_load_time="0.00" total_unload_time="0.00" />\n'
        f'    <nozzle id="0" extruder_id="1" nozzle_diameter="{diameter}"'
        f' volume_type="{volume_type}"/>\n'
        "    <layer_filament_lists>\n"
        f'      <layer_filament_list filament_list="0" layer_ranges="0 {total_layers}"/>\n'
        "    </layer_filament_lists>\n"
        "  </plate>\n"
        "</config>\n"
    )


#: ``Metadata/model_settings.config``: Connect reads ``gcode_file`` (matched
#: against the zip entry name), ``plater_id`` (its own spelling of plate id) and
#: ``thumbnail_file`` out of each ``<plate>``; the other keys mirror what Bambu
#: Studio writes so the page has a complete plate record.
def _model_settings_config(name: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<config>\n"
        "  <plate>\n"
        '    <metadata key="plater_id" value="1"/>\n'
        f'    <metadata key="plater_name" value="{_xml_escape(name)}"/>\n'
        '    <metadata key="locked" value="false"/>\n'
        '    <metadata key="filament_map_mode" value="Auto For Flush"/>\n'
        '    <metadata key="filament_maps" value="1"/>\n'
        '    <metadata key="filament_volume_maps" value="0"/>\n'
        '    <metadata key="gcode_file" value="Metadata/plate_1.gcode"/>\n'
        '    <metadata key="thumbnail_file" value="Metadata/plate_1.png"/>\n'
        '    <metadata key="thumbnail_no_light_file" value="Metadata/plate_no_light_1.png"/>\n'
        '    <metadata key="top_file" value="Metadata/top_1.png"/>\n'
        '    <metadata key="pick_file" value="Metadata/pick_1.png"/>\n'
        "  </plate>\n"
        "</config>\n"
    )


#: ``Metadata/_rels/model_settings.config.rels``: points at the gcode, like
#: Bambu Studio writes for the sliced plate.
_MODEL_SETTINGS_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/Metadata/plate_1.gcode" Id="rel-1" Type="http://schemas.bambulab.com/package/2021/gcode"/>
</Relationships>
"""

#: ``Metadata/filament_sequence.json``: single-filament plate -> empty sequences.
_FILAMENT_SEQUENCE = (
    '{"plate_1":{"nozzle_sequence":[],"optimal_assignment":[],"sequence":[]}}'
)


def _project_settings_config(meta: dict[str, Any]) -> str:
    """``Metadata/project_settings.config``: JSON project settings.

    Bambu Studio writes these values as arrays (``filament_ids: ["GFA00"]``) and
    Connect's renderer calls ``.map()``/``.join()`` on them without guards, so
    a bare string — or a missing key — white-screens the import page.  Values
    follow the A1 / 0.4 mm / single-filament profile Bambu Studio emits.
    """
    # shortcut: handoff metadata assumes A1 / 0.4 mm / Textured PEI; derive it
    # from the target/printer once other Bambu models are validated on hardware.
    nozzle = [meta["nozzle_diameter"]]
    return json.dumps(
        {
            "filament_ids": ["GFA00"],
            "nozzle_diameter": nozzle,
            "printer_variant": meta["nozzle_diameter"],
            "filament_type": [meta["filament_type"]],
            "filament_colour": [meta["filament_colour"]],
            "filament_colour_type": ["2"],
            "filament_diameter": ["1.75"],
            "filament_diameter_map": nozzle,
            "extruder_colour": [meta["filament_colour"]],
            "extruder_nozzle_diameter": nozzle,
            "curr_bed_type": "Textured PEI Plate",
            "print_compatible_printers": ["Bambu Lab A1 0.4 nozzle"],
            "single_extruder_multi_material": "1",
            "nozzle_temperature": ["220"],
            "nozzle_temperature_initial_layer": ["220"],
            "nozzle_temperature_range_high": ["240"],
            "nozzle_temperature_range_low": ["190"],
            "hot_plate_temp": ["65"],
            "hot_plate_temp_initial_layer": ["65"],
        }
    )


def build_3mf(gcode: bytes, *, name: str = "plate") -> bytes:
    """Wrap sliced G-code in the 3MF layout Bambu Connect's import-file accepts.

    Connect's import parser — and the page it renders afterwards — expects the
    full sliced-project layout Bambu Studio writes: the config trio, the plate
    thumbnails referenced from model_settings, a filament-sequence file and an
    md5 of the gcode.  A bare gcode package white-screens the import page: the
    renderer dereferences missing keys (e.g. ``print_compatible_printers.map``)
    with no guard.  Nozzle/filament values come from the G-code header.
    """
    if not gcode:
        raise InvalidArgument("Cannot build a 3MF from empty G-code")
    meta = _gcode_slice_meta(gcode)
    md5 = hashlib.md5(gcode).hexdigest()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _RELS)
        archive.writestr("3D/3dmodel.model", _MODEL)
        for png in (
            "plate_1.png",
            "plate_1_small.png",
            "plate_no_light_1.png",
            "top_1.png",
            "pick_1.png",
        ):
            archive.writestr(f"Metadata/{png}", _THUMBNAIL_PNG)
        archive.writestr("Metadata/plate_1.gcode.md5", md5)
        archive.writestr("Metadata/plate_1.gcode", gcode)
        archive.writestr("Metadata/_rels/model_settings.config.rels", _MODEL_SETTINGS_RELS)
        archive.writestr("Metadata/model_settings.config", _model_settings_config(name))
        archive.writestr("Metadata/slice_info.config", _slice_info_config(meta, name))
        archive.writestr("Metadata/filament_sequence.json", _FILAMENT_SEQUENCE)
        archive.writestr("Metadata/project_settings.config", _project_settings_config(meta))
    return buffer.getvalue()


def is_answer(reply: dict[str, Any]) -> bool:
    """Whether one report message actually answers a request.

    Bambu firmware pushes unrequested partial snapshots (``msg: 1``, often only
    ``wifi_signal``/``bed_temper``) right after a client subscribes, and keeps
    sending further deltas while printing.  They carry no ``gcode_state``, no
    ``command`` and no ``result``, so returning the first one as the reply makes
    a printer look like ``state="unknown"``.
    """

    if "info" in reply:
        return True
    payload = reply.get("print")
    if not isinstance(payload, dict):
        return False
    return any(payload.get(key) for key in ("gcode_state", "command", "result"))


class _BambuMqtt:
    """Thin paho-mqtt wrapper with one request -> reply round trip."""

    def __init__(
        self,
        host: str,
        serial: str,
        access_code: str,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        tls_ca_file: str | None = None,
        tls_insecure: bool = False,
    ) -> None:
        self.host = host
        self.serial = serial
        self.access_code = access_code
        self.timeout_s = timeout_s
        self.tls_ca_file = tls_ca_file
        self.tls_insecure = tls_insecure
        self._client: Any = None
        self._replies: list[dict[str, Any]] = []

    def _on_message(self, _client: Any, _userdata: Any, message: Any) -> None:
        try:
            payload = json.loads(message.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if isinstance(payload, dict):
            self._replies.append(payload)

    def connect(self) -> None:
        import paho.mqtt.client as mqtt

        client_id = "print3d-" + "".join(
            random.choices(string.ascii_lowercase + string.digits, k=8)
        )
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        client.username_pw_set(BAMBU_MQTT_USER, self.access_code)
        context = _tls_context(tls_ca_file=self.tls_ca_file, tls_insecure=self.tls_insecure)
        client.tls_set_context(context)
        client.on_message = self._on_message
        client.connect(self.host, BAMBU_MQTT_PORT, keepalive=30)
        client.subscribe(f"device/{self.serial}/report")
        client.loop_start()
        self._client = client

    def request(self, payload: dict[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]:
        if timeout_s is None or timeout_s <= 0:
            effective_timeout = self.timeout_s
        elif not math.isfinite(timeout_s):
            raise InvalidArgument("timeout_s must be a positive finite number")
        else:
            effective_timeout = timeout_s
        if self._client is None:
            self.connect()
        else:
            self._client.subscribe(f"device/{self.serial}/report")
        self._replies.clear()
        info = self._client.publish(
            f"device/{self.serial}/request",
            json.dumps(payload),
            qos=1,
        )
        rc = getattr(info, "rc", 0)
        if rc:
            raise AdapterUnavailable(
                f"Bambu printer {self.host} rejected the MQTT command (rc={rc})",
                hint="Check LAN mode, the access code, and that the printer serial is correct.",
            )
        deadline = time.monotonic() + effective_timeout
        while time.monotonic() < deadline:
            while self._replies:
                reply = self._replies.pop(0)
                if is_answer(reply):
                    return reply
            time.sleep(0.05)
        raise AdapterUnavailable(
            f"Bambu printer {self.host} did not answer within {effective_timeout:g}s",
            hint="Check LAN mode, the access code, and that the printer serial is correct.",
        )

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            finally:
                self._client = None


class _ImplicitFTP_TLS(ftplib.FTP_TLS):
    """Implicit-TLS FTP client: TLS starts before the FTP banner."""

    def __init__(
        self,
        host: str,
        access_code: str,
        *,
        port: int = BAMBU_FTP_PORT,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        tls_ca_file: str | None = None,
        tls_insecure: bool = False,
    ) -> None:
        super().__init__(timeout=timeout_s)
        self.host = host
        self.access_code = access_code
        self.port = port
        self.timeout_s = timeout_s
        self.context = _tls_context(tls_ca_file=tls_ca_file, tls_insecure=tls_insecure)

    def connect(  # type: ignore[override]
        self,
        host: str = "",
        port: int = 0,
        timeout: float = -1,
        source_address: tuple[str, int] | None = None,
    ) -> str:
        sock = socket.create_connection(
            (host or self.host, port or self.port),
            timeout=timeout if timeout and timeout > 0 else self.timeout_s,
            source_address=source_address,
        )
        self.sock = self.context.wrap_socket(sock, server_hostname=host or self.host)
        self.af = self.sock.family
        self.file = self.sock.makefile("r", encoding=self.encoding)
        self.welcome = self.getresp()
        return self.welcome

    def upload(self, local_path: Path, remote_path: str) -> None:
        self.connect()
        try:
            self.login(BAMBU_MQTT_USER, self.access_code)
            self.prot_p()
            with local_path.open("rb") as handle:
                self.store(remote_path, handle)
        finally:
            try:
                self.quit()
            except (OSError, EOFError):
                self.close()

    def store(self, remote_path: str, handle: Any) -> None:
        """Upload one file, surviving the printer's missing TLS ``close_notify``.

        Bambu's FTP server never answers the data-connection shutdown, so
        ``ftplib``'s ``storbinary`` raises ``TimeoutError`` *after* a fully
        delivered upload.  Send the bytes, close the data socket ourselves and
        read the transfer reply instead.
        """

        connection, _ = self.ntransfercmd(f"STOR {remote_path}")
        try:
            while True:
                chunk = handle.read(_STOR_CHUNK)
                if not chunk:
                    break
                connection.sendall(chunk)
        finally:
            connection.settimeout(_DATA_CLOSE_TIMEOUT_S)
            with contextlib.suppress(OSError, ssl.SSLError):
                connection.unwrap()
            connection.close()
        self.voidresp()


@dataclass
class BambuLanPrinter:
    """Adapter for one Bambu Lab printer in LAN mode."""

    id: str
    host: str
    serial: str
    access_code: str
    timeout_s: float = DEFAULT_TIMEOUT_S
    # Operator-only TLS settings (config.json): trust a self-signed printer
    # certificate via a CA file, or explicitly disable verification for a
    # trusted LAN.  Verification is on unless tls_insecure is set.
    tls_ca_file: str | None = None
    tls_insecure: bool = False
    mqtt: Any | None = None
    ftp: Any | None = None
    _last_upload: dict[str, Any] = field(default_factory=dict, init=False, repr=False)

    adapter = "bambu_lan"

    def __post_init__(self) -> None:
        if not self.host:
            raise InvalidArgument(f"Printer {self.id} has no host")
        if not self.serial:
            raise InvalidArgument(
                f"Printer {self.id} has no serial",
                hint="Add the printer serial (Settings > Device on the printer).",
            )
        if not self.access_code:
            raise AdapterUnavailable(
                f"Printer {self.id} has no LAN access code",
                hint=(
                    "Store it as printers.<id>.access_code in secrets.json or "
                    "PRINT3D_PRINTER_<ID>_ACCESS_CODE; access_code_env is ignored."
                ),
            )

    # -- transport --------------------------------------------------------
    def _mqtt(self) -> _BambuMqtt:
        if self.mqtt is None:
            self.mqtt = _BambuMqtt(
                self.host,
                self.serial,
                self.access_code,
                timeout_s=self.timeout_s,
                tls_ca_file=self.tls_ca_file,
                tls_insecure=self.tls_insecure,
            )
        return self.mqtt

    def _ftp(self) -> Any:
        if self.ftp is None:
            self.ftp = _ImplicitFTP_TLS(
                self.host,
                self.access_code,
                timeout_s=self.timeout_s,
                tls_ca_file=self.tls_ca_file,
                tls_insecure=self.tls_insecure,
            )
        return self.ftp

    def close(self) -> None:
        """Release the pooled MQTT/FTP clients.

        ``_close_adapter`` looks this up dynamically; without it every
        status() call would leak a connected paho client and its network
        thread, which is enough to wedge a Bambu printer's lightweight MQTT
        broker.
        """
        if self.mqtt is not None:
            with contextlib.suppress(Exception):
                self.mqtt.close()
            self.mqtt = None
        if self.ftp is not None:
            with contextlib.suppress(Exception):
                self.ftp.close()
            self.ftp = None

    # -- adapter API ------------------------------------------------------
    def status(self) -> PrinterState:
        reply = self._mqtt().request(
            {
                "pushing": {
                    "command": "pushall",
                    "version": 1,
                    "push_target": 1,
                    "sequence_id": str(int(time.time() * 1000)),
                }
            }
        )
        payload = reply.get("print") or {}
        state = _STATE_MAP.get(str(payload.get("gcode_state", "")).upper(), "unknown")
        percent = payload.get("mc_percent")
        return PrinterState(
            online=True,
            state=state,
            detail=payload.get("gcode_state"),
            filename=payload.get("subtask_name") or payload.get("gcode_file"),
            progress=(float(percent) / 100.0) if isinstance(percent, (int, float)) else None,
            bed_temp=payload.get("bed_temper"),
            nozzle_temp=payload.get("nozzle_temper"),
            raw=payload,
        )

    def upload(self, path: Path, *, name: str) -> str:
        archive = build_3mf(path.read_bytes(), name=name)
        remote = f"/cache/{name}.3mf"
        with tempfile.NamedTemporaryFile(suffix=".3mf", delete=False) as handle:
            handle.write(archive)
            temp = Path(handle.name)
        try:
            self._ftp().upload(temp, remote)
        finally:
            temp.unlink(missing_ok=True)
        self._last_upload = {"remote": remote, "md5": _md5(archive), "name": name}
        return remote

    def start(self, filename: str) -> None:
        remote = filename or self._last_upload.get("remote")
        if not remote:
            raise InvalidArgument("No uploaded 3MF to print")
        payload = {
            "print": {
                "sequence_id": str(int(time.time() * 1000)),
                "command": "project_file",
                "param": "Metadata/plate_1.gcode",
                "subtask_name": self._last_upload.get("name") or Path(remote).stem,
                "url": f"ftp://{self.host}{remote}",
                "md5": self._last_upload.get("md5", ""),
                "use_ams": False,
                "timelapse": False,
            }
        }
        self._mqtt().request(payload)

    def cancel(self) -> None:
        self._mqtt().request(
            {
                "print": {
                    "sequence_id": str(int(time.time() * 1000)),
                    "command": "stop",
                }
            }
        )

    def filament_slots(self) -> dict[str, Any]:
        """Report the filament loaded in each slot, when the printer publishes it.

        Bambu's MQTT reports carry AMS state only when an AMS or AMS lite is
        attached, and the payload differs between the two; there is no
        fleet-wide slot query to rely on yet, so raise ``AdapterUnavailable``
        and let the caller keep the configured table instead of clearing it.
        """
        raise AdapterUnavailable(
            "The 'bambu_lan' adapter cannot report loaded filament",
            hint=(
                "Keep printers[].slots configured by hand with printer(action='save'); "
                "Bambu printers with an attached AMS may report slots in a future version."
            ),
        )


def _md5(data: bytes) -> str:
    import hashlib

    return hashlib.md5(data).hexdigest()


def parse_host(value: str) -> str:
    """Accept ``192.168.1.20``, ``http://…`` or ``https://…`` as base URL."""
    text = (value or "").strip()
    for prefix in ("http://", "https://"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    return text.split("/")[0].split(":")[0]


__all__ = [
    "BAMBU_FTP_PORT",
    "BAMBU_MQTT_PORT",
    "BambuLanPrinter",
    "build_3mf",
    "parse_host",
]
