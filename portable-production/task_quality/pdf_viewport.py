"""Checks shared by the candidate gate and final author-folder inventory."""
from __future__ import annotations

from typing import Final, TypedDict

import pymupdf

EDGE_REVIEW_BAND_PT: Final = 4.0


class Finding(TypedDict):
    code: str
    message: str


def page_box_issue(page: pymupdf.Page) -> Finding | None:
    """Author PDFs must have one unrotated, zero-origin physical viewport."""
    if page.rotation or page.mediabox != page.rect or page.cropbox != page.rect:
        return {
            "code": "page-box-mismatch",
            "message": "物理页面框和可见裁切框须统一到零原点，重导后与修前画面比对。",
        }
    return None


def edge_text_review(page: pymupdf.Page) -> list[Finding]:
    """Flag near-edge text objects without treating font bounds as visible ink."""
    review: list[Finding] = []
    viewport = page.rect
    margin = EDGE_REVIEW_BAND_PT
    edge_band = viewport + (-margin, -margin, margin, margin)
    for span in page.get_texttrace():
        if not span["opacity"] or span["type"] == 3:
            continue
        outside = []
        for unicode, _, _, bounds in span["chars"]:
            char = chr(unicode)
            if char.isspace():
                continue
            box = pymupdf.Rect(bounds)
            center = (box.tl + box.br) * 0.5
            if center not in viewport and box.intersects(edge_band):
                outside.append(char)
        if outside:
            bbox = ", ".join(f"{coordinate:.2f}" for coordinate in span["bbox"])
            review.append({
                "code": "off-page-text-object",
                "message": f"页外字符 {''.join(outside)!r}（{bbox} pt）。"
                           "请确认是旧字残片、被裁切的有效文字还是受剪切路径限制的对象。",
            })
            if len(review) >= 3:
                break
    return review
