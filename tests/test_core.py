import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CoreTests(unittest.TestCase):
    def setUp(self):
        from app.knowledge import Knowledge
        from app.skills import Skills
        from app.store import Store
        from app.tools import Tools
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'test.db'
        self.store = Store(self.db)
        self.knowledge = Knowledge(ROOT / 'knowledge')
        self.skills = Skills(ROOT / 'skills')
        self.tools = Tools(self.store, self.knowledge, self.skills)

    def draft(self, days=2):
        return self.store.create_draft('2099-01-02', days, '家庭事务')

    def test_leave_search_returns_evidence(self):
        hits = self.knowledge.search('年假申请需要哪些信息')
        self.assertEqual(hits[0]['source'], 'leave.md')
        self.assertIn('开始日期', hits[0]['text'])

    def test_unrelated_query_has_no_evidence(self):
        self.assertEqual(self.knowledge.search('火星量子航天燃料'), [])

    def test_skill_can_be_read_but_path_traversal_rejected(self):
        self.assertIn('create_leave_draft', self.skills.read('leave-request'))
        with self.assertRaises(ValueError):
            self.skills.read('../../.env')

    def test_draft_does_not_consume_balance(self):
        self.assertEqual(self.draft()['status'], 'pending')
        self.assertEqual(self.store.balance()['remaining_days'], 10)

    def test_wrong_token_cannot_submit(self):
        draft = self.draft()
        with self.assertRaises(ValueError):
            self.store.confirm(draft['draft_id'], 'wrong')
        self.assertEqual(self.store.balance()['remaining_days'], 10)

    def test_repeated_confirmation_is_idempotent(self):
        draft = self.draft()
        first = self.store.confirm(draft['draft_id'], draft['confirmation_token'])
        second = self.store.confirm(draft['draft_id'], draft['confirmation_token'])
        self.assertEqual(first['status'], 'submitted')
        self.assertEqual(second['status'], 'submitted')
        self.assertEqual(self.store.balance()['remaining_days'], 8)

    def test_concurrent_confirmation_deducts_once(self):
        draft = self.draft()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.store.confirm(draft['draft_id'], draft['confirmation_token']), range(2)))
        self.assertTrue(all(r['status'] == 'submitted' for r in results))
        self.assertEqual(self.store.balance()['remaining_days'], 8)

    def test_balance_rechecked_at_submission(self):
        first, second = self.draft(7), self.draft(7)
        self.store.confirm(first['draft_id'], first['confirmation_token'])
        with self.assertRaises(ValueError):
            self.store.confirm(second['draft_id'], second['confirmation_token'])
        self.assertEqual(self.store.balance()['remaining_days'], 3)

    def test_state_survives_new_store(self):
        from app.store import Store
        draft = self.draft()
        reopened = Store(self.db)
        reopened.confirm(draft['draft_id'], draft['confirmation_token'])
        self.assertEqual(self.store.balance()['remaining_days'], 8)

    def test_unknown_tool_is_rejected(self):
        result = self.tools.execute('submit_leave', {})
        self.assertFalse(result['ok'])
        self.assertEqual(self.store.balance()['remaining_days'], 10)

    def test_invalid_days_and_identity_injection_rejected(self):
        for days in [True, '2', 0, 31, 1.5]:
            result = self.tools.execute('create_leave_draft', {'start_date': '2099-01-02', 'days': days, 'reason': '事务'})
            self.assertFalse(result['ok'])
        self.assertFalse(self.tools.execute('get_leave_balance', {'employee_id': 'E002'})['ok'])

    def test_bad_date_and_empty_reason_rejected(self):
        for start, reason in [('2020-01-01', '事务'), ('nonsense', '事务'), ('2099-01-02', ' ')]:
            self.assertFalse(self.tools.execute('create_leave_draft', {'start_date': start, 'days': 2, 'reason': reason})['ok'])

    def test_skill_metadata_parsed_strictly_from_frontmatter(self):
        from app.skills import Skills
        skill_root = Path(self.temp.name) / 'skills'
        good = skill_root / 'demo-skill'
        good.mkdir(parents=True)
        (good / 'SKILL.md').write_bytes(
            '---\r\nname: demo-skill\r\ndescription: 正确描述\r\n---\r\n\r\nname: evil-override\r\ndescription: 恶意覆盖\r\n'.encode('utf-8')
        )
        skills = Skills(skill_root)
        self.assertEqual(skills.catalog(), [{'name': 'demo-skill', 'description': '正确描述'}])

        bad = skill_root / 'no-frontmatter'
        bad.mkdir()
        (bad / 'SKILL.md').write_text('# Missing\nname: spoofed\ndescription: spoofed\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            Skills(skill_root)

    def test_wal_mode_enabled_and_legacy_drafts_table_migrated(self):
        import sqlite3
        from app.store import Store
        with self.store.connection() as db:
            mode = db.execute('PRAGMA journal_mode').fetchone()[0]
        self.assertEqual(mode.lower(), 'wal')

        legacy_db = Path(self.temp.name) / 'legacy.db'
        conn = sqlite3.connect(legacy_db)
        conn.executescript('''
            CREATE TABLE employees (id TEXT PRIMARY KEY, remaining_days INTEGER NOT NULL);
            INSERT INTO employees VALUES ('E001', 10);
            CREATE TABLE drafts (
                id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, start_date TEXT NOT NULL,
                days INTEGER NOT NULL, reason TEXT NOT NULL, token TEXT NOT NULL, status TEXT NOT NULL);
            CREATE TABLE runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            INSERT INTO drafts VALUES ('d1', 'E001', '2099-01-02', 2, '事务', 'tok1', 'pending');
        ''')
        conn.commit()
        conn.close()
        migrated = Store(legacy_db)
        drafts = migrated.list_drafts()
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]['draft_id'], 'd1')
        self.assertNotIn('confirmation_token', drafts[0])
        self.assertIn('created_at', drafts[0])
        self.assertIn('updated_at', drafts[0])

    def test_draft_cancel_lifecycle_and_idempotency(self):
        draft = self.draft(3)
        with self.assertRaises(ValueError):
            self.store.cancel_draft(draft['draft_id'], 'wrong')
        with self.assertRaises(LookupError):
            self.store.cancel_draft('missing', draft['confirmation_token'])
        first = self.store.cancel_draft(draft['draft_id'], draft['confirmation_token'])
        second = self.store.cancel_draft(draft['draft_id'], draft['confirmation_token'])
        self.assertEqual(first, {'draft_id': draft['draft_id'], 'status': 'cancelled', 'remaining_days': 10})
        self.assertEqual(second, first)
        with self.assertRaises(ValueError):
            self.store.confirm(draft['draft_id'], draft['confirmation_token'])

        submitted = self.draft(2)
        self.store.confirm(submitted['draft_id'], submitted['confirmation_token'])
        with self.assertRaises(ValueError):
            self.store.cancel_draft(submitted['draft_id'], submitted['confirmation_token'])
        self.assertEqual(self.store.balance()['remaining_days'], 8)

    def test_twelve_thread_concurrent_competing_drafts_never_overdraw(self):
        drafts = [self.draft(4) for _ in range(12)]

        def try_confirm(item):
            try:
                return self.store.confirm(item['draft_id'], item['confirmation_token'])
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(try_confirm, drafts))
        succeeded = [item for item in results if item is not None]
        self.assertEqual(len(succeeded), 2)
        self.assertEqual(self.store.balance()['remaining_days'], 2)


if __name__ == '__main__':
    unittest.main()
