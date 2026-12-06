"""Dataset registry, rights enforcement, safe local path handling, and offline doctor."""
from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import platform
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from app.research.contracts import (
    CorpusOrigin,
    ResearchModel,
    RightsStatus,
    canonical_json,
    sha256_bytes,
    sha256_canonical,
)

DataRole = Literal["train", "dev", "test", "legacy", "diagnostic"]


def safe_resolve_under(root: Path, relative_path: str) -> Path:
    """Resolve relative_path strictly under root; deny path traversal and escaping symlinks."""
    root_resolved = root.resolve()
    norm = relative_path.replace("\\", "/")
    if norm.startswith("/") or ":" in norm or ".." in norm.split("/"):
        raise ValueError(f"Unsafe relative path denied: {relative_path!r}")
    candidate = root_resolved / norm
    # Reject symlinks anywhere along the target path
    cur = root_resolved
    for part in Path(norm).parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Symlink escape denied: {cur}")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Path escapes owned root {root_resolved}: {resolved}") from exc
    return resolved


class DatasetRecord(ResearchModel):
    dataset_id: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=64)
    case_id: str = Field(min_length=1, max_length=128)
    family_id: str = Field(min_length=1, max_length=128)
    source_group: str = Field(min_length=1, max_length=128)
    split: Literal["train_smoke", "dev", "test_id", "test_ood", "legacy", "oracle_small"]
    data_role: DataRole
    origin: CorpusOrigin
    task: Literal["roof_geometry_opt", "prompted_cv", "full_scene_cv", "energy_ref", "layout_stress", "legacy_replay"]
    stratum: str = Field(default="general", max_length=64)
    image_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    asset_path: str | None = Field(default=None, max_length=512)
    mask_ref: str | None = Field(default=None, max_length=512)
    geometry_ref: str | None = Field(default=None, max_length=512)
    transform_ref: str | None = Field(default=None, max_length=512)
    prompt_ref: str | None = Field(default=None, max_length=512)
    scenario_refs: list[str] = Field(default_factory=list)
    gold_ref: str | None = Field(default=None, max_length=512)
    license: str = Field(min_length=1, max_length=128)
    attribution: str = Field(min_length=1, max_length=256)
    original_source_url: str = Field(min_length=1, max_length=512)
    source_revision: str = Field(min_length=1, max_length=128)
    labels_origin: str = Field(min_length=1, max_length=128)
    rights_status: RightsStatus
    eligible: bool = True
    exclusion_reason: str | None = None
    created_by: str = Field(default="solaropt_research_generator", max_length=64)
    review_status: Literal["FROZEN", "DRAFT", "NEEDS_REVIEW"] = "FROZEN"

    @model_validator(mode="after")
    def validate_eligibility(self) -> "DatasetRecord":
        if not self.eligible and not self.exclusion_reason:
            raise ValueError("Ineligible dataset record must provide exclusion_reason.")
        return self

    def strip_labels_for_inference(self) -> dict[str, Any]:
        """Return an inference-safe copy with all gold/mask/label paths stripped."""
        data = self.model_dump(mode="python")
        for forbidden in ("mask_ref", "gold_ref"):
            data[forbidden] = None
        return data


