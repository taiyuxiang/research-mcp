"""Compare only unambiguous observations in a cited passage, never infer causality or equivalence by word overlap."""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from . import flow_rules

GROUP = r'(?:第[一二三四五六七八九十]|实验|对照|干预|控制|处理|安慰剂|[甲乙丙丁一二三四ABCDE])组|\bgroup\s+[a-e]\b|\b(?:control|experimental|treatment|intervention|placebo)\s+group\b'
WHO = re.compile(GROUP, re.I)
METRICS = {
    '反应率': 'response',
    '响应率': 'response',
    'response rate': 'response',
    '治愈率': 'cure',
    'cure rate': 'cure',
    '成功率': 'success',
    'success rate': 'success',
    '通过率': 'pass',
    'pass rate': 'pass',
    '正确率': 'accuracy',
    '准确率': 'accuracy',
    'accuracy': 'accuracy',
    '死亡率': 'mortality',
    'mortality': 'mortality',
    '错误率': 'error',
    'error rate': 'error',
    '合格率': 'qualification',
    '反应时间': 'latency',
    'response time': 'latency',
    '人数': 'count',
    '样本量': 'count',
    '得分': 'score',
    '评分': 'score',
    'score': 'score',
    '患病率': 'prevalence',
    'prevalence': 'prevalence',
    '发生率': 'incidence',
    'incidence': 'incidence',
    '时长': 'duration',
    '时间': 'duration',
    '剂量': 'dose',
    '比例': 'proportion',
    '占比': 'proportion',
    '概率': 'probability',
    '完成率': 'completion',
    '改善率': 'improvement',
}
MEASURE = '|'.join(sorted(METRICS, key=len, reverse=True))
TIME = r'基线|随访|前测|后测|干预前|干预后|治疗前|治疗后|训练前|训练后|测试前|测试后|第\s*(?:\d+|[一二三四五六七八九十]+)\s*(?:周|天|个月|月|年)|(?:19|20)\d\d年|baseline|week\s+\d+'
UNIT = (
    flow_rules.MEASURE_UNIT
    + r'|月|年|分|倍|%|(?:percentage\s+points?|percent|participants?|people|days?|weeks?|months?|years?|hours?|minutes?|seconds?|ms|mg|kg|cases?|items?)\b'
)
VALUE = rf'(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*({UNIT})(?!\d)'
NUM = re.compile(VALUE, re.I)
TIM = re.compile(TIME, re.I)
ORDER = re.compile(rf'({GROUP})(?:的)?({MEASURE})?(高于|低于|多于|少于|等于)({GROUP})', re.I)
PAIR = re.compile(
    rf'({GROUP})\s*(?:与|和|及|、|and)\s*({GROUP})\s*(?:的)?\s*({MEASURE})?\s*分别(?:为|是|有)?\s*{VALUE}\s*(?:和|与|及|、|,|以及)\s*{VALUE}',
    re.I,
)
CONDITION = re.compile(
    r'假设|例如|比如|如果|若|约为|大约|以上|以下|高出|低于|高于|多于|少于|提高|减少|增加|下降|相差|降低|增长|不超过|超过|未达|不等|并非|并不|不是|不能|未必|没有|不一定|未见|至少|至多|可能|左右|相比|比较|差异|变化|增长|[?<>≥≤≈]|(?:\b(?:not|if|at least|about|increase|decrease|versus|than)\b)',
    re.I,
)
UNITS = {
    '秒钟': '秒',
    '毫秒': '毫秒',
    '名': '人',
    '星期': '周',
    '月': '个月',
    '公斤': '千克',
    'percent': '%',
    'ms': '毫秒',
    'mg': '毫克',
    'kg': '千克',
    'participant': '人',
    'people': '人',
    'day': '天',
    'week': '周',
    'month': '个月',
    'year': '年',
    'hour': '小时',
    'minute': '分钟',
    'second': '秒',
    'percentage point': '个百分点',
    'case': '例',
    'item': '件',
    '千米': '公里',
}
SUB = {
    'control group': '对照组',
    'experimental group': '实验组',
    'treatment group': '治疗组',
    'intervention group': '干预组',
    'placebo group': '安慰剂组',
}


