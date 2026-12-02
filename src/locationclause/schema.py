from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import re
import time
import unicodedata


class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def phrase(value):
    normalized = unicodedata.normalize('NFKC', value).casefold()
    return ' '.join(normalized.split())


def terms(value):
    return tuple(dict.fromkeys(re.findall(r'[^\W_]+', phrase(value))))


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError('invalid_text', field)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ContractError('invalid_text', field)
    return value.strip()


def key(value, name='key'):
    value = text(value, name, 96)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}', value):
        raise ContractError('invalid_key', name)
    return value


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ContractError('invalid_integer', name)
    return value


def number(value, name, lower, upper):
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise ContractError('invalid_number', name)
    return float(value)


def choices(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ContractError('invalid_choice', name)
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ContractError('invalid_boolean', name)
    return value


def strings(value, name, normalizer=text):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ContractError('invalid_list', name)
    return tuple(dict.fromkeys(normalizer(item, name) for item in value))


def instant(value, name):
    return integer(value, name, 0, 32_503_680_000)


def temporal(row):
    begin = instant(row.get('starts', 0), 'starts')
    end = row.get('ends')
    if end is not None and instant(end, 'ends') <= begin:
        raise ContractError('invalid_window', 'ends must be strictly later than starts')
    return begin, end


@dataclass(frozen=True, slots=True)
class PermitQuestion:
    query: str
    at: int
    actor: str
    scope: str
    limit: int
    shoot_facts: dict
    thread: str | None

    @classmethod
    def parse(cls, raw, actor=None):
        unknown = raw.keys() - {'query', 'at', 'actor', 'scope', 'limit', 'facts', 'thread'}
        if unknown:
            raise ContractError('unknown_request_field', min(unknown))
        shoot_facts = raw.get('facts', {})
        if not isinstance(shoot_facts, dict) or len(shoot_facts) > 24:
            raise ContractError('invalid_facts', 'facts must be an object with at most 24 fields')
        claimed_actor = raw.get('actor', actor or 'operator')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'the request actor is determined by the gateway')
        return cls(
            text(raw.get('query'), 'query', 480),
            instant(raw.get('at', int(time.time())), 'at'),
            key(claimed_actor, 'actor'),
            key(raw.get('scope', 'desk'), 'scope'),
            integer(raw.get('limit', 5), 'limit', 1, 20),
            validate_request_filters(shoot_facts),
            key(raw['thread'], 'thread') if raw.get('thread') is not None else None,
        )


@dataclass(frozen=True, slots=True)
class PermittedPassage:
    ref: str
    label: str
    group: str
    shoot_facts: dict
    votes: tuple[tuple[str, float], ...] = ()

    @property
    def score(self):
        return math.fsum(weight for _, weight in self.votes)

    def vote(self, name, amount, **updates):
        return replace(self, votes=(*self.votes, (name, amount)), shoot_facts=self.shoot_facts | updates)

    def deliver(self, fields):
        result = {'ref': self.ref, 'label': self.label, 'group': self.group, 'score': round(self.score, 8),
                  'signals': {key: round(weight, 8) for key, weight in self.votes}}
        result.update({name: self.shoot_facts[name] for name in fields if name in self.shoot_facts})
        return result


@dataclass(slots=True)
class PermitReview:
    demand: PermitQuestion
    scene_terms: tuple[str, ...] = ()
    visible_passages: dict[str, PermittedPassage] = field(default_factory=dict)
    restricted_hits: Counter = field(default_factory=Counter)
    permit_versions: dict = field(default_factory=dict)
    earlier_question: dict = field(default_factory=dict)
    feedback: dict = field(default_factory=dict)
    internal: dict = field(default_factory=dict)
    indexed: set[str] | None = None
    withdrawn: set[str] = field(default_factory=set)
    permit_trace: dict = field(default_factory=dict)
    permit_citations: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.scene_terms = self.scene_terms or terms(self.demand.query)

    def reject(self, reference, reason):
        if self.visible_passages.pop(reference, None) is not None:
            self.restricted_hits[reason] += 1

    def ordered(self):
        return sorted(self.visible_passages.values(), key=lambda entry: (-entry.score, entry.ref))


def active(row, at):
    return row.starts <= at and (row.ends is None or at < row.ends)



def amount(raw, label, minimum, maximum, precision):
    measurement = number(raw, label, minimum, maximum)
    quantized = round(measurement, precision)
    if abs(quantized - measurement) > 1e-9:
        raise ContractError('invalid_precision', label)
    return quantized


