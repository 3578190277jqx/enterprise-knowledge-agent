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


if __name__ == '__main__':
    unittest.main()
