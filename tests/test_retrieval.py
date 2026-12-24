import tempfile
import unittest
from pathlib import Path

from app.knowledge import Knowledge

ROOT = Path(__file__).resolve().parents[1]


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.knowledge = Knowledge(ROOT / 'knowledge')

    def test_paraphrase_queries_retrieve_expected_chunk(self):
        cases = (
            ('年假申请需要哪些信息', 'leave-1'),
            ('休假要写什么理由', 'leave-1'),
            ('申请年假要准备哪些事由', 'leave-1'),
            ('一次休假最多能请几天', 'leave-2'),
            ('年假能请半天吗', 'leave-2'),
            ('演示员工初始年假多少', 'leave-2'),
            ('需要提前给领导说交接吗', 'leave-3'),
            ('提交后主管算批准了吗', 'leave-3'),
            ('草稿会不会扣减余额', 'leave-1'),
            ('差旅报销需要什么材料', 'expense-1'),
            ('出差报账要提供哪些凭证', 'expense-1'),
            ('报销要交车票和清单吗', 'expense-1'),
            ('差旅结束后多久提交报销', 'expense-1'),
            ('出差饭补每天给多少', 'expense-2'),
            ('伙食补贴标准是什么', 'expense-2'),
            ('支持识别发票或转账吗', 'expense-2'),
        )
        for query, expected_chunk in cases:
            with self.subTest(query=query):
                hits = self.knowledge.search(query)
                self.assertTrue(hits, f'Expected hits for: {query}')
                self.assertEqual(hits[0]['chunk_id'], expected_chunk)

    def test_synonym_expansion_respects_domain_isolation(self):
        hits = self.knowledge.search('出差饭补和餐费凭证怎么算')
        self.assertTrue(hits)
        self.assertEqual({hit['source'] for hit in hits}, {'expense.md'})

        leave_hits = self.knowledge.search('休假理由和天数上限')
        self.assertTrue(leave_hits)
        self.assertEqual({hit['source'] for hit in leave_hits}, {'leave.md'})

    def test_mixed_domain_query_returns_both_sources(self):
        hits = self.knowledge.search('年假申请和差旅报销需要提供哪些资料')
        self.assertEqual({hit['source'] for hit in hits}, {'leave.md', 'expense.md'})

    def test_fullwidth_ascii_query_normalization(self):
        hits = self.knowledge.search('Ｅ００１初始余额')
        self.assertTrue(hits)
        self.assertEqual(hits[0]['chunk_id'], 'leave-2')

    def test_unrelated_and_blank_queries_return_empty(self):
        for query in ('年终奖有多少？', '社保每月交多少？', '火星量子航天燃料', '', '   ', '12345'):
            with self.subTest(query=query):
                self.assertEqual(self.knowledge.search(query), [])

    def test_top_k_bounds_result_count(self):
        self.assertEqual(len(self.knowledge.search('年假申请', top_k=1)), 1)
        self.assertEqual(self.knowledge.search('年假申请', top_k=0), [])
        self.assertLessEqual(len(self.knowledge.search('年假', top_k=10)), 3)

    def test_verbatim_match_outranks_synonym_only_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'a.md').write_text('# 制度\n\n差旅报销需要餐补标准。', encoding='utf-8')
            (root / 'b.md').write_text('# 制度\n\n差旅报销需要饭补标准。', encoding='utf-8')
            knowledge = Knowledge(root)
            hits = knowledge.search('餐补')
            self.assertEqual(hits[0]['chunk_id'], 'a-1')

    def test_crlf_empty_and_section_markdown_files_handled_safely(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'empty.md').write_text('   \r\n\r\n', encoding='utf-8')
            (root / 'guide.md').write_bytes(
                '# 员工手册\r\n\r\n## 考勤规则\r\n\r\n员工请假需提前报备。\r\n\r\n## 附件\r\n\r\n说明文档。'.encode('utf-8')
            )
            knowledge = Knowledge(root)
            hits = knowledge.search('提前报备')
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]['source'], 'guide.md')
            self.assertEqual(hits[0]['section'], '考勤规则')

    def test_inverted_index_and_idf_precomputed(self):
        self.assertTrue(self.knowledge.inverted_index)
        self.assertTrue(self.knowledge.idf)
        self.assertIn('年假', self.knowledge.doc_freq)
        self.assertEqual(set(self.knowledge.doc_freq), set(self.knowledge.idf))

    def test_list_documents_returns_safe_catalog(self):
        docs = self.knowledge.list_documents()
        self.assertEqual([doc['source'] for doc in docs], ['expense.md', 'leave.md'])
        self.assertEqual(docs[0]['chunk_count'], 2)
        self.assertEqual(docs[1]['chunk_count'], 3)
        self.assertTrue(all('chunk_id' in chunk and 'preview' in chunk for doc in docs for chunk in doc['chunks']))


if __name__ == '__main__':
    unittest.main()
