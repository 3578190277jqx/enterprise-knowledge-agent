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

    def test_provider_session_reuses_client_and_records_token_breakdown(self):
        from unittest.mock import patch
        settings = self.settings()
        replies = iter([
            {'choices': [{'message': {'role': 'assistant', 'content': None, 'tool_calls': [
                {'id': 'b1', 'type': 'function', 'function': {'name': 'get_leave_balance', 'arguments': '{}'}}]}}],
             'usage': {'prompt_tokens': 11, 'completion_tokens': 5, 'total_tokens': 16}},
            {'choices': [{'message': {'role': 'assistant', 'content': '余额10天。'}}],
             'usage': {'prompt_tokens': 20, 'completion_tokens': 4, 'total_tokens': 24}},
        ])
        provider = ChatProvider(settings, transport=httpx.MockTransport(lambda request: httpx.Response(200, json=next(replies))))
        created = []
        real_client = httpx.Client

        def tracking_client(*args, **kwargs):
            client = real_client(*args, **kwargs)
            created.append(client)
            return client

        with patch('app.provider.httpx.Client', side_effect=tracking_client):
            result = Agent(settings, provider).run('查年假余额')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].is_closed)
        self.assertEqual(result['usage'], {'total_tokens': 40, 'prompt_tokens': 31, 'completion_tokens': 9})

    def test_retry_after_header_is_honored_and_bounded(self):
        from unittest.mock import patch
        settings = self.settings()
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429, headers={'Retry-After': '999'})
            return httpx.Response(200, json={'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}]})

        provider = ChatProvider(settings, transport=httpx.MockTransport(handler))
        with patch('app.provider.time.sleep') as sleeper:
            reply = provider.complete([{'role': 'user', 'content': 'hi'}], [])
        self.assertEqual(reply['message']['content'], 'ok')
        self.assertEqual(reply['attempts'], 2)
        sleeper.assert_called_once_with(2.0)

    def test_malformed_env_values_raise_clean_chinese_errors(self):
        import os
        from unittest.mock import patch
        for key, bad_value in (('LLM_TIMEOUT_SECONDS', 'oops'),
                               ('LLM_TIMEOUT_SECONDS', 'nan'),
                               ('LLM_MAX_STEPS', 'abc'),
                               ('LLM_MAX_ATTEMPTS', 'xyz'),
                               ('LLM_EXTRA_BODY', '{bad-json')):
            with self.subTest(key=key, bad_value=bad_value):
                with patch.dict(os.environ, {key: bad_value}, clear=False):
                    with self.assertRaises(ValueError) as error:
                        Settings.from_env()
                self.assertNotIn(bad_value, str(error.exception))
