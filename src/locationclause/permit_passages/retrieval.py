from collections import Counter, defaultdict
from math import log1p
import re

from ..schema import PermittedPassage, active, instant, number, phrase, terms

class Shelf:
    def __init__(self, rows):
        self.listings = tuple(rows)

    def lexical(self, frame, eligible):
        valid = list(eligible.values())
        if not valid:
            return
        query = tuple(dict.fromkeys(frame.scene_terms))
        vocabulary = {row.ref: Counter(re.findall(r'[^\W_]+',phrase(row.label+' '+row.field))) for row in valid}
        df = Counter(symbol for tokens in vocabulary.values() for symbol in query if tokens[symbol])
        document_mean = sum(sum(count.values()) for count in vocabulary.values())/len(valid)
        for record in valid:
            if frame.indexed is not None and record.ref not in frame.indexed:
                continue
            counts = vocabulary[record.ref]
            title = set(terms(record.label))
            aliases = {word for text in record.keywords for word in terms(text)}
            length = sum(counts.values())
            hits = {}
            for token in query:
                occurrences = counts[token] + int(token in aliases)
                if not occurrences:
                    continue
                importance = log1p((len(valid) - df[token] + .5)/(df[token] + .5))
                saturation = occurrences*2.1/(occurrences + 1.1*(.65 + .35*length/max(1,document_mean)))
                hits[token] = importance*saturation*(1.3 if token in title else 1)
            if hits:
                yield record, sum(hits.values()) / max(1,len(query)) + .12*record.quality, hits


def lexical_candidates(frame, rows):
    shelf = Shelf(rows)
    visible = {}
    for row in shelf.listings:
        if row.ref in frame.withdrawn or not active(row, frame.demand.at):
            continue
        if permitted(frame, row):
            visible[row.ref] = row
    scores = list(shelf.lexical(frame, visible))
    for row, weight, hits in scores:
        shoot_facts = row.shoot_facts | {'starts': row.starts, 'ends': row.ends, 'field': row.field,
                             'keywords': row.keywords, 'matched': sorted(hits)}
        frame.visible_passages[row.ref] = PermittedPassage(row.ref, row.label, row.group, shoot_facts).vote('lexical', weight)
    augment(frame, visible)
    operational_constraints(frame)


def permitted(frame, row):
    return row.shoot_facts.get('access_class') in frame.internal.get('grants', set()) and row.shoot_facts.get('issued_at', 2**63) <= min(frame.demand.at, instant(frame.demand.shoot_facts.get('permit_at', frame.demand.at), 'permit_at'))
RRF_OFFSET = 12
LEXICAL_WEIGHT = 1.5
DOMAIN_WEIGHT = 0.4
DOMAIN_LABEL = 'location_context'

def domain_lane(frame, inventory):
    lot = frame.demand.shoot_facts.get('location_id')
    if not isinstance(lot, str):
        return ()
    return tuple(ref for ref, row in sorted(inventory.items()) if row.shoot_facts.get('location_code') == lot)


def ordered(scored):
    above_zero = (pair for pair in scored if pair[0] > 0)
    return tuple(ref for _, ref in sorted(above_zero, key=lambda pair: (-pair[0], pair[1]))[:120])


def reciprocal(lanes):
    sums = defaultdict(float)
    for weight, ranking in lanes:
        for position, ref in enumerate(dict.fromkeys(ranking), 1):
            sums[ref] += weight / (RRF_OFFSET + position)
    return dict(sums)


def augment(frame, visible):
    rank_based = tuple(item.ref for item in frame.ordered())
    policy_based = domain_lane(frame, visible)
    fused = reciprocal(((LEXICAL_WEIGHT, rank_based), (DOMAIN_WEIGHT, policy_based)))
    for ref, normal in fused.items():
        previous = frame.visible_passages.get(ref)
        listing = visible[ref]
        if previous is None:
            shoot_facts = listing.shoot_facts | {'starts': listing.starts, 'ends': listing.ends, 'field': listing.field,
                                     'keywords': listing.keywords, 'matched': []}
        else:
            shoot_facts = previous.shoot_facts
        methods = tuple(method for method, ordering in (('term', rank_based), (DOMAIN_LABEL, policy_based)) if ref in ordering)
        frame.visible_passages[ref] = PermittedPassage(ref, listing.label, listing.group, shoot_facts | {'recall': methods}).vote('rank_fusion', normal * RRF_OFFSET)
    frame.permit_trace['recall'] = {'terms': len(rank_based), DOMAIN_LABEL: len(policy_based)}


def check_area_capacity(record, minimum):
    measured = record.shoot_facts.get('area_capacity')
    if measured is None:
        return None
    minimum = number(minimum, 'min_area_capacity', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (15.0 + clearance)
    return 0.33 * ratio, {'units': '人', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_outlet_distance(record, target):
    measured = record.shoot_facts.get('outlet_distance')
    if measured is None:
        return None
    target = number(target, 'preferred_outlet_distance', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 5.0:
        return None
    ratio = 1 - gap / 5.0
    return 0.35 * ratio, {'units': 'm', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_clause_age(record, maximum):
    measured = record.shoot_facts.get('clause_age')
    if measured is None:
        return None
    maximum = number(maximum, 'max_clause_age', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (11.0 + clearance)
    return 0.3 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('min_area_capacity', check_area_capacity, 'area_capacity'),
        ('preferred_outlet_distance', check_outlet_distance, 'outlet_distance'),
        ('max_clause_age', check_clause_age, 'clause_age'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'permit_passages'}
            credibility.append(weight)
        else:
            frame.visible_passages[ref] = entry.vote('permit_passages_measurements', sum(credibility), criteria=explanations)