def write_manifest_jsonl(path: Path, records: list[DatasetRecord]) -> str:
    """Write deterministic JSONL manifest atomically and return its SHA-256 digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [canonical_json(r.model_dump(mode="python")) for r in records]
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, path)
    return sha256_bytes(payload)


def load_manifest_jsonl(path: Path) -> tuple[list[DatasetRecord], str]:
    """Load and validate a frozen JSONL manifest; return (records, manifest_sha256)."""
    raw = path.read_bytes()
    digest = sha256_bytes(raw)
    records: list[DatasetRecord] = []
    for line_no, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            records.append(DatasetRecord.model_validate(obj))
        except Exception as exc:
            raise ValueError(f"Invalid manifest record at line {line_no}: {exc}") from exc
    return records, digest


def verify_manifest(manifest_path: Path, *, allow_blocked_rights: bool = False) -> dict[str, Any]:
    """Verify manifest integrity: family-disjoint splits, file existence, SHA-256, rights."""
    records, manifest_sha = load_manifest_jsonl(manifest_path)
    root = manifest_path.parent
    errors: list[str] = []

    case_ids: set[str] = set()
    family_to_split: dict[str, str] = {}
    split_counts: dict[str, int] = {}
    strata_counts: dict[str, int] = {}
    rights_counts: dict[str, int] = {}

    for rec in records:
        if rec.case_id in case_ids:
            errors.append(f"Duplicate case_id: {rec.case_id}")
        case_ids.add(rec.case_id)

        if rec.family_id in family_to_split and family_to_split[rec.family_id] != rec.split:
            errors.append(
                f"Family split leakage: family_id={rec.family_id} appears in both "
                f"{family_to_split[rec.family_id]} and {rec.split}"
            )
        family_to_split[rec.family_id] = rec.split
        split_counts[rec.split] = split_counts.get(rec.split, 0) + 1
        strata_counts[rec.stratum] = strata_counts.get(rec.stratum, 0) + 1
        rights_counts[rec.rights_status] = rights_counts.get(rec.rights_status, 0) + 1

        if not allow_blocked_rights and rec.rights_status not in ("APPROVED_LOCAL_OFFLINE", "APPROVED_SYNTHETIC"):
            errors.append(f"Case {rec.case_id} has unapproved rights_status={rec.rights_status}")

        for ref_field in ("asset_path", "mask_ref", "geometry_ref", "transform_ref", "prompt_ref", "gold_ref"):
            rel = getattr(rec, ref_field)
            if rel is None:
                continue
            try:
                resolved = safe_resolve_under(root, rel)
            except ValueError as exc:
                errors.append(f"{rec.case_id}.{ref_field}: {exc}")
                continue
            if not resolved.exists():
                errors.append(f"{rec.case_id}.{ref_field} missing file: {rel}")
            elif ref_field == "asset_path" and rec.image_sha is not None:
                actual_sha = sha256_bytes(resolved.read_bytes())
                if actual_sha != rec.image_sha:
                    errors.append(f"{rec.case_id}: image_sha mismatch ({actual_sha} != {rec.image_sha})")

    return {
        "valid": len(errors) == 0,
        "manifest_path": str(manifest_path),
        "manifest_sha256": manifest_sha,
        "record_count": len(records),
        "unique_families": len(family_to_split),
        "split_counts": split_counts,
        "strata_counts": strata_counts,
        "rights_counts": rights_counts,
        "errors": errors,
    }


_DIST_NAMES = {
    "cv2": "opencv-python-headless",
    "yaml": "PyYAML",
    "PIL": "pillow",
}


def _probe_pkg(name: str, *, light: bool = False) -> str | None:
    if importlib.util.find_spec(name) is None:
        return None
    if light:
        dist = _DIST_NAMES.get(name, name)
        try:
            return importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            return "installed"
    try:
        mod = importlib.import_module(name)
        return str(getattr(mod, "__version__", "installed"))
    except Exception as exc:
        return f"BROKEN:{type(exc).__name__}"


def run_doctor(repo_root: Path, *, offline: bool = True) -> dict[str, Any]:
    """Offline-safe environment, dependency, hardware, and local-asset diagnostics (no secrets)."""
    core_pkgs = ["numpy", "scipy", "cv2", "ortools", "shapely", "pvlib", "pydantic", "yaml", "PIL", "pytest"]
    optional_pkgs = ["psutil", "tifffile", "pyproj", "rasterio", "torch", "torchvision"]

    core_status = {p: _probe_pkg(p, light=False) for p in core_pkgs}
    opt_status = {p: _probe_pkg(p, light=(p in ("torch", "torchvision"))) for p in optional_pkgs}

    # Check pinned local D0 assets without touching network
    nacala_dir = repo_root / "data" / "public" / "nacala"
    nacala_expected = {
        "LICENSE": "a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499",
        "01.geojson": "95595a16046282abea1bcc427a561f3492cac6daeb5cd232f689e15a4ce24a59",
        "01.tif": "22640a3a013fa1aa589b513d94ee398073d2b4b877e26e2b038e729e8414687f",
    }
    nacala_ok = True
    nacala_files: dict[str, str] = {}
    for fname, expected in nacala_expected.items():
        fpath = nacala_dir / fname
        if not fpath.exists():
            nacala_ok = False
            nacala_files[fname] = "MISSING"
        else:
            actual = hashlib.sha256(fpath.read_bytes()).hexdigest()
            nacala_files[fname] = "OK" if actual == expected else "SHA_MISMATCH"
            if actual != expected:
                nacala_ok = False

    exeter_path = repo_root / "sample_data" / "benchmark" / "osm_rooftop_pv_exeter.json"
    weather_path = repo_root / "backend" / "tests" / "fixtures" / "weather_hcmc.json"

    cuda_available = False
    if opt_status.get("torch") and not str(opt_status["torch"]).startswith("BROKEN"):
        if "+cpu" in str(opt_status["torch"]):
            cuda_available = False
        else:
            try:
                import torch
                cuda_available = bool(torch.cuda.is_available())
            except Exception:
                cuda_available = False

    ram_total_gib = None
    if opt_status.get("psutil") and not str(opt_status["psutil"]).startswith("BROKEN"):
        import psutil
        ram_total_gib = round(psutil.virtual_memory().total / (1024 ** 3), 2)

    missing_core = [k for k, v in core_status.items() if v is None or str(v).startswith("BROKEN")]
    env_fingerprint = sha256_canonical({
        "python": platform.python_version(),
        "platform": platform.platform(),
        "core": core_status,
        "optional": opt_status,
    })

    return {
        "offline": offline,
        "env_hash": env_fingerprint,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "ram_total_gib": ram_total_gib,
        "cuda_available": cuda_available,
        "core_packages": core_status,
        "optional_packages": opt_status,
        "missing_or_broken_core": missing_core,
        "p0_cpu_ready": len(missing_core) == 0,
        "local_assets": {
            "d0_nacala_sample": {"ready": nacala_ok, "files": nacala_files, "license": "CC0-1.0"},
            "d0_exeter_osm": {"ready": exeter_path.exists(), "license": "ODbL 1.0"},
            "d4_weather_hcmc": {"ready": weather_path.exists(), "source": "PVGIS-ERA5"},
        },
        "blocked_lanes": {
            "P1_SAM2_GPU": "No CUDA GPU / no approved local checkpoint",
            "P1_SPACENET_INRIA": "BLOCKED_RIGHTS (not acquired offline)",
            "P2_FIELD_PILOT": "BLOCKED_PRIVACY_CONSENT (no consented field data)",
        },
    }
