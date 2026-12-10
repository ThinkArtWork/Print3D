"""Human-readable L1 acceptance report for one built revision.

The report is a single self-contained HTML file written next to the revision
artifacts.  It combines the stored spec, measured dimensions/features, wall
thickness, printability and the latest slice record — enough to send to a
colleague without the MCP server.  It is evidence, not a compliance
certificate; the STL/STEP measurements and their limits stay visible.
"""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .assets import AssetStore
from .errors import InvalidArgument, Print3DError
from .evaluation import load_spec_file, measure_model, validation_report
from .features import measure_features
from .printability import mesh_from_stl, printability_report
from .runtime import Runtime

REPORT_NAME = "report.html"


def _esc(value: Any) -> str:
    if value is None:
        return "—"
    return html.escape(str(value))


def _num(value: Any, digits: int = 2) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return _esc(value)


def _cell(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(_num(item) for item in value) if value else "—"
    return _num(value)


def _latest_slice(runtime: Runtime, asset_id: str, revision: str) -> dict[str, Any] | None:
    root = runtime.workspace.slices_dir
    if not root.is_dir():
        return None
    candidates: list[tuple[float, dict[str, Any]]] = []
    for path in root.glob("*/slice.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if record.get("asset_id") != asset_id or record.get("revision") != revision:
            continue
        candidates.append((path.stat().st_mtime, record))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def _status_class(status: str | None) -> str:
    return {"pass": "ok", "warn": "warn", "fail": "bad", "needs_evidence": "unknown"}.get(
        status or "", "unknown"
    )


def _verdict(validation: dict[str, Any] | None, printable: dict[str, Any]) -> tuple[str, str]:
    if validation is None:
        return "no spec", "unknown"
    status = validation.get("status") or "unknown"
    if status == "fail" or validation.get("blocking"):
        return "FAIL", "bad"
    if status == "needs_evidence":
        return "NEEDS EVIDENCE", "unknown"
    if status == "warn":
        return "PASS WITH WARNINGS", "warn"
    if status == "not_applicable":
        return "NO CHECKS", "unknown"
    if printable.get("watertight") is not True:
        return "GEOMETRY NOT WATERTIGHT", "bad"
    return "PASS", "ok"


def _dimension_rows(validation: dict[str, Any] | None) -> str:
    rows = []
    for item in (validation or {}).get("dimensions", []):
        rows.append(
            "<tr>"
            f"<td>{_esc(item.get('id'))}</td>"
            f"<td>{_esc(item.get('measure'))}</td>"
            f"<td>{_cell(item.get('nominal'))}</td>"
            f"<td>{_cell(item.get('measured'))}</td>"
            f"<td>{_cell(item.get('delta'))}</td>"
            f"<td>{_cell(item.get('tolerance'))}</td>"
            f"<td>{_esc(item.get('source'))}</td>"
            f'<td class="{_status_class(item.get("status"))}">{_esc(item.get("status"))}</td>'
            "</tr>"
        )
    if not rows:
        return '<tr><td colspan="8" class="muted">No named dimensions in the spec.</td></tr>'
    return "".join(rows)


def _feature_rows(validation: dict[str, Any] | None) -> str:
    rows = []
    for item in (validation or {}).get("features", []):
        measured = {
            key: item.get(key)
            for key in (
                "measured_diameter_mm",
                "measured_count",
                "measured_min_mm",
                "measured_position_mm",
                "position_error_mm",
            )
            if item.get(key) is not None
        }
        rows.append(
            "<tr>"
            f"<td>{_esc(item.get('id'))}</td>"
            f"<td>{_esc(item.get('type'))}</td>"
            f"<td>{_esc(item.get('detail'))}</td>"
            f"<td>{_esc(json.dumps(measured, ensure_ascii=False) if measured else None)}</td>"
            f'<td class="{_status_class(item.get("status"))}">{_esc(item.get("status"))}</td>'
            "</tr>"
        )
    if not rows:
        return '<tr><td colspan="5" class="muted">No features in the spec.</td></tr>'
    return "".join(rows)


def _issue_rows(printable: dict[str, Any]) -> str:
    rows = []
    for item in printable.get("issues", []):
        rows.append(
            "<tr>"
            f'<td class="{"bad" if item.get("severity") == "error" else "warn"}">{_esc(item.get("severity"))}</td>'
            f"<td>{_esc(item.get('code'))}</td>"
            f"<td>{_esc(item.get('message'))}</td>"
            f"<td>{_esc(item.get('hint'))}</td>"
            "</tr>"
        )
    if not rows:
        return '<tr><td colspan="4" class="muted">No printability issues reported.</td></tr>'
    return "".join(rows)


def _slice_section(record: dict[str, Any] | None) -> str:
    if record is None:
        return "<p class=\"muted\">No slice record for this revision. Run <code>slice(action='plan')</code> / <code>slice(action='run')</code> to add one.</p>"
    stats = record.get("statistics") or {}
    checks = record.get("checks") or {}
    warnings = record.get("warnings") or checks.get("warnings") or []
    return (
        "<table>"
        "<tbody>"
        f"<tr><th>Slice ID</th><td><code>{_esc(record.get('slice_id'))}</code></td></tr>"
        f"<tr><th>Target</th><td>{_esc(record.get('target'))}</td></tr>"
        f"<tr><th>G-code</th><td>{_num((stats or {}).get('gcode_bytes'))} bytes</td></tr>"
        f"<tr><th>Layers</th><td>{_num((stats or {}).get('layer_count'))}</td></tr>"
        f"<tr><th>Warnings</th><td>{_esc('; '.join(warnings)) if warnings else 'none'}</td></tr>"
        "</tbody></table>"
    )


MAX_NOTE_CHARS = 2000


def _printable(stl: str | Path) -> dict[str, Any]:
    """Cheap printability summary used by the before/after comparison."""

    try:
        triangles, normals, areas = mesh_from_stl(stl)
        return printability_report(triangles, normals, areas)
    except (ValueError, Print3DError) as exc:
        return {
            "score": 0,
            "watertight": False,
            "issues": [
                {
                    "severity": "error",
                    "code": "mesh",
                    "message": str(exc),
                    "hint": "Rebuild the model.",
                }
            ],
        }


def _compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Before/after metrics that are cheap to measure from the built STL."""

    def row(actual: dict[str, Any], printable: dict[str, Any]) -> dict[str, Any]:
        walls = actual.get("walls") or {}
        return {
            "bbox_mm": actual.get("bbox_mm"),
            "volume_cm3": actual.get("volume_cm3"),
            "triangles": actual.get("triangles"),
            "p5_wall_mm": walls.get("p5_wall_mm"),
            "printability_score": printable.get("score"),
            "watertight": printable.get("watertight"),
        }

    first, last = (
        row(before["actual"], before["printable"]),
        row(after["actual"], after["printable"]),
    )
    delta: dict[str, Any] = {}
    for key in ("volume_cm3", "triangles", "p5_wall_mm", "printability_score"):
        if isinstance(first[key], (int, float)) and isinstance(last[key], (int, float)):
            delta[key] = round(float(last[key]) - float(first[key]), 3)
    return {"before": first, "after": last, "delta": delta}


def _review_html(note: str, comparison: dict[str, Any] | None) -> str:
    blocks: list[str] = []
    if note:
        blocks.append(
            '<h2>Review note</h2><p class="note">' + _esc(note).replace("\n", "<br>") + "</p>"
        )
    if comparison:
        before, after, delta = comparison["before"], comparison["after"], comparison["delta"]
        rows = (
            ("Bounding box (mm)", "bbox_mm"),
            ("Volume (cm³)", "volume_cm3"),
            ("Triangles", "triangles"),
            ("Wall p5 (mm)", "p5_wall_mm"),
            ("Printability", "printability_score"),
            ("Watertight", "watertight"),
        )
        body = []
        for label, key in rows:
            change = delta.get(key, "—") if key != "bbox_mm" and key != "watertight" else "—"
            body.append(
                f"<tr><th>{label}</th><td>{_cell(before.get(key))}</td>"
                f"<td>{_cell(after.get(key))}</td><td>{_num(change)}</td></tr>"
            )
        blocks.append(
            "<h2>Before / after</h2>"
            f'<p class="muted">Compared with revision <code>{_esc(comparison.get("revision"))}</code>. '
            "Both revisions are measured from their built STL.</p>"
            "<table><thead><tr><th>Metric</th><th>Before</th><th>After</th><th>Delta</th></tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table>"
        )
    return "\n".join(blocks)


def _html(
    *,
    asset_id: str,
    revision: str,
    version: str,
    validation: dict[str, Any] | None,
    printable: dict[str, Any],
    actual: dict[str, Any],
    slice_record: dict[str, Any] | None,
    note: str = "",
    comparison: dict[str, Any] | None = None,
) -> str:
    verdict, verdict_class = _verdict(validation, printable)
    walls = actual.get("walls") or {}
    confidence = walls.get("confidence") or {}
    holes = actual.get("holes") or {}
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    dims = (validation or {}).get("summary") or {}
    features = (validation or {}).get("features_summary") or {}
    remaining = (validation or {}).get("remaining_evidence") or []
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Print3D acceptance report — {_esc(asset_id)} {_esc(revision)}</title>
<style>
:root {{ color-scheme: light; }}
body {{ font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 32px auto; max-width: 980px; padding: 0 20px; color: #18202a; }}
h1 {{ font-size: 24px; margin: 0 0 4px; }}
h2 {{ font-size: 16px; margin: 28px 0 8px; border-bottom: 1px solid #e3e8ef; padding-bottom: 4px; }}
.meta, .muted {{ color: #667085; }}
.verdict {{ display: inline-block; padding: 6px 12px; border-radius: 6px; font-weight: 700; letter-spacing: .02em; }}
.ok {{ color: #067647; background: #ecfdf3; }}
.warn {{ color: #b54708; background: #fffaeb; }}
.bad {{ color: #b42318; background: #fef3f2; }}
.unknown {{ color: #475467; background: #f2f4f7; }}
table {{ width: 100%; border-collapse: collapse; margin: 8px 0 4px; }}
th, td {{ text-align: left; vertical-align: top; padding: 6px 8px; border-bottom: 1px solid #eaecf0; }}
th {{ color: #475467; font-weight: 600; background: #f8fafc; }}
code {{ font: 12px/1.4 ui-monospace, SFMono-Regular, Menlo, monospace; }}
.grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 12px 0; }}
.card {{ border: 1px solid #e3e8ef; border-radius: 8px; padding: 10px 12px; }}
.card b {{ display: block; font-size: 20px; }}
.footer {{ margin-top: 28px; font-size: 12px; color: #667085; border-top: 1px solid #e3e8ef; padding-top: 10px; }}
@media print {{ body {{ margin: 12mm; max-width: none; }} .noprint {{ display: none; }} }}
</style></head><body>
<h1>Print3D acceptance report</h1>
<p class="meta"><code>{_esc(asset_id)}</code> / <code>{_esc(revision)}</code> · Print3D {_esc(version)} · generated {_esc(generated)}</p>
<p><span class="verdict {verdict_class}">{_esc(verdict)}</span></p>
{_review_html(note, comparison)}
<div class="grid">
  <div class="card"><span class="muted">Spec status</span><b class="{_status_class((validation or {}).get("status"))}">{_esc((validation or {}).get("status") or "no spec")}</b></div>
  <div class="card"><span class="muted">Dimensions</span><b>{_num(dims.get("pass", 0))}/{_num(dims.get("total", 0))}</b></div>
  <div class="card"><span class="muted">Features</span><b>{_num(features.get("pass", 0))}/{_num(features.get("total", 0))}</b></div>
  <div class="card"><span class="muted">Printability</span><b>{_num(printable.get("score"))}/100</b></div>
</div>
<h2>Measured geometry</h2>
<table><tbody>
<tr><th>Bounding box (mm)</th><td>{_cell(actual.get("bbox_mm"))}</td></tr>
<tr><th>Volume (cm³)</th><td>{_num(actual.get("volume_cm3"))}</td></tr>
<tr><th>Triangles</th><td>{_num(actual.get("triangles"))}</td></tr>
<tr><th>Wall p5 / min (mm)</th><td>{_num(walls.get("p5_wall_mm"))} / {_num(walls.get("min_wall_mm"))}</td></tr>
<tr><th>Wall confidence</th><td>{_esc(confidence.get("level"))} ({_num(confidence.get("samples"), 0)} samples, spread {_num(confidence.get("spread_mm"))} mm)</td></tr>
<tr><th>Thin-wall fraction</th><td>{_num(walls.get("thin_wall_fraction"))}</td></tr>
<tr><th>Holes (source)</th><td>{_num(len(holes.get("holes") or []))} ({_esc(holes.get("method") or holes.get("source") or "n/a")})</td></tr>
<tr><th>Smallest observed feature (mm)</th><td>{_num(actual.get("min_feature_mm"))}</td></tr>
</tbody></table>
<h2>Spec dimensions</h2>
<table><thead><tr><th>ID</th><th>Measure</th><th>Nominal</th><th>Measured</th><th>Delta</th><th>±</th><th>Source</th><th>Status</th></tr></thead>
<tbody>{_dimension_rows(validation)}</tbody></table>
<h2>Spec features</h2>
<table><thead><tr><th>ID</th><th>Type</th><th>Detail</th><th>Measured</th><th>Status</th></tr></thead>
<tbody>{_feature_rows(validation)}</tbody></table>
<h2>Printability</h2>
<p>Watertight: <b>{_esc(printable.get("watertight"))}</b> · score <b>{_num(printable.get("score"))}/100</b></p>
<table><thead><tr><th>Severity</th><th>Code</th><th>Message</th><th>Fix</th></tr></thead>
<tbody>{_issue_rows(printable)}</tbody></table>
<h2>Slice</h2>
{_slice_section(slice_record)}
<h2>Evidence and limits</h2>
<p class="muted">Dimensions and features are measured from the built STL/STEP, not from the script parameters. Wall thickness is a ray-sampled p5, not GD&amp;T; holes are classified from STEP cylindrical faces (or a Z-axis STL fallback) and may over-count chamfers/counterbores. Printability is heuristic. This report is not a manufacturing or compliance certificate.</p>
<p class="muted">Remaining evidence: {_esc(", ".join(remaining)) if remaining else "none declared by the spec"}.</p>
<p class="footer noprint">Generated by Print3D. Open in a browser; use Print → Save as PDF to share a one-page copy.</p>
</body></html>
"""


def build_report(
    runtime: Runtime,
    asset_id: str,
    revision: str = "",
    *,
    note: str = "",
    compare_revision: str = "",
) -> dict[str, Any]:
    """Measure one revision and write ``report.html`` next to its artifacts."""

    note = (note or "").strip()
    if len(note) > MAX_NOTE_CHARS:
        raise InvalidArgument(f"note must be at most {MAX_NOTE_CHARS} characters")
    store = AssetStore(runtime.workspace)
    manifest = store.load(asset_id)
    chosen = revision or store.latest_revision(manifest)
    if not chosen:
        raise InvalidArgument(
            f"asset {asset_id!r} has no built revision", hint="Call model_build first."
        )
    directory = store.revision_dir(asset_id, chosen)
    stl = directory / "model.stl"
    if not stl.is_file():
        raise InvalidArgument(
            f"revision {chosen} has no model.stl",
            hint="Call model_build first; the report measures the built artifact.",
        )
    before: dict[str, Any] | None = None
    if compare_revision:
        if compare_revision == chosen:
            raise InvalidArgument("compare_revision must differ from the reported revision")
        before_dir = store.revision_dir(asset_id, compare_revision)
        before_stl = before_dir / "model.stl"
        if not before_stl.is_file():
            raise InvalidArgument(
                f"revision {compare_revision!r} has no model.stl to compare against",
                hint="Compare against a built revision.",
            )
        before = {"actual": measure_model(before_stl), "printable": _printable(before_stl)}
    actual = measure_model(stl)
    cache = runtime.workspace.root / "cache" / "features"
    measured = measure_features(
        directory, stl, cache_dir=cache, python=getattr(runtime.loaded.config.cad, "python", None)
    )
    actual.update(measured)
    spec_path = directory / "spec.json"
    spec = load_spec_file(spec_path) if spec_path.is_file() else None
    validation = validation_report(spec, actual, actual_source="measured") if spec else None
    printable = _printable(stl)
    comparison = (
        {
            "revision": compare_revision,
            **_compare(before, {"actual": actual, "printable": printable}),
        }
        if before
        else None
    )
    slice_record = _latest_slice(runtime, asset_id, chosen)
    document = _html(
        asset_id=asset_id,
        revision=chosen,
        version=runtime_version(),
        validation=validation,
        printable=printable,
        actual=actual,
        slice_record=slice_record,
        note=note,
        comparison=comparison,
    )
    path = directory / REPORT_NAME
    path.write_text(document, encoding="utf-8")
    path.chmod(0o644)
    store.record_output(
        asset_id,
        chosen,
        key="report",
        meta={
            "status": (validation or {}).get("status"),
            "blocking": bool((validation or {}).get("blocking")),
            "printability_score": printable.get("score"),
            "slice_id": (slice_record or {}).get("slice_id"),
        },
        files={REPORT_NAME: path},
    )
    return {
        "ok": True,
        "writes_performed": True,
        "asset_id": asset_id,
        "revision": chosen,
        "file": runtime.workspace.rel(path),
        "status": (validation or {}).get("status") or "no_spec",
        "blocking": bool((validation or {}).get("blocking")),
        "printability_score": printable.get("score"),
        "watertight": printable.get("watertight"),
        "slice_id": (slice_record or {}).get("slice_id"),
        "note": note,
        "compare_revision": compare_revision,
        "comparison": comparison,
        "summary": {
            "dimensions": (validation or {}).get("summary"),
            "features": (validation or {}).get("features_summary"),
            "walls": {"p5_wall_mm": (actual.get("walls") or {}).get("p5_wall_mm")},
        },
        "hint": "Open the HTML in a browser; Print → Save as PDF for a shareable one-page copy.",
    }


def runtime_version() -> str:
    from . import __version__

    return __version__
