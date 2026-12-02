"""Check raster diagram transcription against a separate reviewed source record."""
from __future__ import annotations

from difflib import SequenceMatcher

from .common import FigureError


def _unwrapped(text: str) -> str:
    return text.replace("\r", "").replace("\n", "")


class DiagramTranscription:
    """Bind one reviewed text to each consumed source region."""

    def __init__(self, record: dict, source_sha256: str, page_id: str) -> None:
        if (
            not isinstance(record, dict)
            or set(record) != {"source_sha256", "page_id", "regions"}
            or record["source_sha256"] != source_sha256
            or record["page_id"] != page_id
            or not isinstance(record["regions"], dict)
            or not record["regions"]
        ):
            raise FigureError(
                "diagram_transcription_required",
                "请先按原图逐框核录，提交绑定当前源哈希和页号的 source_transcription。",
            )
        self.regions = record["regions"]
        self.used: set[str] = set()

    def resolve(self, ref: str, proposed: str | None = None, *, node: str = "") -> str:
        """Use the reviewed text and permit line breaks in the proposed text."""
        original = self.regions.get(ref)
        if not isinstance(original, str) or not original.strip():
            raise FigureError(
                "diagram_transcription_region_missing",
                "此节点缺少原文。请找到该候选区域的原图局部，逐字核录后更新转录清单。",
                ref=ref, node=node,
            )
        if ref in self.used:
            raise FigureError(
                "duplicate_node_ref", "同一转录区域已使用，请核对是否重复排了节点或连线文字。",
                ref=ref, node=node,
            )
        if proposed is not None:
            expected, actual = _unwrapped(original), _unwrapped(proposed)
            if expected != actual:
                changes = [
                    {"operation": op, "expected": expected[a:b], "actual": actual[c:d]}
                    for op, a, b, c, d in SequenceMatcher(None, expected, actual, autojunk=False).get_opcodes()
                    if op != "equal"
                ]
                raise FigureError(
                    "diagram_source_text_mismatch",
                    "排版文字与原图转录不同。请删除节点的手录文字直接引用原文，或按差异恢复原字后再生成。",
                    ref=ref, node=node, original=original, proposed=proposed, changes=changes,
                )
        self.used.add(ref)
        return original if proposed is None else proposed

    def require_complete(self) -> None:
        """Reject omission of a reviewed region from the layout."""
        unused = sorted(self.regions.keys() - self.used)
        if unused:
            raise FigureError(
                "diagram_transcription_unused",
                "有已核录的原图文字未进入排版。请按区域编号补回对应节点或连线文字。",
                refs=unused,
            )
