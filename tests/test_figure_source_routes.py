"""Exercise the source-content boundary with real containers."""
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from figure_source_routes import compare_images, comparison_image, content_pairing, inspect_source, native_panel_labels, plan_routes
from figure_preview_cache import cached_preview
from figure_route_queue import canvas_features, queue_for


@pytest.mark.parametrize("suffix,part", [("pptx", "ppt/slides/slide1.xml"), ("vsdx", "visio/pages/page1.xml")])
def test_office_container_cannot_be_assumed_to_be_a_single_figure(tmp_path, suffix, part):
    asset = tmp_path / f"图1_original.{suffix}"
    with ZipFile(asset, "w") as archive:
        archive.writestr(part, "<page/>")
    figure = {"number": "1", "caption": "test", "paragraph": 1, "members": [{}], "status": "ready"}
    result = plan_routes(tmp_path, [figure], [])[0]
    assert result["route"] == "inspect-office-objects"
    assert result["stage"] == "review"


def test_pdf_detects_vector_scan_and_mixed(tmp_path):
    fitz = pytest.importorskip("pymupdf")
    image = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 10, 10), False)
    image.clear_with(255)
    for kind in ("vector", "raster", "mixed"):
        path = tmp_path / f"{kind}.pdf"
        with fitz.open() as doc:
            page = doc.new_page()
            if kind != "raster":
                page.draw_line((10, 10), (30, 30))
            if kind != "vector":
                page.insert_image(page.rect, pixmap=image)
            doc.save(path)
        assert inspect_source(path)["kind"] == f"pdf-{kind}"


def test_metafile_signature_checked(tmp_path):
    path = tmp_path / "image.emf"
    path.write_bytes(b"fake")
    assert inspect_source(path)["kind"] == "invalid-source"
    path.write_bytes(b"\x01\x00\x00\x00" + bytes(36) + b" EMF")
    assert inspect_source(path)["kind"] == "embedded-metafile"


def test_matching_canvas_does_not_prove_matching_content(tmp_path):
    from PIL import Image
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    from PIL import ImageDraw
    image = Image.new("RGB", (80, 80), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 68, 68), outline="black", width=3)
    draw.line((10, 10, 68, 68), fill="black", width=4)
    image.save(first)
    image.save(second, compress_level=0)
    source = inspect_source(first)
    word = {"source": str(second), "sha256": inspect_source(second)["sha256"]}
    assert content_pairing(first, source, word)["method"] == "perceptual-hash"
    draw.line((68, 10, 10, 68), fill="black", width=10)
    image.save(second)
    word["sha256"] = inspect_source(second)["sha256"]
    assert content_pairing(first, source, word)["status"] == "unconfirmed"


def test_tolerance_allows_small_rendering_changes_after_word_crop(tmp_path):
    from PIL import Image, ImageDraw

    figure = Image.new("RGB", (200, 100), "white")
    ImageDraw.Draw(figure).rectangle((25, 20, 170, 75), fill=(30, 30, 30))
    ImageDraw.Draw(figure).ellipse((45, 30, 70, 65), fill="white")
    padded = Image.new("RGB", (250, 100), "white")
    padded.paste(figure, (25, 0))
    attachment, word = tmp_path / "attachment.png", tmp_path / "word.png"
    ImageDraw.Draw(figure).rectangle((25, 20, 170, 75), fill=(32, 32, 32))
    ImageDraw.Draw(figure).ellipse((45, 30, 70, 65), fill="white")
    figure.save(attachment)
    padded.save(word)
    evidence = content_pairing(attachment, inspect_source(attachment), {
        "source": str(word), "sha256": inspect_source(word)["sha256"], "crop": [.1, 0, .1, 0],
    })
    assert evidence["method"] == "opencv-template"
    assert evidence["previewCrop"] == [0, 0, 1, 1]
    assert evidence["phashDistance"] <= 10


