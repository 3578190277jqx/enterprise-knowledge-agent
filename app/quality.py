"""Conservative, testable checks. These checks do not prove semantic correctness."""
import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal

NUMBER = r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
UNITS = r'人民币|RMB|CNY|美元|USD|欧元|EUR|港元|HKD|英镑|GBP|元'
MONEY = re.compile(rf'(?P<prefix>{UNITS}|¥|\$|€|£)\s*(?P<before>{NUMBER})'
                   rf'|(?P<after>{NUMBER})\s*(?P<suffix>{UNITS})', re.IGNORECASE)
CURRENCIES = {'人民币':'CNY','RMB':'CNY','CNY':'CNY','元':'CNY','¥':'CNY',
              '美元':'USD','USD':'USD','$':'USD','欧元':'EUR','EUR':'EUR','€':'EUR',
              '港元':'HKD','HKD':'HKD','英镑':'GBP','GBP':'GBP','£':'GBP'}


def monetary_amounts(text: str) -> set[tuple[str, Decimal]]:
    amounts = set()
    for match in MONEY.finditer(unicodedata.normalize('NFKC', text)):
        unit = match['prefix'] or match['suffix']
        value = match['before'] or match['after']
        amounts.add((CURRENCIES[unit.upper()], Decimal(value.replace(',', ''))))
    return amounts


