# SolarOpt Research Edition — Data & Model Rights Inventory

**Updated At:** 2026-12-06 (T08 + T12 + T13 Verified) | **Policy:** Offline default locally; unknown license/terms = `BLOCKED_RIGHTS`; zero unauthorized downloads, scraping, or private user data.

## 1. Local & Authorized P0 Assets

| Asset ID | Track | Local Path | Provenance & Revision | License / Terms | Rights Status | Redistribution / Privacy Rules |
|---|---|---|---|---|---|---|
| `d0_nacala_sample` | D0 Legacy | `data/public/nacala/{01.tif,01.geojson,LICENSE}` | `mosquito-risk/Nacala` commit `c48938260f1755089ac9510e500f5c93f8c465aa`; exact SHA-256 verified against `source.json` | `CC0-1.0` (verified in local `LICENSE` file for pinned sample; full archive NOT assumed CC0) | `APPROVED_LOCAL_OFFLINE` | Gitignored (`data/public/`). Historical replay ONLY; NOT fresh held-out test. No implicit fetch. |
| `d0_exeter_osm` | D0 Legacy | `sample_data/benchmark/osm_rooftop_pv_exeter.json` | OpenStreetMap Overpass snapshot retrieved 2026-10-31 (4 flat roofs) | `ODbL 1.0`, © OpenStreetMap contributors | `APPROVED_LOCAL_OFFLINE` | Attribution preserved. Historical location-agreement regression ONLY; no obstacles or true optima. |
| `d4_weather_hcmc` | D4 EnergyRef | `backend/tests/fixtures/weather_hcmc.json` | PVGIS TMY `PVGIS-ERA5 2005-2023`, HCMC (10.7769, 106.7009), 288 month-hour grid | EU JRC PVGIS public TMY output (attribution required; non-commercial/research use) | `APPROVED_LOCAL_OFFLINE` | Representative weather fixture ONLY; NOT metered actual generation. |
| `d1_roofsim_v1` | D1 RoofSimBench | `data/research/roofsim_v1/` (generated locally) | Deterministic synthetic generator (`numpy` PCG64, seed `20261206`) | Project-owned synthetic data (MIT/internal research) | `APPROVED_SYNTHETIC` | Gitignored (`data/research/`). Manifests/hashes locked in `docs/solaropt-research/`. Never mislabel as real rooftops. |
| `d2_georoof_promptbench_v1` | D2 PromptBench | `data/research/georoof_promptbench_v1/` (generated locally) | Deterministic synthetic renderer (`seed 20261207`), separate from segmenter | Project-owned synthetic data | `APPROVED_SYNTHETIC` | Gitignored (`data/research/`). Separate from real imagery metrics. |
| `d5_layoutstress_v1` | D5 Stress/Oracle | `data/research/roofsim_v1/oracle_small/` + edit sequences | Exact integer-mm small cases (`n <= 18`) + paired edit events | Project-owned synthetic data | `APPROVED_SYNTHETIC` | Independent of production solver/geometry code. |

## 2. Verified P1/P2 External Open Datasets & Pretrained Checkpoints (Used on Kaggle for `T08` & `T12`)

