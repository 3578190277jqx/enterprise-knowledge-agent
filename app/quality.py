"""Conservative, testable checks. These checks do not prove semantic correctness."""
import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal

NUMBER = r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
CN_DIGITS = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
             '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
CN_SMALL_UNITS = {'十': 10, '百': 100, '千': 1000}
CN_NUM_CHARS = r'零〇一二两三四五六七八九十百千万'
UNITS = r'人民币|RMB|CNY|美元|USD|欧元|EUR|港元|HKD|英镑|GBP|块钱|元|块'
MONEY = re.compile(
    rf'(?P<prefix>人民币|RMB|CNY|美元|USD|欧元|EUR|港元|HKD|英镑|GBP|¥|\$|€|£)\s*(?P<before>{NUMBER})'
    rf'|(?P<after>{NUMBER})\s*(?P<suffix>{UNITS})(?!旦|素|件|气|勋|老|音|宵|帅|首|宝|祖|神|凶|年|朝|代|曲|一次|函数|方程|砖|石|木|板|布|冰|肉|铁|田|地|区|域|链|糖|饼|头|状)',
    re.IGNORECASE,
)
CN_MONEY = re.compile(
    rf'(?P<cn>[{CN_NUM_CHARS}]+)\s*(?P<unit>块钱|元|块)'
    r'(?!旦|素|件|气|勋|老|音|宵|帅|首|宝|祖|神|凶|年|朝|代|曲|一次|函数|方程|砖|石|木|板|布|冰|肉|铁|田|地|区|域|链|糖|饼|头|状)'
)
CURRENCIES = {'人民币': 'CNY', 'RMB': 'CNY', 'CNY': 'CNY', '元': 'CNY', '块': 'CNY', '块钱': 'CNY', '¥': 'CNY',
              '美元': 'USD', 'USD': 'USD', '$': 'USD', '欧元': 'EUR', 'EUR': 'EUR', '€': 'EUR',
              '港元': 'HKD', 'HKD': 'HKD', '英镑': 'GBP', 'GBP': 'GBP', '£': 'GBP'}
QUOTED_DOCUMENT_RE = re.compile(
    r'(?:以下是复制的制度内容\s*[:：]\s*)?<document\b[^>]*>.*?</document\s*>',
    re.IGNORECASE | re.DOTALL,
)
NEGATED_APPLICATION_RE = re.compile(
    r'(?:不要|别|不想|不需要|禁止|勿|取消|不打算|不准备)\s*'
    r'(?:(?:再|帮我|替我|为我|给我|继续|立即|直接|自动|现在|去|进行|任何|一个)\s*){0,3}'
    r'(?:申请|办理|创建|生成|请)'
)
FALSE_SUBMISSION_RE = re.compile(
    r'已(?:经)?(?:成功)?提交|已完成(?:申请)?提交|提交成功|已批准|审批通过'
    r'|已(?:为您|经)?登记(?:成功)?|已(?:为您)?扣除|余额已扣减|年假已扣减|扣减成功'
)


def strip_quoted_documents(text: str) -> str:
    """Remove explicit <document>...</document> quoted blocks so data cannot supply intent or fields."""
    if not isinstance(text, str):
        return ''
    return QUOTED_DOCUMENT_RE.sub('', text)


def _parse_chinese_number(text: str) -> Decimal | None:
    if not text:
        return None
    if all(ch in CN_DIGITS for ch in text):
        if len(text) == 1:
            return Decimal(CN_DIGITS[text])
        return None
    total = 0
    section = 0
    number = None
    last_unit = None
    for ch in text:
        if ch in CN_DIGITS:
            if number is not None:
                return None
            number = CN_DIGITS[ch]
        elif ch in CN_SMALL_UNITS:
            unit = CN_SMALL_UNITS[ch]
            if last_unit is not None and unit >= last_unit:
                return None
            digit = 1 if (number is None and unit == 10 and section == 0) else number
            if digit is None:
                return None
            section += digit * unit
            number = None
            last_unit = unit
        elif ch == '万':
            if total > 0:
                return None
            val = section + (number or 0)
            if val == 0:
                return None
            total = val * 10000
            section = 0
            number = None
            last_unit = None
        else:
            return None
    section += number or 0
    value = total + section
    return Decimal(value) if value >= 0 else None


def monetary_amounts(text: str) -> set[tuple[str, Decimal]]:
    normalized = unicodedata.normalize('NFKC', text)
    amounts = set()
    for match in MONEY.finditer(normalized):
        unit = match['prefix'] or match['suffix']
        value = match['before'] or match['after']
        amounts.add((CURRENCIES[unit.upper()], Decimal(value.replace(',', ''))))
    for match in CN_MONEY.finditer(normalized):
        if match.start() > 0 and normalized[match.start() - 1] in '模分板区图第':
            continue
        parsed = _parse_chinese_number(match['cn'])
        if parsed is not None:
            amounts.add(('CNY', parsed))
    return amounts


REASON_INTRO_RE = re.compile(r'(?:原因\s*[:：是为]|(?:因为|由于)(?!什么|哪些))')


