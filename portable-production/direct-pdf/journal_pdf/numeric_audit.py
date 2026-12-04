from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from math import cos, radians, sin
from typing import Final, TypeAlias

import pymupdf


NumericLabel: TypeAlias = tuple[str, tuple[float, float, float, float]] | tuple[str, tuple[float, float, float, float], float]
BBOX_PROTECTION_PT: Final = 0.5


def _normalized_label_text(text: str) -> str:
    return " ".join(text.split())


def missing_numeric_labels(
    page: pymupdf.Page, labels: Sequence[NumericLabel]
) -> dict[str, int]:
    """Return declared numeric labels absent from their expected PDF regions."""
    crop = page.cropbox_position
    missing: Counter[str] = Counter()
    trace = None
    for label in labels:
        text, bbox = label[:2]
        rotation = label[2] if len(label) == 3 else 0
        region = pymupdf.Rect(
            bbox[0] - crop.x - BBOX_PROTECTION_PT,
            bbox[1] - crop.y - BBOX_PROTECTION_PT,
            bbox[2] - crop.x + BBOX_PROTECTION_PT,
            bbox[3] - crop.y + BBOX_PROTECTION_PT,
        )
        if not rotation:
            words = page.get_text("words", clip=region)
            ordered = sorted(words, key=lambda word: (word[1], word[0]))
            actual = _normalized_label_text(" ".join(word[4] for word in ordered))
        else:
            if trace is None:
                trace = page.get_texttrace()
            dx, dy = cos(radians(rotation)), -sin(radians(rotation))
            chars = []
            for span in trace:
                if dx*span["dir"][0]+dy*span["dir"][1] < .999:
                    continue
                for char, _, origin, bounds in span["chars"]:
                    center = pymupdf.Rect(bounds).tl + (pymupdf.Rect(bounds).br-pymupdf.Rect(bounds).tl)/2
                    if center in region or pymupdf.Point(origin) in region:
                        chars.append((origin[0]*dx+origin[1]*dy, chr(char)))
            actual = _normalized_label_text("".join(char for _, char in sorted(chars)))
        if actual != _normalized_label_text(text):
            missing[text] += 1
    return dict(missing)
