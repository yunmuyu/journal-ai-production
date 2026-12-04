"""Exercise the public Node entry with generated sources and fonts only."""
import hashlib
import json
import shutil
from pathlib import Path
import subprocess
import sys

import pymupdf as fitz
import pytest

from test_bitmap_plot import _font


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux production entry regression")


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_linux_pdf_and_svg_to_audited_pdf(tmp_path, monkeypatch):
    from journal_pdf.source_path_text_coverage import path_fingerprint

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("JFW_PYTHON", sys.executable)
    workspace = tmp_path / "外部 工作目录"
    workspace.mkdir()
    source = tmp_path / "图源"
    source.mkdir()
    config = workspace / "machine.local.json"

    def journal(*args, expected=0):
        result = subprocess.run(
            ["node", str(ROOT / "journal.mjs"), *map(str, args)],
            cwd=tmp_path, text=True, encoding="utf-8", capture_output=True, timeout=60,
        )
        assert result.returncode == expected, result.stdout + result.stderr
        return result

    font = workspace / "fixture.ttf"
    _font(font, "ABCH12R-fixturepdsvg单栏候选 ")
    profile = write_json(workspace / "fonts.json", {
        "version": 1, "purpose": "preview",
        "faces": {role: {"path": font.name} for role in ("cn", "punct", "latin")},
    })
    journal("configure", "--python", sys.executable, "--fonts", profile, "--data", workspace, "--config", config)
    assert "wordRoot" not in json.loads(config.read_text(encoding="utf-8"))
    journal("doctor", "--config", config)
    machine = json.loads(config.read_text(encoding="utf-8"))
    machine["fontProfile"] = profile.name
    write_json(config, machine)

    original = source / "原图.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=180, height=120)
        page.draw_polyline([(10, 80), (65, 55), (170, 80)], width=0.5)
        page.insert_text((20, 30), "R1", fontsize=9)
        doc.save(original)

    svg = source / "原图.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="180pt" height="120pt" viewBox="0 0 180 120">'
        '<path d="M10,80 L65,55 L170,80" stroke="black" stroke-width=".5" fill="none"/>'
        '<text x="20" y="30" font-family="sans-serif" font-size="9">R1</text></svg>', encoding="utf-8",
    )
    intermediate = source / "矢量中间件.pdf"
    receipt = tmp_path / "svg-receipt.json"
    journal("prepare-vector", "--config", config, "--input", svg, "--sha256", sha256(svg),
            "--output", intermediate, "--report", receipt)
    conversion = json.loads(receipt.read_text(encoding="utf-8"))
    assert conversion["sourceSha256"] == sha256(svg)
    assert conversion["outputSha256"] == sha256(intermediate)

    ids = ["pdf", "svg"]
    for figure_id, pdf in zip(ids, [original, intermediate], strict=True):
        with fitz.open(pdf) as doc:
            span = doc[0].get_text("dict")["blocks"][0]["lines"][0]["spans"][0]
            assert span["text"] == "R1"
            paths = [{"index": index, "sha256": path_fingerprint(drawing), "role": "curve",
                      "basis": "This fixture draws a single curve with no lettering in its paths."}
                     for index, drawing in enumerate(doc[0].get_drawings())]
        sources = [pdf] if figure_id == "pdf" else [svg, pdf]
        write_json(tmp_path / f"{figure_id}.json", {
            "version": 1, "id": figure_id, "author": "fixture", "kind": "scene",
            "width_pt": 210, "height_pt": 150,
            "policy": {"column": "single", "design_font_size_pt": 8},
            "sources": [{"path": item.name, "sha256": sha256(item)} for item in sources],
            "assets": [{
                "id": "body", "path": pdf.name, "source_kind": "pdf", "source_vector_body": True,
                "clip": [0, 0, 180, 120], "target": [5, 5, 185, 125],
                "nontext_path_bindings": paths,
                "text_replacements": [{
                    "source_text": "R1", "source_bbox": span["bbox"], "target_text_id": "label",
                }],
            }],
            "texts": [{"id": "label", "text": "R1", "x": 30, "y": 30}],
        })

    batch = write_json(tmp_path / "batch.json", {
        "version": 1, "source_root": source.name, "expected_export_ids": ids,
        "specs": [f"{figure_id}.json" for figure_id in ids],
    })
    output = tmp_path / "出版候选"
    args = ["figure-candidates", "--config", config, "--batch", batch]
    result = journal(*args, "--output", output)
    assert json.loads(result.stdout)["rendered"] == 2
    report = json.loads((output / "batch-report.json").read_text(encoding="utf-8"))
    delivery = tmp_path / "样本交付复验"
    author = delivery / "01 fixture"
    author.mkdir(parents=True)
    hashes = {}
    for number, figure in enumerate(report["results"], 1):
        audit = figure["pdf_audit"]
        assert audit["page_count"] == 1
        assert 0 < audit["width_mm"] <= 80
        assert audit["body_font_size_pt"] == 8
        assert audit["all_fonts_embedded"]
        assert audit["text_multiset_exact"]
        assert audit["neutral_rgb_300dpi"]
        assert audit["effective_path_strokes_05pt"]
        assert audit["audited_stroke_count"] > 0
        assert audit["image_resource_count"] == 0
        pdf = output / figure["output_pdf"]
        assert sha256(pdf) == figure["pdf_sha256"]
        assert figure["overall_checks_passed"]
        hashes[str(number)] = figure["pdf_sha256"]
        shutil.copyfile(pdf, author / f"fixture-图{number}.pdf")
    expected = write_json(tmp_path / "expected.json", [
        {"folder": author.name, "author": "fixture", "numbers": list(hashes), "verifiedHashes": hashes},
    ])
    inventory = journal("inventory", "--input", delivery, "--expected", expected, "--verify-pdf")
    verification = json.loads(inventory.stdout)["verification"]
    assert verification["pdfCount"] == 2
    assert not [issue for row in verification["findings"] for issue in row["issues"]]

    batch_data = json.loads(batch.read_text(encoding="utf-8"))
    write_json(batch, batch_data | {"source_root": r"D:\figures"})
    inaccessible = tmp_path / "windows-source-output"
    result = journal(*args, "--output", inaccessible, expected=2)
    error = json.loads(result.stderr.splitlines()[-1])["error"]
    assert error["code"] == "windows_path_requires_workstation"
    assert "Windows 工作机" in error["message"]
    assert not inaccessible.exists()
    write_json(batch, batch_data)

    font.unlink()
    blocked = tmp_path / "missing-font-output"
    result = journal(*args, "--output", blocked, expected=2)
    assert json.loads(result.stderr.splitlines()[-1])["error"]["code"] == "font_missing"
    assert not list(blocked.rglob("*.pdf"))

    for windows_path in (r"C:\Office\python.exe", r"\\server\share\python.exe"):
        machine["python"] = windows_path
        write_json(config, machine)
        result = journal(*args, "--output", blocked, expected=1)
        assert "Windows 工作机" in result.stderr

    result = journal("prepare-figures", "--input", source, "--output", blocked, expected=1)
    assert "Word 图源批量准备需在 Windows 工作机完成" in result.stderr


def test_linux_platform_guards_for_office_and_ocr(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from figure_citespace_auto import ocr
    from figure_preview_cache import convert
    from PIL import Image

    with pytest.raises(ValueError, match="Office COM 取源需在 Windows 工作机完成"):
        convert(tmp_path / "source.vsdx", tmp_path)
    with pytest.raises(ValueError, match="OCR 自动遮罩需在 Windows 工作机完成"):
        ocr(Image.new("RGB", (1, 1)))