def clean(t):
    t = unicodedata.normalize('NFKC', flow_rules.LINK.sub(lambda m: m[1], t)).replace('−', '-').casefold()
    return re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))', '', t)


def group(s):
    return SUB.get(s, re.sub(r'^group\s+([a-e])$', r'\1组', s))


def unit(s):
    return UNITS.get(s, UNITS.get(s.removesuffix('s'), s))


def metric(s):
    return METRICS.get(s, s or '')


@dataclass(frozen=True)
class Read:
    who: str
    metric: str
    time: str
    value: Decimal
    unit: str


def readings(text):
    for sentence in re.split(r'[;。!?\n]|(?<!\d)\.(?:\s+|$)', clean(text)):
        if not sentence:
            continue
        for piece in re.split(r',|(?<=%)(?:而|和|与|及)(?=(?:' + GROUP + '))', sentence):
            if CONDITION.search(piece):
                continue
            t = TIM.findall(piece)
            if len(t) > 1:
                continue
            period = t[0] if t else ''
            part = TIM.sub('', piece)
            if m := PAIR.search(part):
                a, b, label, x, u, y, v = m.groups()
                yield Read(group(a), metric(label), period, Decimal(x), unit(u))
                yield Read(group(b), metric(label), period, Decimal(y), unit(v))
                continue
            gs = list(WHO.finditer(part))
            if len(gs) != 1:
                continue
            g = gs[0]
            tail = part[g.end() :]
            values = list(NUM.finditer(tail))
            if len(values) != 1:
                continue
            val = values[0]
            mid = tail[: val.start()].strip()
            if len(mid) > 38 or re.search(r'\d|分别|[±/]|不是|未|差值|从|比对', mid):
                continue
            mid = re.sub(
                r"^(?:的|中|在|['’]s)\s*|(?:为|是|共|有|约|:|=|\bwas|\bis|\bof|\bhad|\bwere|\s)+$", '', mid
            ).strip()
            if mid and mid not in METRICS and len(mid) > 12:
                continue
            yield Read(group(g[0]), metric(mid), period, Decimal(val[1]), unit(val[2]))


def compare(text, quotes):
    """Return conflicts and questions separately. Only a uniquely matched coordinate can reject."""
    text = re.sub(r'“[^”]+”[^。！？；,，]{0,12}(?:错误|错|不成立|不对|不准确)', ' ', text)
    src = set(x for q in quotes for x in readings(q))
    errors = []
    questions = []
    for x in readings(text):
        rows = {y for y in src if y.who == x.who}
        if not rows:
            continue
        exact = {y for y in rows if y.metric == x.metric}
        if not exact:
            questions.append(f'{x.who} 的指标名称不同或省略，回原文确认是否同一指标')
            continue
        subset = {y for y in exact if y.time == x.time}
        if not subset:
            questions.append(f'{x.who} 的时点不同或未指明，需回到原文')
            continue
        if x in subset:
            continue
        if len(subset) != 1:
            questions.append(f'{x.who} 在不同记录中有多个读数，核对时点和指标')
            continue
        y = next(iter(subset))
        if y.unit != x.unit:
            if (
                x.value == y.value
                and x.value != 0
                and {x.unit, y.unit}
                <= set('周年天克分秒'.strip()) | {'个月', '毫克', '小时', '分钟', '毫秒', '千克'}
            ):
                errors.append(f'{x.who} 数字相同、单位不同：{x.value}{x.unit} 与 {y.value}{y.unit}')
            else:
                questions.append(f'{x.who} 单位不同，需核对换算')
        elif x.value != y.value:
            if abs(x.value - y.value) <= Decimal('0.5') * Decimal(10) ** min(0, x.value.as_tuple().exponent):
                questions.append(f'{x.who} 核对舍入精度')
            else:
                errors.append(f'{x.who} 的读数是 {y.value}{y.unit}，不是 {x.value}{x.unit}')
    contradictions, ambiguities = relations(text, quotes)
    contradictions += plain_conflicts(text, quotes)
    errors.extend(contradictions)
    questions.extend(ambiguities)
    for m in ORDER.finditer(clean(text)):
        before = re.split(r'[,。;!\n]', clean(text)[: m.start()])[-1][-12:]
        if re.search(
            r'未必|并非|不|没有|无法|可能|是否|假设|如果|[?]', before + clean(text)[m.end() : m.end() + 2]
        ):
            continue
        a, label, op, b = m.groups()
        rows = [
            [x for x in src if x.who == group(g) and (not label or x.metric == metric(label))] for g in (a, b)
        ]
        if any(len(r) != 1 for r in rows):
            continue
        x, y = [r[0] for r in rows]
        if (x.unit, x.time, x.metric) != (y.unit, y.time, y.metric):
            continue
        correct = (
            x.value == y.value
            if op == '等于'
            else x.value > y.value
            if op in ('高于', '多于')
            else x.value < y.value
        )
        if not correct:
            errors.append('同一指标的比较方向与原文不符：' + m[0])
    return list(dict.fromkeys(errors)), list(dict.fromkeys(questions))


