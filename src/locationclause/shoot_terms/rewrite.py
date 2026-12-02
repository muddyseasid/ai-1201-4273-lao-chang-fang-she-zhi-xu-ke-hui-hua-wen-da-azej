from heapq import heappop, heappush
import json
import re

from ..schema import ContractError, active, encode, number, phrase, terms, validate_request_filters
from .contracts import ShootAlias

# 会话续问的记忆窗口（秒）。只有窗口内的续问才继承上一轮的拍摄事项词汇。
THREAD_MEMORY_WINDOW = 900
MEMORY_VERSION = 1
FOLLOW_UP_PHRASES = ('那条呢', '再说一下', '这个场地呢')

def resolve_glossary(rows, scope, at):
    applicable = [row for row in rows if active(row, at) and row.scope in ('global', scope)]
    applicable.sort(key=lambda row: (-(row.scope == scope), -row.priority, -row.starts, row.ref))
    references = {}
    for row in applicable:
        references.setdefault(row.form, row)
    return references


def resolve_terms(query, glossary, matches, expansion_limit=18):
    # For fault descriptions, retain separate first-level alias evidence for each matched phrase.
    roots = [rule for rule in glossary.values() if matches(query,rule.form)]
    roots.sort(key=lambda item:(-len(item.form),-item.priority,item.ref))
    output, rule_ids, cycles = {}, {}, set()
    for initial in roots:
        from collections import deque
        pending = deque([(initial.form, frozenset({initial.form}), 0)])
        reached = set()
        while pending and len(output)<expansion_limit:
            called, route, distance = pending.popleft()
            if called in reached:
                continue
            reached.add(called)
            alias = glossary[called]
            rule_ids[alias.ref] = None
            for equivalent in alias.expansions:
                if equivalent in route:
                    cycles.add(equivalent)
                    continue
                output.setdefault(equivalent,None)
                if equivalent in glossary and distance<5:
                    pending.append((equivalent,route | {equivalent},distance+1))
                if len(output)>=expansion_limit:
                    break
    return list(output),list(rule_ids),cycles


def bounded_phrase(query, form):
    return re.search(r'(?<!\w)' + re.escape(form) + r'(?!\w)', query) is not None


def rewrite(frame, rows):
    normalized = normalize(frame.demand)
    memory = parse_thread_memory(frame)
    frame.internal['thread_memory'] = memory or {}
    cleaned = carry_context(frame, normalized, memory)
    cleaned = strip_facets(frame, cleaned)
    dictionary = resolve_glossary(rows, frame.demand.scope, frame.demand.at)
    # 词典更新后旧俗称可能已不在当前词条表；窗口内用上一轮记住的别名规则补位，
    # 但当前发布的同形词条永远优先（TRAP-54 的新展开照常生效）。
    virtual = remembered_rules(memory, dictionary) if memory else []
    active = {rule.form: rule for rule in virtual}
    active.update(dictionary)
    expansions, triggered, cycles = resolve_terms(cleaned, active, matcher)
    continued = bool(frame.internal.get('carried'))
    connected = continued or (memory is not None and memory_connects(normalized, memory))
    sources = [cleaned, *expansions]
    if connected and memory is not None:
        carried_cues = memory_cue_text(memory)
        if carried_cues:
            sources.append(carried_cues)
    clue_tokens = (token for form in sources for token in terms(form))
    frame.scene_terms = tuple(dict.fromkeys(clue_tokens))[:40]
    frame.permit_trace['rewritten'] = cleaned
    frame.permit_trace['glossary_rules'] = triggered
    if continued:
        frame.permit_trace['continued'] = True
    revived = sorted({rule.ref for rule in virtual} & set(triggered))
    if revived:
        frame.permit_trace['alias_memory'] = revived
    if cycles:
        frame.restricted_hits['alias_cycle_stopped'] += len(cycles)
    persist_thread_memory(frame, active, triggered)


def normalize(demand):
    return phrase(demand.query.replace('「', ' ').replace('」', ' '))


def matcher(query, form):
    return bounded_phrase(query, form) or (len(form) >= 2 and any(ord(c) > 0x2fff for c in form) and form in query)


def annotate(frame, cleaned, expansions):
    # 兼容直接调用：续问标记由 carry_context / rewrite 统一写入。
    if frame.internal.get('carried'):
        frame.permit_trace['continued'] = True


def follow_up(query):
    return query.rstrip('？?。') in FOLLOW_UP_PHRASES


# --- 会话记忆：只继承“拍摄事项”词汇，不继承旧场地指代与旧数值门槛 ---

