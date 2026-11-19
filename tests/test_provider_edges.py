import tempfile
import unittest
from pathlib import Path

import httpx

from app.agent import Agent
from app.config import Settings
from app.provider import ChatProvider

ROOT = Path(__file__).resolve().parents[1]


class ProviderEdgeTests(unittest.TestCase):
    def settings(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Settings(mode='live', api_key='test-only-secret', root=ROOT, db_path=Path(directory.name) / 'test.db')

    def test_timeout_budget_finishes_with_persisted_failure(self):
        settings = self.settings()
        requests = []
        def handler(request):
            requests.append(request)
            raise httpx.ReadTimeout('test-only-secret', request=request)
        agent = Agent(settings, ChatProvider(settings, transport=httpx.MockTransport(handler)))
        result = agent.run('查余额')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(len(requests), 2)
        self.assertNotIn(settings.api_key, str(result))
        self.assertEqual(agent.store.get_run(result['run_id'])['status'], 'failed')

    def test_invalid_tool_batch_fails_before_any_draft(self):
        settings = self.settings()
        calls = [{'id': 'same', 'type': 'function', 'function': {'name': 'create_leave_draft',
                  'arguments': '{"start_date":"2099-01-02","days":2,"reason":"事务"}'}}] * 2
        response = {'choices': [{'message': {'role': 'assistant', 'content': None, 'tool_calls': calls}}]}
        provider = ChatProvider(settings, transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response)))
        agent = Agent(settings, provider)
        result = agent.run('申请')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['drafts'], [])
        with agent.store.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM drafts').fetchone()[0], 0)

    def test_too_many_tool_calls_are_rejected_before_side_effects(self):
        settings = self.settings()
        calls = [{'id': str(index), 'type': 'function', 'function': {'name': 'get_leave_balance', 'arguments': '{}'}}
                 for index in range(9)]
        response = {'choices': [{'message': {'role': 'assistant', 'content': None, 'tool_calls': calls}}]}
        agent = Agent(settings, ChatProvider(settings, transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response))))
        result = agent.run('查询')
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(any(event['type'] == 'tool' for event in result['events']))