SCALAR = re.compile(r'(?<![\d.])([+-]?\d+(?:\.\d+)?)(?!\d|\.\d)\s*(' + UNIT + r')?', re.I)


def plain_conflicts(text, quotes):
    """The same printed number with another unit, or with the opposite sign written out. Direction in words is for a reader."""
    seen = {}
    for q in quotes:
        for m in SCALAR.finditer(flow_rules.PLACE.sub(' ', clean(q))):
            seen.setdefault(abs(Decimal(m[1])), set()).add(
                (m[1][0] if m[1][0] in '+-' else '', unit(m[2] or ''))
            )
    errors = []
    for m in SCALAR.finditer(flow_rules.PLACE.sub(' ', clean(text))):
        rows = seen.get(abs(Decimal(m[1])))
        sign = m[1][0] if m[1][0] in '+-' else ''
        u = unit(m[2] or '')
        if not rows or not Decimal(m[1]) or flow_rules.figures(abs(float(m[1]))) < 2:
            continue
        if m.start() and clean(text)[m.start() - 1 : m.start()] in '0123456789%':
            sign = ''
        if sign and not any(s in ('', sign) for s, _ in rows):
            errors.append(f'{m[0].strip()} 与原文写出的正负号相反')
        elif u in ('%', '人', '例') and all(
            x and x != u and x in ('%', '人', '例', '个百分点') for _, x in rows
        ):
            errors.append(f'{m[0].strip()} 的单位与原文不同')
    return errors


# Only interpret a printed comparison. Merely finding two percentages somewhere
# in a paper does not establish that they are the endpoints of an intervention.
_D = r'\d{1,15}(?:\.\d{1,14})?'
FRACTION = re.compile(
    r'(?<![-/\d.])(\d{1,15})\s*/\s*(\d{1,15})(?![/\d]|\.\d)(?:\s*\(\s*(' + _D + r')\s*%\s*\))?'
)
SHIFT = re.compile(
    r'(?:从|由|自|from\b)\s*('
    + _D
    + r')\s*%\s*(升至|升到|增至|提高到|涨至|降到|降至|降为|减至|下降到|变为|到|至|to)\s*('
    + _D
    + r')\s*%'
)
DELTA = re.compile(
    r'(提高了?|增长了?|增加了?|上升了?|高了|下降了?|下降幅度为|减少了?|降低了?|低了|相差|差为|相差了)\s*(?:约|为)?\s*('
    + _D
    + r')\s*(个百分点|%)'
)


