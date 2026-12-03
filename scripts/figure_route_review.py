"""Generate compact review sheets for unresolved figure classification."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Final

from figure_source_routes import comparison_image

CHOICES: Final = ("KEEP_BITMAP", "REDRAW_FLOWCHART", "MISSING_DATA_CHART", "SPLIT_PANELS")
VISUAL_REASONS: Final = {"possible-multiple-panels", "visual-classification-needed", "canvas-evidence-unconfirmed"}


def make_review_sheets(report: dict, output: Path) -> dict:
    """Render unresolved visual decisions only, retaining stable per-figure IDs."""
    from PIL import Image, ImageDraw

    items = {}
    for article in report["manifests"]:
        evidence = json.loads(Path(article["evidence"]).read_text(encoding="utf-8"))
        for figure in evidence["figures"]:
            items[(article["folder"], figure["paragraph"])] = figure["members"]
    output.mkdir(parents=True, exist_ok=True)
    pending, omitted, sheets = [], [], []
    for decision in report["routeDecisions"]:
        if decision["reason"] not in VISUAL_REASONS:
            continue
        key = decision["folder"], decision["paragraph"]
        member_images = []
        for member in items.get(key, []):
            try:
                image = comparison_image(Path(member["source"]))
            except (OSError, RuntimeError, ValueError):
                image = None
            if image is not None:
                image.thumbnail((180, 190) if decision["wordMembers"] > 1 else (370, 220))
                member_images.append(image)
        ident = f"{key[0]}/fig-{decision['number']}/p-{key[1]}"
        if not member_images or len(member_images) != len(items.get(key, [])) or len(member_images) > 2:
            omitted.append({"id": ident, "reason": "complete-thumbnail-unavailable",
                            "previewableMembers": len(member_images)})
            continue
        pending.append(({"id": ident, "caption": decision["caption"], "reason": decision["reason"]}, member_images))
    for offset in range(0, len(pending), 6):
        batch = pending[offset:offset + 6]
        sheet = Image.new("RGB", (800, 780), "white")
        draw = ImageDraw.Draw(sheet)
        for index, (record, images) in enumerate(batch):
            x, y = (index % 2) * 400, (index // 2) * 260
            draw.text((x + 12, y + 10), record["id"], fill="black")
            for subindex, image in enumerate(images):
                sheet.paste(image, (x + 12 + subindex * 186, y + 32), image.getchannel("A"))
        path = output / f"review-{offset // 6 + 1:03d}.jpg"
        sheet.save(path, quality=85)
        sheets.append({"sheet": str(path), "items": [record for record, _ in batch]})
    return {"choices": CHOICES, "sheets": sheets, "omitted": omitted, "modelDecisions": []}
