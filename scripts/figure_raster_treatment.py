"""Bind reviewed bitmap treatments without inferring masks from a figure number."""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops


def pixel_rect(value: object, outer: list[int]) -> list[int]:
    if not isinstance(value, list) or len(value) != 4 or any(type(v) is not int for v in value):
        raise ValueError("invalid-raster-treatment-rectangle")
    x0, y0, x1, y1 = value
    if not (outer[0] <= x0 < x1 <= outer[2] and outer[1] <= y0 < y1 <= outer[3]):
        raise ValueError("raster-treatment-rectangle-outside-source")
    return value


def trim_white(path: Path, viewport: list[int]) -> list[int]:
    with Image.open(path) as source:
        rgba = source.crop(viewport).convert("RGBA")
        background = Image.new("RGBA", rgba.size, "white")
        background.alpha_composite(rgba)
        rgb = background.convert("RGB")
        ink = ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white")).getbbox()
    if ink is None:
        raise ValueError("raster-treatment-no-visible-content")
    return [ink[0] + viewport[0], ink[1] + viewport[1],
            ink[2] + viewport[0], ink[3] + viewport[1]]


def placement(
    receipt: dict, treatment: dict | None, limit_mm: float, grade: str
) -> tuple[list[int], list[list[int]], float]:
    viewport = pixel_rect(receipt["clip"], [0, 0, *receipt["pixels"]])
    if treatment is None:
        return viewport, [], limit_mm
    if not isinstance(treatment, dict) or treatment.get("sourceSha256") != receipt["sha256"]:
        raise ValueError("raster-treatment-source-hash-mismatch")
    kind = treatment.get("kind")
    if kind == "interface":
        if set(treatment) != {"kind", "sourceSha256"}:
            raise ValueError("interface-treatment-must-preserve-bound-viewport")
        return viewport, [], limit_mm
    if kind == "low-resolution-module":
        width = treatment.get("approvedWidthMm")
        if (grade != "yellow" or type(width) not in (int, float)
                or not math.isfinite(width) or not 0 < width < limit_mm):
            raise ValueError("yellow-module-requires-approved-narrow-width")
        if set(treatment) != {"kind", "sourceSha256", "approvedWidthMm"}:
            raise ValueError("module-treatment-only-allows-white-trim")
        return trim_white(Path(receipt["path"]), viewport), [], float(width)
    if kind == "citespace-burst-table":
        if set(treatment) != {"kind", "sourceSha256"}:
            raise ValueError("burst-table-only-allows-white-trim")
        return trim_white(Path(receipt["path"]), viewport), [], limit_mm - 0.2
    if kind != "citespace-network":
        raise ValueError("unsupported-raster-treatment")
    if grade != "green":
        raise ValueError("citespace-near-column-width-requires-green-source")
    if "contentViewportPx" not in treatment and "approvedNonContent" not in treatment:
        from figure_citespace_auto import detect

        clip, generated = detect(Path(receipt["path"]), viewport,
                                 color_key_approved=treatment.get("removeRedundantColorKey") is True)
        return clip, intersect_masks(clip, generated), limit_mm - 0.2
    clip = pixel_rect(treatment.get("contentViewportPx"), viewport)
    masks = []
    regions = treatment.get("approvedNonContent")
    if not isinstance(regions, list) or not regions:
        raise ValueError("citespace-requires-reviewed-non-content-regions")
    for region in regions:
        if not isinstance(region, dict) or region.get("role") not in {
            "software-metadata", "software-logo", "non-content-color-key"
        }:
            raise ValueError("citespace-unapproved-mask-role")
        rect = pixel_rect(region.get("rect"), [0, 0, *receipt["pixels"]])
        masks.append(rect)
    return clip, intersect_masks(clip, masks), limit_mm - 0.2


def intersect_masks(clip: list[int], masks: list[list[int]]) -> list[list[int]]:
    result = []
    for rect in masks:
        overlap = [max(clip[0], rect[0]), max(clip[1], rect[1]),
                   min(clip[2], rect[2]), min(clip[3], rect[3])]
        if overlap[0] < overlap[2] and overlap[1] < overlap[3]:
            result.append(overlap)
    return result
