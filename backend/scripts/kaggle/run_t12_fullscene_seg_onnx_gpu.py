"""SolarOpt T12 GPU Training, Cross-Domain Shift & ONNX Export (E12 & E13).

Runs on Kaggle Tesla T4 GPU (CUDA CC 7.5) following SOLAROPT_RESEARCH_TECHNICAL_SPEC.md §14:
- Task B ONLY (Full-Scene Semantic Building/Roof Segmentation, ZERO prompts/GT boxes).
- Strictly geo-grouped / tile-grouped splits (NEVER random patches across overlapping tiles):
    1. E12 Massachusetts Buildings (MassGIS + OSM ODbL, 1m/px footprint proxy):
       137 train / 4 dev / 10 held-out test full 1500x1500 tiles -> 512x512 crops strictly within split.
    2. E13 Dubai MBRSC Aerial Imagery (CC0-1.0, 8 geographic tiles):
       Tile 1..5 train / Tile 6 dev / Tile 7..8 held-out test.
    3. E13 Zero-Shot Cross-Domain Evaluation:
       Boston <-> Dubai <-> Nacala test/01 (CC0-1.0, Mozambique, never trained on).
- Controlled ablation under matched loss (BCEWithLogits + SoftDice), AdamW, T4 FP16 AMP, and train-only aug:
    B0_threshold_morph vs B1a_unet_scratch vs B1b_unet_resnet18_ft vs B1b_unet_resnet18_frozen
    vs B1c_unet_mobilenetv3_ft (2 seeds: 42 & 2026).
- Exports lightweight MobileNetV3 U-Net to ONNX FP32 (opset 17) + parity tensors for local CPU ONNXRuntime.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import platform
import random
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import cv2
import numpy as np
from PIL import Image


def _ensure_deps() -> None:
    pkgs = []
    for mod, spec in [("tifffile", "tifffile>=2024.0"), ("onnx", "onnx>=1.16.0"), ("onnxruntime", "onnxruntime>=1.19.0"), ("onnxscript", "onnxscript")]:
        try:
            __import__(mod)
        except ImportError:
            pkgs.append(spec)
    if pkgs:
        print(f"[T12] Installing packages: {pkgs}", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", *pkgs])


_ensure_deps()

import onnx
import onnxruntime as ort
import tifffile
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
import torchvision
from torchvision.models import (
    MobileNet_V3_Large_Weights,
    ResNet18_Weights,
    mobilenet_v3_large,
    resnet18,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def find_input_file(roots: list[Path], filename: str) -> Path:
    for r in roots:
        if not r.exists():
            continue
        hits = list(r.rglob(filename))
        if hits:
            return sorted(hits)[0]
    raise FileNotFoundError(f"Could not locate {filename} under {[str(r) for r in roots]}")


# ---------------------------------------------------------------------------
# Compact, Self-Contained Architectures (Scratch U-Net, ResNet18 U-Net, MobileNetV3 U-Net)
# ---------------------------------------------------------------------------
class ConvBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(in_ch, out_ch, 3, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_ch, out_ch, 3, padding=1, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class SimpleUNetScratch(nn.Module):
    """4-level compact scratch U-Net (~1.94M params), no pretraining."""

    def __init__(self, base: int = 24):
        super().__init__()
        self.enc1 = ConvBlock(3, base)
        self.enc2 = ConvBlock(base, base * 2)
        self.enc3 = ConvBlock(base * 2, base * 4)
        self.enc4 = ConvBlock(base * 4, base * 8)
        self.pool = nn.MaxPool2d(2)
        self.up3 = ConvBlock(base * 8 + base * 4, base * 4)
        self.up2 = ConvBlock(base * 4 + base * 2, base * 2)
        self.up1 = ConvBlock(base * 2 + base, base)
        self.head = nn.Conv2d(base, 1, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        e1 = self.enc1(x)
        e2 = self.enc2(self.pool(e1))
        e3 = self.enc3(self.pool(e2))
        b = self.enc4(self.pool(e3))
        d3 = self.up3(torch.cat([F.interpolate(b, size=e3.shape[-2:], mode="bilinear", align_corners=False), e3], dim=1))
        d2 = self.up2(torch.cat([F.interpolate(d3, size=e2.shape[-2:], mode="bilinear", align_corners=False), e2], dim=1))
        d1 = self.up1(torch.cat([F.interpolate(d2, size=e1.shape[-2:], mode="bilinear", align_corners=False), e1], dim=1))
        return self.head(d1)


class ResNet18UNet(nn.Module):
    """U-Net with ImageNet-pretrained ResNet18 encoder (torchvision BSD-3-Clause)."""

    def __init__(self, pretrained: bool = True, freeze_encoder: bool = False):
        super().__init__()
        backbone = resnet18(weights=ResNet18_Weights.IMAGENET1K_V1 if pretrained else None)
        self.stem = nn.Sequential(backbone.conv1, backbone.bn1, backbone.relu)  # 64, /2
        self.maxpool = backbone.maxpool
        self.layer1 = backbone.layer1  # 64, /4
        self.layer2 = backbone.layer2  # 128, /8
        self.layer3 = backbone.layer3  # 256, /16
        self.layer4 = backbone.layer4  # 512, /32
        self.encoder_modules = [self.stem, self.layer1, self.layer2, self.layer3, self.layer4]
        if freeze_encoder:
            for m in self.encoder_modules:
                for p in m.parameters():
                    p.requires_grad = False

        self.dec4 = ConvBlock(512 + 256, 256)
        self.dec3 = ConvBlock(256 + 128, 128)
        self.dec2 = ConvBlock(128 + 64, 64)
        self.dec1 = ConvBlock(64 + 64, 48)
        self.head = nn.Sequential(
            nn.Conv2d(48, 32, 3, padding=1, bias=False),
            nn.BatchNorm2d(32),
            nn.ReLU(inplace=True),
            nn.Conv2d(32, 1, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h, w = x.shape[-2:]
        s0 = self.stem(x)
        s1 = self.layer1(self.maxpool(s0))
        s2 = self.layer2(s1)
        s3 = self.layer3(s2)
        s4 = self.layer4(s3)
        d4 = self.dec4(torch.cat([F.interpolate(s4, size=s3.shape[-2:], mode="bilinear", align_corners=False), s3], dim=1))
        d3 = self.dec3(torch.cat([F.interpolate(d4, size=s2.shape[-2:], mode="bilinear", align_corners=False), s2], dim=1))
        d2 = self.dec2(torch.cat([F.interpolate(d3, size=s1.shape[-2:], mode="bilinear", align_corners=False), s1], dim=1))
        d1 = self.dec1(torch.cat([F.interpolate(d2, size=s0.shape[-2:], mode="bilinear", align_corners=False), s0], dim=1))
        out = F.interpolate(d1, size=(h, w), mode="bilinear", align_corners=False)
        return self.head(out)


class MobileNetV3UNet(nn.Module):
    """Lightweight U-Net with ImageNet-pretrained MobileNetV3-Large encoder (BSD-3-Clause, ONNX CPU friendly)."""

    def __init__(self, pretrained: bool = True, freeze_encoder: bool = False):
        super().__init__()
        feats = mobilenet_v3_large(weights=MobileNet_V3_Large_Weights.IMAGENET1K_V1 if pretrained else None).features
        # Exact MobileNetV3-Large feature taps: /2 (ch 16), /4 (ch 24), /8 (ch 40), /16 (ch 112), /32 (ch 960)
        self.stage1 = feats[:2]     # /2, 16
        self.stage2 = feats[2:4]    # /4, 24
        self.stage3 = feats[4:7]    # /8, 40
        self.stage4 = feats[7:13]   # /16, 112
        self.stage5 = feats[13:]    # /32, 960
        if freeze_encoder:
            for m in (self.stage1, self.stage2, self.stage3, self.stage4, self.stage5):
                for p in m.parameters():
                    p.requires_grad = False

        self.bot = ConvBlock(960, 192)
        self.dec4 = ConvBlock(192 + 112, 128)
        self.dec3 = ConvBlock(128 + 40, 64)
        self.dec2 = ConvBlock(64 + 24, 48)
        self.dec1 = ConvBlock(48 + 16, 32)
        self.head = nn.Sequential(
            nn.Conv2d(32, 24, 3, padding=1, bias=False),
            nn.BatchNorm2d(24),
            nn.ReLU(inplace=True),
            nn.Conv2d(24, 1, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h, w = x.shape[-2:]
        s1 = self.stage1(x)
        s2 = self.stage2(s1)
        s3 = self.stage3(s2)
        s4 = self.stage4(s3)
        s5 = self.bot(self.stage5(s4))
        d4 = self.dec4(torch.cat([F.interpolate(s5, size=s4.shape[-2:], mode="bilinear", align_corners=False), s4], dim=1))
        d3 = self.dec3(torch.cat([F.interpolate(d4, size=s3.shape[-2:], mode="bilinear", align_corners=False), s3], dim=1))
        d2 = self.dec2(torch.cat([F.interpolate(d3, size=s2.shape[-2:], mode="bilinear", align_corners=False), s2], dim=1))
        d1 = self.dec1(torch.cat([F.interpolate(d2, size=s1.shape[-2:], mode="bilinear", align_corners=False), s1], dim=1))
        out = F.interpolate(d1, size=(h, w), mode="bilinear", align_corners=False)
        return self.head(out)


# ---------------------------------------------------------------------------
# Tile Dataset Preparation (Strictly Inside Pre-Grouped Spatial Splits)
# ---------------------------------------------------------------------------
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)


def crop_positions(length: int, tile: int = 512) -> list[int]:
    if length <= tile:
        return [0]
    n = math.ceil(length / tile)
    if n == 1:
        return [0]
    return [int(round(i * (length - tile) / (n - 1))) for i in range(n)]


def extract_512_patches(
    rgb: np.ndarray,
    mask: np.ndarray,
    tile_id: str,
    group_id: str,
    tile_size: int = 512,
    max_patches: int | None = None,
) -> list[dict[str, Any]]:
    h, w = rgb.shape[:2]
    if h < tile_size or w < tile_size:
        pad_h = max(0, tile_size - h)
        pad_w = max(0, tile_size - w)
        rgb = np.pad(rgb, ((0, pad_h), (0, pad_w), (0, 0)), mode="reflect")
        mask = np.pad(mask, ((0, pad_h), (0, pad_w)), mode="constant", constant_values=0)
        h, w = rgb.shape[:2]

    ys = crop_positions(h, tile_size)
    xs = crop_positions(w, tile_size)
    patches = []
    idx = 0
    for y0 in ys:
        for x0 in xs:
            img_p = rgb[y0:y0 + tile_size, x0:x0 + tile_size].copy()
            msk_p = mask[y0:y0 + tile_size, x0:x0 + tile_size].copy()
            # Exclude Massachusetts invalid white-padding border tiles (>30% pure white 255,255,255)
            white_frac = float(np.mean((img_p[:, :, 0] >= 253) & (img_p[:, :, 1] >= 253) & (img_p[:, :, 2] >= 253)))
            if white_frac > 0.30:
                continue
            patches.append({
                "patch_id": f"{tile_id}_p{idx:02d}",
                "tile_id": tile_id,
                "group_id": group_id,
                "img": img_p,
                "mask": msk_p,
            })
            idx += 1
    if max_patches is not None and len(patches) > max_patches:
        patches = patches[:max_patches]
    return patches


def load_massachusetts_splits(mass_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Load official Massachusetts Buildings splits (137 train / 4 val / 10 test, 1500x1500 -> 512x512)."""
    png_dirs = [p for p in mass_root.rglob("png") if p.is_dir() and (p / "train").exists()]
    if not png_dirs:
        raise FileNotFoundError(f"Could not find png/train under {mass_root}")
    base = png_dirs[0]

    splits: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "test": []}
    for split_name in ("train", "val", "test"):
        img_dir = base / split_name
        lbl_dir = base / f"{split_name}_labels"
        img_files = sorted(list(img_dir.glob("*.png")) + list(img_dir.glob("*.tif*")))
        for img_p in img_files:
            lbl_p = lbl_dir / img_p.name
            if not lbl_p.exists():
                lbl_p = lbl_dir / f"{img_p.stem}.png"
            if not lbl_p.exists():
                continue
            rgb = np.asarray(Image.open(img_p).convert("RGB"), dtype=np.uint8)
            raw_m = np.asarray(Image.open(lbl_p).convert("L"), dtype=np.uint8)
            msk = (raw_m > 127).astype(np.uint8)
            # All 9 crops per 1500x1500 tile stay strictly inside this geographic split!
            patches = extract_512_patches(rgb, msk, tile_id=img_p.stem, group_id=img_p.stem, tile_size=512)
            splits[split_name].extend(patches)
    return splits


