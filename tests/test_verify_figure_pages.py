"""Exercise the final-inventory PDF scanner with synthetic page objects."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pymupdf


def test_final_pdf_scanner_distinguishes_blockers_from_edge_review(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[1] / "scripts" / "verify_figure_pages.py"
    inputs: list[dict[str, str]] = []
    for name, edge_text, old_crop in (
        ("figure-ok.pdf", False, False),
        ("figure-fragment.pdf", True, False),
        ("figure-crop.pdf", False, True),
    ):
        with pymupdf.open() as document:
            page = document.new_page(width=100, height=100)
            page.insert_text((8, 20), "Random Guess", fontsize=8)
            page.insert_text((8, 150), "hidden artwork label", fontsize=8)
            if edge_text:
                page.insert_text((102, 60), "ess", fontsize=8)
            if old_crop:
                page.set_cropbox(pymupdf.Rect(0, 0, 100, 75))
            data = document.tobytes()
        (tmp_path / name).write_bytes(data)
        inputs.append({"relative": name, "sha256": hashlib.sha256(data).hexdigest()})
    inputs.append({"relative": "figure-ok.pdf", "sha256": "0" * 64})

    result = subprocess.run(
        [sys.executable, str(script), str(tmp_path)], input=json.dumps(inputs),
        encoding="utf-8", capture_output=True, check=True,
    )
    fragment, crop, changed = json.loads(result.stdout)
    assert fragment["file"] == "figure-fragment.pdf"
    assert fragment["issues"] == []
    assert fragment["review"][0]["code"] == "off-page-text-object"
    assert crop["issues"][0]["code"] == "page-box-mismatch"
    assert changed["issues"][0]["code"] == "changed-after-inventory"
