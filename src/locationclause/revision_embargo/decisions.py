from collections import defaultdict

from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_editions(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    rule = settings[0]
    requested_at = instant(frame.demand.shoot_facts.get('permit_at', frame.demand.at), 'permit_at')
    reference_time = min(requested_at, frame.demand.at, rule.values['ceiling'])
    group_versions = defaultdict(list)
    for ref, entry in list(frame.visible_passages.items()):
        issue = entry.shoot_facts.get(rule.values['field'])
        family = entry.shoot_facts.get('clause_family', '')
        if not family or type(issue) is not int or issue > reference_time:
            frame.reject(ref, 'permit_superseded')
        else:
            group_versions[family].append((issue, ref))
    for revisions in group_versions.values():
        latest = max(issue for issue, _ in revisions)
        for index, (issue, ref) in enumerate(sorted(revisions, key=lambda item: (-item[0], item[1]))):
            if index >= rule.values['tenure']:
                frame.reject(ref, 'permit_superseded')
                continue
            penalty = (latest - issue) / max(1, reference_time - issue)
            frame.visible_passages[ref] = frame.visible_passages[ref].vote('permit_edition', rule.weight * (1 - penalty),
                                                           edition_stamp=issue)




def check_expired_appendices(record, maximum):
    measured = record.shoot_facts.get('expired_appendices')
    if measured is None:
        return None
    maximum = number(maximum, 'max_expired_appendices', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (2.0 + clearance)
    return 0.35 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_signed_revisions(record, minimum):
    measured = record.shoot_facts.get('signed_revisions')
    if measured is None:
        return None
    minimum = number(minimum, 'min_signed_revisions', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.31 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_version_pause(record, maximum):
    measured = record.shoot_facts.get('version_pause')
    if measured is None:
        return None
    maximum = number(maximum, 'max_version_pause', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (8.0 + clearance)
    return 0.29 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_liability_windows(record, minimum):
    measured = record.shoot_facts.get('liability_windows')
    if measured is None:
        return None
    minimum = number(minimum, 'min_liability_window', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (4.0 + clearance)
    return 0.29 * ratio, {'units': 'h', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('max_expired_appendices', check_expired_appendices, 'expired_appendices'),
        ('min_signed_revisions', check_signed_revisions, 'signed_revisions'),
        ('max_version_pause', check_version_pause, 'version_pause'),
        ('min_liability_window', check_liability_windows, 'liability_windows'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'revision_embargo'}
            credibility.append(weight)
        else:
            frame.visible_passages[ref] = entry.vote('revision_embargo_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_editions(frame, policies)
