"""T07 tests: CLI subcommands, config strictness, offline HTML report rendering, and E01 checksum guard."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.research import cli
from app.research.evaluation.e01_replay import _verify_nacala_offline
from app.research.evaluation.report import render_run_html_report

pytestmark = pytest.mark.research


def test_cli_doctor_offline_returns_zero(capsys):
    rc = cli.main(["doctor", "--offline"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["offline"] is True and out["p0_cpu_ready"] is True


def test_cli_rejects_unknown_config_key_and_network_enabled(tmp_path: Path):
    bad_cfg = tmp_path / "bad.yaml"
    bad_cfg.write_text("schema_version: 1\nunknown_knob: 42\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown top-level config keys"):
        cli._load_and_validate_config(bad_cfg)

    net_cfg = tmp_path / "net.yaml"
    net_cfg.write_text("schema_version: 1\nallow_network: true\n", encoding="utf-8")
    with pytest.raises(ValueError, match="offline default"):
        cli._load_and_validate_config(net_cfg)


def test_cli_make_data_verify_data_and_report_end_to_end(tmp_path: Path, capsys):
    ds_dir = tmp_path / "rs_test"
    rc_make = cli.main(["make-data", "--track", "roofsim", "--profile", "p0", "--seed", "101", "--version", "t1", "--out", str(ds_dir)])
    assert rc_make == 0
    make_out = json.loads(capsys.readouterr().out)
    assert make_out["valid"] is True and make_out["record_count"] == 64

    rc_ver = cli.main(["verify-data", "--manifest", str(ds_dir / "manifest.jsonl"), "--offline"])
    assert rc_ver == 0
    ver_out = json.loads(capsys.readouterr().out)
    assert ver_out["valid"] is True and ver_out["manifest_sha256"] == make_out["manifest_sha256"]

    # Test sanitized HTML report rendering (XSS-escaped, zero external script tags)
    run_dir = tmp_path / "run_demo"
    run_dir.mkdir()
    (run_dir / "summary.json").write_text(json.dumps({
        "experiment": "E04",
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "caveats": ["<script>alert('xss')</script> sanitized"],
    }), encoding="utf-8")
    (run_dir / "run_manifest.json").write_text(json.dumps({
        "run_id": "demo_run", "status": "SUCCESS", "dataset_sha": "a" * 64,
    }), encoding="utf-8")

    rc_rep = cli.main(["report", "--run", str(run_dir), "--offline"])
    assert rc_rep == 0
    html_text = (run_dir / "report.html").read_text(encoding="utf-8")
    assert "DRAFT_RESEARCH ONLY" in html_text
    assert "<script>" not in html_text
    assert "&lt;script&gt;" in html_text


def test_e01_offline_nacala_checksum_guard_rejects_tampered_file(tmp_path: Path):
    (tmp_path / "LICENSE").write_text("tampered", encoding="utf-8")
    ok, errs = _verify_nacala_offline(tmp_path)
    assert not ok
    assert any("SHA-256 mismatch" in e for e in errs)
    assert any("Missing local pinned file" in e for e in errs)