def measurements(raw, name):
    if not isinstance(raw, (list,tuple)) or len(raw) != 3:
        raise ContractError('invalid_dimensions', name)
    return tuple(amount(edge, name, .1, 2000, 2) for edge in raw)


def validate_request_filters(submitted):
    checked = {}
    if 'location_id' in submitted:
        location_id = submitted['location_id']
        checked['location_id'] = text(location_id, 'location_id', 120)
    if 'shoot_context' in submitted:
        shoot_context = submitted['shoot_context']
        checked['shoot_context'] = strings(shoot_context, 'shoot_context')
    if 'permit_at' in submitted:
        permit_at = submitted['permit_at']
        checked['permit_at'] = instant(permit_at, 'permit_at')
    if 'quote_terms' in submitted:
        quote_terms = submitted['quote_terms']
        checked['quote_terms'] = strings(quote_terms, 'quote_terms')
    if 'min_area_capacity' in submitted:
        min_area_capacity = submitted['min_area_capacity']
        checked['min_area_capacity'] = amount(min_area_capacity, 'min_area_capacity', 0, 100000, 0)
    if 'preferred_outlet_distance' in submitted:
        preferred_outlet_distance = submitted['preferred_outlet_distance']
        checked['preferred_outlet_distance'] = amount(preferred_outlet_distance, 'preferred_outlet_distance', 0, 25000, 3)
    if 'max_clause_age' in submitted:
        max_clause_age = submitted['max_clause_age']
        checked['max_clause_age'] = amount(max_clause_age, 'max_clause_age', 0, 18250, 0)
    if 'max_lot_distance' in submitted:
        max_lot_distance = submitted['max_lot_distance']
        checked['max_lot_distance'] = amount(max_lot_distance, 'max_lot_distance', 0, 25000, 3)
    if 'min_night_hours' in submitted:
        min_night_hours = submitted['min_night_hours']
        checked['min_night_hours'] = amount(min_night_hours, 'min_night_hours', 0, 3000, 3)
    if 'min_operator_refs' in submitted:
        min_operator_refs = submitted['min_operator_refs']
        checked['min_operator_refs'] = amount(min_operator_refs, 'min_operator_refs', 0, 10000, 0)
    if 'max_lighting_noise' in submitted:
        max_lighting_noise = submitted['max_lighting_noise']
        checked['max_lighting_noise'] = amount(max_lighting_noise, 'max_lighting_noise', 0, 150, 2)
    if 'min_authorization_days' in submitted:
        min_authorization_days = submitted['min_authorization_days']
        checked['min_authorization_days'] = amount(min_authorization_days, 'min_authorization_days', 0, 18250, 0)
    if 'min_escort_count' in submitted:
        min_escort_count = submitted['min_escort_count']
        checked['min_escort_count'] = amount(min_escort_count, 'min_escort_count', 0, 10000, 0)
    if 'min_id_matches' in submitted:
        min_id_matches = submitted['min_id_matches']
        checked['min_id_matches'] = amount(min_id_matches, 'min_id_matches', 0, 10000, 0)
    if 'max_boundary_error' in submitted:
        max_boundary_error = submitted['max_boundary_error']
        checked['max_boundary_error'] = amount(max_boundary_error, 'max_boundary_error', 0, 25000, 3)
    if 'max_expired_appendices' in submitted:
        max_expired_appendices = submitted['max_expired_appendices']
        checked['max_expired_appendices'] = amount(max_expired_appendices, 'max_expired_appendices', 0, 10000, 0)
    if 'min_signed_revisions' in submitted:
        min_signed_revisions = submitted['min_signed_revisions']
        checked['min_signed_revisions'] = amount(min_signed_revisions, 'min_signed_revisions', 0, 10000, 0)
    if 'max_version_pause' in submitted:
        max_version_pause = submitted['max_version_pause']
        checked['max_version_pause'] = amount(max_version_pause, 'max_version_pause', 0, 18250, 0)
    if 'min_liability_window' in submitted:
        min_liability_window = submitted['min_liability_window']
        checked['min_liability_window'] = amount(min_liability_window, 'min_liability_window', 0, 3000, 3)
    if 'min_excerpt_chars' in submitted:
        min_excerpt_chars = submitted['min_excerpt_chars']
        checked['min_excerpt_chars'] = amount(min_excerpt_chars, 'min_excerpt_chars', 0, 100000, 0)
    if 'min_venue_mentions' in submitted:
        min_venue_mentions = submitted['min_venue_mentions']
        checked['min_venue_mentions'] = amount(min_venue_mentions, 'min_venue_mentions', 0, 10000, 0)
    if 'max_context_distance' in submitted:
        max_context_distance = submitted['max_context_distance']
        checked['max_context_distance'] = amount(max_context_distance, 'max_context_distance', 0, 100000, 0)
    if 'min_scope_confidence' in submitted:
        min_scope_confidence = submitted['min_scope_confidence']
        checked['min_scope_confidence'] = amount(min_scope_confidence, 'min_scope_confidence', 0, 100, 3)
    extras = submitted.keys() - checked.keys()
    if extras:
        raise ContractError('unknown_business_field', min(extras))
    return checked