_VENUE_QUALIFIER_RE = re.compile(r'^[一二三四五六七八九十百千两零〇0-9０-９]+号?')
_VENUE_SUFFIXES = (
    '摄影棚', '影棚', '厂房', '工厂', '库房', '仓库', '库区', '厂区', '场地', '大棚', '棚屋',
    '大院', '院子', '东门', '西门', '南门', '北门', '东库', '西库', '南库', '北库',
    '东院', '西院', '南院', '北院', '主楼', '车间',
)
_VENUE_EXACT = frozenset((
    '东门', '西门', '南门', '北门', '东库', '西库', '南库', '北库',
    '东院', '西院', '南院', '北院',
))
# 场地类型的通用词属于拍摄事项域，不能当作“旧场地”剔除。
GENERIC_VENUE_WORDS = frozenset((
    '厂房', '工厂', '库房', '仓库', '库区', '厂区', '场地', '影棚', '摄影棚',
    '大棚', '棚', '库', '院', '门', '楼', '车间',
))


def is_venue_token(token):
    """识别带具体限定的旧场地指代（如“二号厂房”“南库”“东门”），通用场地词不算。"""
    if token in GENERIC_VENUE_WORDS:
        return False
    if token in _VENUE_EXACT:
        return True
    for suffix in _VENUE_SUFFIXES:
        if len(token) <= len(suffix) or not token.endswith(suffix):
            continue
        if _VENUE_QUALIFIER_RE.match(token) or token[0] in '东西南北' or any(
                '0' <= char <= '9' or '０' <= char <= '９' for char in token):
            return True
    return False


def is_stale_facet_token(token):
    """数值门槛、度量单位和查询 facet 字段名不进入续问检索词。"""
    if token in MEASUREMENT_FIELDS:
        return True
    unit_aliases = {alias for aliases in UNIT_TOKENS.values() for alias in aliases}
    if token in unit_aliases:
        return True
    if re.search(r'[0-9０-９]', token):
        return True
    return False


def transferable_tokens(tokens):
    """过滤掉旧场地与旧数值，只保留可跨场地继承的拍摄事项词。"""
    kept = []
    for raw_token in tokens or ():
        token = phrase(raw_token)
        if not token or token in kept:
            continue
        if is_stale_facet_token(token) or is_venue_token(token):
            continue
        kept.append(token)
    return tuple(kept)


def parse_thread_memory(frame):
    """读取上一轮写入 lookups.clue 的结构化记忆；兼容旧版整句纯文本线索。"""
    earlier = frame.earlier_question if isinstance(frame.earlier_question, dict) else {}
    raw = earlier.get('clue')
    if not isinstance(raw, str) or not raw.strip():
        return None
    envelope = None
    if raw[:1] == '{':
        try:
            decoded = json.loads(raw)
        except ValueError:
            decoded = None
        if isinstance(decoded, dict) and decoded.get('v') == MEMORY_VERSION:
            envelope = decoded
    if envelope is None:
        envelope = {'v': 0, 'at': earlier.get('search_at'), 'cues': terms(raw),
                    'aliases': (), 'venue': {}}
    try:
        recorded_at = int(envelope.get('at', earlier.get('search_at', frame.demand.at)))
    except (TypeError, ValueError):
        return None
    age = frame.demand.at - recorded_at
    if age < 0 or age >= THREAD_MEMORY_WINDOW:
        frame.internal['thread_memory_expired'] = age
        return None
    envelope['at'] = recorded_at
    return envelope


def memory_cue_text(memory):
    return ' '.join(transferable_tokens(memory.get('cues') or ()))


def memory_connects(query, memory):
    """当前续问是否与记忆中的拍摄事项相连：共享事项词，或复用了先前的俗称。"""
    wanted = set(transferable_tokens(memory.get('cues') or ()))
    if wanted & set(terms(query)):
        return True
    for item in memory.get('aliases') or ():
        form = item.get('form') if isinstance(item, dict) else None
        if isinstance(form, str) and form and matcher(query, form):
            return True
    return False


def remembered_rules(memory, dictionary):
    """把上一轮实际命中的别名规则重建为临时规则；当前词典仍有同形词条时不补位。"""
    rules = []
    for item in memory.get('aliases') or ():
        if not isinstance(item, dict):
            continue
        form = item.get('form')
        if not isinstance(form, str) or not form or form in dictionary:
            continue
        try:
            rules.append(ShootAlias(
                ref=str(item.get('ref', 'thread-alias')),
                form=phrase(form),
                expansions=tuple(phrase(value) for value in item.get('expansions', ())),
                scope=str(item.get('scope', 'global')),
                priority=int(item.get('priority', 0)),
                starts=int(item.get('starts', 0)),
                ends=item.get('ends'),
            ))
        except (TypeError, ValueError, ContractError):
            continue
    return rules


