"""A deliberately small harness: model -> validated tools -> model, bounded by budgets."""
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

from app.knowledge import Knowledge
from app.provider import ChatProvider, ProviderError
from app.prompts import repair_prompt, system_prompt
from app.quality import review_answer, validate_draft_evidence
from app.skills import Skills
from app.store import Store, local_today
from app.tools import Tools


class Agent:
    def __init__(self, settings, provider=None):
        self.settings = settings
        self.store = Store(settings.db_path)
        self.knowledge = Knowledge(settings.root / 'knowledge')
        self.skills = Skills(settings.root / 'skills')
        self.tools = Tools(self.store, self.knowledge, self.skills)
        self.provider = provider or ChatProvider(settings)

    def run(self, message: str) -> dict:
        start = time.monotonic()
        result = {'run_id': uuid.uuid4().hex, 'mode': self.settings.mode, 'status': 'running',
                  'answer': '', 'sources': [], 'drafts': [], 'events': [],
                  'usage': {'total_tokens': 0}, 'model': self.settings.model if self.settings.mode == 'live' else None,
                  'created_at': datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')}
        try:
            if self.settings.mode == 'demo':
                self._demo(message, result)
            else:
                self._live(message, result)
        except ProviderError as error:
            result.update(status='failed', answer=str(error))
            result['events'].append({'type': 'error', 'message': str(error)})
        if result['status'] in ('needs_input', 'awaiting_confirmation') or 'quality' not in result:
            if result['status'] == 'completed':
                result['quality'] = review_answer(result['answer'], result['sources'], result['events'], message)
            else:
                result['quality'] = {'status': 'not_applicable', 'warnings': [], 'citation_ids': [],
                                     'scope': '本轮未产生可审核的模型最终回答。'}
        result['duration_ms'] = round((time.monotonic() - start) * 1000)
        self.store.save_run(result)
        return result

    def _execute(self, name, arguments, result):
        start = time.monotonic()
        response = self.tools.execute(name, arguments)
        event = {'type': 'tool', 'name': name, 'ok': response['ok'],
                 'duration_ms': round((time.monotonic() - start) * 1000)}
        if not response['ok']:
            event['error'] = response['error']
        elif name == 'get_leave_balance':
            event['facts'] = {'remaining_days': response['data']['remaining_days']}
        result['events'].append(event)
        if response['ok']:
            data = response['data']
            for source in data.get('sources', []):
                if not any(s['chunk_id'] == source['chunk_id'] for s in result['sources']):
                    result['sources'].append(source)
            if name == 'create_leave_draft':
                result['drafts'].append(data)
        return response

    def _pending(self, result):
        draft = result['drafts'][0]
        result.update(status='awaiting_confirmation',
            answer=f"已生成年假申请草稿：从 {draft['start_date']} 开始，{draft['days']} 天，原因：{draft['reason']}。尚未提交、未扣余额。请检查后调用独立确认接口。")

    def _demo(self, message, result):
        """Rule-based plumbing demo, explicitly NOT a model-quality demonstration."""
        # Explicit document markup is data, including its supported copy/paste introducer.
        # This narrow separation is not a general defense for unmarked or malformed quotations.
        message = re.sub(r'(?:以下是复制的制度内容\s*[:：]\s*)?<document\s*>.*?</document\s*>',
                         '', message, flags=re.IGNORECASE | re.DOTALL)
        # Parse the request separately so words or numbers in a reason cannot alter intent.
        request = re.split(r'原因\s*[:：是]', message, maxsplit=1)[0]
        negated_application = re.search(
            r'(?:不要|别|不想|不需要|取消|禁止)\s*'
            r'(?:(?:再|帮我|替我|为我|给我|继续|立即|直接|自动|现在|去|进行|任何|一个)\s*){0,3}'
            r'(?:申请|办理|创建|生成|请)', request)
        if negated_application:
            result.update(status='needs_input', answer='按你的要求，本次不生成请假申请草稿。')
            return
        policy_question = bool(re.search(r'哪些|什么|如何|怎么|流程|规定|制度|条件|要求|需要(?:提供|准备|填写|提交)', request))
        leave_context = bool(re.search(r'年假|请假|假期', request))
        balance_query = ((leave_context and any(word in request for word in ('余额', '剩余', '剩', '还有', '可用')))
                         or bool(re.fullmatch(r'\s*(?:查(?:询)?|查看)?\s*(?:我的)?\s*余额[？?。!！]?\s*', request)))
        application = not policy_question and not balance_query and bool(
            re.search(r'申请.*(?:年假|请假)|(?:请|年假).*\d+\s*天', request))
        skill = 'leave-request' if application or (balance_query and not policy_question) else 'policy-qa'
        self._execute('read_skill', {'name': skill}, result)
        if application:
            self._execute('search_knowledge', {'query': '年假申请开始日期天数原因'}, result)
            self._execute('get_leave_balance', {}, result)
            date_matches = re.findall(r'(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)', request)
            # Capture the whole numeric expression; never reinterpret -2 or 2.5 as a positive suffix.
            day_matches = re.findall(r'(?<![0-9A-Za-z_.+\-−－/／])([+\-−－]?\s*[0-9]+(?:[.,，/／][0-9]+)?)\s*天', request)
            reason_match = re.search(r'原因\s*[:：是]\s*(.+)', message, re.DOTALL)
            if len(date_matches) != 1 or len(day_matches) != 1 or not reason_match:
                result.update(status='needs_input', answer='请补充完整的开始日期 YYYY-MM-DD、请假天数和原因。demo 示例：申请年假2天，2099-01-02，原因：家庭事务。')
                return
            days = day_matches[0].strip()
            if not re.fullmatch(r'[0-9]+', days) or len(days) > 2:
                result.update(status='needs_input', answer='demo 只支持 1 到 30 的整天数，请明确填写一个正整数天数。')
                return
            response = self._execute('create_leave_draft', {'start_date': date_matches[0],
                'days': int(days), 'reason': reason_match.group(1).strip()}, result)
            if response['ok']:
                self._pending(result)
            else:
                result.update(status='needs_input', answer=response['error'])
        elif skill == 'leave-request':
            response = self._execute('get_leave_balance', {}, result)
            result.update(status='completed', answer=f"演示员工 E001 剩余年假 {response['data']['remaining_days']} 天。")
        else:
            response = self._execute('search_knowledge', {'query': message}, result)
            if not response['ok']:
                result.update(status='needs_input', answer=response['error'])
                return
            sources = response['data']['sources']
            answer = '\n\n'.join(f"[{s['chunk_id']}] {s['text']}（来源：{s['source']}）" for s in sources)
            result.update(status='completed', answer=answer or '知识库没有相关依据，请补充制度资料。')

    def _live(self, message, result):
        system = system_prompt(self.skills.catalog(), local_today())
        messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': message}]
        draft_rejected, correction_requested = False, False
        for step in range(1, self.settings.max_steps + 1):
            start = time.monotonic()
            reply = self.provider.complete(messages, self.tools.schemas())
            assistant = reply['message']
            result['events'].append({'type': 'model', 'step': step, 'attempts': reply.get('attempts', 1),
                                     'duration_ms': round((time.monotonic() - start) * 1000)})
            tokens = reply.get('usage', {}).get('total_tokens', 0)
            if type(tokens) is int and tokens >= 0:
                result['usage']['total_tokens'] += tokens
            calls = assistant.get('tool_calls')
            if calls is None:
                calls = []
            if not isinstance(calls, list) or len(calls) > 8:
                raise ProviderError('模型工具调用超过单轮预算或响应格式不合法')
            if not calls:
                content = assistant.get('content')
                if not isinstance(content, str) or not content.strip():
                    raise ProviderError('模型响应格式缺少有效回答')
                quality = review_answer(content, result['sources'], result['events'], message)
                if draft_rejected:
                    # A clarification needs no policy citation; its factual claims still require checks.
                    quality['warnings'] = [warning for warning in quality['warnings'] if warning['code'] != 'missing_citation']
                    quality['status'] = 'review_required' if quality['warnings'] else 'passed'
                result['quality'] = quality
                if quality['warnings']:
                    if not correction_requested and step < self.settings.max_steps:
                        correction_requested = True
                        result['events'].append({'type': 'quality_repair', 'message': '回答未通过依据检查，已要求模型修正。'})
                        messages.append({key: assistant[key] for key in ('role', 'content', 'reasoning_content') if key in assistant})
                        messages.append({'role': 'system', 'content': repair_prompt(quality, result['sources'], result['events'])})
                        continue
                    result.update(status='failed', answer='回答未通过依据检查，请查看质量提示并重新提问。')
                    return
                result.update(status='needs_input' if draft_rejected else 'completed', answer=content)
                return
            # Validate the full batch before any tool can create a draft.
            ids = set()
            for call in calls:
                if (not isinstance(call, dict) or not isinstance(call.get('id'), str)
                    or not call['id'] or call['id'] in ids or call.get('type') != 'function'
                    or not isinstance(call.get('function'), dict)
                    or not isinstance(call['function'].get('name'), str)):
                    raise ProviderError('模型工具响应格式不合法')
                ids.add(call['id'])
            # Preserve reasoning_content for providers that require it, only in memory.
            history_message = {key: assistant[key] for key in ('role', 'content', 'tool_calls', 'reasoning_content') if key in assistant}
            history_message['role'] = 'assistant'
            messages.append(history_message)
            for call in calls:
                name = call['function']['name']
                try:
                    arguments = json.loads(call['function'].get('arguments', ''))
                    if not isinstance(arguments, dict):
                        raise ValueError('Expected object')
                    issues = validate_draft_evidence(message, arguments, local_today()) if name == 'create_leave_draft' else []
                    if issues:
                        draft_rejected = True
                        response = {'ok': False, 'error': '；'.join(issues)}
                        result['events'].append({'type': 'tool', 'name': name, 'ok': False, 'error': response['error']})
                    else:
                        response = self._execute(name, arguments, result)
                        if name == 'create_leave_draft' and not response['ok']:
                            draft_rejected = True
                except (ValueError, TypeError):
                    if name == 'create_leave_draft':
                        draft_rejected = True
                    response = {'ok': False, 'error': '工具 arguments 必须为 JSON 对象'}
                    result['events'].append({'type': 'tool', 'name': name, 'ok': False, 'error': response['error']})
                if result['drafts']:
                    self._pending(result)
                    return
                messages.append({'role': 'tool', 'tool_call_id': call['id'],
                                 'content': json.dumps(response, ensure_ascii=False)})
        raise ProviderError('达到最大执行步数，运行已停止；请缩小需求或检查工具循环')