def extract_measurements(row):
    resolved = {}
    if 'area_capacity' in row:
        area_capacity = row['area_capacity']
        resolved['area_capacity'] = amount(area_capacity, 'area_capacity', 0, 100000, 0)
    if 'outlet_distance' in row:
        outlet_distance = row['outlet_distance']
        resolved['outlet_distance'] = amount(outlet_distance, 'outlet_distance', 0, 25000, 3)
    if 'clause_age' in row:
        clause_age = row['clause_age']
        resolved['clause_age'] = amount(clause_age, 'clause_age', 0, 18250, 0)
    if 'lot_distance' in row:
        lot_distance = row['lot_distance']
        resolved['lot_distance'] = amount(lot_distance, 'lot_distance', 0, 25000, 3)
    if 'night_hours' in row:
        night_hours = row['night_hours']
        resolved['night_hours'] = amount(night_hours, 'night_hours', 0, 3000, 3)
    if 'operator_refs' in row:
        operator_refs = row['operator_refs']
        resolved['operator_refs'] = amount(operator_refs, 'operator_refs', 0, 10000, 0)
    if 'lighting_noise' in row:
        lighting_noise = row['lighting_noise']
        resolved['lighting_noise'] = amount(lighting_noise, 'lighting_noise', 0, 150, 2)
    if 'authorization_days' in row:
        authorization_days = row['authorization_days']
        resolved['authorization_days'] = amount(authorization_days, 'authorization_days', 0, 18250, 0)
    if 'security_escort' in row:
        security_escort = row['security_escort']
        resolved['security_escort'] = amount(security_escort, 'security_escort', 0, 10000, 0)
    if 'permit_id_matches' in row:
        permit_id_matches = row['permit_id_matches']
        resolved['permit_id_matches'] = amount(permit_id_matches, 'permit_id_matches', 0, 10000, 0)
    if 'lot_boundary_error' in row:
        lot_boundary_error = row['lot_boundary_error']
        resolved['lot_boundary_error'] = amount(lot_boundary_error, 'lot_boundary_error', 0, 25000, 3)
    if 'expired_appendices' in row:
        expired_appendices = row['expired_appendices']
        resolved['expired_appendices'] = amount(expired_appendices, 'expired_appendices', 0, 10000, 0)
    if 'signed_revisions' in row:
        signed_revisions = row['signed_revisions']
        resolved['signed_revisions'] = amount(signed_revisions, 'signed_revisions', 0, 10000, 0)
    if 'version_pause' in row:
        version_pause = row['version_pause']
        resolved['version_pause'] = amount(version_pause, 'version_pause', 0, 18250, 0)
    if 'liability_windows' in row:
        liability_windows = row['liability_windows']
        resolved['liability_windows'] = amount(liability_windows, 'liability_windows', 0, 3000, 3)
    if 'excerpt_chars' in row:
        excerpt_chars = row['excerpt_chars']
        resolved['excerpt_chars'] = amount(excerpt_chars, 'excerpt_chars', 0, 100000, 0)
    if 'venue_mentions' in row:
        venue_mentions = row['venue_mentions']
        resolved['venue_mentions'] = amount(venue_mentions, 'venue_mentions', 0, 10000, 0)
    if 'context_distance' in row:
        context_distance = row['context_distance']
        resolved['context_distance'] = amount(context_distance, 'context_distance', 0, 100000, 0)
    if 'scope_confidence' in row:
        scope_confidence = row['scope_confidence']
        resolved['scope_confidence'] = amount(scope_confidence, 'scope_confidence', 0, 100, 3)
    return resolved