def persist_thread_memory(frame, active_rules, triggered):
    """把本轮认出的事项词与别名绑定写回线程线索，供时限内的下一轮使用。"""
    if not frame.demand.thread:
        return
    used = tuple(triggered)
    aliases, seen = [], set()
    for rule in active_rules.values():
        ref = getattr(rule, 'ref', None)
        if ref is None or ref in seen or ref not in used:
            continue
        dump = getattr(rule, 'dump', None)
        if callable(dump):
            try:
                aliases.append(dump())
            except Exception:
                pass
        seen.add(ref)
    cues = tuple(frame.scene_terms)
    envelope = {
        'v': MEMORY_VERSION,
        'at': frame.demand.at,
        'cues': list(cues),
        'aliases': aliases,
        'venue': {
            'location_id': frame.demand.shoot_facts.get('location_id'),
            'terms': [token for token in cues if is_venue_token(token)],
        },
    }
    frame.permit_trace['remember'] = encode(envelope)


def carry_context(frame, cleaned, memory=None):
    """指称型续问只继承经过滤的拍摄事项词，不再整句沿用旧场地与旧门槛。"""
    if not follow_up(cleaned):
        return cleaned
    if memory is None:
        memory = parse_thread_memory(frame)
    if memory is None:
        return cleaned
    matter = memory_cue_text(memory)
    if not matter:
        return cleaned
    frame.internal['carried'] = True
    frame.permit_trace['continued'] = True
    return matter



UNIT_TOKENS = {'件': ('件','units'), 'count': ('count','pcs'), 'h': ('h','小时'), 'mm': ('mm','毫米'),
               'Nm3/h': ('nm3/h','标方每小时'), 'kPa': ('kpa','千帕'), 'percent': ('%','％'),
               'Nm': ('nm','牛米'), 'grade': ('grade','级'), 'legs': ('legs','段'), 'days': ('d','天'),
               'records': ('records','条'), 'm': ('m','米'), 'deg': ('°','度'), 'Hz': ('hz','赫兹'),
               'parts': ('parts','份'), 'ratio': ('ratio','倍'), '册': ('册',), 'km': ('km','千米'),
               '张': ('张',), 'kW': ('kw','千瓦'), 'm/s': ('m/s','米每秒'), 'min': ('min','分钟'),
               'C': ('c','℃','摄氏度'), 'cm': ('cm','厘米'), 'kg': ('kg','千克'), 'kg/m3': ('kg/m3','千克每立方米'),
               '元': ('元',), '千元': ('千元',), '百人': ('百人',), '行': ('行',), '个': ('个',),
               '人': ('人',), '处': ('处',), 's': ('s','秒'), 'lph': ('l/h','升每小时'), 'years': ('y','年'),
               'months': ('months','月'), 'N': ('n','牛'), 'ms': ('ms','毫秒'), 'minutes': ('min','分钟'),
               'dB': ('db','分贝'), 'chars': ('chars','字符'), '晚': ('晚','夜')}


def decode_quantity(raw, unit):
    source = phrase(raw)
    accepted = sorted(UNIT_TOKENS[unit], key=len, reverse=True)
    for suffix in accepted:
        if source.endswith(suffix):
            source = source[:-len(suffix)].strip()
            break
    if not re.fullmatch(r'(?:[0-9]{1,7})(?:\.[0-9]{1,4})?', source):
        raise ContractError('invalid_query_measurement', raw)
    return number(float(source), unit, 0, 1_000_000)


MEASUREMENT_FIELDS = {
    'min_area_capacity': '人',
    'preferred_outlet_distance': 'm',
    'max_clause_age': 'days',
    'max_lot_distance': 'm',
    'min_night_hours': 'h',
    'min_operator_refs': 'count',
    'max_lighting_noise': 'dB',
    'min_authorization_days': 'days',
    'min_escort_count': 'count',
    'min_id_matches': 'count',
    'max_boundary_error': 'm',
    'max_expired_appendices': 'count',
    'min_signed_revisions': 'count',
    'max_version_pause': 'days',
    'min_liability_window': 'h',
    'min_excerpt_chars': 'chars',
    'min_venue_mentions': 'count',
    'max_context_distance': 'chars',
    'min_scope_confidence': 'percent',
}


def strip_facets(frame, normalized):
    markers = re.compile(r'(?<!\w)([a-z][a-z0-9_]{2,63})\s*[=:]\s*([^ \t,;，；]+)')
    configured = {}
    parts = []
    previous = 0
    for marker in markers.finditer(normalized):
        name, raw = marker.group(1, 2)
        if name not in MEASUREMENT_FIELDS:
            continue
        if name in configured:
            raise ContractError('duplicate_query_measurement', name)
        configured[name] = decode_quantity(raw, MEASUREMENT_FIELDS[name])
        parts.append(normalized[previous:marker.start()])
        previous = marker.end()
    parts.append(normalized[previous:])
    for name, inferred in configured.items():
        if name in frame.demand.shoot_facts and frame.demand.shoot_facts[name] != inferred:
            raise ContractError('conflicting_query_measurement', name)
    if configured:
        from dataclasses import replace
        effective = validate_request_filters(configured | frame.demand.shoot_facts)
        frame.demand = replace(frame.demand, shoot_facts=effective)
        frame.permit_trace['quantities'] = configured
    return phrase(' '.join(parts))
