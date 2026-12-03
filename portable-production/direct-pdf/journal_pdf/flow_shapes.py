from typing import Final

TERMINAL_LABELS: Final = frozenset({
    '开始', '结束', 'start', 'end', '进入平台', '进入预测', '训练结束', '预测结束',
})


def is_flow_terminal(text: str, role: str | None = None) -> bool:
    return role in ('start', 'end') or text.strip().lower() in TERMINAL_LABELS
