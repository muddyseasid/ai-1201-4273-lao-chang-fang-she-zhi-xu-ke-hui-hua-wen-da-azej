from ..schema import phrase, strings, text
from ..schema import number
from .contracts import applicable


def normalized_overlap(planned, present):
    wanted, listed = set(planned), set(present)
    if not wanted:
        return 0.
    shared = wanted & listed
    if not shared:
        return 0.
    return similarity(len(shared), len(wanted), len(listed))


def evaluate_affinity(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    rule = settings[0]
    target = frame.demand.shoot_facts.get('shoot_context', rule.values['tags'])
    tags = strings(target, 'shoot_context', lambda value, name: phrase(text(value, name)))
    for reference, candidate in list(frame.visible_passages.items()):
        coverage = normalized_overlap(tags, candidate.shoot_facts.get('topics', ()))
        if coverage < rule.values['minimum']:
            frame.reject(reference, 'location_topic')
        else:
            frame.visible_passages[reference] = candidate.vote('location_match', coverage * rule.values['boost'] * rule.weight,
                                                        overlap=round(coverage, 6))


def similarity(matches, wanted, listed):
    return matches / (wanted + .35 * (listed - matches))

def check_lot_distance(record, maximum):
    measured = record.shoot_facts.get('lot_distance')
    if measured is None:
        return None
    maximum = number(maximum, 'max_lot_distance', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (25.0 + clearance)
    return 0.32 * ratio, {'units': 'm', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_night_hours(record, minimum):
    measured = record.shoot_facts.get('night_hours')
    if measured is None:
        return None
    minimum = number(minimum, 'min_night_hours', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.34 * ratio, {'units': 'h', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_operator_refs(record, minimum):
    measured = record.shoot_facts.get('operator_refs')
    if measured is None:
        return None
    minimum = number(minimum, 'min_operator_refs', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.29 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_lighting_noise(record, maximum):
    measured = record.shoot_facts.get('lighting_noise')
    if measured is None:
        return None
    maximum = number(maximum, 'max_lighting_noise', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (18.0 + clearance)
    return 0.3 * ratio, {'units': 'dB', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('max_lot_distance', check_lot_distance, 'lot_distance'),
        ('min_night_hours', check_night_hours, 'night_hours'),
        ('min_operator_refs', check_operator_refs, 'operator_refs'),
        ('max_lighting_noise', check_lighting_noise, 'lighting_noise'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'location_context'}
            credibility.append(weight)
        else:
            frame.visible_passages[ref] = entry.vote('location_context_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    constrain_permit_building(frame, policies)
    operational_constraints(frame)
    evaluate_affinity(frame, policies)



def constrain_permit_building(frame, evidence):
    requested = frame.demand.shoot_facts.get('location_id')
    if requested is None:
        return
    matches = []
    for reference, passage in tuple(frame.visible_passages.items()):
        bound = passage.shoot_facts.get('location_code')
        if bound != requested:
            frame.reject(reference,'permit_site_mismatch')
        elif passage.shoot_facts.get('lighting_noise') is not None:
            matches.append(passage)
    for passage in matches:
        score = 1 / (1 + passage.shoot_facts['lighting_noise']/100)
        frame.visible_passages[passage.ref] = passage.vote('location_scope_binding',score/4)