def load_dubai_geo_splits(dubai_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Load Dubai MBRSC CC0-1.0 strictly grouped by Tile (Tile 1..5 train, Tile 6 val, Tile 7..8 test)."""
    BUILDING_RGB = np.array([60, 16, 152], dtype=np.int16)
    tile_dirs = sorted(
        [p for p in dubai_root.rglob("Tile *") if p.is_dir() and (p / "images").exists()],
        key=lambda p: p.name,
    )
    splits: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "test": []}
    for td in tile_dirs:
        tnum = int("".join(ch for ch in td.name if ch.isdigit()) or "0")
        tname = f"dubai_tile_{tnum}"
        if tnum in (1, 2, 3, 4, 5):
            sp = "train"
        elif tnum == 6:
            sp = "val"
        else:
            sp = "test"
        for img_p in sorted((td / "images").glob("*.jpg")):
            mask_p = td / "masks" / f"{img_p.stem}.png"
            if not mask_p.exists():
                continue
            rgb = np.asarray(Image.open(img_p).convert("RGB"), dtype=np.uint8)
            m_rgb = np.asarray(Image.open(mask_p).convert("RGB"), dtype=np.int16)
            msk = (np.abs(m_rgb - BUILDING_RGB).sum(axis=-1) <= 12).astype(np.uint8)
            patches = extract_512_patches(rgb, msk, tile_id=f"{tname}_{img_p.stem}", group_id=tname, tile_size=512)
            splits[sp].extend(patches)
    return splits


def load_nacala_full_scene_tiles(bundle_root: Path) -> list[dict[str, Any]]:
    """Zero-shot full-scene tiles from pinned Nacala test/01 (CC0-1.0, never trained on)."""
    tif_path = find_input_file([bundle_root], "01.tif")
    gj_path = find_input_file([bundle_root], "01.geojson")
    with tifffile.TiffFile(tif_path) as tif:
        meta = tif.geotiff_metadata
        raw = tif.asarray()
    rgb = np.clip(raw[:, :, :3], 0, 255).astype(np.uint8)
    scale = meta["ModelPixelScale"]
    tie = meta["ModelTiepoint"]
    features = json.loads(gj_path.read_text(encoding="utf-8"))["features"]
    H, W = rgb.shape[:2]
    full_mask = np.zeros((H, W), dtype=np.uint8)
    for feat in features:
        geom = feat["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        for poly in polys:
            outer = np.array([[(p[0] - tie[3]) / scale[0] + tie[0], (tie[4] - p[1]) / scale[1] + tie[1]] for p in poly[0]])
            cv2.fillPoly(full_mask, [np.rint(outer).astype(np.int32)], 1)
            for hole in poly[1:]:
                hpts = np.array([[(p[0] - tie[3]) / scale[0] + tie[0], (tie[4] - p[1]) / scale[1] + tie[1]] for p in hole])
                cv2.fillPoly(full_mask, [np.rint(hpts).astype(np.int32)], 0)
    return extract_512_patches(rgb, full_mask, tile_id="nacala_01", group_id="nacala_tile_01", tile_size=512)


class TileSegDataset(Dataset):
    def __init__(self, patches: list[dict[str, Any]], augment: bool = False):
        self.patches = patches
        self.augment = augment

    def __len__(self) -> int:
        return len(self.patches)

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, torch.Tensor, str, str]:
        rec = self.patches[idx]
        img = rec["img"].copy()
        msk = rec["mask"].copy()
        if self.augment:
            if random.random() < 0.5:
                img = np.ascontiguousarray(img[:, ::-1])
                msk = np.ascontiguousarray(msk[:, ::-1])
            if random.random() < 0.5:
                img = np.ascontiguousarray(img[::-1, :])
                msk = np.ascontiguousarray(msk[::-1, :])
            k = random.randint(0, 3)
            if k:
                img = np.ascontiguousarray(np.rot90(img, k))
                msk = np.ascontiguousarray(np.rot90(msk, k))
            # Mild photometric jitter (train only; preserves mask alignment)
            alpha = random.uniform(0.88, 1.12)
            beta = random.uniform(-12.0, 12.0)
            img = np.clip(img.astype(np.float32) * alpha + beta, 0, 255).astype(np.uint8)
            if random.random() < 0.25:
                noise = np.random.normal(0.0, 4.0, size=img.shape).astype(np.float32)
                img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)

        x = img.astype(np.float32).transpose(2, 0, 1) / 255.0
        x = (x - IMAGENET_MEAN) / IMAGENET_STD
        y = msk.astype(np.float32)[None, :, :]
        return torch.from_numpy(x), torch.from_numpy(y), rec["patch_id"], rec["group_id"]


# ---------------------------------------------------------------------------
# Loss, B0 Non-ML Baseline, Training, Evaluation & Bootstrap CI
# ---------------------------------------------------------------------------
def bce_soft_dice_loss(logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
    bce = F.binary_cross_entropy_with_logits(logits, targets)
    probs = torch.sigmoid(logits)
    inter = (probs * targets).sum(dim=(1, 2, 3))
    denom = probs.sum(dim=(1, 2, 3)) + targets.sum(dim=(1, 2, 3))
    dice = 1.0 - ((2.0 * inter + 1e-6) / (denom + 1e-6)).mean()
    return bce + dice


def b0_threshold_morph_predict(rgb: np.ndarray, mode: str = "bright_or_sat") -> np.ndarray:
    """Simple non-ML full-tile threshold + morphology baseline (B0)."""
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    # Suppress vegetation (green hue 35..85 with moderate saturation) and dark shadows
    veg = (hsv[:, :, 0] >= 32) & (hsv[:, :, 0] <= 90) & (hsv[:, :, 1] >= 40)
    otsu_t, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if mode == "bright_non_veg":
        raw = ((gray >= otsu_t) & (~veg)).astype(np.uint8)
    else:
        # High gradient or non-veg bright roof proxy
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        mag = np.hypot(gx, gy)
        mag_t = float(np.percentile(mag, 75))
        raw = (((gray >= max(90, int(otsu_t * 0.9))) | (mag >= mag_t)) & (~veg)).astype(np.uint8)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    clean = cv2.morphologyEx(raw, cv2.MORPH_OPEN, k)
    clean = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, k)
    return clean


def compute_semantic_metrics(preds: list[np.ndarray], golds: list[np.ndarray], groups: list[str]) -> dict[str, Any]:
    """Compute pooled & per-group foreground IoU, Dice, Precision, Recall, 2-class mIoU, empty FP."""
    tp = fp = fn = tn = 0
    empty_fp_fracs = []
    by_group: dict[str, list[int]] = {}  # [tp, fp, fn, tn]

    for p, g, gid in zip(preds, golds, groups):
        pb = np.asarray(p, dtype=bool)
        gb = np.asarray(g, dtype=bool)
        t_tp = int(np.count_nonzero(pb & gb))
        t_fp = int(np.count_nonzero(pb & (~gb)))
        t_fn = int(np.count_nonzero((~pb) & gb))
        t_tn = int(np.count_nonzero((~pb) & (~gb)))
        tp += t_tp
        fp += t_fp
        fn += t_fn
        tn += t_tn
        if int(np.count_nonzero(gb)) == 0:
            empty_fp_fracs.append(float(t_fp / max(1, pb.size)))
        acc = by_group.setdefault(gid, [0, 0, 0, 0])
        acc[0] += t_tp
        acc[1] += t_fp
        acc[2] += t_fn
        acc[3] += t_tn

    fg_iou = tp / max(1, tp + fp + fn)
    bg_iou = tn / max(1, tn + fp + fn)
    miou = 0.5 * (fg_iou + bg_iou)
    dice = (2.0 * tp) / max(1, 2 * tp + fp + fn)
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)

    per_group_fg_iou = {}
    for g, (gtp, gfp, gfn, gtn) in sorted(by_group.items()):
        per_group_fg_iou[g] = round(float(gtp / max(1, gtp + gfp + gfn)), 5)

    # Cluster bootstrap 95% CI across independent geographic groups
    g_vals = np.array(list(per_group_fg_iou.values()), dtype=np.float64)
    ci95 = None
    if len(g_vals) >= 2:
        rng = np.random.default_rng(20261206)
        boots = [float(np.mean(g_vals[rng.integers(0, len(g_vals), size=len(g_vals))])) for _ in range(1000)]
        lo, hi = np.percentile(boots, [2.5, 97.5])
        ci95 = [round(float(lo), 5), round(float(hi), 5)]

    return {
        "n_patches": len(preds),
        "n_groups": len(by_group),
        "fg_iou_pooled": round(float(fg_iou), 5),
        "bg_iou_pooled": round(float(bg_iou), 5),
        "miou_2class_pooled": round(float(miou), 5),
        "fg_dice_pooled": round(float(dice), 5),
        "fg_precision": round(float(prec), 5),
        "fg_recall": round(float(rec), 5),
        "group_macro_fg_iou": round(float(np.mean(g_vals)), 5) if len(g_vals) else None,
        "group_bootstrap_ci95": ci95,
        "empty_patch_count": len(empty_fp_fracs),
        "empty_patch_mean_fp_frac": round(float(np.mean(empty_fp_fracs)), 5) if empty_fp_fracs else None,
        "per_group_fg_iou": per_group_fg_iou,
    }


@torch.inference_mode()
def predict_probs(model: nn.Module, patches: list[dict[str, Any]], device: str, batch_size: int = 8) -> tuple[list[np.ndarray], float]:
    model.eval()
    loader = DataLoader(TileSegDataset(patches, augment=False), batch_size=batch_size, shuffle=False, num_workers=2, pin_memory=(device == "cuda"))
    probs_list: list[np.ndarray] = []
    if device == "cuda":
        torch.cuda.synchronize()
    t0 = perf_counter_ns()
    for xb, _, _, _ in loader:
        xb = xb.to(device, non_blocking=True)
        with torch.amp.autocast("cuda", dtype=torch.float16, enabled=(device == "cuda")):
            logits = model(xb)
        probs = torch.sigmoid(logits.float()).cpu().numpy()[:, 0]
        for i in range(probs.shape[0]):
            probs_list.append(probs[i])
    if device == "cuda":
        torch.cuda.synchronize()
    total_ms = (perf_counter_ns() - t0) / 1e6
    return probs_list, total_ms / max(1, len(patches))


def tune_threshold_on_dev(probs: list[np.ndarray], patches: list[dict[str, Any]]) -> tuple[float, dict[str, Any]]:
    golds = [p["mask"] for p in patches]
    groups = [p["group_id"] for p in patches]
    best_th = 0.5
    best_iou = -1.0
    best_m: dict[str, Any] = {}
    for th in (0.35, 0.40, 0.45, 0.50, 0.55, 0.60):
        preds = [(pr >= th).astype(np.uint8) for pr in probs]
        m = compute_semantic_metrics(preds, golds, groups)
        if m["fg_iou_pooled"] > best_iou:
            best_iou = m["fg_iou_pooled"]
            best_th = th
            best_m = m
    return best_th, best_m


def train_and_eval_model(
    arm_id: str,
    model_fn,
    train_patches: list[dict[str, Any]],
    val_patches: list[dict[str, Any]],
    test_patches: list[dict[str, Any]],
    *,
    device: str,
    seed: int = 42,
    max_epochs: int = 20,
    patience: int = 5,
    batch_size: int = 8,
    lr: float = 1e-3,
) -> tuple[nn.Module, dict[str, Any], list[dict[str, Any]]]:
    seed_everything(seed)
    model = model_fn().to(device)
    n_params = sum(p.numel() for p in model.parameters())
    n_trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)

    train_loader = DataLoader(
        TileSegDataset(train_patches, augment=True),
        batch_size=batch_size, shuffle=True, num_workers=2, pin_memory=(device == "cuda"), drop_last=False,
    )
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max_epochs)
    scaler = torch.amp.GradScaler("cuda", enabled=(device == "cuda"))

    best_val_iou = -1.0
    best_state = None
    best_epoch = 0
    wait = 0
    history = []

    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
    t_train0 = perf_counter_ns()

    for epoch in range(1, max_epochs + 1):
        model.train()
        losses = []
        for xb, yb, _, _ in train_loader:
            xb = xb.to(device, non_blocking=True)
            yb = yb.to(device, non_blocking=True)
            opt.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=torch.float16, enabled=(device == "cuda")):
                logits = model(xb)
                loss = bce_soft_dice_loss(logits, yb)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            losses.append(float(loss.item()))
        sched.step()

        val_probs, _ = predict_probs(model, val_patches, device, batch_size=batch_size)
        val_preds = [(pr >= 0.5).astype(np.uint8) for pr in val_probs]
        val_m = compute_semantic_metrics(val_preds, [p["mask"] for p in val_patches], [p["group_id"] for p in val_patches])
        val_iou = float(val_m["fg_iou_pooled"])
        history.append({"epoch": epoch, "train_loss": round(float(np.mean(losses)), 5), "val_fg_iou_05": val_iou})

        if val_iou > best_val_iou + 1e-4:
            best_val_iou = val_iou
            best_epoch = epoch
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            wait = 0
        else:
            wait += 1
            if wait >= patience:
                break

    if device == "cuda":
        torch.cuda.synchronize()
    train_s = (perf_counter_ns() - t_train0) / 1e9
    peak_alloc = round(torch.cuda.max_memory_allocated() / (1024 ** 2), 2) if device == "cuda" else 0.0

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()

    # Freeze threshold on DEV split ONLY, then evaluate HELD-OUT TEST once
    dev_probs, _ = predict_probs(model, val_patches, device, batch_size=batch_size)
    best_th, dev_metrics = tune_threshold_on_dev(dev_probs, val_patches)

    test_probs, ms_per_tile = predict_probs(model, test_patches, device, batch_size=batch_size)
    test_preds = [(pr >= best_th).astype(np.uint8) for pr in test_probs]
    test_metrics = compute_semantic_metrics(test_preds, [p["mask"] for p in test_patches], [p["group_id"] for p in test_patches])

    print(
        f"[T12] {arm_id} (seed={seed}): epochs={len(history)} (best={best_epoch}) "
        f"dev_fg_iou={dev_metrics['fg_iou_pooled']:.4f} (th={best_th}) "
        f"TEST_fg_iou={test_metrics['fg_iou_pooled']:.4f} TEST_dice={test_metrics['fg_dice_pooled']:.4f} "
        f"train={train_s:.1f}s gpu_ms/tile={ms_per_tile:.2f} peak_vram={peak_alloc:.0f}MiB",
        flush=True,
    )

    result = {
        "arm_id": arm_id,
        "seed": seed,
        "params_m": round(n_params / 1e6, 3),
        "trainable_params_m": round(n_trainable / 1e6, 3),
        "epochs_run": len(history),
        "best_epoch": best_epoch,
        "train_wall_s": round(train_s, 2),
        "peak_vram_mib": peak_alloc,
        "dev_selected_threshold": best_th,
        "dev_metrics": dev_metrics,
        "test_metrics": test_metrics,
        "gpu_infer_ms_per_512tile": round(ms_per_tile, 3),
        "history": history,
    }
    return model, result, [
        {"arm_id": arm_id, "seed": seed, "patch_id": p["patch_id"], "group_id": p["group_id"], "pred_fg_px": int(pr.sum()), "gold_fg_px": int(p["mask"].sum())}
        for p, pr in zip(test_patches, test_preds)
    ]


def export_onnx_and_verify(
    model: nn.Module,
    sample_patches: list[dict[str, Any]],
    threshold: float,
    onnx_path: Path,
    parity_npz_path: Path,
) -> dict[str, Any]:
    """Export FP32 ONNX (opset 17) + save deterministic parity tensors for local Windows CPU ORT check."""
    model_cpu = model.cpu().eval()
    dummy = torch.randn(1, 3, 512, 512, dtype=torch.float32)
    export_kwargs = dict(
        input_names=["image"],
        output_names=["logits"],
        opset_version=17,
        do_constant_folding=True,
    )
    try:
        torch.onnx.export(model_cpu, dummy, str(onnx_path), dynamo=False, **export_kwargs)
    except TypeError:
        torch.onnx.export(model_cpu, dummy, str(onnx_path), **export_kwargs)

    onnx_model = onnx.load(str(onnx_path))
    onnx.checker.check_model(onnx_model)

    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name

    xs_save = []
    pt_logits_save = []
    golds_save = []
    max_abs_diffs = []
    mask_agrees = []

    with torch.inference_mode():
        for rec in sample_patches[:6]:
            x_np = (rec["img"].astype(np.float32).transpose(2, 0, 1) / 255.0 - IMAGENET_MEAN) / IMAGENET_STD
            x_b = x_np[None, :, :, :].astype(np.float32)
            pt_log = model_cpu(torch.from_numpy(x_b)).numpy()
            ort_log = sess.run([out_name], {in_name: x_b})[0]
            max_abs_diffs.append(float(np.max(np.abs(pt_log - ort_log))))
            pt_m = (1.0 / (1.0 + np.exp(-pt_log))) >= threshold
            ort_m = (1.0 / (1.0 + np.exp(-ort_log))) >= threshold
            mask_agrees.append(float(np.mean(pt_m == ort_m)))
            xs_save.append(x_b[0])
            pt_logits_save.append(pt_log[0, 0])
            golds_save.append(rec["mask"])

    np.savez_compressed(
        parity_npz_path,
        inputs=np.stack(xs_save, axis=0).astype(np.float32),
        pt_logits=np.stack(pt_logits_save, axis=0).astype(np.float32),
        golds=np.stack(golds_save, axis=0).astype(np.uint8),
        threshold=np.array([threshold], dtype=np.float32),
    )

    return {
        "onnx_file": onnx_path.name,
        "onnx_size_mib": round(onnx_path.stat().st_size / (1024 ** 2), 3),
        "onnx_sha256": sha256_file(onnx_path),
        "opset": 17,
        "n_parity_tiles": len(xs_save),
        "max_abs_logit_diff": round(float(max(max_abs_diffs)), 6),
        "mask_pixel_agreement": round(float(min(mask_agrees)), 6),
        "threshold": threshold,
    }


def save_seg_overlay(rgb: np.ndarray, gold: np.ndarray, pred: np.ndarray, title: str, out_path: Path) -> None:
    def _tint(base: np.ndarray, mask: np.ndarray, color: tuple[int, int, int], lbl: str) -> np.ndarray:
        c = base.copy()
        ov = c.copy()
        ov[mask > 0] = color
        c = cv2.addWeighted(ov, 0.45, c, 0.55, 0)
        c = cv2.resize(c, (256, 256), interpolation=cv2.INTER_AREA)
        bar = np.full((24, 256, 3), 24, dtype=np.uint8)
        cv2.putText(bar, lbl[:32], (6, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (240, 240, 240), 1, cv2.LINE_AA)
        return np.vstack([bar, c])

    # Error map: TP=green, FP=red, FN=yellow
    err = rgb.copy()
    pb, gb = pred > 0, gold > 0
    ov = err.copy()
    ov[pb & gb] = (34, 197, 94)
    ov[pb & (~gb)] = (239, 68, 68)
    ov[(~pb) & gb] = (250, 204, 21)
    err = cv2.addWeighted(ov, 0.50, err, 0.50, 0)
    err = cv2.resize(err, (256, 256), interpolation=cv2.INTER_AREA)
    bar = np.full((24, 256, 3), 24, dtype=np.uint8)
    cv2.putText(bar, "TP=Grn FP=Red FN=Yel", (6, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.43, (240, 240, 240), 1, cv2.LINE_AA)
    err_panel = np.vstack([bar, err])

    p1 = _tint(rgb, gold, (34, 197, 94), f"Gold | {title}")
    p2 = _tint(rgb, pred, (59, 130, 246), "Pred (Full-Scene)")
    Image.fromarray(np.hstack([p1, p2, err_panel])).save(out_path)


def main() -> None:
    started = utc_now()
    out_dir = Path("/kaggle/working/t12_outputs")
    exp_dir = out_dir / "exports"
    ov_dir = out_dir / "overlays"
    exp_dir.mkdir(parents=True, exist_ok=True)
    ov_dir.mkdir(parents=True, exist_ok=True)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    gpu_info: dict[str, Any] = {"cuda_available": torch.cuda.is_available()}
    if torch.cuda.is_available():
        prop = torch.cuda.get_device_properties(0)
        gpu_info.update({
            "device_name": prop.name,
            "compute_capability": f"{prop.major}.{prop.minor}",
            "total_vram_mib": round(prop.total_memory / (1024 ** 2), 1),
            "torch_cuda_version": torch.version.cuda,
        })
    print(f"[T12] Hardware: {gpu_info}", flush=True)

    input_root = Path("/kaggle/input")
    bundle_root = next((p for p in input_root.iterdir() if "solaropt" in p.name.lower()), input_root)
    dubai_root = next((p for p in input_root.iterdir() if "aerial" in p.name.lower() or "semantic" in p.name.lower()), input_root)
    mass_root = next((p for p in input_root.iterdir() if "massachusetts" in p.name.lower() or "building" in p.name.lower()), input_root)

    mass_splits = load_massachusetts_splits(mass_root)
    dubai_splits = load_dubai_geo_splits(dubai_root)
    nacala_tiles = load_nacala_full_scene_tiles(bundle_root)
    print(
        f"[T12] Loaded patches (512x512): "
        f"Massachusetts train={len(mass_splits['train'])} val={len(mass_splits['val'])} test={len(mass_splits['test'])} | "
        f"Dubai train={len(dubai_splits['train'])} val={len(dubai_splits['val'])} test={len(dubai_splits['test'])} | "
        f"Nacala zero-shot={len(nacala_tiles)}",
        flush=True,
    )

    # -----------------------------------------------------------------------
    # 1. E12: Massachusetts Buildings Full-Scene Semantic Segmentation (Boston 1m/px)
    # -----------------------------------------------------------------------
    print("[T12] === E12: Massachusetts Buildings Full-Scene Benchmark ===", flush=True)
    # B0 Threshold + Morphology baseline (select mode on val, evaluate on test)
    b0_best_mode, b0_best_iou = "bright_non_veg", -1.0
    for m_name in ("bright_non_veg", "bright_or_edge"):
        vp = [b0_threshold_morph_predict(p["img"], mode=m_name) for p in mass_splits["val"]]
        vm = compute_semantic_metrics(vp, [p["mask"] for p in mass_splits["val"]], [p["group_id"] for p in mass_splits["val"]])
        if vm["fg_iou_pooled"] > b0_best_iou:
            b0_best_iou = vm["fg_iou_pooled"]
            b0_best_mode = m_name
    b0_mass_preds = [b0_threshold_morph_predict(p["img"], mode=b0_best_mode) for p in mass_splits["test"]]
    b0_mass_test = compute_semantic_metrics(b0_mass_preds, [p["mask"] for p in mass_splits["test"]], [p["group_id"] for p in mass_splits["test"]])
    print(f"[T12] B0_threshold_morph (Mass, mode={b0_best_mode}): TEST_fg_iou={b0_mass_test['fg_iou_pooled']:.4f}", flush=True)

    e12_results: dict[str, Any] = {
        "B0_threshold_morph": {"arm_id": "B0_threshold_morph", "dev_selected_mode": b0_best_mode, "test_metrics": b0_mass_test}
    }
    e12_models: dict[str, tuple[nn.Module, float]] = {}

    mass_configs = [
        ("B1a_unet_scratch", lambda: SimpleUNetScratch(base=24), 42, 18),
        ("B1b_unet_resnet18_frozen", lambda: ResNet18UNet(pretrained=True, freeze_encoder=True), 42, 18),
        ("B1b_unet_resnet18_ft", lambda: ResNet18UNet(pretrained=True, freeze_encoder=False), 42, 18),
        ("B1c_unet_mobilenetv3_ft_s42", lambda: MobileNetV3UNet(pretrained=True, freeze_encoder=False), 42, 18),
        ("B1c_unet_mobilenetv3_ft_s2026", lambda: MobileNetV3UNet(pretrained=True, freeze_encoder=False), 2026, 18),
    ]
    for arm_id, fn, seed, ep in mass_configs:
        mdl, res, _ = train_and_eval_model(
            arm_id, fn, mass_splits["train"], mass_splits["val"], mass_splits["test"],
            device=device, seed=seed, max_epochs=ep, patience=5, batch_size=8, lr=1e-3,
        )
        e12_results[arm_id] = res
        if arm_id in ("B1b_unet_resnet18_ft", "B1c_unet_mobilenetv3_ft_s42"):
            e12_models[arm_id] = (mdl.cpu(), res["dev_selected_threshold"])
        else:
            del mdl
        if device == "cuda":
            torch.cuda.empty_cache()

    # -----------------------------------------------------------------------
    # 2. E13: Dubai MBRSC CC0-1.0 Geo-Grouped Training (Tile 1..5 -> Tile 6 -> Tile 7..8)
    # -----------------------------------------------------------------------
    print("[T12] === E13: Dubai CC0-1.0 Geo-Grouped Full-Scene Training ===", flush=True)
    b0_dubai_preds = [b0_threshold_morph_predict(p["img"], mode="bright_or_edge") for p in dubai_splits["test"]]
    b0_dubai_test = compute_semantic_metrics(b0_dubai_preds, [p["mask"] for p in dubai_splits["test"]], [p["group_id"] for p in dubai_splits["test"]])
    print(f"[T12] B0_threshold_morph (Dubai Tile 7..8): TEST_fg_iou={b0_dubai_test['fg_iou_pooled']:.4f}", flush=True)

    e13_dubai_results: dict[str, Any] = {
        "B0_threshold_morph": {"arm_id": "B0_threshold_morph", "test_metrics": b0_dubai_test}
    }
    e13_models: dict[str, tuple[nn.Module, float]] = {}

    dubai_configs = [
        ("B1a_unet_scratch", lambda: SimpleUNetScratch(base=24), 42, 30),
        ("B1c_unet_mobilenetv3_frozen", lambda: MobileNetV3UNet(pretrained=True, freeze_encoder=True), 42, 30),
        ("B1c_unet_mobilenetv3_ft_s42", lambda: MobileNetV3UNet(pretrained=True, freeze_encoder=False), 42, 30),
        ("B1c_unet_mobilenetv3_ft_s2026", lambda: MobileNetV3UNet(pretrained=True, freeze_encoder=False), 2026, 30),
    ]
    for arm_id, fn, seed, ep in dubai_configs:
        mdl, res, _ = train_and_eval_model(
            arm_id, fn, dubai_splits["train"], dubai_splits["val"], dubai_splits["test"],
            device=device, seed=seed, max_epochs=ep, patience=7, batch_size=8, lr=1e-3,
        )
        e13_dubai_results[arm_id] = res
        if arm_id == "B1c_unet_mobilenetv3_ft_s42":
            e13_models[arm_id] = (mdl.cpu(), res["dev_selected_threshold"])
        else:
            del mdl
        if device == "cuda":
            torch.cuda.empty_cache()

    # -----------------------------------------------------------------------
    # 3. E13 Cross-Domain Zero-Shot Generalization (Boston <-> Dubai <-> Nacala CC0-1.0)
    # -----------------------------------------------------------------------
    print("[T12] === E13: Cross-Domain Zero-Shot Shift Audit ===", flush=True)
    cross_domain: dict[str, Any] = {}

    def _eval_zero_shot(tag: str, mdl_cpu: nn.Module, th: float, patches: list[dict[str, Any]], save_ov_prefix: str | None = None) -> dict[str, Any]:
        mdl = mdl_cpu.to(device).eval()
        probs, ms_t = predict_probs(mdl, patches, device, batch_size=8)
        preds = [(pr >= th).astype(np.uint8) for pr in probs]
        m = compute_semantic_metrics(preds, [p["mask"] for p in patches], [p["group_id"] for p in patches])
        m["threshold_used"] = th
        m["gpu_infer_ms_per_512tile"] = round(ms_t, 3)
        if save_ov_prefix and patches:
            # Pick richest foreground tile for visual inspection (CC0-1.0 only)
            best_i = int(np.argmax([int(p["mask"].sum()) for p in patches]))
            save_seg_overlay(patches[best_i]["img"], patches[best_i]["mask"], preds[best_i], save_ov_prefix, ov_dir / f"{save_ov_prefix}.png")
        mdl.cpu()
        print(f"[T12] Zero-shot {tag}: fg_iou={m['fg_iou_pooled']:.4f} dice={m['fg_dice_pooled']:.4f}", flush=True)
        return m

    mass_mnv3, mass_mnv3_th = e12_models["B1c_unet_mobilenetv3_ft_s42"]
    mass_r18, mass_r18_th = e12_models["B1b_unet_resnet18_ft"]
    dubai_mnv3, dubai_mnv3_th = e13_models["B1c_unet_mobilenetv3_ft_s42"]

    cross_domain["boston_mnv3_to_dubai_test"] = _eval_zero_shot("Boston_MNV3->Dubai_T78", mass_mnv3, mass_mnv3_th, dubai_splits["test"], "zs_boston_to_dubai")
    cross_domain["boston_r18_to_dubai_test"] = _eval_zero_shot("Boston_R18->Dubai_T78", mass_r18, mass_r18_th, dubai_splits["test"])
    cross_domain["boston_mnv3_to_nacala_cc0"] = _eval_zero_shot("Boston_MNV3->Nacala_01", mass_mnv3, mass_mnv3_th, nacala_tiles, "zs_boston_to_nacala")
    cross_domain["dubai_mnv3_to_boston_test"] = _eval_zero_shot("Dubai_MNV3->Boston_Test", dubai_mnv3, dubai_mnv3_th, mass_splits["test"])
    cross_domain["dubai_mnv3_to_nacala_cc0"] = _eval_zero_shot("Dubai_MNV3->Nacala_01", dubai_mnv3, dubai_mnv3_th, nacala_tiles, "zs_dubai_to_nacala")
    # Also save in-domain Dubai held-out Tile 7..8 overlay (CC0-1.0)
    _eval_zero_shot("Dubai_MNV3_indomain_T78", dubai_mnv3, dubai_mnv3_th, dubai_splits["test"], "indomain_dubai_t78")

    # -----------------------------------------------------------------------
    # 4. ONNX FP32 Export & Parity Check (for local Windows CPU ORT benchmark!)
    # -----------------------------------------------------------------------
    print("[T12] === Exporting Lightweight MobileNetV3 U-Net to ONNX FP32 ===", flush=True)
    onnx_mass = export_onnx_and_verify(
        mass_mnv3, mass_splits["test"], mass_mnv3_th,
        exp_dir / "unet_mobilenetv3_mass_fp32.onnx",
        exp_dir / "parity_mass_samples.npz",
    )
    onnx_dubai = export_onnx_and_verify(
        dubai_mnv3, dubai_splits["test"], dubai_mnv3_th,
        exp_dir / "unet_mobilenetv3_dubai_fp32.onnx",
        exp_dir / "parity_dubai_samples.npz",
    )
    print(f"[T12] ONNX Mass: {onnx_mass}", flush=True)
    print(f"[T12] ONNX Dubai: {onnx_dubai}", flush=True)

    # -----------------------------------------------------------------------
    # 5. Persist Summary & Manifest
    # -----------------------------------------------------------------------
    summary = {
        "task": "T12",
        "experiments": ["E12", "E13"],
        "publication_state": "DRAFT_RESEARCH",
        "task_separation_notice": "Task B (Full-Scene Semantic Building/Roof Segmentation, zero prompts). NEVER compare Task B mIoU directly as equivalent to Task A prompted single-roof IoU.",
        "evidence_kinds": {
            "E12_massachusetts": "REAL_GPU",
            "E13_dubai_geo_grouped": "REAL_GPU",
            "E13_cross_domain_nacala": "REAL_GPU_ZERO_SHOT_SHIFT",
            "field_pilot_metered_yield": "NOT_RUN_BLOCKED_PRIVACY_CONSENT",
        },
        "hardware": gpu_info,
        "dataset_splits": {
            "massachusetts_buildings": {
                "license": "MassGIS public imagery + OSM ODbL footprints (Mnih 2013 academic benchmark, 1m/px footprint proxy)",
                "train_patches": len(mass_splits["train"]),
                "val_patches": len(mass_splits["val"]),
                "test_patches": len(mass_splits["test"]),
                "test_tiles": len({p["group_id"] for p in mass_splits["test"]}),
            },
            "dubai_mbrsc_aerial": {
                "license": "CC0-1.0",
                "split_rule": "Tile 1..5 train | Tile 6 dev | Tile 7..8 held-out geographic test",
                "train_patches": len(dubai_splits["train"]),
                "val_patches": len(dubai_splits["val"]),
                "test_patches": len(dubai_splits["test"]),
            },
            "nacala_test_01": {
                "license": "CC0-1.0",
                "role": "zero-shot cross-domain evaluation only (never trained on)",
                "tiles_512": len(nacala_tiles),
            },
        },
        "E12_massachusetts_results": e12_results,
        "E13_dubai_results": e13_dubai_results,
        "E13_cross_domain_zero_shot": cross_domain,
        "onnx_exports": {
            "massachusetts_mobilenetv3_fp32": onnx_mass,
            "dubai_mobilenetv3_fp32": onnx_dubai,
        },
        "caveats": [
            "Massachusetts Buildings uses 1 m/px OSM building footprints (proxy), NOT high-resolution roof plane outlines, pitch, openings, or rooftop obstacles.",
            "Dubai MBRSC #3C1098 is a semantic Building class (CC0-1.0) across 8 tiles; cross-city generalization is explicitly tested and expected to degrade under domain shift.",
            "Trained models output semantic masks only; engineer confirmation and calibrated scale remain mandatory before SolarOpt layout optimization.",
            "Authorized field pilot with metered inverter telemetry remains NOT_RUN (BLOCKED_PRIVACY_CONSENT).",
        ],
    }
    (out_dir / "t12_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Compact flat CSV of all E12/E13 test arms for easy inspection
    flat_rows = []
    for corpus_label, table in [("E12_massachusetts", e12_results), ("E13_dubai_geo", e13_dubai_results)]:
        for arm_id, rec in table.items():
            tm = rec["test_metrics"]
            flat_rows.append({
                "corpus": corpus_label,
                "arm_id": arm_id,
                "seed": rec.get("seed", 0),
                "params_m": rec.get("params_m", 0.0),
                "fg_iou_pooled": tm["fg_iou_pooled"],
                "fg_dice_pooled": tm["fg_dice_pooled"],
                "miou_2class_pooled": tm["miou_2class_pooled"],
                "group_macro_fg_iou": tm["group_macro_fg_iou"],
                "precision": tm["fg_precision"],
                "recall": tm["fg_recall"],
                "train_wall_s": rec.get("train_wall_s", 0.0),
                "gpu_ms_per_tile": rec.get("gpu_infer_ms_per_512tile", 0.0),
                "peak_vram_mib": rec.get("peak_vram_mib", 0.0),
            })
    for tag, tm in cross_domain.items():
        flat_rows.append({
            "corpus": "E13_cross_domain_zeroshot",
            "arm_id": tag,
            "seed": 42,
            "params_m": 0.0,
            "fg_iou_pooled": tm["fg_iou_pooled"],
            "fg_dice_pooled": tm["fg_dice_pooled"],
            "miou_2class_pooled": tm["miou_2class_pooled"],
            "group_macro_fg_iou": tm["group_macro_fg_iou"],
            "precision": tm["fg_precision"],
            "recall": tm["fg_recall"],
            "train_wall_s": 0.0,
            "gpu_ms_per_tile": tm.get("gpu_infer_ms_per_512tile", 0.0),
            "peak_vram_mib": 0.0,
        })
    with (out_dir / "e12_e13_summary_rows.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(flat_rows[0].keys()))
        w.writeheader()
        w.writerows(flat_rows)

    manifest = {
        "run_id": "t12_e12_e13_kaggle_t4_gpu",
        "started_at_utc": started,
        "ended_at_utc": utc_now(),
        "status": "SUCCESS",
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "versions": {
            "torch": torch.__version__,
            "torchvision": torchvision.__version__,
            "onnx": onnx.__version__,
            "onnxruntime": ort.__version__,
            "cv2": cv2.__version__,
            "numpy": np.__version__,
        },
        "hardware": gpu_info,
        "output_hashes": {
            str(p.relative_to(out_dir)): sha256_file(p)
            for p in sorted(out_dir.rglob("*"))
            if p.is_file()
        },
    }
    (out_dir / "t12_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("[T12] COMPLETE! Summary written to /kaggle/working/t12_outputs/t12_summary.json", flush=True)


if __name__ == "__main__":
    main()
