"""Conservative layout detection for the registered CiteSpace canvas format."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

_METADATA = re.compile(
    r"^(CiteSpace|CNKI|Timespan|Selection Criteria|Network|Largest|Nodes Labeled|"
    r"Pruning|Modularity|Weighted Mean|Harmonic Mean|Excluded|"
    r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", re.I
)


def ocr(image: Image.Image) -> list[dict]:
    if os.name != "nt":
        raise ValueError("citespace-auto-ocr-unavailable: OCR 自动遮罩需在 Windows 工作机完成。")
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "ocr.png"
        image.save(path)
        helper = Path(__file__).with_name("read_bitmap_ocr.ps1")
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(helper), str(path)],
                check=True, capture_output=True, encoding="utf-8", timeout=15,
            )
            return json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError("citespace-auto-ocr-unavailable") from error


def bounds(pixels: np.ndarray) -> list[int] | None:
    rows, cols = np.nonzero(pixels)
    return [int(cols.min()), int(rows.min()), int(cols.max()) + 1, int(rows.max()) + 1] if rows.size else None


def word_box(line: dict) -> list[int]:
    words = [word["rect"] for word in line["words"]]
    return [min(p[0] for p in words), min(p[1] for p in words),
            max(p[2] for p in words), max(p[3] for p in words)]


def detect(path: Path, viewport: list[int], *, color_key_approved: bool) -> tuple[list[int], list[list[int]]]:
    with Image.open(path) as source:
        rgba = source.crop(viewport).convert("RGBA")
    background = Image.new("RGBA", rgba.size, "white")
    background.alpha_composite(rgba)
    image = background.convert("RGB")
    w, h = image.size
    pixels = np.asarray(image)
    low, high = pixels.min(axis=2), pixels.max(axis=2)
    chroma = high - low
    saturated = (chroma >= 30) & (low < 205)
    neutral = (chroma <= 12) & (low < 200)
    foreground = (low < 232) & ((chroma >= 15) | (high < 232))
    prefix_w, prefix_h = round(w * .31), round(h * .21)
    top = ocr(image.crop((0, 0, prefix_w, prefix_h)))
    lines = [line for line in top if line.get("words") and _METADATA.match(line["text"])]
    if (not lines or not re.match(r"^CiteSpace.{0,12}\d", lines[0]["text"], re.I)
            or not any(line["text"].lower().startswith("selection criteria") for line in lines)
            or not any(line["text"].lower().startswith("excluded") for line in lines)):
        raise ValueError("citespace-metadata-signature-unconfirmed")
    masks = []
    metadata_right = min(prefix_w, max(word_box(line)[2] for line in lines) + 8)
    for line in lines:
        x0, y0, x1, y1 = word_box(line)
        if x0 > w * .04:
            raise ValueError("citespace-metadata-not-left-aligned")
        y0, y1 = max(0, y0 - 4), min(prefix_h, y1 + 4)
        # OCR may omit punctuation, paths or scientific parameter suffixes.
        color = bounds(saturated[y0:y1, :metadata_right])
        if color and color[0] <= x1 + 8:
            raise ValueError("citespace-mask-intersects-possible-data")
        right = min(metadata_right, color[0] - 4) if color else metadata_right
        ink = bounds(neutral[y0:y1, :right])
        if ink is not None:
            masks.append([max(0, min(x0, ink[0]) - 3), y0,
                          min(right, max(x1, ink[2]) + 4), y1])
    bottom_y, bottom_x = round(h * .69), round(w * .18)
    bottom = ocr(image.crop((0, bottom_y, bottom_x, h)))
    logo = [word_box(line) for line in bottom if re.fullmatch(r"CiteSpace[.,]?", line["text"], re.I)]
    if len(logo) > 1:
        raise ValueError("citespace-software-logo-ambiguous")
    if logo:
        x0, y0, x1, y1 = logo[0]
        if x1 > w * .09:
            raise ValueError("citespace-logo-outside-corner")
        x0, x1 = max(0, x0 - (x1 - x0) // 3), min(round(w * .09), x1 + (x1 - x0) // 3)
        y0, y1 = bottom_y + max(0, y0 - 12), min(h, bottom_y + y1 + 2 * (y1 - y0))
        ink = bounds(foreground[y0:y1, x0:x1])
        if ink:
            masks.append([x0 + ink[0], y0 + ink[1], x0 + ink[2], y0 + ink[3]])
    # A color key is distinct from data: a detached, narrow rectangle with
    # multiple flat saturated swatches spanning the same horizontal footprint.
    key_right = round(w * .075)
    colors = saturated[bottom_y:, :key_right]
    key = bounds(colors)
    if key:
        x0, y0, x1, y1 = key
        part = colors[y0:y1, x0:x1]
        signatures = np.unique(pixels[bottom_y+y0:bottom_y+y1, x0:x1][part] // 32, axis=0)
        is_key = (y1 - y0 > 2 * (x1 - x0) and part.mean() > .65
                  and len(signatures) >= 5 and x1 < key_right)
        if not is_key or not color_key_approved:
            raise ValueError("citespace-color-key-or-corner-content-unconfirmed")
        bottom = min(h, bottom_y + y1 + round((y1 - y0) / 9))
        if saturated[bottom_y+y1:bottom, x0:x1].any():
            raise ValueError("citespace-color-key-tail-intersects-data")
        masks.append([x0, bottom_y + y0, x1, bottom])
    for index, (x0, y0, x1, y1) in enumerate(masks):
        if saturated[y0:y1, x0:x1].any() and not (key and index == len(masks) - 1):
            raise ValueError("citespace-mask-intersects-possible-data")
        foreground[y0:y1, x0:x1] = False
    if not (saturated & foreground).any():
        raise ValueError("citespace-network-color-evidence-unconfirmed")
    content = bounds(foreground)
    if not content:
        raise ValueError("citespace-no-remaining-network-content")
    x0, y0, x1, y1 = content
    # Keep a conservative halo around pale strokes and antialiasing.
    halo = max(16, round(min(w, h) * .018))
    clip = [max(0, x0-halo), max(0, y0-halo), min(w, x1+halo), min(h, y1+halo)]
    dx, dy = viewport[:2]
    return ([clip[0]+dx, clip[1]+dy, clip[2]+dx, clip[3]+dy],
            [[a+dx, b+dy, c+dx, d+dy] for a,b,c,d in masks])
