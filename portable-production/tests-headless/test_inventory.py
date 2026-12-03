import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'direct-pdf'))
from figure_audit.guard_checks import inventory_leaks


def test_vector_rebuild_reports_missing_text_numbers_nodes_and_edges():
    report = inventory_leaks(
        {'texts': ['A12', '保留'], 'nodes': ['甲', '乙'], 'edges': ['甲-乙']},
        {'texts': ['A12'], 'nodes': ['甲'], 'edges': []},
    )
    assert report['skipped'] is False and report['ok'] is False
    assert report['texts']['missing'] == {'保留': 1}
    assert report['numbers']['missing'] == {}
    assert report['nodes']['missing'] == ['乙']
    assert report['edges']['missing'] == ['甲-乙']
    assert set(report['leaked']) == {'texts', 'nodes', 'edges'}


def test_matching_counts_and_a_dropped_number_are_not_called_equal():
    same = inventory_leaks(
        {'texts': ['12'], 'nodes': 2, 'edges': 1},
        {'texts': ['12'], 'nodes': 2, 'edges': 1},
    )
    assert same['ok'] is True and same['numbers']['missing'] == {}
    dropped = inventory_leaks(
        {'texts': ['12', '3'], 'nodes': 2, 'edges': 1},
        {'texts': ['12'], 'nodes': 2, 'edges': 1},
    )
    assert dropped['ok'] is False
    assert dropped['numbers']['missing']['3.0'] == 1
    assert 'numbers' in dropped['leaked']


def test_absent_graph_is_reported_instead_of_a_silent_pass():
    report = inventory_leaks({'texts': ['A']}, {'texts': ['A']})
    assert report['ok'] is True
    assert report['nodes']['unchecked'] == '没有节点清单'
    assert report['edges']['unchecked'] == '没有连线清单'
