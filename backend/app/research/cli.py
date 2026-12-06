"""Offline-first CLI entrypoint for SolarOpt Research Edition (§13).

Usage (from backend/):
  python -m app.research.cli doctor --offline
  python -m app.research.cli make-data --track roofsim --profile p0 --seed 20261206 --out ../data/research/roofsim_v1
  python -m app.research.cli make-data --track promptbench --profile p0 --seed 20261207 --out ../data/research/georoof_promptbench_v1
  python -m app.research.cli verify-data --manifest ../data/research/roofsim_v1/manifest.jsonl --offline
  python -m app.research.cli run --experiment E04 --config ../docs/solaropt-research/configs/p0.yaml --split all --out ../output/research/e04_all
  python -m app.research.cli report --run ../output/research/e04_all --offline
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

from app.research.cv.benchmark import run_e02_prompt_benchmark
from app.research.evaluation.e01_replay import run_e01_historical_replay
from app.research.evaluation.report import render_run_html_report
from app.research.evaluation.roofsim import generate_promptbench_dataset, generate_roofsim_dataset
from app.research.incremental.benchmark import (
    run_e06_incremental_cache_benchmark,
    run_e07_minimal_repair_benchmark,
)
from app.research.incremental.spatial_benchmark import run_e10_spatial_invalidation_benchmark
from app.research.layout.benchmark import (
    run_e04_disjoint_sort_vs_cpsat,
    run_e05_conflict_graph_benchmark,
)
from app.research.physics.reference import run_e11_physics_fidelity_benchmark
from app.research.registry import run_doctor, verify_manifest
from app.research.robustness.benchmark import run_e09_robust_benchmark

ALLOWED_CONFIG_TOP_KEYS = {
    "schema_version", "profile", "offline_default", "allow_network", "publication_state",
    "seed", "threads", "limits", "tolerances", "datasets", "experiments", "statistics",
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _git_sha(repo_root: Path) -> str:
    try:
        out = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_root, stderr=subprocess.DEVNULL, text=True).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def _load_and_validate_config(config_path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Config at {config_path} must be a YAML mapping.")
    unknown = set(raw.keys()) - ALLOWED_CONFIG_TOP_KEYS
    if unknown:
        raise ValueError(f"Unknown top-level config keys rejected: {sorted(unknown)}")
    if raw.get("allow_network", False):
        raise ValueError("Implicit network enabled in config; P0 CLI enforces offline default.")
    return raw


def _parse_splits(split_arg: str, default_all: tuple[str, ...]) -> tuple[str, ...]:
    if split_arg == "all":
        return default_all
    return tuple(s.strip() for s in split_arg.split(",") if s.strip())


def _cmd_doctor(args: argparse.Namespace) -> int:
    info = run_doctor(_repo_root(), offline=args.offline)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0 if info["p0_cpu_ready"] else 2


def _cmd_make_data(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    if args.track == "roofsim":
        report = generate_roofsim_dataset(out_dir, seed=args.seed, version=args.version, resume=args.resume)
    elif args.track == "promptbench":
        report = generate_promptbench_dataset(out_dir, seed=args.seed, version=args.version, resume=args.resume)
    else:
        raise ValueError(f"Unsupported track: {args.track}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["valid"] else 1


def _cmd_verify_data(args: argparse.Namespace) -> int:
    report = verify_manifest(Path(args.manifest), allow_blocked_rights=False)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["valid"] else 1


def _cmd_run(args: argparse.Namespace) -> int:
    repo = _repo_root()
    cfg = _load_and_validate_config(Path(args.config))
    doc = run_doctor(repo, offline=True)
    code_sha = _git_sha(repo)
    env_hash = doc["env_hash"]
    seed = int(args.seed if args.seed is not None else cfg.get("seed", 20261206))
    out_dir = Path(args.out)
    exp = args.experiment.upper()

    roofsim_manifest = Path(args.manifest) if args.manifest else (repo / "data" / "research" / "roofsim_v1" / "manifest.jsonl")
    pb_manifest = Path(args.manifest) if args.manifest else (repo / "data" / "research" / "georoof_promptbench_v1" / "manifest.jsonl")

    if exp == "E01":
        summary = run_e01_historical_replay(repo, out_dir, code_sha=code_sha, env_hash=env_hash)
    elif exp == "E02":
        splits = _parse_splits(args.split, ("dev", "test_id", "test_ood"))
        summary = run_e02_prompt_benchmark(
            pb_manifest, out_dir, splits=splits, save_overlays=True,
            code_sha=code_sha, env_hash=env_hash, seed=seed,
        )
    elif exp == "E04":
        splits = _parse_splits(args.split, ("train_smoke", "dev", "test_id", "test_ood"))
        exp_cfg = cfg.get("experiments", {}).get("E04", {})
        summary = run_e04_disjoint_sort_vs_cpsat(
            roofsim_manifest, out_dir, splits=splits,
            repeats=int(exp_cfg.get("repeats", 3)),
            warmup=int(exp_cfg.get("warmup", 1)),
            solver_time_s=float(cfg.get("limits", {}).get("solver_time_s", 3.0)),
            seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    elif exp == "E05":
        splits = _parse_splits(args.split, ("train_smoke", "dev", "test_id", "test_ood"))
        exp_cfg = cfg.get("experiments", {}).get("E05", {})
        summary = run_e05_conflict_graph_benchmark(
            roofsim_manifest, out_dir, splits=splits,
            top_k_grids=int(exp_cfg.get("top_k_grids", 3)),
            repeats=int(exp_cfg.get("repeats", 3)),
            warmup=int(exp_cfg.get("warmup", 1)),
            solver_time_s=float(cfg.get("limits", {}).get("solver_time_s", 3.0)),
            seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    elif exp == "E06":
        splits = _parse_splits(args.split, ("dev", "test_id", "test_ood"))
        exp_cfg = cfg.get("experiments", {}).get("E06", {})
        summary = run_e06_incremental_cache_benchmark(
            roofsim_manifest, out_dir, splits=splits,
            repeats=int(exp_cfg.get("repeats", 3)),
            warmup=int(exp_cfg.get("warmup", 1)),
            seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    elif exp == "E07":
        splits = _parse_splits(args.split, ("dev", "test_id", "test_ood"))
        exp_cfg = cfg.get("experiments", {}).get("E07", {})
        deltas = tuple(float(d) for d in exp_cfg.get("energy_regret_deltas", [0.0, 0.01, 0.03, 0.05]))
        summary = run_e07_minimal_repair_benchmark(
            roofsim_manifest, out_dir, splits=splits, deltas=deltas,
            seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    elif exp == "E09":
        splits = _parse_splits(args.split, ("dev", "test_id", "test_ood"))
        exp_cfg = cfg.get("experiments", {}).get("E09", {})
        summary = run_e09_robust_benchmark(
            roofsim_manifest, out_dir, splits=splits,
            max_cases=int(exp_cfg.get("max_cases", 12)),
            time_limit_s=float(cfg.get("limits", {}).get("solver_time_s", 3.0)),
            seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    elif exp == "E10":
        splits = _parse_splits(args.split, ("dev", "test_id", "test_ood"))
        exp_cfg = cfg.get("experiments", {}).get("E10", {})
        summary = run_e10_spatial_invalidation_benchmark(
            roofsim_manifest, out_dir, splits=splits,
            max_cases=int(exp_cfg.get("max_cases", 8)),
            tile_size_m=float(exp_cfg.get("tile_size_m", 2.0)),
            repeats=int(exp_cfg.get("repeats", 3)),
            warmup=int(exp_cfg.get("warmup", 1)),
            seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    elif exp == "E11":
        exp_cfg = cfg.get("experiments", {}).get("E11", {})
        res_m = tuple(float(r) for r in exp_cfg.get("resolutions_m", [0.05, 0.10, 0.20]))
        summary = run_e11_physics_fidelity_benchmark(
            repo, out_dir, resolutions_m=res_m, seed=seed, code_sha=code_sha, env_hash=env_hash,
        )
    else:
        raise ValueError(f"Experiment {exp} is not implemented (supported: E01, E02, E04, E05, E06, E07, E09, E10, E11).")

    manifest_file = out_dir / "run_manifest.json"
    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {}
    print(json.dumps({"experiment": exp, "status": manifest_data.get("status"), "out_dir": str(out_dir), "summary": summary}, indent=2, ensure_ascii=False))
    return 0 if manifest_data.get("status") == "SUCCESS" else 1


def _cmd_report(args: argparse.Namespace) -> int:
    html_path = render_run_html_report(Path(args.run))
    print(json.dumps({"report_html": str(html_path), "offline": args.offline}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.research.cli", description="SolarOpt Research Edition CLI (offline default)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Inspect Python environment, hardware, and local assets offline")
    p_doc.add_argument("--offline", action=argparse.BooleanOptionalAction, default=True)
    p_doc.set_defaults(func=_cmd_doctor)

    p_make = sub.add_parser("make-data", help="Generate deterministic synthetic benchmark track offline")
    p_make.add_argument("--track", choices=["roofsim", "promptbench"], required=True)
    p_make.add_argument("--profile", default="p0", choices=["p0"])
    p_make.add_argument("--seed", type=int, default=20261206)
    p_make.add_argument("--version", default="v1")
    p_make.add_argument("--out", required=True)
    p_make.add_argument("--resume", action="store_true", default=False)
    p_make.set_defaults(func=_cmd_make_data)

    p_ver = sub.add_parser("verify-data", help="Verify frozen dataset manifest integrity and split isolation")
    p_ver.add_argument("--manifest", required=True)
    p_ver.add_argument("--offline", action=argparse.BooleanOptionalAction, default=True)
    p_ver.set_defaults(func=_cmd_verify_data)

    p_run = sub.add_parser("run", help="Run a research experiment offline and persist manifest/CSV/JSON artifacts")
    p_run.add_argument("--experiment", choices=["E01", "E02", "E04", "E05", "E06", "E07", "E09", "E10", "E11"], required=True)
    p_run.add_argument("--config", required=True)
    p_run.add_argument("--split", default="all")
    p_run.add_argument("--manifest", default=None)
    p_run.add_argument("--seed", type=int, default=None)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--offline", action=argparse.BooleanOptionalAction, default=True)
    p_run.set_defaults(func=_cmd_run)

    p_rep = sub.add_parser("report", help="Render self-contained offline HTML report from a run directory")
    p_rep.add_argument("--run", required=True)
    p_rep.add_argument("--offline", action=argparse.BooleanOptionalAction, default=True)
    p_rep.set_defaults(func=_cmd_report)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
