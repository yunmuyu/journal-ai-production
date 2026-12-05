"""Synthetic: tight right padding only grows the horizontal layout enough to fit."""
import hashlib

import pymupdf

from test_compact_flow_real_geometry import MM80, circle_signal_renderer  # noqa: F401

SIZE = 2.14
# Source frame with a tight right inset.
FRAME = (0.38597, 0.38617, 52.62066, 18.27)
# two children; the right one leaves a 1.16 pt source gap to the frame
CHILD_L = (11.32, 1.54, 24.70, 16.88)
CHILD_R = (33.19, 1.54, 51.46276, 16.88)  # right pad 1.1579 pt
TITLE = "甲"


def make_tight_pad_pdf(path, *, extra_right=0.0):
    with pymupdf.open() as doc:
        page = doc.new_page(width=80, height=30)
        page.draw_rect(FRAME, color=(0, 0, 0), width=.5)
        right = CHILD_R[2] + extra_right
        boxes = (CHILD_L, (CHILD_R[0], CHILD_R[1], right, CHILD_R[3]))
        labels = (("模块甲", "单元一"), ("模块乙", "单元二"))
        for (x0, y0, x1, y1), lines in zip(boxes, labels):
            page.draw_rect((x0, y0, x1, y1), color=(0, 0, 0), width=.5)
            for i, line in enumerate(lines):
                w = pymupdf.get_text_length(line, fontname="china-s", fontsize=SIZE)
                page.insert_text(((x0 + x1) / 2 - w / 2, y0 + 3.2 + i * 2.9), line,
                                 fontname="china-s", fontsize=SIZE)
        for i, ch in enumerate(TITLE):
            page.insert_text((4.0, 6.0 + i * 2.1), ch, fontname="china-s", fontsize=SIZE)
        doc.save(path)


def bind_tight(tmp_path, monkeypatch, **options):
    from prepare_route_specs import native_spec

    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    make_tight_pad_pdf(root / "source.pdf", **options)
    monkeypatch.setenv("JFW_ROUTE_FONT_PROFILE", str(tmp_path / "test-font.json"))
    spec = native_spec({"path": "source.pdf", "page": 1, "previewCrop": None,
                        "sha256": hashlib.sha256((root / "source.pdf").read_bytes()).hexdigest(),
                        "role": "source"}, root, "flowchart-80mm-8pt")
    spec.update(id="synthetic", synthetic=True)
    spec["policy"].update(strict_route="flowchart-80mm-8pt", column="single",
                          targetWidthMm=80, maxWidthMm=80)
    return spec


def test_sub_point_overflow_from_tight_right_pad_fits_80_mm(tmp_path, monkeypatch, circle_signal_renderer):
    spec = bind_tight(tmp_path, monkeypatch)
    pdf, result = circle_signal_renderer(spec)
    assert result["overall_checks_passed"] is True
    assert not [w for w in result["warnings"] if w["code"].startswith("base_font")]
    with pymupdf.open(pdf) as document:
        page = document[0]
        assert page.rect.width <= MM80 + .01
        assert {round(span["size"], 2) for block in page.get_text("dict")["blocks"]
                for line in block.get("lines", []) for span in line["spans"]} == {8.0}
        def outer_ink(drawing):
            rect, half = drawing["rect"], (drawing["width"] or .5) / 2
            return pymupdf.Rect(rect.x0 - half, rect.y0 - half, rect.x1 + half, rect.y1 + half)
        inks = [outer_ink(d) for d in page.get_drawings() if d["type"] == "s"]
        frame = max(inks, key=lambda rect: rect.width)
        child = max((rect for rect in inks if rect is not frame and frame.contains(rect)),
                    key=lambda rect: rect.x1)
        assert frame.x1 - .5 - child.x1 >= 4.5 - .05          # confirmed net right padding