def _rounds_to(actual, printed):
    value = Decimal(printed)
    return abs(actual - value) <= Decimal('0.5') * Decimal(10) ** value.as_tuple().exponent


def _fraction_group(source, m):
    # A label immediately before a count, not every group mentioned in the sentence.
    prefix = re.split(r'[,;:。\n]', source[: m.start()])[-1][-40:]
    found = re.search(r'([\u4e00-\u9fffA-Za-z0-9]{1,25}组)[^组\d/]{0,14}$', prefix)
    return found[1] if found else ''


def relations(text, quotes):
    """Reject coordinate and arithmetic contradictions. Ask when the base is ambiguous."""
    errors = []
    ask = []
    source = []
    for q in quotes:
        s = clean(q)
        for m in FRACTION.finditer(s):
            source.append((int(m[1]), int(m[2]), _fraction_group(s, m)))
    for clause in re.split(r'[;。!?\n]', clean(text)):
        if not clause:
            continue
        for match in FRACTION.finditer(clause):
            a, b = int(match[1]), int(match[2])
            if re.search(r'(?:并非|不是|不等于|假设|若为)\s*$', clause[: match.start()]):
                continue
            if match[3] and (not b or not _rounds_to(Decimal(a) * 100 / b, match[3])):
                errors.append('分子、分母与括号里的百分比不符：' + match[0])
            if not source:
                continue
            name = _fraction_group(clause, match)
            same = {
                (x, y)
                for x, y, label in source
                if name
                and label
                and (
                    name == label
                    or min(len(name), len(label)) >= 2
                    and (name.endswith(label) or label.endswith(name))
                )
            }
            if same and (a, b) not in same:
                if len(same) == 1:
                    errors.append(name + ' 的分子、分母与原文不符：' + match[0])
                else:
                    ask.append('核对该组的分子、分母和时点：' + match[0])
            elif (a, b) not in {(x, y) for x, y, _ in source}:
                ask.append('原文里未找到这个分子和分母的组合：' + match[0])
        for move in SHIFT.finditer(clause):
            if re.search(r'并非|不是|假设|如果|并未', clause[max(0, move.start() - 12) : move.start()]):
                continue
            left, right = Decimal(move[1]), Decimal(move[3])
            up = move[2].startswith(('升', '增', '提', '涨'))
            down = move[2].startswith(('降', '减', '下'))
            if up and right < left or down and right > left:
                errors.append('变化方向和两个端点矛盾：' + move[0])
        for delta in DELTA.finditer(clause):
            pre = clause[: delta.start()]
            if re.search(r'(?:并非|不是|未|并未|如果|假设|预计|应当)[^,]{0,12}$', pre):
                continue
            moves = list(SHIFT.finditer(pre))
            pairs = [f for f in FRACTION.finditer(pre) if f[3]]
            if moves and len(moves) == 1:
                left, right = Decimal(moves[0][1]), Decimal(moves[0][3])
            elif len(pairs) == 2:
                left, right = [Decimal(f[3]) for f in pairs]
            else:
                continue
            if re.search(r'前者|后者|相比|分别|相较|比[^,]{1,14}$', pre):
                continue
            absolute = abs(right - left)
            if delta[3] == '个百分点':
                if not _rounds_to(absolute, delta[2]):
                    errors.append('百分点差值与文中两项读数不符：' + delta[0])
            elif not left or not _rounds_to(absolute * 100 / left, delta[2]):
                ask.append('核对相对变化的基数，百分比与百分点不是同一读数：' + delta[0])
            if (
                delta[1].startswith(('高', '提', '增', '上'))
                and right < left
                or delta[1].startswith(('低', '下', '减', '降'))
                and right > left
            ):
                # Two unordered groups do not by themselves determine which is the baseline.
                (errors if moves else ask).append('核对变化方向及比较基准：' + delta[0])
    return list(dict.fromkeys(errors)), list(dict.fromkeys(ask))
