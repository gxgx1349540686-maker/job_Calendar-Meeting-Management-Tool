import json
import sqlite3
import unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

from workflow import Workflow


class OutputBudget(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.w = Workflow.__new__(Workflow)
        self.w.db = sqlite3.connect(':memory:')
        self.addCleanup(self.w.db.close)
        self.w.model = 'deepseek-flash'

    def response(self, content, finish):
        return N(choices=[N(message=N(content=content), finish_reason=finish)], usage=None)

    async def call(self, responses, **options):
        create = AsyncMock(side_effect=responses)
        self.w.llm = N(chat=N(completions=N(create=create)))
        with patch('context_bridge.prepare', side_effect=lambda messages: (messages, {})):
            result = await self.w.extract('提取JSON', '输入', **options)
        return result, create.call_args_list

    async def test_length_retry_expands_budget_and_preserves_real_model(self):
        result, calls = await self.call([
            self.response('', 'length'), self.response('{"ok":true}', 'stop')
        ], max_tokens=8192, reasoning_effort='low')
        self.assertEqual(result, {'ok': True})
        self.assertEqual([c.kwargs['max_tokens'] for c in calls], [8192, 16384])
        self.assertTrue(all(c.kwargs['model'] == 'deepseek-flash' for c in calls))
        self.assertTrue(all(c.kwargs['reasoning_effort'] == 'low' for c in calls))
        self.assertEqual(self.w.db.execute('SELECT count(*) FROM agent_model_diagnostics').fetchone()[0], 2)

    async def test_other_nodes_keep_default_effort(self):
        _, calls = await self.call([self.response('{}', 'stop')])
        self.assertNotIn('reasoning_effort', calls[0].kwargs)
        self.assertEqual(calls[0].kwargs['max_tokens'], 1800)

    async def test_provider_specific_option_does_not_leak(self):
        self.w.model = 'other-configured-model'
        _, calls = await self.call([self.response('{}', 'stop')], reasoning_effort='low')
        self.assertNotIn('reasoning_effort', calls[0].kwargs)


if __name__ == '__main__':
    unittest.main()
