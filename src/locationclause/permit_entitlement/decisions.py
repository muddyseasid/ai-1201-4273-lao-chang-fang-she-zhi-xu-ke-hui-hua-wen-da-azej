from collections import defaultdict

from ..schema import number
from .contracts import applicable


def authorizations(frame, policies):
    by_class = defaultdict(list)
    principal = frame.demand.actor
    for lease in applicable(frame, policies):
        if principal in lease.values['actors'] or '*' in lease.values['actors']:
            by_class[lease.values['target']].append(lease)
    allow = set()
    for target, matches in by_class.items():
        if all(lease.values['allowed'] for lease in matches):
            allow.add(target)
    return allow


def evaluate_audience(frame, policies):
    permitted = authorizations(frame, policies)
    for reference, option in list(frame.visible_passages.items()):
        bracket = option.shoot_facts.get('access_class')
        if bracket not in permitted:
            frame.reject(reference, 'location_acl')
            continue
        frame.visible_passages[reference] = option.vote('location_permission', .08)




def check_authorization_days(record, minimum):
    measured = record.shoot_facts.get('authorization_days')
    if measured is None:
        return None
    minimum = number(minimum, 'min_authorization_days', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (4.0 + clearance)
    return 0.37 * ratio, {'units': 'days', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_security_escort(record, minimum):
    measured = record.shoot_facts.get('security_escort')
    if measured is None:
        return None
    minimum = number(minimum, 'min_escort_count', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.32 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_permit_id_matches(record, minimum):
    measured = record.shoot_facts.get('permit_id_matches')
    if measured is None:
        return None
    minimum = number(minimum, 'min_id_matches', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.28 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_lot_boundary_error(record, maximum):
    measured = record.shoot_facts.get('lot_boundary_error')
    if measured is None:
        return None
    maximum = number(maximum, 'max_boundary_error', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.24 * ratio, {'units': 'm', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('min_authorization_days', check_authorization_days, 'authorization_days'),
        ('min_escort_count', check_security_escort, 'security_escort'),
        ('min_id_matches', check_permit_id_matches, 'permit_id_matches'),
        ('max_boundary_error', check_lot_boundary_error, 'lot_boundary_error'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'permit_entitlement'}
            credibility.append(weight)
        else:
            frame.visible_passages[ref] = entry.vote('permit_entitlement_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_audience(frame, policies)