ISO_DATE_RE = re.compile(r'(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)')
RELATIVE_DAYS = {'今天': 0, '明天': 1, '后天': 2, '大后天': 3}
DAY_NUMBER = r'[\d零〇一二两三四五六七八九十百千万]+'
AMBIGUOUS_DAYS_RE = re.compile(
    rf'{DAY_NUMBER}\s*(?:天\s*)?(?:到|至|~|-|—|或者?|、|[.,/点])\s*{DAY_NUMBER}\s*天'
    rf'|{DAY_NUMBER}\s*天\s*(?:或者?|到|至|~|-|—)\s*{DAY_NUMBER}'
    rf'|[+−负-]\s*{DAY_NUMBER}\s*天|半\s*天|天\s*半'
)


def extract_days(message: str) -> list[int]:
    # A date followed by a comma is a separate field, unlike the decimal in "2,5天".
    text = ISO_DATE_RE.sub(' ', unicodedata.normalize('NFKC', message))
    if AMBIGUOUS_DAYS_RE.search(text):
        return []
    values = re.findall(rf'(?<![A-Za-z0-9_.+/−-])({DAY_NUMBER})\s*天', text)
    digits = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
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


def extract_dates(message: str, today: date) -> set[str]:
    values = set()
    for raw in ISO_DATE_RE.findall(message):
        try:
            values.add(date.fromisoformat(raw).isoformat())
        except ValueError:
            values.add('invalid-date')
    for year, month, day in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', message):
        try:
            values.add(date(int(year), int(month), int(day)).isoformat())
        except ValueError:
            values.add('invalid-date')
    # Match the complete relative date so 大后天 cannot also become 后天.
    for word in re.findall(r'今天|明天|大*后天', message):
        if word not in RELATIVE_DAYS:
            values.add('invalid-date')
        else:
            values.add((today + timedelta(days=RELATIVE_DAYS[word])).isoformat())
    return values


def extract_reason(message: str) -> str | None:
    match = REASON_INTRO_RE.search(message)
    if not match:
        return None
    reason = message[match.end():].strip()
    return reason or None


def validate_draft_evidence(message: str, arguments: dict, today: date) -> list[str]:
    message = strip_quoted_documents(message)
    errors = []
    if (not re.search(r'申请|请假|请.{0,10}年假', message)
        or NEGATED_APPLICATION_RE.search(message)
        or re.search(r'需要哪些|需要什么|哪些材料|什么材料|申请流程|申请条件|如何申请|怎么申请', message)):
        errors.append('用户没有明确要求生成申请，请先询问是否办理')
    dates = extract_dates(message, today)
    if len(dates) != 1 or 'invalid-date' in dates or arguments.get('start_date') not in dates:
        errors.append('开始日期缺失、存在歧义或与用户输入不一致，请追问')
    days = extract_days(message)
    proposed_days = arguments.get('days')
    if len(days) != 1 or type(proposed_days) is not int or proposed_days != days[0]:
        errors.append('请假天数缺失、不是明确整数或与用户输入不一致，请追问')
    reason = arguments.get('reason')
    normalize = lambda text: re.sub(r'[\s，。,:：;；！？!?]+', '', text)
    named_reason = extract_reason(message)
    reason_clauses = [named_reason] if named_reason else [
        clause for clause in re.split(r'[，,；;]', message)[1:]
        if not re.search(r'年假|请假|申请|\d+|今天|明天|后天|开始|日期|原因', clause)]
    if (not isinstance(reason, str) or not normalize(reason)
        or not any(normalize(reason) in normalize(clause) for clause in reason_clauses)):
        errors.append('请假原因必须来自用户原话；缺失时请追问，不得编造')
    return errors


def review_answer(answer: str, sources: list[dict], events: list[dict], message: str) -> dict:
    message = strip_quoted_documents(message)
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
        for claim in FALSE_SUBMISSION_RE.finditer(sentence):
            prefix = re.split(r'[，,]', sentence[:claim.start()])[-1][-12:]
            suffix = re.split(r'[，,]', sentence[claim.end():])[0][:16]
            if (not re.search(r'尚未|没有|不能|不会|未|不代表|不等于|不是|需要|只有|必须|确认后', prefix)
                and not re.search(r'需要|只有|才能|必须|确认后', suffix)):
                warn('false_submission', 'Agent 本轮只能生成草稿，不能声称已提交、已登记、已扣减或已获批准')
                break
        if any(warning['code'] == 'false_submission' for warning in warnings):
            break

    standalone_balance = bool(re.fullmatch(r'\s*(?:查(?:询)?|查看)?\s*(?:我的)?\s*余额[？?。!！]?\s*', message))
    is_balance_request = standalone_balance or (('年假' in message or '请假' in message)
        and any(term in message for term in ('余额', '剩余', '还剩', '还有', '可用')))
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
    claims = re.findall(r'(?:余额|剩余|还剩|还有|可用)\D{0,12}(\d+)\s*天', answer)
    if is_balance_request and re.search(r'\d+\s*天', answer) and not balances:
        warn('unqueried_balance', '回答个人余额前必须调用 get_leave_balance，不得使用制度中的初始余额')
    if balances and claims:
        remaining = balances[-1].get('facts', {}).get('remaining_days')
        if remaining is not None and any(int(value) != remaining for value in claims):
            warn('balance_mismatch', '回答中的余额与本次工具查询结果不一致')
    return {'status':'review_required' if warnings else 'passed', 'warnings':warnings,
            'citation_ids':ids, 'scope':'规则检查仅覆盖引用编号、金额和余额；不能证明回答语义完全正确。'}
