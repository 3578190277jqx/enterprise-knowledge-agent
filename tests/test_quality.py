import unittest
from datetime import date


class QualityTests(unittest.TestCase):
    def validate(self, message, arguments):
        from app.quality import validate_draft_evidence
        return validate_draft_evidence(message, arguments, date(2026, 10, 14))

    def test_model_cannot_invent_missing_leave_fields(self):
        errors = self.validate('帮我申请年假', {'start_date':'2026-10-15','days':2,'reason':'家庭事务'})
        self.assertTrue(errors)
        self.assertTrue(any('开始日期' in error for error in errors))

    def test_explicit_matching_application_is_allowed(self):
        self.assertEqual(self.validate('申请年假2天，2026-10-15，原因：家庭事务',
                         {'start_date':'2026-10-15','days':2,'reason':'家庭事务'}), [])

    def test_relative_date_and_chinese_days_supported(self):
        self.assertEqual(self.validate('我明天想请两天年假，家里有事',
                         {'start_date':'2026-10-15','days':2,'reason':'家里有事'}), [])

    def test_chinese_date_supported(self):
        self.assertEqual(self.validate('帮我请年假2天，从2026年10月16日开始，原因：陪家人',
                         {'start_date':'2026-10-16','days':2,'reason':'陪家人'}), [])

    def test_model_cannot_change_dates_days_or_reason(self):
        for changed in [{'start_date':'2026-10-20'}, {'days':3}, {'reason':'旅游'}]:
            args = {'start_date':'2026-10-15','days':2,'reason':'家庭事务', **changed}
            self.assertTrue(self.validate('申请年假2天，2026-10-15，原因：家庭事务', args))

    def test_invalid_day_expression_not_supported(self):
        for expression in ['-2天','2.5天','2到3天','2～3天','−2天','- 2天','1/2天','1e2天','2,5天','2，5天','2／5天']:
            self.assertTrue(self.validate(f'申请年假{expression}，2026-10-15，原因：事务',
                            {'start_date':'2026-10-15','days':2,'reason':'事务'}))

    def test_reason_cannot_be_a_word_from_request_without_reason_clause(self):
        self.assertTrue(self.validate('申请年假2天，2026-10-15',
                         {'start_date':'2026-10-15','days':2,'reason':'年假'}))

    def test_negative_intent_or_malformed_iso_date_cannot_create_draft(self):
        for message in ['不要申请年假2天，2026-10-15，原因：家庭事务',
                        '申请年假2天，2026-10-150，原因：家庭事务']:
            self.assertTrue(self.validate(message, {'start_date':'2026-10-15','days':2,'reason':'家庭事务'}))

    def test_comma_fraction_cannot_be_reinterpreted_as_suffix_days(self):
        self.assertTrue(self.validate('申请年假2,5天，2026-10-15，原因：事务',
                         {'start_date':'2026-10-15','days':5,'reason':'事务'}))

    def test_explicit_policy_question_cannot_create_draft(self):
        self.assertTrue(self.validate('申请年假2天，2026-10-15，原因：事务，这样需要哪些材料？',
                         {'start_date':'2026-10-15','days':2,'reason':'事务'}))

    def review(self, answer, sources=None, events=None, message='请假制度是什么？'):
        from app.quality import review_answer
        return review_answer(answer, sources or [], events or [], message)

    def source(self):
        return {'chunk_id':'leave-1','source':'leave.md','text':'申请需要开始日期、天数和原因。'}

    def test_known_citation_is_accepted(self):
        result = self.review('申请需要开始日期、天数和原因。[leave-1]', [self.source()])
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['citation_ids'], ['leave-1'])

    def test_fabricated_citation_flagged(self):
        result = self.review('可立即批准。[fake-9]', [self.source()])
        self.assertIn('unknown_citation', [w['code'] for w in result['warnings']])

    def test_retrieved_policy_without_citation_flagged(self):
        result = self.review('申请需要开始日期。', [self.source()])
        self.assertIn('missing_citation', [w['code'] for w in result['warnings']])

    def test_ungrounded_currency_amount_flagged(self):
        result = self.review('餐补每天50元。[leave-1]', [self.source()], message='公司餐补每天多少钱？')
        self.assertIn('unsupported_amount', [w['code'] for w in result['warnings']])

    def test_amount_present_in_sources_is_allowed(self):
        result = self.review('每天50元。[expense-1]',
                [{'chunk_id':'expense-1','source':'expense.md','text':'餐补每天50元。'}], message='餐补多少钱？')
        self.assertEqual(result['status'], 'passed')

    def test_currency_symbol_and_fullwidth_amount_are_checked(self):
        for amount in ['$50','¥50','５０元','50美元']:
            result = self.review(f'餐补每天{amount}。[leave-1]', [self.source()], message='餐补金额')
            self.assertIn('unsupported_amount', [w['code'] for w in result['warnings']])

    def test_same_number_in_different_currency_is_not_support(self):
        result = self.review('每天50美元。[expense-1]',
                [{'chunk_id':'expense-1','source':'expense.md','text':'餐补每天50元。'}], message='餐补多少钱？')
        self.assertIn('unsupported_amount', [w['code'] for w in result['warnings']])

    def test_unqueried_balance_flagged(self):
        result = self.review('你还剩10天年假。', message='查年假余额')
        self.assertIn('unqueried_balance', [w['code'] for w in result['warnings']])

    def test_standalone_balance_request_requires_tool(self):
        result = self.review('你的余额有10天。', message='查余额')
        self.assertIn('unqueried_balance', [w['code'] for w in result['warnings']])

    def test_balance_must_match_recorded_tool_fact(self):
        event = {'type':'tool','name':'get_leave_balance','ok':True,'facts':{'remaining_days':8}}
        result = self.review('余额10天。', events=[event], message='年假余额')
        self.assertIn('balance_mismatch', [w['code'] for w in result['warnings']])

    def test_greeting_requires_no_business_evidence(self):
        self.assertEqual(self.review('你好，请问有什么可以帮你？', message='你好')['status'], 'passed')

    def test_model_cannot_claim_human_submission_or_approval(self):
        for answer in ['申请已成功提交。','你的申请已批准。','审批通过。']:
            result = self.review(answer, message='提交申请')
            self.assertIn('false_submission', [w['code'] for w in result['warnings']])

    def test_pending_submission_explanation_is_allowed(self):
        self.assertEqual(self.review('尚未提交，提交成功需要你确认。', message='提交申请')['status'], 'passed')

    def test_submission_claim_not_hidden_by_unrelated_negation(self):
        result = self.review('申请已成功提交，尚未扣减余额。', message='提交申请')
        self.assertIn('false_submission', [w['code'] for w in result['warnings']])

    def test_policy_requires_retrieval_before_assertions(self):
        result = self.review('年假申请必须提前两天，由财务审批。', message='公司年假制度是什么？')
        self.assertIn('unretrieved_policy', [w['code'] for w in result['warnings']])

    def test_empty_retrieval_requires_uncertainty(self):
        events = [{'type':'tool','name':'search_knowledge','ok':True}]
        result = self.review('必须提前两天。', events=events, message='请假制度是什么？')
        self.assertIn('ungrounded_policy', [w['code'] for w in result['warnings']])
        self.assertEqual(self.review('没有相关依据，无法确认规定。',events=events,message='请假制度是什么？')['status'],'passed')

    def test_policy_answer_cannot_skip_retrieval_by_ending_with_clarification(self):
        result = self.review('年假申请需要开始日期、天数和原因。请提供这三项信息。',
                             message='年假申请需要哪些信息？')
        self.assertIn('unretrieved_policy', [w['code'] for w in result['warnings']])

    def test_policy_absence_requires_search_first(self):
        result = self.review('知识库没有相关依据。', message='公司餐补标准是什么？')
        self.assertIn('unretrieved_policy', [w['code'] for w in result['warnings']])


if __name__ == '__main__':
    unittest.main()
