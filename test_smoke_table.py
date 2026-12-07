import json
from pathlib import Path
import tempfile
import unittest
from smoke_table import create_and_rename


class Tests(unittest.TestCase):
    def test_create_rename_verify_and_rerun(self):
        calls = []
        def fake(args):
            calls.append(args)
            if args[:2] == ['smartsheet', 'create']:
                return {'docid': 'test_doc', 'url': 'https://example.invalid/test'}
            if args[:3] == ['doc', 'names', 'update']:
                self.assertEqual(json.loads(args[-1])['new_name'], '新增')
                return {}
            return {'docs': [{'docid': 'test_doc', 'doc_name': '新增'}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.json'
            self.assertEqual(create_and_rename(fake, path)['stage'], 'verified')
            create_and_rename(fake, path)
            self.assertEqual(len(calls), 3)

    def test_uncertain_creation_not_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.json'
            def failed(args):
                raise RuntimeError('网络超时')
            with self.assertRaises(RuntimeError):
                create_and_rename(failed, path)
            with self.assertRaisesRegex(RuntimeError, '不会再次创建'):
                create_and_rename(failed, path)


if __name__ == '__main__':
    unittest.main()
