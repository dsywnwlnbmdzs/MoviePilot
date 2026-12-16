import ast
import importlib.util
import unittest
from pathlib import Path

path = Path(__file__).resolve().parent / 'patch_python_warnings.py'
if not path.is_file():
    path = Path(__file__).resolve().parents[1] / 'patch_python_warnings.py'
spec = importlib.util.spec_from_file_location('compat', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class CompatibilityTests(unittest.TestCase):
    def test_predicate_distinguishes_boolean_and_integer(self):
        source = '\n'.join(f'def {fn}(pred):\n    return (pred is 0, pred is not 1)\n' for fn in sorted(m.WALKERS))
        fixed, count = m.patch_iterdir(source)
        self.assertEqual(count, 8)
        m.clean_compile(fixed, 'iterdir-fixture')
        scope = {}
        exec(fixed, scope)
        for fn in m.WALKERS:
            for value, expected in [(True, (False, True)), (False, (False, True)), (0, (True, True)), (1, (False, False)), (2, (False, True)), (1.0, (False, True))]:
                self.assertEqual(scope[fn](value), expected)
        self.assertEqual(m.patch_iterdir(fixed), (fixed, 0))
        with self.assertRaises(ValueError):
            m.patch_iterdir('def _iterdir_bfs(pred):\n    return pred is 0\n')

    def test_finally_preserves_partial_count_and_cleanup(self):
        source = '''def get_remaining_open_count(resource, failure):
    def gen_step():
        cache = [resource]
        try:
            if failure:
                raise failure
        finally:
            for f in cache:
                f.close()
            return len(cache)
    return gen_step()
'''
        fixed, count = m.patch_p115client(source)
        self.assertEqual(count, 1)
        m.clean_compile(fixed, 'p115-fixture')
        scope = {}
        exec(fixed, scope)
        call = scope['get_remaining_open_count']
        class Resource:
            closed = False
            def close(self):
                self.closed = True
        for err in (None, OSError('limit'), StopIteration()):
            r = Resource()
            self.assertEqual(call(r, err), 1)
            self.assertTrue(r.closed)
        for err in (GeneratorExit(), KeyboardInterrupt()):
            r = Resource()
            with self.assertRaises(type(err)):
                call(r, err)
            self.assertTrue(r.closed)
        self.assertEqual(m.patch_p115client(fixed), (fixed, 0))
        with self.assertRaises(ValueError):
            m.patch_p115client(source.replace('return len(cache)', 'return 0'))


if __name__ == '__main__':
    unittest.main()
