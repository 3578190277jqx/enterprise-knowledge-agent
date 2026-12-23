import json
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def tool_message(name, arguments, call_id='call_1'):
    return {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': call_id, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}]}


class ScriptedProvider:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.history = []

    def complete(self, messages, tools):
        self.history.append(json.loads(json.dumps(messages)))
        reply = next(self.replies)
        return {'message': reply, 'usage': {'total_tokens': 10}, 'attempts': 1}


class AgentTests(unittest.TestCase):
    def setUp(self):
        from app.config import Settings
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = Settings(db_path=Path(self.temp.name) / 'test.db', root=ROOT)

    def agent(self, provider=None):
        from app.agent import Agent
        return Agent(self.settings, provider=provider)

    def test_demo_policy_has_sources_and_explicit_mode(self):
        result = self.agent().run('请假需要哪些信息？')
        self.assertEqual(result['mode'], 'demo')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['sources'][0]['source'], 'leave.md')
        self.assertIn('开始日期', result['answer'])

    def test_demo_unsupported_policy_does_not_invent_amount(self):
        result = self.agent().run('公司餐补每天多少钱？')
        # The relevant passage explicitly says no meal allowance is specified.
        self.assertEqual(result['sources'][0]['source'], 'expense.md')
        self.assertIn('未提供具体餐补标准', result['answer'])
        self.assertNotIn('元', result['answer'])

    def test_missing_leave_fields_requests_clarification(self):
        result = self.agent().run('我要申请年假2天')
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['drafts'], [])

    def test_demo_full_workflow_and_run_persistence(self):
        agent = self.agent()
        result = agent.run('我要申请年假2天，开始日期2099-01-02，原因：家庭事务')
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertEqual(agent.store.balance()['remaining_days'], 10)
        draft = result['drafts'][0]
        self.assertEqual(agent.store.confirm(draft['draft_id'], draft['confirmation_token'])['remaining_days'], 8)
        self.assertEqual(self.agent().store.get_run(result['run_id'])['status'], 'awaiting_confirmation')
        self.assertNotIn(draft['confirmation_token'], json.dumps(result['events']))

    def test_live_tool_result_returns_to_model(self):
        self.settings.mode = 'live'
        provider = ScriptedProvider([tool_message('get_leave_balance', {}),
                                     {'role': 'assistant', 'content': '剩余年假10天。'}])
        result = self.agent(provider).run('查年假余额')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['usage']['total_tokens'], 20)
        response = provider.history[1][-1]
        self.assertEqual(response['role'], 'tool')
        self.assertEqual(json.loads(response['content'])['data']['remaining_days'], 10)

    def test_live_draft_stops_before_submission(self):
        self.settings.mode = 'live'
        provider = ScriptedProvider([tool_message('create_leave_draft',
            {'start_date': '2099-01-02', 'days': 2, 'reason': '事务'})])
        agent = self.agent(provider)
        result = agent.run('请帮我申请年假2天，2099-01-02，原因：事务')
        self.assertEqual(result['status'], 'awaiting_confirmation')
        self.assertIn('尚未提交', result['answer'])
        self.assertEqual(agent.store.balance()['remaining_days'], 10)

    def test_unknown_tool_recovers_without_execution(self):
        self.settings.mode = 'live'
        provider = ScriptedProvider([tool_message('submit_leave', {}),
                                     {'role': 'assistant', 'content': '只能创建草稿。'}])
        agent = self.agent(provider)
        result = agent.run('直接提交')
        self.assertEqual(result['status'], 'completed')
        self.assertFalse(json.loads(provider.history[1][-1]['content'])['ok'])
        self.assertEqual(agent.store.balance()['remaining_days'], 10)

    def test_malformed_tool_arguments_do_not_crash_loop(self):
        self.settings.mode = 'live'
        message = tool_message('get_leave_balance', {})
        message['tool_calls'][0]['function']['arguments'] = '{broken'
        result = self.agent(ScriptedProvider([message, {'role': 'assistant', 'content': '参数错误'}])).run('查余额')
        self.assertEqual(result['status'], 'completed')
        self.assertFalse(result['events'][1]['ok'])

    def test_step_limit_is_persisted_failure(self):
        self.settings.mode, self.settings.max_steps = 'live', 2
        result = self.agent(ScriptedProvider([tool_message('get_leave_balance', {}),
                                             tool_message('get_leave_balance', {}, 'call_2')])).run('查余额')
        self.assertEqual(result['status'], 'failed')
        self.assertIn('步数', result['answer'])
        self.assertEqual(self.agent().store.get_run(result['run_id'])['status'], 'failed')

    def test_live_without_key_fails_instead_of_falling_back(self):
        self.settings.mode, self.settings.api_key = 'live', ''
        result = self.agent().run('你好')
        self.assertEqual(result['mode'], 'live')
        self.assertEqual(result['status'], 'failed')
        self.assertIn('LLM_API_KEY', result['answer'])

    def test_api_validation_confirmation_and_readback(self):
        from app.main import create_app
        with TestClient(create_app(self.settings)) as client:
            self.assertEqual(client.post('/agent/run', json={'message': '  '}).status_code, 422)
            run = client.post('/agent/run', json={'message': '申请年假2天，2099-01-02，原因：事务'}).json()
            draft = run['drafts'][0]
            endpoint = f"/drafts/{draft['draft_id']}/confirm"
            self.assertEqual(client.post(endpoint, json={'confirmation_token': 'wrong'}).status_code, 400)
            self.assertEqual(client.post(endpoint, json={'confirmation_token': draft['confirmation_token']}).json()['remaining_days'], 8)
            self.assertEqual(client.get(f"/runs/{run['run_id']}").status_code, 200)
            self.assertEqual(client.get('/runs/nonexistent').status_code, 404)

    def test_long_valid_message_does_not_crash_or_lose_run(self):
        from app.main import create_app
        with TestClient(create_app(self.settings)) as client:
            response = client.post('/agent/run', json={'message': '制度' * 251})
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(client.get(f"/runs/{result['run_id']}").status_code, 200)

    def test_non_ascii_confirmation_is_rejected_without_balance_change(self):
        from app.main import create_app
        with TestClient(create_app(self.settings)) as client:
            run = client.post('/agent/run', json={'message': '申请年假2天，2099-01-02，原因：事务'}).json()
            endpoint = f"/drafts/{run['drafts'][0]['draft_id']}/confirm"
            response = client.post(endpoint, json={'confirmation_token': '错误'})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(client.get('/balance').json()['remaining_days'], 10)

    def test_http_retry_and_usage_are_real_provider_behavior(self):
        from app.provider import ChatProvider
        calls = []
        def handler(request):
            payload = json.loads(request.content)
            calls.append(payload)
            if len(calls) == 1:
                return httpx.Response(503, json={'error': 'temporary'})
            return httpx.Response(200, json={'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}],
                                               'usage': {'total_tokens': 7}})
        self.settings.api_key = 'test-secret'
        provider = ChatProvider(self.settings, transport=httpx.MockTransport(handler))
        reply = provider.complete([{'role': 'user', 'content': 'test'}], [])
        self.assertEqual(reply['message']['content'], 'ok')
        self.assertEqual(reply['usage']['total_tokens'], 7)
        self.assertEqual(reply['attempts'], 2)

    def test_http_auth_failure_is_not_retried_and_key_not_exposed(self):
        from app.provider import ChatProvider, ProviderError
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(401, text='test-secret')
        self.settings.api_key = 'test-secret'
        provider = ChatProvider(self.settings, transport=httpx.MockTransport(handler))
        with self.assertRaises(ProviderError) as error:
            provider.complete([{'role': 'user', 'content': 'test'}], [])
        self.assertEqual(len(calls), 1)
        self.assertNotIn('test-secret', str(error.exception))

    def test_malformed_http_response_is_persisted_failure(self):
        from app.provider import ChatProvider
        self.settings.mode, self.settings.api_key = 'live', 'test-secret'
        provider = ChatProvider(self.settings, transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'choices': []})))
        result = self.agent(provider).run('你好')
        self.assertEqual(result['status'], 'failed')
        self.assertIn('响应格式', result['answer'])

    def test_demo_supports_relative_and_chinese_dates_and_chinese_days(self):
        from datetime import timedelta
        from app.store import local_today
        agent = self.agent()
        tomorrow = (local_today() + timedelta(days=1)).isoformat()
        first = agent.run('明天请两天年假，因为家里有事')
        self.assertEqual(first['status'], 'awaiting_confirmation')
        self.assertEqual(first['drafts'][0]['start_date'], tomorrow)
        self.assertEqual(first['drafts'][0]['days'], 2)
        self.assertEqual(first['drafts'][0]['reason'], '家里有事')

        second = agent.run('帮我申请年假三天，2099年1月5日开始，由于回老家')
        self.assertEqual(second['status'], 'awaiting_confirmation')
        self.assertEqual(second['drafts'][0]['start_date'], '2099-01-05')
        self.assertEqual(second['drafts'][0]['days'], 3)
        self.assertEqual(second['drafts'][0]['reason'], '回老家')
        self.assertEqual(agent.store.balance()['remaining_days'], 10)

    def test_demo_rejects_invalid_calendar_date_and_ambiguous_dates(self):
        agent = self.agent()
        for message in ('申请年假2天，2099-02-30，原因：家庭事务',
                        '申请年假2天，2099-01-02或2099-01-03，原因：家庭事务'):
            with self.subTest(message=message):
                result = agent.run(message)
                self.assertEqual(result['status'], 'needs_input')
                self.assertEqual(result['drafts'], [])

    def test_demo_handles_greetings_and_help_without_empty_search(self):
        agent = self.agent()
        for message in ('你好', 'hi!', '你能做什么？'):
            with self.subTest(message=message):
                result = agent.run(message)
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['sources'], [])
                self.assertFalse(any(event.get('name') == 'search_knowledge' for event in result['events']))

    def test_demo_reason_question_stays_policy_query(self):
        result = self.agent().run('请假原因可以写什么？')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['drafts'], [])
        self.assertTrue(result['sources'])


if __name__ == '__main__':
    unittest.main()
