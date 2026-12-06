# SolarOpt Research Edition — Final Comprehensive Technical Report (`P0 + P1 + P2`, `T00–T13`)

**Date:** 2026-12-06 | **Publication State:** `DRAFT_RESEARCH` | **Branch:** `research/p2-gpu-final` (on top of merged PR #69 `c6254a3`)  
**Compute Provenance (Explicitly Separated):**
- **Local CPU (`REAL_CPU`, 100% offline):** Intel Core i5-1135G7 (8 logical cores, 7.68 GiB RAM, Windows 10 AMD64, Python 3.11.8, ONNXRuntime `1.32.0`) — `E00–E02`, `E04–E07`, `E09–E11`, `F13/F14`, local ONNX FP32/INT8 parity & latency, full regression suite.
- **Cloud GPU (`REAL_GPU`, Kaggle Tesla T4):** NVIDIA Tesla T4 (CC 7.5, 14,911.7 MiB VRAM, CUDA `13.0`, PyTorch `2.11.0+cu130`, Torchvision `0.26.0+cu130`, ONNX `1.23.2`) — `T12` (`E12` Massachusetts Buildings + `E13` Dubai MBRSC geo-grouped + cross-city zero-shot shift + ONNX export).
- **Cloud CPU (`REAL_CPU`, Kaggle 4-vCPU Xeon):** PyTorch `2.11.0+cpu`, `transformers 5.20.2`, OpenCV `4.14.0`, Shapely `2.2.0` — `T08` (`E03` + `E08` matched 5-arm prompted CV comparison across Nacala, Dubai, and D2 synthetic).

> [!CAUTION]
> **Mandatory Safety, Privacy & Scientific Claim Boundaries:**
> 1. Every artifact and figure in this report is **`DRAFT_RESEARCH`** for algorithm evaluation and preliminary screening only. SolarOpt does **NOT** certify structural load capacity, fire safety (PCCC), electrical protection, regulatory compliance, real-world metered energy yield, or financial payback.
> 2. **Task A vs Task B Separation:** Prompted single-roof IoU (`E01`, `E02`, `E03`, `E08`) uses target bounding boxes and is **NEVER** comparable to zero-prompt full-scene semantic segmentation (`E12`, `E13`).
> 3. **Simulated & Proxy Disclaimers:** Oracle-click curves (`E03`) are **`SIMULATED_ORACLE_NOT_HUMAN_EFFORT`**; 8760h/`ModelChain`/3D ray-slab physics checks (`E11`) are **`SIMULATED_REFERENCE`**; Massachusetts Buildings uses 1 m/px OSM ODbL footprints (proxy, not high-res roof planes/openings).
> 4. **Field Pilot Remains Blocked:** The optional `T12` consented customer rooftop survey & metered inverter telemetry pilot remains **`NOT_RUN (BLOCKED_PRIVACY_CONSENT)`**.

---

## 1. Complete Experimental Matrix (`E00–E13`)

| Exp | Task | Scope & Evidence Kind | Primary Corpus & Exact Denominator | Headline Verified Result | Manifest SHA-256 (prefix) |
|---|---|---|---|---|---|
| **E00** | T02/T03 | Contracts, EXIF/GeoTIFF, Synthetic Data (`SYNTHETIC_REAL_ALGORITHM`) | `roofsim_v1` (64), `georoof_promptbench_v1` (26) | `<= 1e-12 px` affine roundtrip; AST-isolated integer-mm exact oracle | `f3277fe6` / `8acd208a` |
| **E01** | T07/F13 | Offline Historical Replay (`REPLAY`) | Nacala `test/01` (50 eligible, CC0-1.0) + Exeter OSM (4 roofs, ODbL) | Caught `−0.1556` production regression (`0.69461`); **`F13` fixed to `0.85093`** (`49/50`, `0` self-intersections); Exeter `0.3055` | `7293fb17` → `b9b8a3f0` |
| **E02** | T04/F13 | Prompt-Conditioned CV (`SYNTHETIC_REAL_ALGORITHM`) | D2 `georoof_promptbench_v1` (24 pos + 2 neg, 216 runs) | `A1_grabcut_f13` `GT_BOX` **`0.96086`** (24/24 `>=0.75`, HD95 `1.0 px`) vs `A0` `0.7503`; `JITTER_BOX` `0.5969` (3/48 fails) | `da66b323` → `609406de` |
| **E03** | **T08** | Prompt Sensitivity, Negatives & Oracle Clicks (`SYNTHETIC_REAL_ALGORITHM` + `SIMULATED_ORACLE_NOT_HUMAN_EFFORT`) | 5 arms × D2 (24 pos + 2 neg) + Oracle Clicks (Nacala 50 + D2 24) | `SAM2.1-Tiny` leads `GT_BOX` (`0.97495`), rejects empty controls via `pred_score=0.0008` (vs SAM1 `0.88–0.93`); all SAM arms collapse under `JITTER_HARD` (`0.16–0.19` < GrabCut `0.313`); 3 oracle clicks recover Nacala jitter `0.739→0.817` (`SAM2.1`) / `0.757→0.830` (`SlimSAM`) | `086dffe8` / `939f5133` |
| **E04** | T05 | Disjoint Single-Grid Sort vs CP-SAT (`SYNTHETIC_REAL_ALGORITHM`) | 48 D1 grids (46 feasible pairs) | Exact $O(n\log n)$ sort matches CP-SAT **`46/46`** at **`83.11×`** lower latency (`0.041` vs `3.408 ms`) | `c3525a16` |
| **E05** | T05 | Multi-Grid Conflict Graph (`SYNTHETIC_REAL_ALGORITHM`) | 12 exact small oracles (`n<=18`) + 44 paired D1 roofs (`top_k=3`) | CP-SAT **`12/12`** exact oracle (`0.00%` gap vs Greedy `5.04%`); **`+4.68%`** mean energy vs Greedy (`22/44` wins, 95% CI `[+2.24%, +7.32%]`, `32.1 ms`) | `37ed5837` |
| **E06** | T06 | Content-Addressed DAG Parity (`SYNTHETIC_REAL_ALGORITHM`) | 8 families × 5 edits (36 evals) | **`36/36` (100%) parity**; `metadata` `15.28×`, `budget` `13.97×`, `setback` `3.58×`, `obstacle_height` **`0.996×`** (proving node ratio ≠ speedup) | `5ad1fdb0` |
| **E07** | T06 | Minimal Repair Pareto (`SYNTHETIC_REAL_ALGORITHM`) | 20 edit scenarios × 9 arms/$\delta$ (180 evals, 0 parity errors) | 1-1 geometric matching raises eligible retention **`43.1% → 71.6%`** at `0.000%` regret ($\delta=0\%$) and **`76.2%`** at `0.019%` regret ($\delta=1\%$) | `1a4d8144` |
| **E08** | **T08** | Multi-Site Real Prompted CV (`REAL_CPU`, Kaggle Xeon) | **5 arms** × Nacala (`50` roofs) + **Dubai MBRSC (`200` roofs across 8 tiles, CC0-1.0)** | On Nacala `GT_BOX`: `GrabCut F13` (`0.85093`, `224 ms`) matches `SAM-ViT-B` (`0.85050`, `13.1 s`). **On Dubai concrete/sand urban roofs:** GrabCut collapses (`0.10641`, `50/200`), while **`SAM2.1-Tiny` reaches `0.61568`** (`200/200`, `Δ=+0.509`, 95% 8-tile CI `[+0.414, +0.581]`, `193/200` wins) | `086dffe8` / `939f5133` |
| **E09** | T09 | Robust Max-Min CP-SAT & `ASK_ENGINEER` (`SYNTHETIC_REAL_ALGORITHM`) | 4 exact robust oracles + 12 D1 roofs (`S_design=8` → unseen `S_heldout=12`) | `4/4` exact oracle parity; `R2_robust_maxmin` lifts fixed-layout held-out hard feasibility **`33.3% → 91.0%`** (`12/12` wins, `41.9 ms`) at `41.1%` price of robustness; illegal re-opt overstates by `+6.59%` mean / `+14.3%` max | `6e49bd4a` |
| **E10** | T10 | Space-Time `(tile, t)` Shadow Invalidation (`SYNTHETIC_REAL_ALGORITHM`) | 8 multi-obstacle roofs × 5 edits (40 checks) | **`40/40` (100%) bit-exact parity**; `obstacle_height_single` **`2.65×` med / `3.26×` tot** (`29.6%` voxels), `obstacle_remove` **`4.94×` / `7.78×`**; ported to production `energy.py` (`4.42×–8.66×`) | `8c18772a` |
| **E11** | T11/F14 | 8760h Physics, Timezone, `ModelChain` & 3D Ray-Slab (`SIMULATED_REFERENCE`) | 48 panel shadow probes (576 rays/panel) + HCMC & Exeter 8760h | `10 cm` raster **`0.142 pct-pts` MAE** vs 3D ray-slab; 12-day vs 8760h `<=0.192%`; `ModelChain` iso POA `-0.0016%`; caught & **`F14`-fixed Exeter dark-hour TZ bug (`6/9 → 0/9`, `41.84° → 0.00°`)** | `2d317691` → `fedbd6d5` |
| **E12** | **T12** | Full-Scene Semantic Building Seg — Task B (`REAL_GPU` Tesla T4 + `REAL_CPU` ONNX) | Massachusetts Buildings (`1,105` train / `36` val / `90` test across 10 tiles, 1 m/px OSM proxy) | **`MobileNetV3-Large U-Net` (`5.69M`, 2.5× smaller than ResNet18)** achieves highest fg IoU **`0.68946`** (Dice `0.81619`, 2-class mIoU `0.80391`, 10-tile CI `[0.652, 0.705]`, `0.0` empty FP, `12.6 ms` T4); ONNX FP32 local CPU: **`146.9 ms/tile`** (4t), **`100.0%`** mask agreement (`3.2e-5` max logit diff) | `f3eff0e3` |
| **E13** | **T12** | Geo-Grouped Dubai + Cross-City Zero-Shot Shift — Task B (`REAL_GPU` Tesla T4 + `REAL_CPU` ONNX) | Dubai `CC0-1.0` (`Tile 1..5` 225 train / `Tile 6` 36 val / `Tile 7..8` 315 test) + Nacala (`25` tiles zero-shot) | Frozen-backbone **`MobileNetV3 U-Net`** beats full fine-tuning on small geo-grouped Dubai (`0.63008` vs `0.62049`, `62.3 s`, `1,130 MiB` VRAM); **cross-city zero-shot collapses `−30` to `−55 pp`** (`Boston→Dubai 0.177`, `Boston→Nacala 0.283`, `Dubai→Boston 0.320`, `Dubai→Nacala 0.099`); dynamic INT8 ONNX is **`3–8×` slower** on x86 CPU and drops IoU → **FP32 selected, dynamic INT8 rejected** | `f3eff0e3` |

---

## 2. `T08` (`E03` + `E08`): Multi-Site Prompted CV & Foundation Model Comparison (Task A)

### 2.1 Protocol, Separation & Model Provenance
All five arms were evaluated on **identical deterministic image crops and SHA-256 seeded bounding boxes** (`GT_BOX` = gold bbox `+3 px`; `JITTER_BOX` = ±15% shift, 0.85–1.15× scale on real corpora; frozen `JITTER_MILD` ±10% and `JITTER_HARD` ±20% on D2). Multi-mask selection used **strictly model-predicted argmax IoU score** (never ground truth). Raw binary masks and `RETR_CCOMP` vectorized polygons (strict Shapely `is_valid`, **zero silent `buffer(0)`**) were scored separately. Fresh single-crop image encoder latency (`encoder_ms`) was separated from per-prompt decoder latency (`decoder_ms`).

| Arm ID | Model / Implementation | License | HF Revision / Source | Weights File & SHA-256 (prefix) | Params | Size |
|---|---|---|---|---|---:|---:|
| `A0_bbox_fill` | Non-model box fill | MIT | `run_t08_prompted_cv_gpu.py` | — | 0.00M | — |
| `A1_grabcut_f13` | Production OpenCV GrabCut post-F13 | Apache-2.0 | `backend/app/services/roof_extract.py` | — | 0.00M | — |
| `A3_sam21_tiny` | `facebook/sam2.1-hiera-tiny` | Apache-2.0 | `de431c4043854a71...` | `model.safetensors` (`48c14467...`) | 31.44M | 148.7 MiB |
| `A4_slimsam_50` | `Zigeng/SlimSAM-uniform-50` | Apache-2.0 | `d67c795ed0caaec7...` | `model.safetensors` (`c6146291...`) | 27.96M | 106.7 MiB |
| `A4_sam_vit_b` | `facebook/sam-vit-base` | Apache-2.0 | `70c1a07f894ebb5b...` | `model.safetensors` (`892c410e...`) | 93.74M | 357.6 MiB |

*Provenance disclosure:* Foundation models (`SAM2.1`, `SAM-ViT-B`, `SlimSAM-50`) were pretrained on SA-1B / SA-V; pretraining overlap with public aerial imagery is **unknown** and explicitly disclosed. Runs executed on Kaggle 4-vCPU Xeon (`REAL_CPU`, `torch 2.11.0+cpu`, `transformers 5.20.2`) after Kaggle free-tier Tesla T4 queue congestion persisted beyond our `kaggle-queued-recovery` timeout; `fp32_vs_fp16_parity_t4` is accordingly marked `SKIPPED_CPU_ONLY_FP32_EXACT`.

### 2.2 Track 1 (`E08_nacala`, 50 Eligible Real Roofs, `CC0-1.0`, Historical Replay) & Track 2 (`E08_dubai_real`, 200 Real Roofs Across 8 Geographic Tiles, `CC0-1.0`)

| Corpus & Protocol | Arm | Completed | Raw IoU | Vector IoU Mean (Med / P10) | `IoU>=0.75` | BF1@2px | HD95 (px) | Topo Valid | Enc / Dec Med (CPU ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Nacala `GT_BOX`** (n=50) | `A0_bbox_fill` | 50/50 | 0.70761 | 0.70761 (0.713 / 0.599) | 32.0% | 0.01989 | 23.18 | 100.0% | 0.0 / 0.39 |
| | **`A1_grabcut_f13`** | 49/50 | **0.85093** | **0.85093** (0.898 / **0.765**) | 90.0% | 0.45023 | 11.99 | **98.0%** | **0.0 / 224.3** |
| | `A3_sam21_tiny` | 50/50 | 0.84943 | 0.84969 (0.896 / 0.678) | 80.0% | **0.48377** | **10.30** | 92.0% | 3,634 / 107.2 |
| | `A4_slimsam_50` | 50/50 | 0.85055 | 0.84991 (0.879 / 0.750) | 90.0% | 0.44074 | 13.89 | 90.0% | 6,750 / 82.9 |
| | `A4_sam_vit_b` | 50/50 | 0.85069 | 0.85050 (0.876 / 0.760) | **92.0%** | 0.44585 | 13.21 | 88.0% | 13,065 / 83.3 |
| **Nacala `JITTER_BOX`** (n=100) | `A0_bbox_fill` | 100/100 | 0.62823 | 0.62823 (0.635 / 0.538) | 8.0% | 0.09471 | 38.60 | 100.0% | 0.0 / 0.39 |
| | `A1_grabcut_f13` | 94/100 | 0.70508 | 0.70508 (**0.783** / 0.393) | 56.0% | 0.30918 | **24.83** | **94.0%** | **0.0 / 286.2** |
| | `A3_sam21_tiny` | 100/100 | 0.68144 | 0.68492 (0.733 / 0.446) | 47.0% | 0.30340 | 38.14 | 71.0% | 3,634 / 112.3 |
| | `A4_slimsam_50` | 100/100 | 0.71228 | 0.71648 (0.759 / **0.527**) | 56.0% | 0.32359 | 33.68 | 80.0% | 6,745 / 84.7 |
| | **`A4_sam_vit_b`** | 100/100 | **0.71798** | **0.72156** (0.763 / 0.513) | 56.0% | **0.33544** | 30.57 | 82.0% | 13,055 / 83.4 |
| **Dubai `GT_BOX`** (n=200, 8 tiles) | `A0_bbox_fill` | 200/200 | 0.42566 | 0.42566 (0.411 / 0.300) | 1.0% | 0.00013 | 23.22 | 100.0% | 0.0 / 0.29 |
| | `A1_grabcut_f13` | **50/200** | 0.10641 | 0.10641 (0.000 / 0.000) | 4.0% | 0.07949 | 27.58 | 25.0% | 0.0 / 26.9 |
| | **`A3_sam21_tiny`** | **200/200** | **0.61118** | **0.61568** (**0.663** / 0.221) | **34.0%** | **0.51556** | **10.95** | 56.0% | **3,611 / 115.9** |
| | `A4_slimsam_50` | 200/200 | 0.60023 | 0.60334 (0.592 / 0.391) | 25.0% | 0.40836 | 15.40 | 64.0% | 6,683 / 82.5 |
| | `A4_sam_vit_b` | 200/200 | 0.60341 | 0.60763 (0.615 / **0.411**) | 22.0% | 0.41317 | 14.71 | 61.5% | 12,910 / 82.3 |
| **Dubai `JITTER_BOX`** (n=200, 8 tiles) | `A0_bbox_fill` | 200/200 | 0.39959 | 0.39959 (0.394 / 0.276) | 0.0% | 0.10878 | 25.17 | 100.0% | 0.0 / 0.28 |
| | `A1_grabcut_f13` | 47/200 | 0.09401 | 0.09401 (0.000 / 0.000) | 3.0% | 0.07024 | 29.72 | 23.5% | 0.0 / 26.5 |
| | `A3_sam21_tiny` | 200/200 | **0.53030** | 0.53160 (**0.592** / 0.101) | **19.0%** | **0.43862** | **14.08** | 53.0% | **3,611 / 108.3** |
| | `A4_slimsam_50` | 200/200 | 0.52445 | 0.52816 (0.524 / 0.317) | 11.0% | 0.35560 | 19.29 | 60.5% | 6,685 / 83.0 |
| | **`A4_sam_vit_b`** | 200/200 | 0.52876 | **0.53260** (0.531 / **0.322**) | 10.0% | 0.36254 | 18.68 | 66.5% | 12,912 / 82.3 |

**Key Empirical Insights (Backed by Visual Overlay Inspection & Paired 8-Tile Cluster Bootstrap):**
1. **High-Contrast Color Roofs (Nacala) vs Low-Contrast Concrete/Sand Urban Roofs (Dubai):** On Nacala, post-F13 CPU GrabCut (`0.85093`, `224 ms`) matches all three SAM foundation models (`0.8497–0.8505`) at **16×–58× lower latency** and higher valid-polygon rate (`98%`). Conversely, on Dubai's sand-colored concrete buildings surrounded by concrete roads/sand (`dubai_worst_grabcut.png`), GrabCut's color GMM collapses to empty on **`150/200` roofs** (`128` empty-mask + `22` too-small; even the `50` completed roofs average only `0.42565`, matching `A0_bbox_fill`), whereas **`SAM2.1-Hiera-Tiny` beats GrabCut by `+0.50927` IoU** (8-tile paired cluster-bootstrap 95% CI **`[+0.41406, +0.58081]`**, winning **`193/200`** roofs; on `JITTER_BOX`: **`+0.43759`**, 95% CI **`[+0.35904, +0.50249]`**, **`187/200`** wins), achieving the best boundary accuracy (`BF1@2px = 0.51556`, `HD95 = 10.95 px`) at **3.5× faster CPU inference than SAM-ViT-Base**.
2. **Dubai `Tile 6` Label-Noise Discovery (Cold-Eyed Visual Audit):** Per-tile `SAM2.1-Tiny` vector IoU is `0.60–0.72` on 7 of 8 Dubai tiles (`tile_1=0.710`, `tile_2=0.716`, `tile_3=0.599`, `tile_4=0.629`, `tile_5=0.681`, `tile_7=0.642`, `tile_8=0.631`) but drops to **`0.317` on `tile_6`**. Visual inspection of `dubai_median_sam21.png` revealed partially unlabeled white warehouse bays inside `Tile 6`'s CC0 building mask — both GrabCut and SAM2.1 correctly trace the full warehouse roof while the CC0 label omits several bays.
3. **Strict Topology Audit on Neural Masks:** Raw vs vector IoU is nearly identical (`0.6112` vs `0.6157` on Dubai), yet `topology_valid` is only `53–66.5%` on Dubai for all three neural arms because 1-pixel diagonal pinches in raw raster masks cause `cv2.findContours` bowtie rings when silent `buffer(0)` is forbidden. Any future production neural integration MUST enforce morphological pinch-cleaning + valid-ring verification prior to layout ingestion.

### 2.3 Track 3 & Track 4 (`E03`): Prompt Sensitivity, Negative-Control Calibration & Simulated Oracle Clicks

| D2 Synthetic Protocol (n=24 pos) | `A0_bbox_fill` | `A1_grabcut_f13` | `A3_sam21_tiny` | `A4_slimsam_50` | `A4_sam_vit_b` |
|---|---:|---:|---:|---:|---:|
| `GT_BOX` Vector IoU (`>=0.75` rate) | 0.76157 (54.2%) | 0.96086 (100%) | **0.97495** (100%) | 0.95749 (100%) | 0.96145 (100%) |
| `JITTER_MILD` (±10%) Vector IoU | 0.59860 (0.0%) | 0.88034 (83.3%) | 0.84625 (87.5%) | **0.90252** (95.8%) | 0.88498 (91.7%) |
| **`JITTER_HARD` (±20%) Vector IoU** *(Negative Result)* | **0.41003** | **0.31345** (21/24) | 0.18685 (med 0.004) | 0.15953 (med 0.002) | 0.17493 (med 0.003) |
| **Negative Controls (`gp_neg_01`, `gp_neg_02`, no roof)** | `0/2` empty (`fp=0.25`) | **`2/2` empty (`fp=0.00`)** | `0/2` raw (`fp=0.135`), **`pred_score=0.0008`** | `0/2` (`fp=0.109`), `pred_score=0.881` | `0/2` (`fp=0.194`), `pred_score=0.921` |

- **Calibration Breakthrough (`SAM2.1` vs `SAM1`):** On empty negative images, `SAM-ViT-B` (`0.915–0.927`) and `SlimSAM-50` (`0.876–0.887`) hallucinate roofs with dangerously high confidence scores. By contrast, `SAM2.1-Hiera-Tiny` emits **`pred_score = 0.0008`** on both negatives versus `min = 0.4090` (Dubai), `min = 0.7894` (Nacala), and `min = 0.9682` (D2) on positive roofs — achieving **100% linear separability** with a simple confidence gate (e.g., `pred_score >= 0.25`).
- **Severe Box Misalignment Failure (`JITTER_HARD`):** When a box slices deeply across a roof and mostly encloses background, all three SAM models lock onto the enclosed background patch (`median IoU ~ 0.002–0.004`, `SAM2.1 - GrabCut = -0.12660`, 95% CI `[-0.22798, -0.01453]`, losing `17/24`), proving that box-only neural prompting is fragile without interactive clicks.
- **Simulated Oracle-Click Recovery (`SIMULATED_ORACLE_NOT_HUMAN_EFFORT`, cached image embedding, `~83–112 ms/click` CPU):**

| Corpus | Arm | `k=0` (Jitter Box) | `k=1` Click | `k=3` Clicks | `k=5` Clicks | Interactive Gain (`0→3` clicks) |
|---|---|---:|---:|---:|---:|---:|
| **Nacala (50 real roofs)** | `A1_grabcut_f13` | 0.72924 (66%) | 0.74539 (70%) | 0.75576 (72%) | 0.73816 (68%) | +0.0265 (saturates / degrades at `k=5`) |
| | `A3_sam21_tiny` | 0.73904 (58%) | 0.77626 (68%) | 0.81664 (80%) | **0.82839 (82%)** | **+0.0776** (monotonic through `k=5`) |
| | `A4_slimsam_50` | 0.75680 (56%) | 0.79823 (70%) | 0.83041 (**86%**) | 0.83349 (82%) | **+0.0736** |
| | `A4_sam_vit_b` | 0.76416 (56%) | 0.80112 (66%) | **0.83840** (84%) | 0.82556 (72%) | **+0.0742** |
| **D2 Synthetic (24 roofs)** | `A1_grabcut_f13` | 0.70622 (58%) | 0.72986 (58%) | 0.72395 (58%) | 0.69059 (54%) | +0.0177 (stalls) |
| | `A3_sam21_tiny` | 0.73190 (67%) | 0.84549 (71%) | 0.87736 (83%) | 0.90233 (88%) | **+0.1455** |
| | `A4_slimsam_50` | 0.79685 (79%) | 0.89263 (96%) | 0.96205 (100%) | **0.96449 (100%)** | **+0.1652** |
| | `A4_sam_vit_b` | 0.80459 (83%) | 0.89198 (96%) | **0.97369 (100%)** | 0.96413 (100%) | **+0.1691** |

---

## 3. `T12` (`E12` + `E13`): Full-Scene Semantic Building Segmentation (Task B), Cross-Domain Shift & Local CPU ONNX Parity

> [!IMPORTANT]
> **Task B Notice:** Models below operate on raw `512×512` aerial tiles with **zero user prompts**. Never compare Task B foreground IoU directly against Task A prompted single-roof IoU. All training ran on a real **NVIDIA Tesla T4 GPU** (`14,911.7 MiB VRAM`, CUDA `13.0`, PyTorch `2.11.0+cu130`, `manifest_sha = f3eff0e3...`), and all ONNXRuntime CPU parity/latency/quantization tests ran on the **local Windows Intel i5-1135G7 CPU** (`local_onnx_cpu_benchmark.json`).

### 3.1 `E12` Massachusetts Buildings (`1,105` Train / `36` Val / `90` Held-Out Test Across `10` Tiles, 1 m/px OSM Footprint Proxy)

| Arm | Seed | Params (Trainable) | Train Time / Peak VRAM (T4) | Dev Thr | Test fg IoU (95% Tile CI) | Test Dice / 2-Class mIoU | Empty FP | T4 Latency (`512²`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `B0_threshold_morph` | — | 0.00M | — | — | 0.19309 `[0.170, 0.209]` | 0.32368 / 0.42012 | 0.02257 | — |
| `B1a_unet_scratch` | 42 | 1.10M (1.10M) | 1,014.6 s / 2,841 MiB | 0.50 | 0.67985 `[0.647, 0.694]` | 0.80942 / 0.79813 | 0.00000 | 19.14 ms |
| `B1b_unet_resnet18_frozen` | 42 | 14.37M (3.19M) | 493.8 s / 1,760 MiB | 0.40 | 0.65961 `[0.632, 0.672]` | 0.79490 / 0.78409 | 0.00000 | 15.18 ms |
| `B1b_unet_resnet18_ft` | 42 | 14.37M (14.37M) | 623.7 s / 2,250 MiB | 0.45 | 0.68672 `[0.651, 0.700]` | 0.81426 / 0.80150 | 0.00000 | 14.51 ms |
| **`B1c_unet_mobilenetv3_ft`** | **42** | **5.69M (5.69M)** | **454.8 s / 2,019 MiB** | **0.45** | **`0.68946` `[0.652, 0.705]`** | **`0.81619` / `0.80391`** | **0.00000** | **12.63 ms** |
| `B1c_unet_mobilenetv3_ft` | 2026 | 5.69M (5.69M) | 324.3 s / 2,019 MiB | 0.45 | 0.67583 `[0.639, 0.691]` | 0.80656 / 0.79411 | 0.00000 | 11.03 ms |

### 3.2 `E13` Dubai MBRSC Geo-Grouped Split (`CC0-1.0`, `Tile 1..5` 225 Train / `Tile 6` 36 Val / `Tile 7..8` 315 Held-Out Test)

| Arm | Seed | Train Time / VRAM (T4) | Test fg IoU (`Tile 7` / `Tile 8`) | Test Dice / 2-Class mIoU | Empty Patch FP (n=85) | T4 Latency |
|---|---:|---:|---:|---:|---:|---:|
| `B0_threshold_morph` | — | — | 0.12197 (`0.084` / `0.183`) | 0.21743 / 0.19830 | 0.90061 | — |
| `B1a_unet_scratch` | 42 | 288.6 s / 2,841 MiB | 0.56621 (`0.491` / `0.619`) | 0.72303 / 0.72914 | 0.00342 | 16.97 ms |
| **`B1c_unet_mobilenetv3_frozen`** | **42** | **62.3 s / 1,130 MiB** | **`0.63008` (`0.614` / `0.640`)** | **`0.77307` / `0.77934`** | **0.00210** | 9.01 ms |
| `B1c_unet_mobilenetv3_ft` | 42 | 141.8 s / 2,019 MiB | 0.62049 (`0.611` / `0.627`) | 0.76581 / 0.77443 | 0.00327 | 8.47 ms |
| `B1c_unet_mobilenetv3_ft` | 2026 | 82.5 s / 2,019 MiB | 0.61316 (`0.579` / `0.634`) | 0.76020 / 0.77090 | 0.00244 | 8.36 ms |

*Regularization insight:* On a small geographically grouped corpus (`225` train patches across 5 Dubai tiles), freezing the ImageNet-pretrained `MobileNetV3-Large` encoder (`B1c_frozen`) generalized **better** to unseen tiles `7..8` than end-to-end fine-tuning (`0.63008` vs `0.62049 / 0.61316`) while using **2.3× less training time and 44% less VRAM**.

### 3.3 `E13` Cross-Domain Zero-Shot Geographic Shift Matrix (Boston ↔ Dubai ↔ Nacala `CC0-1.0`)

| Source Model → Unseen Target City | Target Tiles / Patches | Pooled fg IoU | Precision / Recall | Drop vs In-Domain |
|---|---:|---:|---:|---:|
| Boston `MobileNetV3-FT` → **Dubai Test (`Tile 7..8`)** | 2 / 315 | **0.17652** | 0.5036 / 0.2137 | **−0.5129** (vs 0.6895 Boston) |
| Boston `ResNet18-FT` → **Dubai Test (`Tile 7..8`)** | 2 / 315 | **0.13535** | 0.1485 / 0.6043 | **−0.5514** (`0.829` empty FP!) |
| Boston `MobileNetV3-FT` → **Nacala `test/01` (`CC0-1.0`)** | 1 / 25 | **0.28254** | 0.5532 / 0.3661 | **−0.4069** |
| Dubai `MobileNetV3-FT` → **Boston Test (10 tiles)** | 10 / 90 | **0.32040** | 0.4239 / 0.5676 | **−0.3001** (per-tile `0.218–0.443`) |
| Dubai `MobileNetV3-FT` → **Nacala `test/01` (`CC0-1.0`)** | 1 / 25 | **0.09925** | 0.2940 / 0.1303 | **−0.5212** |

**Architectural Takeaway:** Single-city semantic U-Nets lose **30 to 55 percentage points of IoU** under cross-continent shift (architecture style, ground resolution, arid vs temperate background). By contrast, zero-shot prompted `SAM2.1-Tiny` achieves `0.850` on Nacala and `0.616` on Dubai with zero city-specific training — strongly validating SolarOpt's **human-in-the-loop prompted confirmation workflow** over fully automatic single-city semantic segmentation.

### 3.4 Local Windows CPU ONNXRuntime Parity & Dynamic INT8 Quantization Benchmark
Measured on local **Intel Core i5-1135G7 (8 logical cores, Windows 10, ONNXRuntime `1.32.0`)** against PyTorch FP32 reference logits on 6 held-out `512×512` tiles per model:

| Model & Precision (`512×512`) | Size (MiB) | SHA-256 (prefix) | Max `|Δlogit|` | Min Mask Agreement | `ΔIoU` vs PT FP32 | Median / P95 (ms, 4t) | Median (1t) | Peak RSS (MiB) | Decision |
|---|---:|---|---:|---:|---:|---:|---:|---:|---|
| **`unet_mobilenetv3_mass_fp32.onnx`** | 21.695 | `10276b41` | **`3.2e-5`** | **`1.000000`** | **`0.000000`** | **`146.88 / 148.70`** | 276.12 | 291.46 | **KEEP (Exact)** |
| `unet_mobilenetv3_mass_int8_dyn.onnx` | 5.646 | `337fcaee` | `3.544867` | `0.989182` | `-0.002928` | `1,199.62 / 2,200.55` | — | 219.91 | **REJECT (8.2× slower!)** |
| **`unet_mobilenetv3_dubai_fp32.onnx`** | 21.695 | `5fb280a8` | **`7.5e-5`** | **`1.000000`** | **`0.000000`** | **`132.67 / 145.58`** | 239.88 | 263.74 | **KEEP (Exact)** |
| `unet_mobilenetv3_dubai_int8_dyn.onnx` | 5.646 | `846b6ab5` | `6.362150` | `0.972122` | `-0.011836` | `406.10 / 435.18` | — | 275.38 | **REJECT (3.1× slower + IoU drop)** |

---

## 4. Consolidated Optimization, Robustness, Incremental Caching & Production Integration (`E04–E07`, `E09–E11`)

All P0/P1 core research findings and verified production Studio integrations (merged via PR #69 at `c6254a3`) remain fully intact and regression-verified:
1. **Finite Combinatorial Optimization (`E04`, `E05`):** Exact $O(n\log n)$ sort matches CP-SAT **`46/46`** at **`83.11×`** lower latency on single conflict-free uniform-cost grids (`E04`), whereas lifting to a multi-grid conflict graph (`top_k=3`, `E05`) allows CP-SAT to achieve **`12/12`** exact agreement with an AST-isolated pure integer-mm oracle (`0.00%` gap vs Greedy `5.04%`) and **`+4.68%` mean energy gain over Greedy** on 44 paired D1 roofs (95% CI `[+2.24%, +7.32%]`, `22/44` wins, `32.1 ms` median).
2. **Robust Max-Min Optimization & Studio `RobustAuditPanel` (`E09`, `PROD-T09`):** `R2_robust_maxmin` (`4/4` exact robust oracle parity) raised unseen held-out (`S_heldout=12`) fixed-layout hard feasibility from **`33.3%` to `91.0%`** (`12/12` roofs, `41.9 ms`) at `41.1%` nominal price of robustness, while exposing illegal per-scenario re-optimization bias (`+6.59%` mean / `+14.3%` max). Deployed in Studio via `stress.py` witness-backed `ASK_ENGINEER`, opt-in `POST /api/design/robust-audit` (behind CSRF, `BoundedSemaphore`, `ProjectQuota`, `10k`-slot DoS guard), and Step 4 `RobustAuditPanel.tsx` (stale-key invalidation, async race guard, apply-to-canvas roundtrip verified into `/api/design/evaluate`).
3. **Conservative Space-Time Shadow Invalidation & 1-1 Minimal Repair (`E06`, `E07`, `E10`, `F05`, `PROD-T10`):** Replaced node-level DAG bottleneck on `obstacle_height` (`0.996×` in `E06`) with per-instant `(tile, t)` dirty-union space-time shadow invalidation (`40/40` bit-exact parity, `29.6%` voxels touched, `2.65×–4.94×` median / `3.26×–7.78×` total speedup in `E10`). Ported directly into `energy.shade_series` (`maxsize=2`, measured **`4.42×`** on height edits and **`8.66×`** on obstacle removal). Deployed 1-1 geometric matching (`F05`) into `layout_search.py`, `optimizer.py`, and `uncertainty.py` (lifting eligible retention `43.1% → 71.6%` at `0.000%` energy regret in `E07`).
4. **Physics Fidelity & Global Timezone Fix (`E11`, `F14`, `F08b`):** Independent 576-ray/panel 3D Kay-Kajiya ray-AABB slab verifier validated SolarOpt's `10 cm` raster at **`0.1418 pct-pts` MAE** (`379.6 ms`). Fixed legacy hardcoded `Asia/Ho_Chi_Minh` timezone across `energy.py`, `weather.py`, and `geometry.py` (`F14`), cutting Exeter UK `CHECK_HOURS` dark-instant errors from **`6/9` to `0/9`** (`41.84° → 0.00°` altitude MAE) while keeping Vietnam `UTC+7` bit-identical. Tightened production `verifier.py` tolerances (`F08b`).

---

## 5. Honest Negative Results & Failure Modes Register

| # | Experiment | Verified Negative / Counter-Intuitive Result | Engineering Implication |
|---|---|---|---|
| 1 | `E01` (pre-F13) | Unverified visual tuning (`c1de1b7`/`2a7f273`) silently broke Nacala CV by **`−0.1556` IoU** (`0.850 → 0.695`). | Mandatory offline CV regression gate on every `roof_extract.py` edit (fixed by `F13` to `0.85093`). |
| 2 | `E04` | CP-SAT adds **`0.00%`** objective value on a single disjoint uniform-cost grid while running **`83×` slower** than sort. | Use CP-SAT only when genuine cross-grid conflicts, multi-scenario coupling, or retention constraints exist. |
| 3 | `E06` | Identical BFS node ratio (`0.8333`) yielded **`3.58×`** speedup (`setback`) vs **`0.996×`** (`obstacle_height`). | Never estimate wall-clock speedup from dependency graph node ratios; profile and invalidate at `(tile, t)` granularity (`E10`). |
| 4 | `E08` (Dubai) | Color-based `GrabCut F13` collapses on **`150/200`** concrete/sand urban roofs (`0.106` mean IoU), despite matching SAM on Nacala (`0.851`). | Low-contrast concrete roofs require a neural prompted segmenter (`SAM2.1-Tiny`) as optional fallback when GrabCut fails or confidence is low. |
| 5 | `E03` (`JITTER_HARD` & Negatives) | All three SAM models collapse below GrabCut (`0.16–0.19` vs `0.313`) when a box severely slices a roof; SAM-1 (`ViT-B`/`SlimSAM`) hallucinates on empty boxes with `0.88–0.93` confidence. | Never trust single-shot box prompts blindly; enforce `SAM2.1` confidence gating (`pred_score >= 0.25`) + interactive click refinement + human visual overlay approval. |
| 6 | `E13` (Cross-City Shift) | Single-city semantic U-Nets lose **`−30` to `−55 pp`** IoU across continents (`Boston ↔ Dubai ↔ Nacala`). | Reject unadapted single-city full-scene auto-segmentation as a standalone product feature; keep human-prompted workflow primary. |
| 7 | `T12` (ONNX INT8) | Uncalibrated dynamic INT8 quantization (`ConvInteger` fallback on x86 CPU) ran **`3.1×–8.2×` SLOWER** than FP32 while reducing IoU (`−0.003` to `−0.012`). | Ship FP32 ONNX (`133–147 ms/tile`, `100%` exact parity) unless static calibrated QDQ INT8 is benchmarked on target AVX-512/VNNI hardware. |

---

## 6. `T13` Local Adoption & Release Decision

| Component / Candidate | Decision | Concrete Evidence & Conditions |
|---|---|---|
| `F13` (`roof_extract.py`), `F14` (longitude TZ), `F05` (1-1 matching), `F08b` (`verifier.py`), `T10` space-time shadow cache, `T09` `ASK_ENGINEER` + `RobustAuditPanel` | **ADOPTED IN PRODUCTION (`main` PR #69)** | Verified `0 CRITICAL / 0 HIGH`, `478/478` backend + `93/93` frontend tests + CI green. |
| `A3_sam21_tiny` (`facebook/sam2.1-hiera-tiny`, Apache-2.0, `31.4M`) | **APPROVE AS OPT-IN RESEARCH / FUTURE SERVER-GPU OR ASYNC-CPU FALLBACK** | Best real multi-site prompted model (`0.616` Dubai, `+0.509` over GrabCut; `0.850` Nacala; `0.0008` negative-control separation; `107–116 ms` per click once encoded). **Conditions before Studio production UI wiring:** (a) add `pred_score >= 0.25` empty-rejection gate, (b) add morphological pinch-safe topology guard to raise Dubai `topo_valid` from `56%` to `>=98%`, (c) serve behind explicit GPU/async timeout budget (`3.6 s` CPU encoder). |
| `B1c_unet_mobilenetv3` ONNX FP32 (`21.7 MiB`, `133–147 ms` local CPU) | **KEEP IN RESEARCH LAB / OPTIONAL ROUGH CANDIDATE DETECTOR ONLY** | Exact `100.0%` CPU parity (`3.2–7.5e-5` max logit diff), strong in-domain Task B (`0.689` Boston / `0.630` Dubai), but severe cross-city domain shift (`0.10–0.32`). Must NOT replace engineer-confirmed roof tracing without target-region fine-tuning. |
| Dynamic INT8 ONNX (`*_int8_dyn.onnx`) | **REJECTED** | `3.1×–8.2×` slower on x86 CPU and degrades accuracy. |
| Authorized Field Survey & Metered Inverter Pilot (`T12` Track 2) | **DEFERRED (`BLOCKED_PRIVACY_CONSENT`)** | Requires explicit owner/customer written consent, PII redaction, physical tape/laser ground-truth survey (`<= 2 cm`), and >= 12 months calibrated inverter metering before any real-yield calibration claim can be made. |