def test_paired_bitmap_selects_processing_even_when_final_is_pdf(tmp_path):
    from PIL import Image

    original = tmp_path / "图1_原图.png"
    extracted = tmp_path / "word-image.png"
    Image.new("RGB", (1000, 600), "gray").save(original)
    extracted.write_bytes(original.read_bytes())
    figure = {"number": "1", "caption": "设备实物照片", "paragraph": 1, "status": "ready",
              "members": [{"source": str(extracted), "sha256": inspect_source(extracted)["sha256"]}]}
    decision = plan_routes(tmp_path, [figure], [])[0]
    assert (decision["stage"], decision["route"]) == ("route-selected", "process-raster-to-pdf")


def test_unrelated_attachments_do_not_block_word_bitmap_routing(tmp_path):
    from PIL import Image

    (tmp_path / "另一个图源.pdf").touch()
    (tmp_path / "图2_other.svg").touch()
    (tmp_path / "图5 报修申请功能示意图1.png").touch()
    word = tmp_path / "word-image.png"
    Image.new("RGB", (1000, 600), "gray").save(word)
    figure = {"number": "1", "caption": "设备实物照片", "paragraph": 1, "status": "ready",
              "members": [{"source": str(word), "sha256": inspect_source(word)["sha256"]}]}
    assert plan_routes(tmp_path, [figure], [])[0]["stage"] == "route-selected"
    (tmp_path / "图1+图3.pptx").touch()
    assert plan_routes(tmp_path, [figure], [])[0]["reason"] == "conflicting-source-or-figure-number"

    (tmp_path / "图1_first.pdf").touch()
    (tmp_path / "图1_second.svg").touch()
    assert plan_routes(tmp_path, [figure], [])[0]["reason"] == "conflicting-source-or-figure-number"


def test_opencv_locates_a_local_crop():
    from PIL import Image, ImageDraw

    canvas = Image.new("RGBA", (240, 180), "white")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((2, 2, 235, 175), outline="black", width=2)
    draw.rectangle((55, 54, 104, 101), fill="black")
    draw.ellipse((61, 60, 85, 91), fill="white")
    draw.polygon([(115, 53), (143, 85), (121, 106)], fill="black")
    result = compare_images(canvas, canvas.crop((52, 49, 147, 110)), local=True)
    assert result["method"] == "opencv-template"
    assert result["templateScore"] >= .97


def test_svg_cache_reuses_verified_pdf(tmp_path):
    pytest.importorskip("cairosvg")
    source = tmp_path / "shape.svg"
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="90" height="45">'
                      '<rect width="50" height="30"/></svg>', encoding="utf8")
    first = cached_preview(source, tmp_path / "cache")
    second = cached_preview(source, tmp_path / "cache")
    assert first["backend"] == "cairosvg"
    assert not first["cacheHit"] and second["cacheHit"]
    assert first["pdfs"] == second["pdfs"]


def test_drawio_light_mode_color_fallback_can_render(tmp_path):
    pytest.importorskip("cairosvg")
    source = tmp_path / "drawio.svg"
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60">'
                      '<rect width="100" height="60" fill="var(--ge-adaptive-bg, #ffffff)"/>'
                      '<circle cx="40" cy="25" r="12" fill="light-dark(#222222, #eeeeee)"/></svg>',
                      encoding="utf8")
    result = cached_preview(source, tmp_path / "cache")
    assert result["pdfs"][0]["pages"] == 1


def test_panel_signal_precedes_high_resolution_bitmap_route():
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (250, 100), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 100, 90), fill="black")
    draw.rectangle((140, 10, 230, 90), fill="black")
    assert queue_for("设备实物照片", "bitmap", canvas_features(image), 500, same_canvas=True)[1] == (
        "possible-multiple-panels"
    )
    assert queue_for("架构图", "bitmap", {"panelBand": False}, 500, same_canvas=True)[1] == (
        "redraw-or-request-editable-source"
    )
    assert queue_for("柱状图", "pdf-vector", {"panelBand": False}, None, same_canvas=True)[2] == "chart-60mm-8pt"


