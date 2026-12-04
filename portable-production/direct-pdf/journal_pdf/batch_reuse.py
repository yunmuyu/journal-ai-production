"""Reuse verified candidate files in a new, isolated direct-PDF batch."""
from __future__ import annotations

from pathlib import Path
import shutil
from stat import FILE_ATTRIBUTE_REPARSE_POINT
from typing import TypedDict

import fontTools
import pymupdf

from .common import FigureError, digest_file, digest_json, resolve_source, safe_name
from .journal_rules import load_rules


class Artifact(TypedDict):
    path: str
    sha256: str


def batch_environment(source: Path, font: str, engine: str) -> str:
    """Seal shared source bytes as well as font and rendering versions."""
    files: dict[str, str] = {}
    for file in sorted(source.rglob("*")):
        if file.is_symlink() or getattr(file.lstat(), "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
            raise FigureError("batch_reuse_linked_source", "增量批次须使用独立素材快照；请先解析链接再制作。")
        if file.is_file():
            files[file.relative_to(source).as_posix()] = digest_file(file)
    return digest_json({
        "source": str(source), "files": files, "font": font, "engine": engine,
        "pymupdf": pymupdf.VersionBind, "fonttools": fontTools.__version__, "rules": load_rules(),
    })


def artifact_manifest(result: dict, output: Path) -> list[Artifact]:
    paths = [result["output_pdf"], result["preview"]]
    paths.extend(str(Path(result["output_pdf"]).with_name(name)) for name in ("report.json", "figure.spec.json"))
    if result.get("reference_preview"):
        paths.append(result["reference_preview"])
    return [{"path": name, "sha256": digest_file(resolve_source(output, name))} for name in paths]


def restore_candidate(previous: Path, output: Path, spec: dict, result: dict,
                      recorded: list[Artifact]) -> bool:
    """Verify the whole candidate before copying anything into the new batch."""
    if result.get("id") != spec["id"] or result.get("spec_hash") != digest_json(spec):
        return False
    prefix = Path(safe_name(spec.get("author", "未归属"))) / safe_name(spec["id"])
    if Path(result["output_pdf"]) != prefix / (spec["id"] + ".pdf"):
        return False
    if Path(result["preview"]) != prefix / (spec["id"] + ".png"):
        return False
    if result.get("reference_preview") and Path(result["reference_preview"]) != prefix / "reference.png":
        return False
    try:
        if recorded != artifact_manifest(result, previous):
            return False
        pdf = resolve_source(previous, result["output_pdf"])
        if digest_file(pdf) != result["pdf_sha256"]:
            return False
    except (OSError, FigureError, KeyError):
        return False
    destination = output / prefix
    destination.mkdir(parents=True, exist_ok=False)
    for artifact in recorded:
        original = resolve_source(previous, artifact["path"])
        target = destination / original.name
        shutil.copyfile(original, target)
        if digest_file(target) != artifact["sha256"]:
            raise FigureError("batch_reuse_artifact_changed", "旧候选在复制时发生改变。请在新目录重新运行。")
    return True
