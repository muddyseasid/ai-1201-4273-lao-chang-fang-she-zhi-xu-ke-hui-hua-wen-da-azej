from collections import defaultdict
from dataclasses import dataclass
from math import log1p

from ..schema import ContractError, amount, extract_measurements, instant, integer, key, number, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class PermitPassage:
    ref: str
    label: str
    group: str
    field: str
    keywords: tuple[str, ...]
    starts: int
    ends: int | None
    quality: float
    shoot_facts: dict

    @classmethod
    def parse(cls, row):
        row = append_supplier_record(row)
        unexpected = row.keys() - {'ref', 'label', 'group', 'field', 'keywords', 'starts', 'ends', 'quality'} - ROW_FIELDS.keys()
        if unexpected:
            raise ContractError('unknown_listing_field', min(unexpected))
        starts, ends = temporal(row)
        label = text(row.get('label'), 'label', 160)
        field = text(row.get('field', label), 'field', 700)
        keywords = strings(row.get('keywords', []), 'keywords', lambda v, n: phrase(text(v, n)))
        shoot_facts = {name: check(row[name], name) for name, check in ROW_FIELDS.items() if name in row}
        shoot_facts.update(extract_measurements(row))
        missing = REQUIRED - shoot_facts.keys()
        if missing:
            raise ContractError('missing_listing_field', min(missing))
        return cls(key(row.get('ref'), 'ref'), label, key(row.get('group'), 'group'), field, keywords,
                   starts, ends, number(row.get('quality', .5), 'quality', 0, 1), shoot_facts)

    def dump(self):
        return dict(ref=self.ref, label=self.label, group=self.group, field=self.field, keywords=list(self.keywords),
                    starts=self.starts, ends=self.ends, quality=self.quality, **self.shoot_facts)

    def token_weights(self):
        exact = terms(self.label)
        alias = {token for field in self.keywords for token in terms(field)}
        notes = set(terms(self.field))
        weighted = {token: .35 for token in notes}
        weighted.update({token: 1.15 for token in alias})
        weighted.update({token: 2.0 for token in exact})
        return weighted


def string_tags(value, name):
    return strings(value, name, lambda part, field: phrase(text(part, field, 72)))

ROW_FIELDS = {
    'source_trace': lambda value, name: validate_supplier_trace(value, name),
    'search_hint': string_tags,
    'location_code': key,
    'display_note': key,
    'queue_depth': lambda value, name: integer(value, name, 0, 86_400),
    'available_units': lambda value, name: integer(value, name, 0, 86_400),
    'received_at': instant,
    'source_marker': key,
    'secondary_aliases': string_tags,
    'topics': string_tags,
    'access_class': key,
    'clause_family': key,
    'issued_at': instant,
    'clause_version': key,
    'area_capacity': lambda value, name: number(value, name, 0, 1_000_000),
    'outlet_distance': lambda value, name: number(value, name, 0, 1_000_000),
    'clause_age': lambda value, name: number(value, name, 0, 1_000_000),
    'lot_distance': lambda value, name: number(value, name, 0, 1_000_000),
    'night_hours': lambda value, name: number(value, name, 0, 1_000_000),
    'operator_refs': lambda value, name: number(value, name, 0, 1_000_000),
    'lighting_noise': lambda value, name: number(value, name, 0, 1_000_000),
    'authorization_days': lambda value, name: number(value, name, 0, 1_000_000),
    'security_escort': lambda value, name: number(value, name, 0, 1_000_000),
    'permit_id_matches': lambda value, name: number(value, name, 0, 1_000_000),
    'lot_boundary_error': lambda value, name: number(value, name, 0, 1_000_000),
    'expired_appendices': lambda value, name: number(value, name, 0, 1_000_000),
    'signed_revisions': lambda value, name: number(value, name, 0, 1_000_000),
    'version_pause': lambda value, name: number(value, name, 0, 1_000_000),
    'liability_windows': lambda value, name: number(value, name, 0, 1_000_000),
    'excerpt_chars': lambda value, name: number(value, name, 0, 1_000_000),
    'venue_mentions': lambda value, name: number(value, name, 0, 1_000_000),
    'context_distance': lambda value, name: number(value, name, 0, 1_000_000),
    'scope_confidence': lambda value, name: number(value, name, 0, 1_000_000),
}


