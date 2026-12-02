import re

from ..schema import phrase, strings, terms
from ..schema import number
from .contracts import applicable


def quotes(field, scene_terms, settings):
    candidates = []
    for segment in re.finditer(SENTENCE_PATTERN, field):
        raw = segment.group()
        content = raw.strip()
        if not content:
            continue
        offset = segment.start() + len(raw) - len(raw.lstrip())
        snippet = content[:settings['limit']].rstrip()
        intersections = set(terms(snippet)) & scene_terms
        if len(intersections) < settings['minimum']:
            continue
        candidates.append((len(intersections), offset, offset + len(snippet), snippet))
    return sorted(candidates, key=lambda quote: (-quote[0], quote[1]))[:settings['sentences']]


def evaluate_citations(frame, policies):
    rules = applicable(frame, policies)
    if not rules:
        for ref in tuple(frame.visible_passages):
            frame.reject(ref, 'permit_no_evidence')
        return
    cited = rules[0]
    additional = strings(frame.demand.shoot_facts.get('quote_terms', []), 'quote_terms')
    cues = set(frame.scene_terms) | {word for text in additional for word in terms(text)}
    for ref, passage in list(frame.visible_passages.items()):
        version = passage.shoot_facts.get('clause_version')
        fragments = quotes(passage.shoot_facts.get('field', ''), cues, cited.values)
        if not fragments or not version:
            frame.reject(ref, 'permit_no_evidence')
            continue
        citations = [dict(source=ref, version=version, start=start, end=end, excerpt=excerpt)
                     for _, start, end, excerpt in fragments]
        weight = sum(coverage for coverage, _, _, _ in fragments) / max(1, len(cues))
        frame.visible_passages[ref] = passage.vote('permit_evidence', cited.weight * weight, citations=citations)


SENTENCE_PATTERN = '[^。！？；\\n]+[。！？；]?'

def check_excerpt_chars(record, minimum):
    measured = record.shoot_facts.get('excerpt_chars')
    if measured is None:
        return None
    minimum = number(minimum, 'min_excerpt_chars', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (10.0 + clearance)
    return 0.35 * ratio, {'units': 'chars', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_venue_mentions(record, minimum):
    measured = record.shoot_facts.get('venue_mentions')
    if measured is None:
        return None
    minimum = number(minimum, 'min_venue_mentions', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.3 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_context_distance(record, maximum):
    measured = record.shoot_facts.get('context_distance')
    if measured is None:
        return None
    maximum = number(maximum, 'max_context_distance', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (13.0 + clearance)
    return 0.27 * ratio, {'units': 'chars', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_scope_confidence(record, minimum):
    measured = record.shoot_facts.get('scope_confidence')
    if measured is None:
        return None
    minimum = number(minimum, 'min_scope_confidence', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (22.0 + clearance)
    return 0.34 * ratio, {'units': 'percent', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('min_excerpt_chars', check_excerpt_chars, 'excerpt_chars'),
        ('min_venue_mentions', check_venue_mentions, 'venue_mentions'),
        ('max_context_distance', check_context_distance, 'context_distance'),
        ('min_scope_confidence', check_scope_confidence, 'scope_confidence'),
    )
    filtered = [(field, evaluator, metric, frame.demand.shoot_facts[field]) for field, evaluator, metric in checks
                if field in frame.demand.shoot_facts]
    if not filtered:
        return
    for ref, entry in list(frame.visible_passages.items()):
        explanations = dict(entry.shoot_facts.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'citation_spans'}
            credibility.append(weight)
        else:
            frame.visible_passages[ref] = entry.vote('citation_spans_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_citations(frame, policies)
