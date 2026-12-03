import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pymupdf as pdf


ROOT = Path(__file__).resolve().parents[2]


def test_curve_scope_preserves_text_and_requires_performance_evidence(tmp_path):
    source = tmp_path / "source.pdf"
    with pdf.open() as model:
        page = model.new_page(width=170, height=130)
        page.draw_line((10, 12), (150, 12))
        page.insert_text((25, 112), "Voltage/V", fontsize=8)
        scope = b"q 20 30 130 75 re W n .5 G .3 w "
        for row in range(12):
            scope += b" ".join(
                f"{22+i*.25:.2f} {52+row*2+8*math.sin(i*.012):.4f} {'m' if i==0 else 'l'}".encode()
                for i in range(481)
            ) + b" S "
        scope += b"Q"
        page.draw_line((15, 19), (140, 19))
        model.update_stream(page.get_contents()[-1], scope)
        with pdf.open() as outer:
            outer.new_page(width=170, height=130).show_pdf_page(page.rect, model, 0)
            outer.save(source)
    env = dict(os.environ, JFW_PYTHON=sys.executable)
    output = tmp_path / "result"
    base = ["node", "journal.mjs", "dense-curves", "apply", str(source)]
    blocked = subprocess.run([*base, str(output)], cwd=ROOT, env=env, capture_output=True)
    assert blocked.returncode and not output.exists()
    inspected = subprocess.run(
        ["node", "journal.mjs", "dense-curves", "inspect", str(source)],
        cwd=ROOT, env=env, capture_output=True, check=True,
    )
    record = json.loads(inspected.stdout)
    request = tmp_path / "request.json"
    review = {
        "figure": "Figure 3.2", "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "candidate": record["candidates"][0]["id"], "confirmed_curves_only": True,
        "evidence_kind": "user_report",
        "performance_evidence": "Illustrator visibly freezes when opening this curve-heavy chart.",
    }
    for invalid in ({"confirmed_curves_only": False}, {"performance_evidence": " "},
                    {"source_sha256": "stale"}, {"candidate": "unverified"}):
        request.write_text(json.dumps({**review, **invalid}))
        refused = subprocess.run([*base, str(output), str(request)], cwd=ROOT, env=env, capture_output=True)
        assert refused.returncode and not output.exists()
    request.write_text(json.dumps(review))
    subprocess.run([*base, str(output), str(request)], cwd=ROOT, env=env, check=True)
    with pdf.open(output / source.name) as result:
        assert result[0].get_text().strip() == "Voltage/V"
        assert len(result[0].get_image_info()) == 1
        assert len(result[0].get_drawings()) == 1
    audit = json.loads((output / "dense-curves-report.json").read_text(encoding="utf-8"))
    assert audit["must_report"] and audit["status"] == "awaiting_visual_review"
    assert audit["after"] == 1


def test_scope_with_extra_vector_objects_is_not_offered(tmp_path):
    with pdf.open() as doc:
        page = doc.new_page(width=170, height=130)
        page.draw_line((15, 19), (140, 19))
        data = b"q 20 30 130 75 re W n .5 G 22 40 m " + b"30 50 l " * 5001 + b"S 30 35 m 31 36 l S Q"
        doc.update_stream(page.get_contents()[0], data)
        with pdf.open() as outer:
            outer.new_page(width=170, height=130).show_pdf_page(page.rect, doc, 0)
            source = tmp_path / "mixed.pdf"
            outer.save(source)
    result = subprocess.check_output(
        ["node", "journal.mjs", "dense-curves", "inspect", str(source)], cwd=ROOT,
        env=dict(os.environ, JFW_PYTHON=sys.executable),
    )
    assert json.loads(result)["candidates"] == []


def test_scatter_scope_leaves_matching_legend_symbol_vector(tmp_path):
    marker = (
        b"30 40 m 30 38.9 30.9 38 32 38 c 33.1 38 34 38.9 34 40 c "
        b"34 41.1 33.1 42 32 42 c 30.9 42 30 41.1 30 40 c h B* "
    )
    style = b"1 g .25 .25 .25 RG 0 J .3 w "
    clip = b"q 20 30 130 75 re W n "
    source = tmp_path / "scatter.pdf"
    with pdf.open() as doc:
        page = doc.new_page(width=170, height=130)
        page.draw_line((15, 19), (140, 19))
        page.insert_text((25, 112), "Time/s", fontsize=8)
        page.draw_line((10, 15), (40, 15))
        xref = page.get_contents()[-1]
        with pdf.open() as outer:
            doc.update_stream(xref, clip + style + marker * 1250 + b"Q q " + style + marker + b"Q")
            outer.new_page(width=170, height=130).show_pdf_page(page.rect, doc, 0)
            outer.save(source)
    cmd = ["node", "journal.mjs", "dense-vectors"]
    env = dict(os.environ, JFW_PYTHON=sys.executable)
    info = json.loads(subprocess.check_output([*cmd, "inspect", str(source)], cwd=ROOT, env=env))
    assert [(item["kind"], item["markers"]) for item in info["candidates"]] == [("scatter", 1250)]
    review = tmp_path / "review.json"
    review.write_text(json.dumps(dict(figure="Figure 4", candidate=info["candidates"][0]["id"],
                                      source_sha256=info["source_sha256"], confirmed_data_only=True,
                                      evidence_kind="reproduced", performance_evidence="Measured delay")))
    output = tmp_path / "candidate"
    subprocess.run([*cmd, "apply", str(source), str(output), str(review)], cwd=ROOT, env=env, check=True)
    with pdf.open(output / source.name) as final:
        assert final[0].get_text().strip() == "Time/s"
        assert len(final[0].get_image_info()) == 1
        assert [len(path["items"]) for path in final[0].get_drawings()] == [1, 4]
