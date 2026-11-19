import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        from app.config import Settings
        from app.main import create_app

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.api = create_app(Settings(db_path=Path(self.temp.name) / 'test.db', root=ROOT))
        self.client = TestClient(self.api)
        self.addCleanup(self.client.close)
        self.store = self.api.state.agent.store

    def static_client(self):
        from app.config import Settings
        from app.main import create_app

        root = Path(self.temp.name) / 'static-fixture'
        web = root / 'web'
        web.mkdir(parents=True)
        (web / 'index.html').write_text('<!doctype html><title>Dashboard fixture</title>', encoding='utf-8')
        (web / 'app.js').write_text('const dashboardFixture = true;', encoding='utf-8')
        (root / 'private.txt').write_text('Private fixture outside web', encoding='utf-8')
        client = TestClient(create_app(Settings(db_path=root / 'test.db', root=root)))
        self.addCleanup(client.close)
        return client

    def test_dashboard_root_serves_html(self):
        response = self.static_client().get('/')

        self.assertEqual(response.status_code, 200)
        self.assertIn('text/html', response.headers['content-type'])
        self.assertEqual(response.text, '<!doctype html><title>Dashboard fixture</title>')

    def test_assets_serve_only_web_directory(self):
        client = self.static_client()

        script = client.get('/assets/app.js')

        self.assertEqual(script.status_code, 200)
        self.assertEqual(script.text, 'const dashboardFixture = true;')
        for path in ('/assets/private.txt', '/assets/%2e%2e/private.txt',
                     '/assets/%2e%2e/app/main.py', '/assets/%2e%2e/data/agent.db'):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404)

    def save_run(self, run_id, **fields):
        payload = {'run_id': run_id, 'mode': 'demo', 'status': 'completed',
                   'answer': '已经完成', 'duration_ms': 12, 'model': None,
                   'events': [], 'drafts': [], 'sources': [], 'usage': {'total_tokens': 0}}
        payload.update(fields)
        self.store.save_run(payload)

    def test_history_is_newest_first_and_contains_only_safe_summaries(self):
        self.save_run('older')
        self.save_run('newer', answer='答' * 220,
                      created_at='2026-10-14T08:00:00+08:00',
                      drafts=[{'confirmation_token': 'private-confirmation-token'}],
                      events=[{'raw_payload': 'private-raw-payload'}])

        response = self.client.get('/runs?limit=1')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [{'run_id': 'newer', 'mode': 'demo',
            'status': 'completed', 'answer_preview': '答' * 160,
            'duration_ms': 12, 'model': None, 'created_at': '2026-10-14T08:00:00+08:00'}])
        self.assertNotIn('private-confirmation-token', response.text)
        self.assertNotIn('private-raw-payload', response.text)
        self.assertEqual([item['run_id'] for item in self.client.get('/runs').json()], ['newer', 'older'])

    def test_history_default_limit_is_ten(self):
        for number in range(12):
            self.save_run(f'run-{number}')

        response = self.client.get('/runs')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['run_id'] for item in response.json()],
                         [f'run-{number}' for number in range(11, 1, -1)])
        self.assertEqual(len(self.client.get('/runs?limit=50').json()), 12)

    def test_history_rejects_limits_outside_budget(self):
        for value in ('0', '-1', '51', 'not-an-integer'):
            with self.subTest(limit=value):
                self.assertEqual(self.client.get('/runs', params={'limit': value}).status_code, 422)

    def test_draft_readback_tracks_confirmation_without_rewriting_run(self):
        run_response = self.client.post('/agent/run', json={
            'message': '申请年假2天，2099-01-02，原因：家庭事务'})
        self.assertEqual(run_response.status_code, 200)
        original = run_response.json()
        draft = original['drafts'][0]
        draft_url = '/drafts/' + draft['draft_id']

        pending = self.client.get(draft_url)

        self.assertEqual(pending.status_code, 200)
        expected = {'draft_id': draft['draft_id'], 'employee_id': 'E001',
                    'start_date': '2099-01-02', 'days': 2, 'reason': '家庭事务', 'status': 'pending'}
        self.assertEqual(pending.json(), expected)
        self.assertNotIn(draft['confirmation_token'], pending.text)

        confirmed = self.client.post(draft_url + '/confirm', json={
            'confirmation_token': draft['confirmation_token']})

        self.assertEqual(confirmed.status_code, 200)
        expected['status'] = 'submitted'
        current = self.client.get(draft_url)
        self.assertEqual(current.json(), expected)
        self.assertNotIn('confirmation_token', json.dumps(current.json()))
        self.assertEqual(self.client.get('/balance').json()['remaining_days'], 8)
        self.assertEqual(self.client.get('/runs/' + original['run_id']).json(), original)

    def test_missing_draft_returns_not_found(self):
        response = self.client.get('/drafts/missing')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {'detail': '申请不存在'})


if __name__ == '__main__':
    unittest.main()
