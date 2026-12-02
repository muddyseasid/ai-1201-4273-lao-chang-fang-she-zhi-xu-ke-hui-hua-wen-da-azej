from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from .desk import PermitDesk
from .schema import ContractError, encode, key


BODY_LIMIT = 512 * 1024
LOOKUP_ROUTE = '/api/ask-permit'
EXPOSURE_ROUTE = '/api/outcomes'
EXPERIMENT = False
ROUTES = [
    ('GET', '/healthz', 'open'), ('GET', '/routes', 'open'), ('GET', '/api/status', 'publisher'),
    ('POST', '/api/releases', 'publisher'), ('POST', LOOKUP_ROUTE, 'reader'),
]
if EXPERIMENT:
    ROUTES.append(('POST', EXPOSURE_ROUTE, 'reader'))
ROUTE_MAP = {(method, route): permission for method, route, permission in ROUTES}
CONFLICTS = {'command_conflict', 'revision_conflict', 'feedback_conflict'}


@dataclass(frozen=True, slots=True)
class Identity:
    actor: str
    publisher: bool
    replay: bool


class Gateway:
    def __init__(self, auth_file):
        configured = json.loads(Path(auth_file).read_text(encoding='utf-8'))
        identities = {}
        for item in configured['accounts']:
            digest = bytes.fromhex(item['token_sha256'])
            if len(digest) != 32 or digest in identities:
                raise ValueError('gateway identity digests must be distinct SHA-256 values')
            identities[digest] = Identity(key(item['actor'], 'actor'), item.get('publisher') is True, item.get('replay') is True)
        self.identities = identities

    def identify(self, authorization):
        scheme, _, raw = (authorization or '').partition(' ')
        if scheme.casefold() != 'bearer' or not raw or len(raw) > 256:
            return None
        presented = sha256(raw.encode('utf-8')).digest()
        for digest, identity in self.identities.items():
            if compare_digest(presented, digest):
                return identity
        return None

    @staticmethod
    def enforce_time(identity, body):
        if 'at' in body and not identity.replay:
            raise ContractError('time_override_denied', 'only a replay identity can set evaluation time')


class RequestHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(8)
        super().setup()

    def log_message(self, fmt, *values):
        super().log_message('%s status=%s', self.command, values[1] if len(values) > 1 else '-')

    def response(self, status, body):
        data = encode(body).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, code, detail):
        self.response(status, {'error': {'code': code, 'detail': detail}})

    def payload(self):
        envelope = self.headers
        if envelope.get_content_type() != 'application/json':
            raise ContractError('unsupported_content', 'application/json required')
        sizes = envelope.get_all('Content-Length', [])
        if len(sizes) != 1 or envelope.get('Transfer-Encoding') or not re.fullmatch(r'[0-9]{1,8}', sizes[0]):
            raise ContractError('invalid_length', 'request length cannot be established')
        remaining = int(sizes[0])
        if remaining < 1 or remaining > BODY_LIMIT:
            raise ContractError('body_limit', 'limit is 512 KiB per submission')
        captured = bytearray()
        while remaining:
            packet = self.rfile.read(min(remaining, 16384))
            if not packet:
                raise ContractError('invalid_length', 'request closed prematurely')
            captured.extend(packet)
            remaining -= len(packet)
        source = captured.decode('utf-8')
        order = json.loads(source, parse_constant=self.bad_constant, object_pairs_hook=self.object_fields)
        if type(order) is not dict:
            raise ContractError('invalid_body', 'JSON object required')
        return order

    @staticmethod
    def bad_constant(value):
        raise ContractError('invalid_number', value)

    @staticmethod
    def object_fields(pairs):
        output = {}
        for name, value in pairs:
            if name in output:
                raise ContractError('duplicate_field', name)
            output[name] = value
        return output

    def authorize(self, permission):
        identity = self.server.gateway.identify(self.headers.get('Authorization'))
        if identity is None:
            raise ContractError('identity_required', 'sign in with a gateway credential')
        if permission == 'publisher' and not identity.publisher:
            raise ContractError('publisher_required', 'write operations require a publisher')
        return identity

    def sanitize_path(self):
        location = urlsplit(self.path)
        if location.query or location.fragment:
            raise ContractError('url_parameters', 'place request fields in the body')
        return location.path

    def do_GET(self):
        self.process(False)

    def do_POST(self):
        self.process(True)

    def resource(self, route_key, mutation):
        permit = ROUTE_MAP.get(('POST' if mutation else 'GET',route_key))
        if permit is None:
            return 404, {'error':{'code':'not_found','detail':'unknown resource'}}
        if route_key == '/healthz':
            return 200, {'status':'ok','service':'locationclause'}
        if route_key == '/routes':
            return 200, {'routes':[dict(zip(('method','path','permission'), line, strict=True)) for line in ROUTES]}
        gate = self.authorize(permit)
        store = self.server.desk
        if not mutation:
            return 200, store.status()
        request = self.payload()
        if permit == 'publisher':
            return 200, store.publish(request)
        Gateway.enforce_time(gate, request)
        business = {LOOKUP_ROUTE:store.lookup, EXPOSURE_ROUTE:store.feedback}
        return 200, business[route_key](request, gate.actor)

    def process(self, mutation):
        try:
            outgoing = self.resource(self.sanitize_path(), mutation)
            return self.response(*outgoing)
        except ContractError as rejected:
            return self.contract_error(rejected)
        except (RecursionError, ValueError):
            return self.error(400, 'malformed_request', 'the submitted document could not be decoded')
        except sqlite3.OperationalError as blocked:
            return self.busy_response(blocked)

    def contract_error(self, failure):
        codes = {'body_limit':413, 'unsupported_content':415, 'identity_required':401,
                 'publisher_required':403, 'actor_mismatch':403, 'time_override_denied':403}
        code = failure.code
        return self.error(codes.get(code, 409 if code in CONFLICTS else 400), code, str(failure))

    def busy_response(self, error):
        locks = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        if getattr(error,'sqlite_errorcode',None) not in locks:
            raise error
        return self.error(503, 'try_again', 'retry after the current publication')



def serve(host, port, database, credentials):
    with ThreadingHTTPServer((host, port), RequestHandler) as server:
        server.desk = PermitDesk(database)
        server.gateway = Gateway(credentials)
        server.serve_forever()