| Asset ID | Track | Source & Pinned Revision | License / Terms | Rights Status | Usage & Mandatory Caveats |
|---|---|---|---|---|---|
| `d2_dubai_mbrsc` | D2/D3 (`E08`, `E13`) | Kaggle `humansintheloop/semantic-segmentation-of-aerial-imagery` (MBRSC Dubai, `Tile 1..8`, Building class `#3C1098`) | **`CC0-1.0`** (Public Domain Dedication, verified on Kaggle dataset card) | `APPROVED_OPEN_CC0` | Strictly tile-grouped (`Tile 1..5` train / `Tile 6` val / `Tile 7..8` test in `E13`; 200 eligible instances across all 8 tiles in `E08`). Semantic building masks may merge touching roofs or omit partial bays (`Tile 6`). |
| `d3_massachusetts_buildings` | D3 (`E12`, `E13`) | Kaggle `balraj98/massachusetts-buildings-dataset` (Mnih 2013 academic benchmark; `137` train / `4` val / `10` held-out test `1500×1500` tiles) | MassGIS public aerial imagery + OpenStreetMap `ODbL 1.0` building footprints | `APPROVED_ACADEMIC_RESEARCH` | Used strictly for academic Task B research benchmarking (`E12`) and cross-city shift testing (`E13`); NOT redistributed in repo. 1 m/px footprint proxy only (not roof planes/pitch/openings). |
| `ckpt_sam21_hiera_tiny` | `T08` (`E03`/`E08`) | HuggingFace `facebook/sam2.1-hiera-tiny`, rev `de431c4043854a71d8101e17995dfe596bf101a5`, `model.safetensors` SHA-256 `48c14467...` (`31.44M`) | **`Apache-2.0`** | `APPROVED_OPEN_WEIGHTS` | Pretraining overlap with public aerial corpora unknown (explicitly disclosed). Weights NOT committed to repo. |
| `ckpt_slimsam_50` | `T08` (`E03`/`E08`) | HuggingFace `Zigeng/SlimSAM-uniform-50`, rev `d67c795ed0caaec7423d799da25cdeded48aac40`, `model.safetensors` SHA-256 `c6146291...` (`27.96M`) | **`Apache-2.0`** | `APPROVED_OPEN_WEIGHTS` | Pruned SAM ViT-B baseline; pretraining overlap unknown. Weights NOT committed to repo. |
| `ckpt_sam_vit_base` | `T08` (`E03`/`E08`) | HuggingFace `facebook/sam-vit-base`, rev `70c1a07f894ebb5b307fd9eaaee97b9dfc16068f`, `model.safetensors` SHA-256 `892c410e...` (`93.74M`) | **`Apache-2.0`** | `APPROVED_OPEN_WEIGHTS` | Reference SAM-1 ViT-Base arm; pretraining overlap unknown. Weights NOT committed to repo. |
| `ckpt_torchvision_backbones` | `T12` (`E12`/`E13`) | PyTorch `torchvision 0.26.0` `ResNet18_Weights.IMAGENET1K_V1` (`14.37M` U-Net) & `MobileNet_V3_Large_Weights.IMAGENET1K_V2` (`5.69M` U-Net) | **`BSD-3-Clause`** | `APPROVED_OPEN_WEIGHTS` | Exported trained FP32 ONNX weights (`21.70 MiB`) stored locally under gitignored `output/research/t12_kaggle_gpu/` with SHA-256 (`10276b41...` Mass, `5fb280a8...` Dubai). |

## 3. Permanently Blocked / Unacquired External Assets

| Candidate Asset | Track | Status | Reason / Blocker | Required Gate Before Acquisition |
|---|---|---|---|---|
| Nacala full archive (`train.zip` / `test.zip`) | D2/D3 | `BLOCKED_RIGHTS` | Only pinned `datasets/sample/test/01` verified CC0; full ERDA archive license & size not cleared | Owner explicit approval + per-artifact license verification |
| SpaceNet 1/2/4 Buildings | D2/D3 | `BLOCKED_RIGHTS` | Large AWS archives; CC BY-SA 4.0 share-alike terms & bounded subset not approved | Owner approval + explicit license review |
| Inria Aerial Image Labeling | D3 | `BLOCKED_RIGHTS` | Upstream site terms & redistribution unclear | Direct official terms verification + owner approval |
| Real customer rooftop photos / utility bills / inverter telemetry | D4 / `T12` Field Pilot | `BLOCKED_PRIVACY_CONSENT` | No written owner/customer consent, PII redaction, or calibrated ground-truth survey available | Explicit consent, PII redaction, physical calibration protocol |
| Google Maps / commercial satellite tiles | Any | `PROHIBITED` | Scraping/automated downloading violates terms of service | Permanently disallowed without commercial API license |