def _days_from_text(message: str) -> list[int]:
    if (re.search(r'\d+\s*(?:到|至|~|～|-)\s*\d+\s*天', message)
        or re.search(r'[+\-−﹣－]\s*\d+(?:\.\d+)?\s*天', message)
        or re.search(r'\d+[.,，/／]\d+\s*天', message)):
        return []
    values = re.findall(r'(?<![A-Za-z0-9.,，+/／−﹣－-])(\d+(?:\.\d+)?|[一二两三四五六七八九十]+)\s*天', message)
    digits = {'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10}
    result = []
    for value in values:
        if value.isdigit():
            result.append(int(value))
        elif value in digits:
            result.append(digits[value])
        elif '十' in value and len(value) <= 3:
            before, after = value.split('十', 1)
            if (not before or before in digits) and (not after or after in digits):
                result.append((digits.get(before, 1) * 10) + digits.get(after, 0))
            else:
                return []
        else:
            return []
    return result


def _dates_from_text(message: str, today: date) -> set[str]:
    values = set(re.findall(r'(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)', message))
    for year, month, day in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', message):
        try:
            values.add(date(int(year), int(month), int(day)).isoformat())
        except ValueError:
            values.add('invalid-date')
    for word, offset in [('今天', 0), ('明天', 1), ('后天', 2)]:
        if word in message:
            values.add((today + timedelta(days=offset)).isoformat())
    return values


def validate_draft_evidence(message: str, arguments: dict, today: date) -> list[str]:
    errors = []
    if (not re.search(r'申请|请假|请.{0,10}年假', message)
        or re.search(r'(?:不要|别|不想|不需要|禁止|勿|取消|不打算|不准备)\s*(?:帮我|替我|给我)?\s*(?:申请|办理|创建|生成|请)', message)
        or re.search(r'需要哪些|需要什么|哪些材料|什么材料|申请流程|申请条件|如何申请|怎么申请', message)):
        errors.append('用户没有明确要求生成申请，请先询问是否办理')
    dates = _dates_from_text(message, today)
    if len(dates) != 1 or arguments.get('start_date') not in dates:
        errors.append('开始日期缺失、存在歧义或与用户输入不一致，请追问')
    days = _days_from_text(message)
    proposed_days = arguments.get('days')
    if len(days) != 1 or type(proposed_days) is not int or proposed_days != days[0]:
        errors.append('请假天数缺失、不是明确整数或与用户输入不一致，请追问')
    reason = arguments.get('reason')
    normalize = lambda text: re.sub(r'[\s，。,:：;；！？!?]+', '', text)
    named_reason = re.search(r'(?:原因\s*[:：是为]?|因为|由于)\s*(.+)', message)
    reason_clauses = [named_reason.group(1)] if named_reason else [
        clause for clause in re.split(r'[，,；;]', message)[1:]
        if not re.search(r'年假|请假|申请|\d+|今天|明天|后天|开始|日期|原因', clause)]
    if (not isinstance(reason, str) or not normalize(reason)
        or not any(normalize(reason) in normalize(clause) for clause in reason_clauses)):
        errors.append('请假原因必须来自用户原话；缺失时请追问，不得编造')
    return errors


def review_answer(answer: str, sources: list[dict], events: list[dict], message: str) -> dict:
    warnings = []
    def warn(code, text):
        warnings.append({'code': code, 'message': text})

    known = {source['chunk_id'] for source in sources}
    ids = list(dict.fromkeys(re.findall(r'[\[【]([a-zA-Z0-9_-]+)[\]】]', answer)))
    if any(identifier not in known for identifier in ids):
        warn('unknown_citation', '引用编号不在本次检索结果中，只能引用已检索的 chunk_id')
    if sources and not any(identifier in known for identifier in ids):
        warn('missing_citation', '有检索依据但回答未引用，请使用 [chunk_id] 标明来源')

    evidence_amounts = set().union(*(monetary_amounts(source['text']) for source in sources))
    if monetary_amounts(answer) - evidence_amounts:
        warn('unsupported_amount', '回答包含原文没有提供的金额，请删除推测并说明缺少依据')

    for sentence in re.split(r'[。；;!！\n]', answer):
        for claim in re.finditer(r'已(?:经)?(?:成功)?提交|提交成功|已批准|审批通过', sentence):
            prefix = re.split(r'[，,]', sentence[:claim.start()])[-1][-12:]
            suffix = re.split(r'[，,]', sentence[claim.end():])[0][:16]
            if (not re.search(r'尚未|没有|不能|不会|未|不代表|不等于|不是|需要|只有|必须|确认后', prefix)
                and not re.search(r'需要|只有|才能|必须|确认后', suffix)):
                warn('false_submission', 'Agent 本轮只能生成草稿，不能声称已提交或已获批准')
                break
        if any(warning['code'] == 'false_submission' for warning in warnings):
            break

    standalone_balance = bool(re.fullmatch(r'\s*(?:查(?:询)?|查看)?\s*(?:我的)?\s*余额[？?。!！]?\s*', message))
    is_balance_request = standalone_balance or (('年假' in message or '请假' in message)
        and any(term in message for term in ('余额','剩余','还剩','还有')))
    policy_request = bool(re.search(r'制度|政策|规定|材料|标准|如何|怎么|哪些|什么', message)
                          and re.search(r'年假|请假|报销|差旅|餐补|发票|制度|政策', message))
    clarification = bool(re.search(r'请(?:先)?(?:补充|提供|告诉|填写|确认)|还需要(?:你)?(?:提供|补充)|开始日期.*[？?]|原因.*[？?]', answer))
    absence = bool(re.search(r'没有相关|没有.*依据|未提供|未规定|未找到|缺少.*依据|无法确认|不知道|不清楚', answer))
    if policy_request and not is_balance_request and not sources:
        searched = any(event.get('name') == 'search_knowledge' and event.get('ok') for event in events)
        if not searched:
            warn('unretrieved_policy', '制度结论必须先调用 search_knowledge 获取依据，不能直接用模型记忆回答')
        elif searched and not absence and not clarification:
            warn('ungrounded_policy', '本次检索没有相关依据，请明确说明无法确认，不得编造制度')
    balances = [event for event in events if event.get('name') == 'get_leave_balance' and event.get('ok')]
    claims = re.findall(r'(?:余额|剩余|还剩)\D{0,12}(\d+)\s*天', answer)
    if is_balance_request and re.search(r'\d+\s*天', answer) and not balances:
        warn('unqueried_balance', '回答个人余额前必须调用 get_leave_balance，不得使用制度中的初始余额')
    if balances and claims:
        remaining = balances[-1].get('facts', {}).get('remaining_days')
        if remaining is not None and any(int(value) != remaining for value in claims):
            warn('balance_mismatch', '回答中的余额与本次工具查询结果不一致')
    return {'status':'review_required' if warnings else 'passed', 'warnings':warnings,
            'citation_ids':ids, 'scope':'规则检查仅覆盖引用编号、金额和余额；不能证明回答语义完全正确。'}
