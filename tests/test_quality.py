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

    def test_live_duration_and_date_must_match_whole_expression(self):
        args = {'start_date': '2026-10-17', 'days': 2, 'reason': '看病'}
        self.assertEqual(self.validate('大后天请两天年假，原因：看病', args), [])
        self.assertEqual(self.validate('申请年假，2026-10-17，2天，原因：看病', args), [])
        for duration, days in [('一到两天', 2), ('二点五天', 5), ('两天半', 2), ('1，2天', 2)]:
            with self.subTest(duration=duration):
                self.assertTrue(self.validate(f'大后天请{duration}年假，原因：看病', {**args, 'days': days}))
        self.assertTrue(self.validate('大后天请两天年假，因为看病，不要申请', args))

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

    def test_quoted_document_cannot_supply_draft_fields_or_intent(self):
        message = '帮我申请年假2天。<document attr="x">2026-10-15，原因：家庭事务</document>'
        errors = self.validate(message, {'start_date': '2026-10-15', 'days': 2, 'reason': '家庭事务'})
        self.assertTrue(errors)
        self.assertTrue(any('开始日期' in error for error in errors))
        self.assertTrue(any('原因' in error for error in errors))

    def test_extended_negation_blocks_draft_but_submission_negation_passes(self):
        for message in ('不要帮我直接申请年假2天，2026-10-15，原因：家庭事务',
                        '别再给我创建年假草稿2天，2026-10-15，原因：家庭事务',
                        '不打算继续办理年假2天，2026-10-15，原因：家庭事务'):
            with self.subTest(message=message):
                errors = self.validate(message, {'start_date': '2026-10-15', 'days': 2, 'reason': '家庭事务'})
                self.assertTrue(any('明确要求' in error for error in errors))
        allowed = self.validate('不要提交，帮我生成年假申请草稿2天，2026-10-15，原因：家庭事务',
                                {'start_date': '2026-10-15', 'days': 2, 'reason': '家庭事务'})
        self.assertEqual(allowed, [])

    def test_chinese_numeral_and_colloquial_currency_amounts_detected(self):
        from decimal import Decimal
        from app.quality import monetary_amounts
        for text, expected in (('餐补五十元', {('CNY', Decimal('50'))}),
                               ('补贴两百块钱', {('CNY', Decimal('200'))}),
                               ('每天50块', {('CNY', Decimal('50'))}),
                               ('差旅费三千五百元', {('CNY', Decimal('3500'))}),
                               ('模块设计，两块砖头，元旦放假', set())):
            with self.subTest(text=text):
                self.assertEqual(monetary_amounts(text), expected)
        for answer in ('餐补每天五十元。[leave-1]', '餐补每天50块钱。[leave-1]', '餐补两百块。[leave-1]'):
            with self.subTest(answer=answer):
                result = self.review(answer, [self.source()], message='公司餐补每天多少钱？')
                self.assertIn('unsupported_amount', [w['code'] for w in result['warnings']])

    def test_false_registration_and_deduction_claims_flagged_with_negation_exemptions(self):
        for answer in ('已完成申请提交。', '已为您登记。', '已登记成功。', '余额已扣减。', '年假已扣减。', '扣减成功。', '已扣除2天。'):
            with self.subTest(answer=answer):
                result = self.review(answer, message='申请年假')
                self.assertIn('false_submission', [w['code'] for w in result['warnings']])
        for safe in ('草稿尚未登记，确认后才扣减。', '不会扣除年假，未扣减余额。'):
            with self.subTest(safe=safe):
                self.assertEqual(self.review(safe, message='申请年假')['status'], 'passed')

    def test_balance_claim_aliases_checked(self):
        event = {'type': 'tool', 'name': 'get_leave_balance', 'ok': True, 'facts': {'remaining_days': 8}}
        for answer in ('你还有10天年假。', '当前可用10天。'):
            with self.subTest(answer=answer):
                result = self.review(answer, events=[event], message='还有多少可用年假？')
                self.assertIn('balance_mismatch', [w['code'] for w in result['warnings']])


if __name__ == '__main__':
    unittest.main()