def supplier_value(value, label):
    if not isinstance(value,dict) or value.keys() != {'quantity','unit'}:
        raise ContractError('invalid_supplier_observation', label)
    quantity = number(value['quantity'], label, 0, 1_000_000)
    unit = text(value['unit'], label, 24)
    return quantity, unit


def decode_area_capacity(panel):
    area_capacity_series = panel.get('LOC:area-capacity')
    if area_capacity_series is None:
        return ()
    reported_area_capacity, declared_unit = supplier_value(area_capacity_series, 'LOC:area-capacity')
    if declared_unit == '人':
        converted = reported_area_capacity
    elif declared_unit == '人':
        converted = round(reported_area_capacity * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:area-capacity')
    indexed_area_capacity = amount(converted, 'area_capacity', 0, 100000, 0)
    return ('area_capacity', indexed_area_capacity, '人')



def decode_outlet_distance(panel):
    outlet_distance_series = panel.get('LOC:outlet-distance')
    if outlet_distance_series is None:
        return ()
    reported_outlet_distance, declared_unit = supplier_value(outlet_distance_series, 'LOC:outlet-distance')
    if declared_unit == 'm':
        converted = reported_outlet_distance
    elif declared_unit == 'cm':
        converted = round(reported_outlet_distance * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:outlet-distance')
    indexed_outlet_distance = amount(converted, 'outlet_distance', 0, 25000, 3)
    return ('outlet_distance', indexed_outlet_distance, 'm')



def decode_clause_age(panel):
    clause_age_series = panel.get('LOC:clause-age')
    if clause_age_series is None:
        return ()
    reported_clause_age, declared_unit = supplier_value(clause_age_series, 'LOC:clause-age')
    if declared_unit == 'days':
        converted = reported_clause_age
    elif declared_unit == 'weeks':
        converted = round(reported_clause_age * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:clause-age')
    indexed_clause_age = amount(converted, 'clause_age', 0, 18250, 0)
    return ('clause_age', indexed_clause_age, 'days')



def decode_lot_distance(panel):
    lot_distance_series = panel.get('LOC:lot-distance')
    if lot_distance_series is None:
        return ()
    reported_lot_distance, declared_unit = supplier_value(lot_distance_series, 'LOC:lot-distance')
    if declared_unit == 'm':
        converted = reported_lot_distance
    elif declared_unit == 'cm':
        converted = round(reported_lot_distance * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:lot-distance')
    indexed_lot_distance = amount(converted, 'lot_distance', 0, 25000, 3)
    return ('lot_distance', indexed_lot_distance, 'm')



def decode_night_hours(panel):
    night_hours_series = panel.get('LOC:night-hours')
    if night_hours_series is None:
        return ()
    reported_night_hours, declared_unit = supplier_value(night_hours_series, 'LOC:night-hours')
    if declared_unit == 'h':
        converted = reported_night_hours
    elif declared_unit == 'minutes':
        converted = round(reported_night_hours * 0.016666666666666666, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:night-hours')
    indexed_night_hours = amount(converted, 'night_hours', 0, 3000, 3)
    return ('night_hours', indexed_night_hours, 'h')



def decode_operator_refs(panel):
    operator_refs_series = panel.get('LOC:operator-refs')
    if operator_refs_series is None:
        return ()
    reported_operator_refs, declared_unit = supplier_value(operator_refs_series, 'LOC:operator-refs')
    if declared_unit == 'count':
        converted = reported_operator_refs
    elif declared_unit == 'count':
        converted = round(reported_operator_refs * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:operator-refs')
    indexed_operator_refs = amount(converted, 'operator_refs', 0, 10000, 0)
    return ('operator_refs', indexed_operator_refs, 'count')



def decode_lighting_noise(panel):
    lighting_noise_series = panel.get('LOC:lighting-noise')
    if lighting_noise_series is None:
        return ()
    reported_lighting_noise, declared_unit = supplier_value(lighting_noise_series, 'LOC:lighting-noise')
    if declared_unit == 'dB':
        converted = reported_lighting_noise
    elif declared_unit == 'dB':
        converted = round(reported_lighting_noise * 1, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:lighting-noise')
    indexed_lighting_noise = amount(converted, 'lighting_noise', 0, 150, 2)
    return ('lighting_noise', indexed_lighting_noise, 'dB')



def decode_authorization_days(panel):
    authorization_days_series = panel.get('LOC:authorization-days')
    if authorization_days_series is None:
        return ()
    reported_authorization_days, declared_unit = supplier_value(authorization_days_series, 'LOC:authorization-days')
    if declared_unit == 'days':
        converted = reported_authorization_days
    elif declared_unit == 'weeks':
        converted = round(reported_authorization_days * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:authorization-days')
    indexed_authorization_days = amount(converted, 'authorization_days', 0, 18250, 0)
    return ('authorization_days', indexed_authorization_days, 'days')



def decode_security_escort(panel):
    security_escort_series = panel.get('LOC:security-escort')
    if security_escort_series is None:
        return ()
    reported_security_escort, declared_unit = supplier_value(security_escort_series, 'LOC:security-escort')
    if declared_unit == 'count':
        converted = reported_security_escort
    elif declared_unit == 'count':
        converted = round(reported_security_escort * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:security-escort')
    indexed_security_escort = amount(converted, 'security_escort', 0, 10000, 0)
    return ('security_escort', indexed_security_escort, 'count')



def decode_permit_id_matches(panel):
    permit_id_matches_series = panel.get('LOC:permit-id-matches')
    if permit_id_matches_series is None:
        return ()
    reported_permit_id_matches, declared_unit = supplier_value(permit_id_matches_series, 'LOC:permit-id-matches')
    if declared_unit == 'count':
        converted = reported_permit_id_matches
    elif declared_unit == 'count':
        converted = round(reported_permit_id_matches * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:permit-id-matches')
    indexed_permit_id_matches = amount(converted, 'permit_id_matches', 0, 10000, 0)
    return ('permit_id_matches', indexed_permit_id_matches, 'count')



def decode_lot_boundary_error(panel):
    lot_boundary_error_series = panel.get('LOC:lot-boundary-error')
    if lot_boundary_error_series is None:
        return ()
    reported_lot_boundary_error, declared_unit = supplier_value(lot_boundary_error_series, 'LOC:lot-boundary-error')
    if declared_unit == 'm':
        converted = reported_lot_boundary_error
    elif declared_unit == 'cm':
        converted = round(reported_lot_boundary_error * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:lot-boundary-error')
    indexed_lot_boundary_error = amount(converted, 'lot_boundary_error', 0, 25000, 3)
    return ('lot_boundary_error', indexed_lot_boundary_error, 'm')



def decode_expired_appendices(panel):
    expired_appendices_series = panel.get('LOC:expired-appendices')
    if expired_appendices_series is None:
        return ()
    reported_expired_appendices, declared_unit = supplier_value(expired_appendices_series, 'LOC:expired-appendices')
    if declared_unit == 'count':
        converted = reported_expired_appendices
    elif declared_unit == 'count':
        converted = round(reported_expired_appendices * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:expired-appendices')
    indexed_expired_appendices = amount(converted, 'expired_appendices', 0, 10000, 0)
    return ('expired_appendices', indexed_expired_appendices, 'count')



def decode_signed_revisions(panel):
    signed_revisions_series = panel.get('LOC:signed-revisions')
    if signed_revisions_series is None:
        return ()
    reported_signed_revisions, declared_unit = supplier_value(signed_revisions_series, 'LOC:signed-revisions')
    if declared_unit == 'count':
        converted = reported_signed_revisions
    elif declared_unit == 'count':
        converted = round(reported_signed_revisions * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:signed-revisions')
    indexed_signed_revisions = amount(converted, 'signed_revisions', 0, 10000, 0)
    return ('signed_revisions', indexed_signed_revisions, 'count')



def decode_version_pause(panel):
    version_pause_series = panel.get('LOC:version-pause')
    if version_pause_series is None:
        return ()
    reported_version_pause, declared_unit = supplier_value(version_pause_series, 'LOC:version-pause')
    if declared_unit == 'days':
        converted = reported_version_pause
    elif declared_unit == 'weeks':
        converted = round(reported_version_pause * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:version-pause')
    indexed_version_pause = amount(converted, 'version_pause', 0, 18250, 0)
    return ('version_pause', indexed_version_pause, 'days')



def decode_liability_windows(panel):
    liability_windows_series = panel.get('LOC:liability-windows')
    if liability_windows_series is None:
        return ()
    reported_liability_windows, declared_unit = supplier_value(liability_windows_series, 'LOC:liability-windows')
    if declared_unit == 'h':
        converted = reported_liability_windows
    elif declared_unit == 'minutes':
        converted = round(reported_liability_windows * 0.016666666666666666, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:liability-windows')
    indexed_liability_windows = amount(converted, 'liability_windows', 0, 3000, 3)
    return ('liability_windows', indexed_liability_windows, 'h')



def decode_excerpt_chars(panel):
    excerpt_chars_series = panel.get('LOC:excerpt-chars')
    if excerpt_chars_series is None:
        return ()
    reported_excerpt_chars, declared_unit = supplier_value(excerpt_chars_series, 'LOC:excerpt-chars')
    if declared_unit == 'chars':
        converted = reported_excerpt_chars
    elif declared_unit == 'chars':
        converted = round(reported_excerpt_chars * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:excerpt-chars')
    indexed_excerpt_chars = amount(converted, 'excerpt_chars', 0, 100000, 0)
    return ('excerpt_chars', indexed_excerpt_chars, 'chars')



def decode_venue_mentions(panel):
    venue_mentions_series = panel.get('LOC:venue-mentions')
    if venue_mentions_series is None:
        return ()
    reported_venue_mentions, declared_unit = supplier_value(venue_mentions_series, 'LOC:venue-mentions')
    if declared_unit == 'count':
        converted = reported_venue_mentions
    elif declared_unit == 'count':
        converted = round(reported_venue_mentions * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:venue-mentions')
    indexed_venue_mentions = amount(converted, 'venue_mentions', 0, 10000, 0)
    return ('venue_mentions', indexed_venue_mentions, 'count')



def decode_context_distance(panel):
    context_distance_series = panel.get('LOC:context-distance')
    if context_distance_series is None:
        return ()
    reported_context_distance, declared_unit = supplier_value(context_distance_series, 'LOC:context-distance')
    if declared_unit == 'chars':
        converted = reported_context_distance
    elif declared_unit == 'chars':
        converted = round(reported_context_distance * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:context-distance')
    indexed_context_distance = amount(converted, 'context_distance', 0, 100000, 0)
    return ('context_distance', indexed_context_distance, 'chars')



def decode_scope_confidence(panel):
    scope_confidence_series = panel.get('LOC:scope-confidence')
    if scope_confidence_series is None:
        return ()
    reported_scope_confidence, declared_unit = supplier_value(scope_confidence_series, 'LOC:scope-confidence')
    if declared_unit == 'percent':
        converted = reported_scope_confidence
    elif declared_unit == 'fraction':
        converted = round(reported_scope_confidence * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'LOC:scope-confidence')
    indexed_scope_confidence = amount(converted, 'scope_confidence', 0, 100, 3)
    return ('scope_confidence', indexed_scope_confidence, 'percent')


WORKSHEET_NAME = 'location_issue_card'


def append_supplier_record(row):
    shipment = row.get(WORKSHEET_NAME)
    if shipment is None:
        return row
    if not isinstance(shipment,dict) or shipment.keys() != {'venue_permit','signed_at','observations'}:
        raise ContractError('invalid_supplier_document', WORKSHEET_NAME)
    signer = key(shipment['venue_permit'], 'venue_permit')
    signed = instant(shipment['signed_at'], 'signed_at')
    panel = shipment['observations']
    if isinstance(panel,dict) is False or not panel:
        raise ContractError('empty_supplier_observations', WORKSHEET_NAME)
    previous_stamp = row.get('received_at', signed)
    if instant(previous_stamp, 'received_at') < signed:
        raise ContractError('future_supplier_document', signer)
    raw = {key: value for key, value in row.items() if key!=WORKSHEET_NAME}
    converters = (
        ('LOC:area-capacity', decode_area_capacity),
        ('LOC:outlet-distance', decode_outlet_distance),
        ('LOC:clause-age', decode_clause_age),
        ('LOC:lot-distance', decode_lot_distance),
        ('LOC:night-hours', decode_night_hours),
        ('LOC:operator-refs', decode_operator_refs),
        ('LOC:lighting-noise', decode_lighting_noise),
        ('LOC:authorization-days', decode_authorization_days),
        ('LOC:security-escort', decode_security_escort),
        ('LOC:permit-id-matches', decode_permit_id_matches),
        ('LOC:lot-boundary-error', decode_lot_boundary_error),
        ('LOC:expired-appendices', decode_expired_appendices),
        ('LOC:signed-revisions', decode_signed_revisions),
        ('LOC:version-pause', decode_version_pause),
        ('LOC:liability-windows', decode_liability_windows),
        ('LOC:excerpt-chars', decode_excerpt_chars),
        ('LOC:venue-mentions', decode_venue_mentions),
        ('LOC:context-distance', decode_context_distance),
        ('LOC:scope-confidence', decode_scope_confidence),
    )
    roster = {name for name,_ in converters}
    invalid = panel.keys() - roster
    if invalid:
        raise ContractError('unknown_supplier_metric', min(invalid))
    worksheet = {'batch':signer,'signed_at':signed,'unit_map':{},'kind':'permit_search'}
    for header, decoder in converters:
        verified = decoder(panel)
        if not verified:
            continue
        measurement, net_value, unit = verified
        if measurement in raw and raw[measurement] != net_value:
            raise ContractError('supplier_value_disagrees', header)
        raw[measurement] = net_value
        worksheet['unit_map'][measurement] = unit
    raw['source_trace'] = worksheet
    raw['received_at'] = previous_stamp
    return raw


def validate_supplier_trace(published, name):
    if not isinstance(published,dict) or published.keys() != {'batch','signed_at','unit_map','kind'}:
        raise ContractError('invalid_supplier_trace',name)
    if published['kind'] != 'permit_search':
        raise ContractError('unexpected_supplier_source',name)
    units = published['unit_map']
    unit_reference = {'area_capacity': '人', 'outlet_distance': 'm', 'clause_age': 'days', 'lot_distance': 'm', 'night_hours': 'h', 'operator_refs': 'count', 'lighting_noise': 'dB', 'authorization_days': 'days', 'security_escort': 'count', 'permit_id_matches': 'count', 'lot_boundary_error': 'm', 'expired_appendices': 'count', 'signed_revisions': 'count', 'version_pause': 'days', 'liability_windows': 'h', 'excerpt_chars': 'chars', 'venue_mentions': 'count', 'context_distance': 'chars', 'scope_confidence': 'percent'}
    if not isinstance(units,dict) or not units or any(unit_reference.get(field) != unit for field,unit in units.items()):
        raise ContractError('unmapped_supplier_trace',name)
    return {'batch':key(published['batch']), 'signed_at':instant(published['signed_at'],name),
             'unit_map':units, 'kind':'permit_search'}

REQUIRED = frozenset(('access_class', 'clause_version'))


def verify(row, existing):
    for starts, stops in ():
        begin, end = row.shoot_facts.get(starts), row.shoot_facts.get(stops)
        if (begin is None) != (end is None) or (begin is not None and begin >= end):
            raise ContractError('invalid_listing_window', row.ref)
    if not row.token_weights():
        raise ContractError('empty_search_index', row.ref)
    earlier = existing.get(row.ref)
    observed = row.shoot_facts.get('received_at')
    if earlier and observed is not None and earlier.get('received_at', 0) > observed:
        raise ContractError('late_listing_update', row.ref)
