"""Self-contained local HTML & summary report generator (zero external JS/CDN, sanitized output)."""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val))


def render_run_html_report(run_dir: Path) -> Path:
    """Read-only report generator: transforms summary.json + run_manifest.json into local HTML."""
    summary_path = run_dir / "summary.json"
    manifest_path = run_dir / "run_manifest.json"
    if not summary_path.exists():
        raise FileNotFoundError(f"Missing summary.json in {run_dir}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    exp = _esc(summary.get("experiment", "UNKNOWN"))
    ev_kind = _esc(summary.get("evidence_kind", manifest.get("evidence_kind", "UNKNOWN")))
    status = _esc(manifest.get("status", "UNKNOWN"))
    run_id = _esc(manifest.get("run_id", run_dir.name))

    caveats_html = "".join(f"<li>{_esc(c)}</li>" for c in summary.get("caveats", []))
    overlays_html = ""
    ov_dir = run_dir / "overlays"
    if ov_dir.exists():
        imgs = sorted(ov_dir.glob("*.png"))[:12]
        cards = "".join(
            f'<figure><img src="overlays/{_esc(p.name)}" alt="{_esc(p.name)}"><figcaption>{_esc(p.name)}</figcaption></figure>'
            for p in imgs
        )
        if cards:
            overlays_html = f"<h2>Sample Visual Overlays (Green=Gold, Orange=Predicted, Yellow=Prompt)</h2><div class='grid'>{cards}</div>"

    csv_links = "".join(
        f'<li><a href="{_esc(p.name)}">{_esc(p.name)}</a></li>'
        for p in sorted(run_dir.glob("*.csv"))
    )

    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SolarOpt Research Report — {exp}</title>
<style>
  body {{ font: 15px/1.5 system-ui, -apple-system, sans-serif; max-width: 1120px; margin: 24px auto; padding: 0 16px; color: #1a2421; background: #f8faf8; }}
  .banner {{ background: #fff4d6; border-left: 4px solid #c97a00; padding: 10px 14px; margin: 12px 0; }}
  .meta {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; color: #42524c; }}
  .badge {{ background: #e3ece7; padding: 3px 8px; border-radius: 4px; font-weight: 600; }}
  pre {{ background: #141c1a; color: #e8f1ee; padding: 14px; border-radius: 6px; overflow-x: auto; font-size: 12.5px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}
  figure {{ margin: 0; background: #fff; border: 1px solid #d9e2dd; border-radius: 6px; padding: 8px; }}
  img {{ max-width: 100%; height: auto; display: block; }}
  figcaption {{ font-size: 11.5px; color: #4b5c55; margin-top: 4px; word-break: break-all; }}
</style>
</head>
<body>
<h1>SolarOpt Research Edition — Experiment {exp}</h1>
<div class="banner"><strong>DRAFT_RESEARCH ONLY:</strong> Preliminary geospatial CV, layout optimization, and incremental caching research artifact. NOT a structural, fire-safety (PCCC), electrical, or energy-yield engineering certification.</div>
<div class="meta">
  <span class="badge">Run ID: {run_id}</span>
  <span class="badge">Status: {status}</span>
  <span class="badge">Evidence: {ev_kind}</span>
  <span class="badge">Dataset SHA: {_esc(str(manifest.get("dataset_sha", ""))[:16])}</span>
</div>
<h2>Mandatory Caveats &amp; Scope Boundaries</h2>
<ul>{caveats_html or "<li>See KNOWN_LIMITATIONS.md.</li>"}</ul>
<h2>Raw CSV Artifacts</h2>
<ul>{csv_links or "<li>None</li>"}</ul>
{overlays_html}
<h2>Structured Summary JSON</h2>
<pre>{_esc(json.dumps(summary, indent=2, ensure_ascii=False))}</pre>
<h2>Run Manifest JSON</h2>
<pre>{_esc(json.dumps(manifest, indent=2, ensure_ascii=False))}</pre>
</body>
</html>
"""
    out_html = run_dir / "report.html"
    out_html.write_text(body, encoding="utf-8")
    return out_html
