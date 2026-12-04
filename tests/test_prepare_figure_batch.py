"""Verify manuscript identity and incremental extraction with real OOXML containers."""
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile


def test_batch_reextracts_only_the_changed_manuscript(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "prepare_figure_batch.py"
    root = tmp_path / "manuscripts"
    output = tmp_path / "evidence"

    def write_manuscript(folder: str, caption: str) -> None:
        home = root / folder
        home.mkdir(parents=True, exist_ok=True)
        with ZipFile(home / "article.docx", "w") as archive:
            archive.writestr("word/document.xml", f"""
              <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                xmlns:v="urn:schemas-microsoft-com:vml"
                xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
                <w:body><w:p><w:r><w:pict><v:shape><v:imagedata r:id="rId1"/></v:shape></w:pict></w:r></w:p>
                <w:p><w:r><w:t>图1 {caption}</w:t></w:r></w:p></w:body></w:document>""")
            archive.writestr("word/_rels/document.xml.rels", """
              <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                <Relationship Id="rId1" Target="media/image1.png"/>
              </Relationships>""")
            archive.writestr("word/media/image1.png", b"fixture-source")

    def run() -> dict:
        result = subprocess.run([sys.executable, "-X", "utf8", str(script), str(root), str(output)],
                                capture_output=True, encoding="utf-8", check=True)
        return json.loads(result.stdout)

    write_manuscript("01 示例作者", "第一篇")
    write_manuscript("02 示例作者", "第二篇")
    fresh = run()
    assert fresh["uniquelyPaired"] == 2
    assert fresh["reusedArticles"] == 0
    assert run()["reusedArticles"] == 2
    write_manuscript("02 示例作者", "第二篇修订")
    changed = run()
    assert changed["reusedArticles"] == 1
    assert changed["manifests"][0] == fresh["manifests"][0]
    assert changed["manifests"][1]["sha256"] != fresh["manifests"][1]["sha256"]

    single = subprocess.run(
        [sys.executable, "-X", "utf8", str(script), str(root / "01 示例作者"), str(output)],
        capture_output=True, encoding="utf-8", check=True,
    )
    assert json.loads(single.stdout)["manifests"] == fresh["manifests"][:1]

    attachment = root / "01 示例作者" / "图1_原图.svg"
    attachment.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/>'
        '<text x="0" y="8">Source</text></svg>',
        encoding="utf8",
    )
    updated = run()
    assert updated["reusedArticles"] == 2
    assert [(hint["number"], hint["route"]) for hint in updated["sourceHints"]] == [
        ("1", "verify-vector-source-first")
    ]
    attachment.with_name("图1_备用.svg").write_bytes(attachment.read_bytes())
    assert run()["sourceHints"] == []


def test_empty_input_reports_failure(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "prepare_figure_batch.py"
    root = tmp_path / "empty"
    root.mkdir()
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(script), str(root), str(tmp_path / "evidence")],
        capture_output=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["manifests"] == []


def test_runtime_preflight_identifies_missing_package_before_creating_output(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "prepare_figure_batch.py"
    output = tmp_path / "evidence"
    result = subprocess.run(
        [
            sys.executable, "-S", str(script), str(tmp_path / "input"),
            str(output), "--check-runtime", "1",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
        check=False,
    )
    assert result.returncode != 0
    assert "pairing-runtime-unavailable" in result.stderr
    assert "ImageHash" in result.stderr
    assert "--pairing-python" in result.stderr
    assert not output.exists()
