"""Bounded JSON parsing for Atelier only; diagnostics never include payload/keys."""
import json

MAX_RESPONSE_BYTES = 65536


class AtelierJSONError(ValueError):
    def __init__(self, code, stage):
        self.code, self.stage = code, stage
        super().__init__('Atelier JSON rejected: ' + code)

    def diagnostics(self):
        return {'stage': self.stage, 'result': 'rejected', 'code': self.code}


def strict_json_loads(value, *, stage='provider_envelope'):
    if stage not in {'provider_envelope', 'message_content', 'ai_envelope', 'model_catalog'}:
        raise ValueError('Unknown Atelier JSON stage')
    try:
        raw = value.encode('utf-8', errors='strict') if isinstance(value, str) else value
        if not isinstance(raw, bytes):
            raise AtelierJSONError('invalid_json_type', stage)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise AtelierJSONError('response_too_large', stage)
        text = raw.decode('utf-8', errors='strict')
    except UnicodeError:
        raise AtelierJSONError('invalid_utf8', stage) from None

    def unique_object(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise AtelierJSONError('duplicate_key', stage)
            result[key] = item
        return result

    def finite_number(_value):
        raise AtelierJSONError('non_finite_number', stage)

    try:
        return json.loads(text, object_pairs_hook=unique_object, parse_constant=finite_number)
    except json.JSONDecodeError:
        raise AtelierJSONError('malformed_json', stage) from None
    except RecursionError:
        raise AtelierJSONError('json_too_deep', stage) from None
