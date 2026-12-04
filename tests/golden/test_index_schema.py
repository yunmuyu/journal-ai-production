"""The local regression index must say what does not match. It must not pass a mismatch."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_golden


def _box(root: Path) -> None:
    author = root / '2026-11' / '张三'
    (author / 'source').mkdir(parents=True)
    (author / 'final').mkdir()
    (author / 'source' / 'a.png').write_bytes(b'png')
    (author / 'final' / 'a.pdf').write_bytes(b'%PDF')


class GoldenIndexTests(unittest.TestCase):
    def test_public_cases_still_pass(self):
        self.assertEqual(run_golden.collect(None, None, None), [])

    def test_local_routing_cases_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cases.json'
            path.write_text(json.dumps({
                'cases': [{'name': '网页截图.png', 'hint': '网页截图', 'route': 'raster-only', 'redraw': False}],
            }, ensure_ascii=False), encoding='utf-8')
            self.assertEqual(run_golden.collect(path, None, None), [])
            path.write_text(json.dumps({
                'cases': [{'name': '网页截图.png', 'hint': '网页截图', 'route': 'vector-diagram', 'redraw': True}],
            }, ensure_ascii=False), encoding='utf-8')
            self.assertIn('网页截图.png', run_golden.collect(path, None, None))

    def test_routing_index_is_explained_instead_of_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _box(root)
            index = root / 'index.json'
            index.write_text(json.dumps({
                'cases': [{'name': 'a.png', 'route': 'raster-only', 'redraw': False}],
            }), encoding='utf-8')
            problems = run_golden.collect(None, str(root), str(index))
            self.assertTrue(any('分流用例' in item for item in problems))

    def test_extra_folder_prefix_is_explained_and_not_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _box(root)
            index = root / 'index.json'
            index.write_text(json.dumps({
                'cases': [{
                    'issue': '2026-11', 'author': '张三',
                    'source': 'source/a.png', 'final': 'a.pdf',
                }],
            }, ensure_ascii=False), encoding='utf-8')
            problems = run_golden.collect(None, str(root), str(index))
            self.assertTrue(problems)
            self.assertTrue(any('多写了一层' in item for item in problems))

    def test_matching_pair_passes_and_absolute_path_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _box(root)
            index = root / 'index.json'
            index.write_text(json.dumps({
                'cases': [{'issue': '2026-11', 'author': '张三', 'source': 'a.png', 'final': 'a.pdf'}],
            }, ensure_ascii=False), encoding='utf-8')
            self.assertEqual(run_golden.collect(None, str(root), str(index)), [])
            index.write_text(json.dumps({
                'cases': [{'issue': '2026-11', 'author': '张三', 'source': str(root / 'a.png'), 'final': 'a.pdf'}],
            }, ensure_ascii=False), encoding='utf-8')
            problems = run_golden.collect(None, str(root), str(index))
            self.assertTrue(any('绝对路径' in item for item in problems))

    def test_hidden_folder_is_ignored_and_a_visible_extra_folder_still_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _box(root)
            (root / '2026-11' / '.notes').mkdir()
            self.assertEqual(run_golden.collect(None, str(root), None), [])
            (root / '2026-11' / '备注').mkdir()
            problems = run_golden.collect(None, str(root), None)
            self.assertTrue(any('备注' in item and 'source' in item for item in problems))

    def test_broken_index_is_explained(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _box(root)
            index = root / 'index.json'
            index.write_text('{', encoding='utf-8')
            problems = run_golden.collect(None, str(root), str(index))
            self.assertTrue(any('不是可读的索引' in item for item in problems))


if __name__ == '__main__':
    unittest.main()