def test_pdf_pairing_requires_one_matching_page(tmp_path):
    import pymupdf as fitz

    path = tmp_path / "pages.pdf"
    with fitz.open() as doc:
        first = doc.new_page(width=240, height=180)
        first.draw_rect((20, 20, 220, 150), color=(0,), width=3)
        first.draw_line((20, 20), (220, 150), color=(0,), width=4)
        other = doc.new_page(width=240, height=180)
        other.draw_circle((120, 90), 50, color=(0,), width=4)
        doc.save(path)
    word = tmp_path / "word.png"
    comparison_image(path).save(word)
    member = {"source": str(word), "sha256": inspect_source(word)["sha256"]}
    assert content_pairing(path, inspect_source(path), member)["sourcePage"] == 1
    with fitz.open(path) as doc:
        doc.fullcopy_page(0)
        doc.saveIncr()
    match = content_pairing(path, inspect_source(path), member)
    assert match["status"] == "unconfirmed"
    assert match["matchingPages"] == [1, 3]


def test_metafile_preview_labelled_panels_and_multiple_word_media_are_split(tmp_path, monkeypatch):
    import pymupdf as fitz
    import figure_preview_cache

    preview = tmp_path / "preview.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=250, height=120)
        page.insert_text((15, 25), "(a) RMSE")
        page.insert_text((145, 25), "(b) MAPE")
        doc.save(preview)
    word = tmp_path / "word.emf"
    word.write_bytes(b"\x01\x00\x00\x00" + bytes(36) + b" EMF")
    member = {"source": str(word), "sha256": inspect_source(word)["sha256"]}
    figure = {"number": "4", "caption": "不同分解层数对预测性能的影响", "paragraph": 87,
              "members": [member], "status": "ready"}
    monkeypatch.setattr(figure_preview_cache, "cached_preview",
                        lambda *_: {"pdfs": [{"path": str(preview), "pages": 1}]})
    assert native_panel_labels(preview, 0) == ["(a)", "(b)"]
    assert plan_routes(tmp_path, [figure], [], tmp_path)[0]["route"] == "review-and-split-panels"
    figure["members"] = [member, member]
    assert plan_routes(tmp_path, [figure], [])[0]["reason"] == "multiple-word-media"


def test_office_failure_keeps_stage_hresult_and_original_description(tmp_path, caplog):
    from figure_preview_cache import office_stage

    class OfficeError(Exception):
        hresult = -2147352567
        excepinfo = (0, "PowerPoint", "未找到指定文件。", None, 0, -2147024809)

    original = OfficeError("发生意外。")
    with pytest.raises(OfficeError) as result:
        with office_stage(tmp_path / "source.emf", "powerpoint.add-picture"):
            raise original
    assert result.value is original
    assert original.office_diagnostic == {
        "stage": "powerpoint.add-picture",
        "errorType": "OfficeError",
        "hresult": "0x80020009",
        "message": "发生意外。",
        "comSource": "PowerPoint",
        "comDescription": "未找到指定文件。",
        "comScode": "0x80070057",
    }
    assert "powerpoint.add-picture" in caplog.text


def test_shared_attachment_stays_pending_when_unique_word_emf_exists(tmp_path):
    shared = tmp_path / "图1图3.vsd"
    shared.write_bytes(b"must not be opened")
    emf = tmp_path / "word.emf"
    emf.write_bytes(b"\x01\x00\x00\x00" + bytes(36) + b" EMF")
    member = {"source": str(emf), "sha256": inspect_source(emf)["sha256"]}
    fig = {"number": "1", "caption": "架构图", "paragraph": 1,
           "members": [member], "status": "ready"}
    bound, = plan_routes(tmp_path, [fig], [])
    assert bound["sharedAttachmentsPendingPage"] == [shared.name]
    assert bound["sourceOrigin"] == "unique-word-vector"
    assert bound["route"] == "convert-metafile-preserving-vector"
    assert bound["evidence"]["sha256"] == member["sha256"]

    other = dict(fig, number="3", paragraph=3)
    assert all(row["reason"] == "conflicting-source-or-figure-number"
               for row in plan_routes(tmp_path, [fig, other], []))
    png = tmp_path / "word.png"
    from PIL import Image
    Image.new("L", (50, 30), 200).save(png)
    bitmap = dict(fig, members=[{"source": str(png), "sha256": inspect_source(png)["sha256"]}])
    blocked, = plan_routes(tmp_path, [bitmap], [])
    assert blocked["reason"] == "conflicting-source-or-figure-number"
