from collections import Counter, defaultdict
from heapq import heappop, heappush
from .contracts import outlet

def select_representatives(frame, versions):
    control = outlet(frame,versions)
    is_mandatory = control.fields.get('mandatory_group')
    priority = []
    for alternative in tuple(frame.visible_passages.values()):
        if alternative.score >= control.min_score:
            first = bool(is_mandatory and alternative.group != is_mandatory)
            heappush(priority, (first,operational_priority(alternative,frame),alternative.ref))
        else:
            frame.reject(alternative.ref,'below_evidence_floor')
    picked = []
    counts = defaultdict(int)
    while priority and len(picked) < frame.demand.limit:
        _, _, ref = heappop(priority)
        row = frame.visible_passages[ref]
        if counts[row.group] == control.group_cap:
            frame.reject(ref,'publication_group_limit')
            continue
        result = result_record(row,frame)
        if validate_proof(result,frame):
            picked.append(result)
            counts[row.group] += 1
        else:
            frame.reject(ref,'publication_evidence_missing')
    required = control.fields.get('minimum_choices') or 0
    if len(picked) < required or (is_mandatory and counts[is_mandatory]==0):
        frame.restricted_hits['coverage_below_publication_minimum'] += 1
    return finalize(frame,control,picked)


def operational_priority(option, frame):
    at = frame.demand.at
    request = frame.demand.shoot_facts
    return (option.shoot_facts.get('location_code') != request.get('location_id'), -len(option.shoot_facts.get('citations', ())), -option.score, option.ref)


def finalize(frame, proof, delivered):
    frame.permit_citations = delivered
    frame.permit_trace['decision'] = 'ask-permit_ready' if delivered else 'ask-permit_no_action'
    frame.permit_trace['publication'] = proof.ref
    attach_bundle(frame)
    publication_record(frame)


RESULT_KEYS = ('citations', 'edition_stamp', 'recall', 'criteria', 'source_trace')


def result_record(entry, frame):
    record = entry.deliver(RESULT_KEYS)
    record['permit_reply'] = ' '.join(citation['excerpt'] for citation in record.get('citations', []))
    record['area'] = entry.shoot_facts.get('location_code')
    return record


KNOWN_CRITERIA = ('min_area_capacity', 'preferred_outlet_distance', 'max_clause_age', 'max_lot_distance', 'min_night_hours', 'min_operator_refs', 'max_lighting_noise', 'min_authorization_days', 'min_escort_count', 'min_id_matches', 'max_boundary_error', 'max_expired_appendices', 'min_signed_revisions', 'max_version_pause', 'min_liability_window', 'min_excerpt_chars', 'min_venue_mentions', 'max_context_distance', 'min_scope_confidence')

def attach_bundle(frame):
    status = {'missing': [], 'applied': {}, 'active_release_profiles': len(frame.permit_versions)}
    requested = [field for field in KNOWN_CRITERIA if field in frame.demand.shoot_facts]
    for field in requested:
        values = [item['criteria'][field] for item in frame.permit_citations if field in item.get('criteria', {})]
        if not values:
            status['missing'].append(field)
            continue
        readings = [proof['observed'] for proof in values]
        status['applied'][field] = {'stage': values[0]['stage'], 'min': min(readings), 'max': max(readings),
                                    'coverage': len(values), 'units': values[0]['units']}
    if requested:
        frame.permit_trace['evidence'] = status


def validate_proof(packet, frame):
    clauses = packet.get('citations', ())
    if clauses:
        area = packet['area']
        intent = frame.demand.shoot_facts.get('location_id')
        if intent and area != intent:
            return False
        packet['permit_reference_card'] = {'location': area, 'no_unquoted_instructions': True,
                                            'permit_ids': sorted({quote['version'] for quote in clauses})}
    return True


from ..schema import checksum


def publication_record(frame):
    if not frame.permit_citations:
        return
    proof = [value['permit_reference_card'] for value in frame.permit_citations if 'permit_reference_card' in value]
    origin = {name: frame.permit_versions[name] for name in ('shoot_terms', 'permit_passages', 'citation_spans', 'permit_answer') if name in frame.permit_versions}
    packet = {'records': proof, 'catalogue': origin, 'scope': frame.demand.scope, 'time': frame.demand.at}
    if proof:
        frame.permit_trace['permit_answer_receipt'] = {'count': len(proof), 'digest': checksum(packet),
                                                         'versions': {key: value['version'] for key, value in origin.items()}}
