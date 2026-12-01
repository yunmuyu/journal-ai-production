"""Replay public cases, and private pairs when JOURNAL_GOLDEN_DIR is set.

Private layout, matching the owner's box:

    $JOURNAL_GOLDEN_DIR/<issue>/<author>/source/
    $JOURNAL_GOLDEN_DIR/<issue>/<author>/final/

Optional index (not inside the cases tree):

    JOURNAL_GOLDEN_INDEX=/path/golden-index.json

Each index case is {"issue", "author", "source", "final"}. source is relative
to that author's source directory, final to final/. A gitignored
tests/golden/local/cases.json, when present, is replayed with the public
routing schema. Missing env is not a failure. A mismatched index is reported
in words and is not treated as a pass.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'portable-production'))
from production_rules.names import FigureNameError, validate_figure_stem
from production_rules.routing import route_source

PUBLIC_CASES = Path(__file__).resolve().parent / 'public' / 'cases.json'
LOCAL_CASES = Path(__file__).resolve().parent / 'local' / 'cases.json'
_PAIR_FIELDS = {'issue', 'author', 'source', 'final'}


def run_file(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return [f'{path.name} 不是一份可读的用例清单']
    cases = data.get('cases') if isinstance(data, dict) else None
    if not isinstance(cases, list):
        return [f'{path.name} 对不上用例清单：需要顶层的 cases 列表']
    problems = []
    for index, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            problems.append(f'{path.name} 第 {index} 条不是记录')
            continue
        if 'stem' in case:
            if not isinstance(case.get('valid'), bool):
                problems.append(f'{path.name} 第 {index} 条文件名用例要有 valid')
                continue
            try:
                validate_figure_stem(case['stem'])
                ok = True
            except FigureNameError:
                ok = False
            if ok != case['valid']:
                problems.append(str(case['stem']))
            continue
        if not {'name', 'route', 'redraw'} <= set(case):
            problems.append(f'{path.name} 第 {index} 条要有 name、route、redraw，或者 stem、valid')
            continue
        actual = route_source(str(case['name']), case.get('hint'))
        if actual['route'] != case['route'] or actual['redraw'] != case['redraw']:
            problems.append(str(case['name']))
    return problems


def _author_dirs(root: Path) -> list[Path]:
    authors = []
    for issue in root.iterdir():
        if not issue.is_dir() or issue.name.startswith('.'):
            continue
        for author in issue.iterdir():
            if author.is_dir() and not author.name.startswith('.'):
                authors.append(author)
    return authors


def _pair_problem(base: Path, folder: str, relative) -> str | None:
    if not isinstance(relative, str) or not relative.strip():
        return f'{folder} 是空的'
    raw = relative.strip()
    path = Path(raw)
    if path.is_absolute() or any(part == '..' for part in path.parts):
        return f'{raw} 不能写成绝对路径，也不能跳出作者目录'
    if path.parts and path.parts[0] == folder and (base / path).is_file():
        return (
            f'{raw} 多写了一层「{folder}」。索引里的 {folder} 只写该文件夹里面的文件名。'
            '目录和索引对不上，这一条没有拿去回归。'
        )
    expected = base / folder / path
    if expected.is_file():
        return None
    if (base / path).is_file():
        return (
            f'{raw} 写在作者目录这一层，程序要的是 {folder} 文件夹里面的文件。'
            '目录和索引对不上，这一条没有拿去回归。'
        )
    return f'找不到文件：{expected}'


def _index_cases(index: Path) -> tuple[list, list[str]]:
    if not index.is_file():
        return [], [f'JOURNAL_GOLDEN_INDEX 不存在: {index}']
    try:
        data = json.loads(index.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return [], [f'{index.name} 不是可读的索引']
    if isinstance(data, dict):
        cases = data.get('cases')
        if not isinstance(cases, list):
            return [], [f'{index.name} 对不上索引：需要 cases 列表，每条含 issue、author、source、final']
    elif isinstance(data, list):
        cases = data
    else:
        return [], [f'{index.name} 对不上索引：需要 cases 列表，或直接是记录列表']
    return cases, []


def check_private(root: Path, index: Path | None) -> list[str]:
    problems = []
    if not root.is_dir():
        return [f'JOURNAL_GOLDEN_DIR 不存在: {root}']
    authors = _author_dirs(root)
    if not authors:
        problems.append(f'{root} 下没有 <期次>/<作者> 目录')
    for author in authors:
        if not (author / 'source').is_dir() or not (author / 'final').is_dir():
            problems.append(f'{author.relative_to(root)} 缺少 source/ 或 final/')
    if index is None:
        return problems
    cases, index_problems = _index_cases(index)
    problems.extend(index_problems)
    if index_problems:
        return problems
    for case in cases:
        if not isinstance(case, dict):
            problems.append('索引有一条不是记录。这一条没有拿去回归。')
            continue
        if 'issue' not in case and ('name' in case or 'stem' in case):
            problems.append(
                '索引里有分流用例（name 或 stem）。期次对照要的是 issue、author、source、final。'
                '分流用例请放在 tests/golden/local/cases.json。这一条没有拿去回归。'
            )
            continue
        if not _PAIR_FIELDS <= set(case):
            problems.append('索引有一条对不上：每条都要有 issue、author、source、final。这一条没有拿去回归。')
            continue
        base = root / str(case['issue']) / str(case['author'])
        for key, folder in (('source', 'source'), ('final', 'final')):
            problem = _pair_problem(base, folder, case.get(key))
            if problem:
                problems.append(f'{case.get("issue")}/{case.get("author")}：{problem}')
    return problems


def collect(local_cases: Path | None, golden_dir: str | None, golden_index: str | None) -> list[str]:
    problems = run_file(PUBLIC_CASES)
    if local_cases is not None and local_cases.is_file():
        problems.extend(run_file(local_cases))
    if golden_dir:
        index = Path(golden_index) if golden_index else None
        problems.extend(check_private(Path(golden_dir), index))
    return problems


def main() -> int:
    private = os.environ.get('JOURNAL_GOLDEN_DIR')
    problems = collect(LOCAL_CASES, private, os.environ.get('JOURNAL_GOLDEN_INDEX'))
    if problems:
        print('golden mismatch: ' + ', '.join(problems))
        return 1
    print('golden ok' + (' (含私有目录)' if private else ''))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
