"""Inspect the exact PDF bytes inventoried in the final author folders."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable-production"))
from task_quality.pdf_viewport import Finding, edge_text_review, page_box_issue


def check_pdf(data: bytes) -> tuple[list[Finding], list[Finding]]:
    """Return blocking findings and independent manual-review prompts."""
    issues: list[Finding] = []
    review: list[Finding] = []
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if not document.is_pdf:
            return [{"code": "unreadable-pdf", "message": "扩展名为 PDF 的正式文件无法按 PDF 读取。"}], review
        if len(document) != 1:
            return [{"code": "single-page-required", "message": "每个正式图号须对应一页 PDF。请拆分或重新导出。"}], review
        issue = page_box_issue(document[0])
        if issue is not None:
            issues.append(issue)
        review = edge_text_review(document[0])
    return issues, review


def main() -> int:
    """Read paths and byte identities from the inventory entry over stdin."""
    root = Path(sys.argv[1]).resolve()
    results = []
    for item in json.load(sys.stdin):
        relative: str = item["relative"]
        try:
            source = (root / relative).resolve()
            if not source.is_relative_to(root):
                raise OSError("正式文件路径越出交付目录。")
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                issues: list[Finding] = [{"code": "changed-after-inventory", "message": "文件在复验期间发生变化，请重新运行。"}]
                review: list[Finding] = []
            else:
                issues, review = check_pdf(data)
        except (OSError, ValueError, RuntimeError) as error:
            issues, review = [{"code": "unreadable-pdf", "message": str(error)}], []
        if issues or review:
            results.append({"file": relative, "issues": issues, "review": review})
    print(json.dumps(results, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
