"""Carry verified semantic decisions across a narrowly scoped retry."""
from __future__ import annotations

from pathlib import Path
from typing import TypedDict

from .common import FigureError, digest_file, digest_json, read_json, resolve_source


class FigureKey(TypedDict):
    author: str
    id: str


def _key(figure: dict) -> tuple[str, str]:
    return figure.get("author", "未归属"), figure["id"]


def _previous(job: Path, state: dict) -> tuple[dict, str, list[dict]]:
    report_ref = state.get("latest_report")
    seal = state.get("latest_reply_file_sha256")
    if not report_ref or not seal:
        raise FigureError("delta_base_missing", "还没有可复用的已封存整批回复。请先运行一次完整回复。")
    attempt = resolve_source(job, report_ref).parent
    reply_file = resolve_source(job, str(attempt / "agent-reply.json"))
    if digest_file(reply_file) != seal:
        raise FigureError("delta_base_changed", "上一轮回复文件已变更，请核对后重新提交完整回复。")
    return read_json(reply_file), seal, read_json(attempt / "production-policy-exceptions.json")


def _selection_keys(selection: list[FigureKey]) -> set[tuple[str, str]]:
    if not isinstance(selection, list) or not all(
        isinstance(figure, dict) and set(figure) == {"author", "id"} and
        all(isinstance(value, str) for value in figure.values()) for figure in selection
    ):
        raise FigureError("delta_scope", "局部修改清单须为仅含 author 和 id 的对象列表。")
    keys = {_key(figure) for figure in selection}
    if not keys or len(keys) != len(selection):
        raise FigureError("delta_scope", "请选择至少一个图件，不能重复选择。")
    return keys


def revision_brief(job: Path, state: dict, selection: list[FigureKey]) -> dict:
    """Expose only the selected prior figures and their bound source pages."""
    base, seal, _ = _previous(job, state)
    keys = _selection_keys(selection)
    chosen = [figure for figure in base["figures"] if _key(figure) in keys]
    if len(chosen) != len(keys):
        raise FigureError("delta_scope", "请按上一轮回复明确选择要改的作者和图件 ID，不要重复或新增。")
    wanted = {(figure["source_id"], figure["page_id"]) for figure in chosen}
    brief = read_json(job / "agent-brief.json")
    sources = []
    for source in brief["sources"]:
        pages = [page for page in source["pages"] if (source["source_id"], page["id"]) in wanted]
        if pages:
            sources.append({**source, "pages": pages})
    return {
        "instruction": "仅返回 patch 对象。保留图件身份和来源页，只改本轮指定的问题。",
        "sources": sources,
        "unchanged_figures": len(base["figures"]) - len(chosen),
        "patch": {"base_reply_file_sha256": seal, "figures": chosen},
    }


def merge_patch(job: Path, state: dict, patch: dict, policy: list[dict] | None,
                selection: list[FigureKey]) -> tuple[dict, list[dict], int]:
    """Merge replacements in place. The caller verifies engine and source seals."""
    base, seal, previous_policy = _previous(job, state)
    if not isinstance(patch, dict) or set(patch) != {"base_reply_file_sha256", "figures"}:
        raise FigureError("delta_schema", "局部回复只接受上一轮回复 SHA 和需要替换的图件。")
    if patch["base_reply_file_sha256"] != seal:
        raise FigureError("delta_base_stale", "上一轮回复已更新。请重新领取局部修改清单。")
    changes = patch["figures"]
    if not isinstance(changes, list) or not 0 < len(changes) <= 80 or not all(
        isinstance(item, dict) and isinstance(item.get("id"), str) and
        isinstance(item.get("author", "未归属"), str) for item in changes
    ):
        raise FigureError("delta_schema", "局部回复须提供需要替换的完整单图对象。")
    replacements = {_key(item): item for item in changes}
    originals = {_key(item): item for item in base["figures"]}
    if len(replacements) != len(changes) or not replacements.keys() <= originals.keys():
        raise FigureError("delta_scope", "局部修改须沿用上一轮的作者及图号。新增、删图或拆图时提交完整回复。")
    if replacements.keys() != _selection_keys(selection):
        raise FigureError("delta_scope", "局部回复的图件集合与调用方指定的修改清单不一致。")
    for key, item in replacements.items():
        original = originals[key]
        if any(item.get(field) != original.get(field) for field in ("source_id", "page_id")):
            raise FigureError("delta_source_changed", "换源或换页须重新核对整批来源，不能作为局部修改。")
    figures = [replacements.get(_key(figure), figure) for figure in base["figures"]]
    if policy is not None and (not isinstance(policy, list) or not all(
        isinstance(item, dict) and isinstance(item.get("reply_sha256"), str) for item in policy
    )):
        raise FigureError("production_policy_exception_schema", "制作字号例外须为独立记录列表。")
    valid = {digest_json(figure) for figure in figures}
    explicit = {item["reply_sha256"] for item in policy or []}
    retained = [item for item in previous_policy if item["reply_sha256"] in valid - explicit]
    return {**base, "figures": figures}, [*retained, *(policy or [])], len(changes)
