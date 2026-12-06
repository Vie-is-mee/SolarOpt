# SolarOpt Research Edition — Data & Model Rights Inventory

**Frozen At:** 2026-12-06 (T01 Gate G0) | **Policy:** Offline default; unknown license/terms = `BLOCKED_RIGHTS`; no unauthorized downloads, scraping, or private user data.

## 1. Local & Authorized P0 Assets

| Asset ID | Track | Local Path | Provenance & Revision | License / Terms | Rights Status | Redistribution / Privacy Rules |
|---|---|---|---|---|---|---|
| `d0_nacala_sample` | D0 Legacy | `data/public/nacala/{01.tif,01.geojson,LICENSE}` | `mosquito-risk/Nacala` commit `c48938260f1755089ac9510e500f5c93f8c465aa`; exact SHA-256 verified against `source.json` | `CC0-1.0` (verified in local `LICENSE` file for pinned sample; full archive NOT assumed CC0) | `APPROVED_LOCAL_OFFLINE` | Gitignored (`data/public/`). Historical replay ONLY; NOT fresh held-out test. No implicit fetch. |
| `d0_exeter_osm` | D0 Legacy | `sample_data/benchmark/osm_rooftop_pv_exeter.json` | OpenStreetMap Overpass snapshot retrieved 2026-10-31 (4 flat roofs) | `ODbL 1.0`, © OpenStreetMap contributors | `APPROVED_LOCAL_OFFLINE` | Attribution preserved. Historical location-agreement regression ONLY; no obstacles or true optima. |
| `d4_weather_hcmc` | D4 EnergyRef | `backend/tests/fixtures/weather_hcmc.json` | PVGIS TMY `PVGIS-ERA5 2005-2023`, HCMC (10.7769, 106.7009), 288 month-hour grid | EU JRC PVGIS public TMY output (attribution required; non-commercial/research use) | `APPROVED_LOCAL_OFFLINE` | Representative weather fixture ONLY; NOT metered actual generation. |
| `d1_roofsim_v1` | D1 RoofSimBench | `data/research/roofsim_v1/` (generated locally) | Deterministic synthetic generator (`numpy` PCG64, seed `20261206`) | Project-owned synthetic data (MIT/internal research) | `APPROVED_SYNTHETIC` | Gitignored (`data/research/`). Manifests/hashes locked in `docs/solaropt-research/`. Never mislabel as real rooftops. |
| `d2_georoof_promptbench_v1` | D2 PromptBench | `data/research/georoof_promptbench_v1/` (generated locally) | Deterministic synthetic renderer (`seed 20261207`), separate from segmenter | Project-owned synthetic data | `APPROVED_SYNTHETIC` | Gitignored (`data/research/`). Separate from real imagery metrics. |
| `d5_layoutstress_v1` | D5 Stress/Oracle | `data/research/roofsim_v1/oracle_small/` + edit sequences | Exact integer-mm small cases (`n <= 18`) + paired edit events | Project-owned synthetic data | `APPROVED_SYNTHETIC` | Independent of production solver/geometry code. |

## 2. Gated / Blocked P1 & P2 External Corpora and Models (NOT Acquired in P0)

| Candidate Asset | Track | Status | Reason / Blocker | Required Gate Before Acquisition |
|---|---|---|---|---|
| Nacala full archive (`train.zip` / `test.zip`) | D2/D3 (P1) | `BLOCKED_RIGHTS` | Only pinned `datasets/sample/test/01` verified CC0; full ERDA archive license & size (>100 MB cap) not cleared | Owner explicit `--approve-rights`, per-artifact license verification, group separation check |
| SpaceNet 1/2/4 Buildings | D2/D3 (P1) | `BLOCKED_RIGHTS` | Large AWS archives; CC BY-SA 4.0 share-alike terms & bounded file-level subset not approved | Owner approval, explicit license review, no AWS account automation |
| Inria Aerial Image Labeling | D3 (P1) | `BLOCKED_RIGHTS` | Upstream site blocked/unverified; terms, split, and redistribution unknown | Direct official terms verification + owner approval |
| SAM2 Checkpoints (`sam2_hiera_tiny`, etc.) | T08 (P1) | `BLOCKED_ASSETS_AND_HW` | Checkpoints not downloaded locally; host has no CUDA GPU (CPU-only i5-1135G7); upstream revision/license pin required | Owner opt-in download, SHA-256 + Apache-2.0 revision verification, compute check |
| Real customer rooftop photos / utility bills / inverter telemetry | D4/T12 (P2) | `BLOCKED_PRIVACY_CONSENT` | No written owner/customer consent, PII redaction, or calibrated ground-truth survey available | Explicit consent, PII redaction, physical calibration protocol |
| Google Maps / commercial satellite tiles | Any | `PROHIBITED` | Scraping/automated downloading violates terms of service | Permanently disallowed without commercial API license |
