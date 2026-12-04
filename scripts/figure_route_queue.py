"""Conservative production queues shared by raster and vector source evidence."""
from __future__ import annotations

import re
from figure_raster_binding import dpi_grade

PANEL = re.compile(r"[（(]\s*[a-hA-H]\s*[)）]")
BITMAP = re.compile(r"实物|照片|电镜|显微|云图|截图|界面|页面|影像|人脸|芯片版图|芯片\s*demo\s*图", re.I)
CHART = re.compile(r"曲线|柱状|雷达图|散点|混淆矩阵|折线|箱线|直方|饼图|误差|热力图|比较|相关性|分布|轨迹|影响|收敛")
FLOW = re.compile(r"架构|流程|原理图|框图|拓扑|结构图|E[-－ ]?R图|接口|逻辑|框架", re.I)
VECTOR = {"pdf-vector", "editable-svg", "embedded-metafile"}


def canvas_features(image) -> dict:
    """Find a substantial empty band separating substantial ink on both sides."""
    import numpy as np
    from PIL import Image

    image = image.copy()
    image.thumbnail((320, 320))
    white = Image.new("RGBA", image.size, "white")
    gray = np.asarray(Image.alpha_composite(white, image.convert("RGBA")).convert("L"))
    ink = gray < 240
    if not ink.any():
        return {"panelBand": False, "whiteFraction": 1.0, "blank": True}
    yy, xx = np.where(ink)
    tight = ink[yy.min():yy.max() + 1, xx.min():xx.max() + 1]
    band = False
    for mask in (tight, tight.T):
        occupied = mask.any(axis=1)
        breaks = np.flatnonzero(np.diff(np.r_[True, occupied, True]))
        for first, last in zip(breaks[::2], breaks[1::2]):
            if (last - first >= max(5, .055 * len(mask)) and first >= .2 * len(mask)
                    and last <= .8 * len(mask)
                    and min(mask[:first].sum(), mask[last:].sum()) >= .17 * mask.sum()):
                band = True
                break
    return {"panelBand": band, "whiteFraction": round(float((gray >= 245).mean()), 3),
            "grayStd": round(float(gray.std()), 1), "blank": False}


def queue_for(caption: str, kind: str, features: dict, dpi: float | None,
              *, same_canvas: bool) -> tuple[str, str, str | None]:
    if len(PANEL.findall(caption)) >= 2 or features.get("panelBand"):
        return "review", "possible-multiple-panels", None
    if not same_canvas or features.get("blank"):
        return "review", "canvas-evidence-unconfirmed", None
    if CHART.search(caption):
        return (("route-selected", "vector-chart", "chart-60mm-8pt") if kind in VECTOR
                else ("review", "missing-original-chart-data", None))
    if FLOW.search(caption):
        return (("route-selected", "vector-flowchart", "flowchart-80mm-8pt") if kind in VECTOR
                else ("review", "redraw-or-request-editable-source", None))
    if kind == "pdf-mixed":
        return "route-selected", "mixed-preserve-graphics", "crop-bitmap-typeset-vector"
    if BITMAP.search(caption) and kind in {"bitmap", "pdf-raster"}:
        grade = dpi_grade(dpi)
        if grade != "red":
            reason = "bitmap-meets-effective-dpi" if grade == "green" else "bitmap-dpi-yellow-editorial-notice"
            return "route-selected", reason, "process-raster-to-pdf"
        return "review", "bitmap-resolution-unconfirmed-or-low", None
    return "review", "visual-classification-needed", None
