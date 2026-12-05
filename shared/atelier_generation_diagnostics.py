"""Atelier-only fixed diagnostics. Never accepts payloads, identities or error text."""
import json
import logging
import math
import time

logger = logging.getLogger('lumiere.atelier.generation')
logger.setLevel(logging.WARNING)

# Exact, fixed messages emitted by the unchanged semantic guards. Never use
# substring matching, str(error), error repr, Pydantic input details or payloads.
SEMANTIC_RULE_CODES = {
    'Category conflict': 'semantic_category_conflict',
    'Current material conflict': 'semantic_material_conflict',
    'Current gemstone conflict': 'semantic_gemstone_conflict',
    'Stone-free conflict': 'semantic_stone_free_conflict',
    'Unknown material': 'semantic_material_unknown',
    'Unknown gemstone': 'semantic_gemstone_unknown',
    'Invalid grounding citation': 'semantic_citation_invalid',
    'Invalid or duplicated reference/citation': 'semantic_reference_or_citation_duplicate',
    'Retrieved inspiration must be cited': 'semantic_reference_required',
    'Reference needs its catalog fact citation': 'semantic_reference_citation_missing',
    'Accessory replaces requested jewelry subject': 'semantic_accessory_subject',
    'Unsupported personalization occasion': 'semantic_occasion_unsupported',
    'Unsupported claim or instruction-like output': 'semantic_claim_or_instruction',
    'Stone-free prose conflict': 'semantic_stone_free_prose',
    'Other jewelry category in creative prose': 'semantic_category_prose_conflict',
    'Contradicting material in creative prose': 'semantic_material_prose_conflict',
    'Gold contradicts silver request': 'semantic_gold_silver_conflict',
    'Contradicting gemstone in creative prose': 'semantic_gemstone_prose_conflict',
}


SEMANTIC_FIELDS = frozenset({'category_id','material_id','gemstone_id','design_name','description',
    'visual_style','personalization_reason','image_generation_prompt','evidence_citations','reference_product_ids'})


class SemanticViolation(ValueError):
    """Trusted fixed rule and field only; never keep a draft value or matched text."""
    def __init__(self, message, field, *, rule=None, expected_taxonomy_id=None, detected_taxonomy_ids=()):
        if message not in SEMANTIC_RULE_CODES or field not in SEMANTIC_FIELDS or rule not in (None,'ruby_achromatic_color'):
            raise ValueError('Invalid semantic diagnostic')
        self.field, self.rule = field, rule
        if (expected_taxonomy_id is not None and (type(expected_taxonomy_id) is not int or expected_taxonomy_id not in range(1,7)) or
                type(detected_taxonomy_ids) is not tuple or len(detected_taxonomy_ids)>6 or
                any(type(v) is not int or v not in range(1,7) for v in detected_taxonomy_ids)):
            raise ValueError('Invalid bounded taxonomy diagnostic')
        self.expected_taxonomy_id=expected_taxonomy_id
        self.detected_taxonomy_ids=detected_taxonomy_ids
        super().__init__(message)


def semantic_rejection_details(error):
    if type(error) is not SemanticViolation or type(error.field) is not str or error.field not in SEMANTIC_FIELDS:
        return {}
    details={'field':error.field}
    if type(error.rule) is str and error.rule=='ruby_achromatic_color':details['rule']=error.rule
    if error.detected_taxonomy_ids:
        details.update(expected_taxonomy_id=error.expected_taxonomy_id,detected_taxonomy_ids=error.detected_taxonomy_ids)
    return details


def semantic_rejection_code(error):
    # Builtin-only exact matches prevent custom exceptions or arbitrary error
    # strings from becoming diagnostics. Unknown failures still reject the draft.
    if type(error) in (ValueError,SemanticViolation) and len(error.args) == 1 and type(error.args[0]) is str:
        return SEMANTIC_RULE_CODES.get(error.args[0], 'semantic_validation_rejected')
    if type(error) in (KeyError, TypeError):
        return 'semantic_validator_internal_error'
    return 'semantic_validation_rejected'

SERVICES = frozenset({'groq', 'ai', 'business'})
STAGES = frozenset({
    'configuration', 'input_validation', 'secret_validation', 'request_serialization',
    'provider_client', 'provider_transport', 'provider_http', 'provider_body',
    'provider_envelope', 'message_content', 'draft_schema', 'draft_semantics',
    'usage_validation', 'provider_complete', 'admission', 'ai_preflight',
    'source_gate', 'ai_complete', 'completion_lease', 'request_lock',
    'initial_snapshot', 'private_status', 'latch_begin', 'retrieval',
    'pre_freshness', 'taxonomy_before', 'dto_assembly', 'ttl_before',
    'private_generate', 'ticket_validation', 'downstream_draft', 'post_freshness',
    'taxonomy_after', 'proposal_assembly', 'private_finish', 'completion_ack',
    'latch_complete', 'business_complete', 'unknown',
})
CODES = frozenset({
    'entered', 'passed', 'reserved', 'transport_attempted', 'http_status',
    'invalid_configuration', 'input_budget_exceeded', 'missing_or_invalid_secret',
    'schema_or_request_rejection', 'authentication_failure', 'permission_denied',
    'rate_limit_or_quota', 'provider_5xx', 'unexpected_http_status',
    'response_too_large', 'possible_secret_echo', 'invalid_envelope_or_model_mismatch',
    'invalid_choices', 'incomplete_completion', 'invalid_message',
    'invalid_draft_schema', 'invalid_usage', 'total_deadline_exceeded',
    'total_deadline_or_timeout', 'network_or_tls_failure',
    'invalid_provider_response_or_draft', 'invalid_json_type', 'invalid_utf8',
    'duplicate_key', 'non_finite_number', 'malformed_json', 'json_too_deep',
    'admission_denied', 'source_gate_unavailable', 'model_warming', 'dialogue_busy',
    'ai_preflight_rejected', 'ai_generation_rejected', 'completion_accepted',
    'completion_closed', 'completion_denied', 'private_configuration_missing',
    'private_http_rejected', 'private_timeout', 'private_network_failure',
    'private_response_rejected', 'business_rejected', 'business_internal_failure',
    'request_busy', 'unclassified_failure', 'semantic_validation_rejected',
    'semantic_validator_internal_error',
}) | frozenset(SEMANTIC_RULE_CODES.values())


class GenerationTrace:
    """One local operation, no correlation/session/run IDs and no context capture."""
    def __init__(self, service, stage):
        self.service = service if service in SERVICES else 'ai'
        self.started = time.monotonic()
        self.stage = 'unknown'
        self.at(stage)

    def at(self, stage):
        self.stage = stage if stage in STAGES else 'unknown'
        self.record('entered')

    def record(self, code, *, http_status=None, usage=None, field=None, rule=None, expected_taxonomy_id=None, detected_taxonomy_ids=()):
        elapsed = time.monotonic() - self.started
        value = {'event': 'atelier_generation_diagnostic', 'service': self.service,
                 'stage': self.stage, 'code': code if code in CODES else 'unclassified_failure',
                 'elapsed_seconds': round(min(max(elapsed, 0), 86400), 6) if math.isfinite(elapsed) else 0}
        if type(http_status) is int and 100 <= http_status <= 599:
            value['http_status'] = http_status
        if type(field) is str and field in SEMANTIC_FIELDS:
            value['field']=field
        if type(rule) is str and rule=='ruby_achromatic_color':
            value['rule']=rule
        if (code=='semantic_gemstone_prose_conflict' and
                (expected_taxonomy_id is None or type(expected_taxonomy_id) is int and expected_taxonomy_id in range(1,7)) and
                type(detected_taxonomy_ids) is tuple and 0<len(detected_taxonomy_ids)<=6 and
                all(type(v) is int and v in range(1,7) for v in detected_taxonomy_ids)):
            value['conflict_taxonomy']={'family':'gemstone','expected_id':expected_taxonomy_id,'detected_ids':list(detected_taxonomy_ids)}
        if type(usage) is dict:
            safe = {k: usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens', 'reasoning_tokens')
                    if type(usage.get(k)) is int and 0 <= usage[k] <= 10**9}
            if safe:
                value['usage'] = safe
        # Logging cannot alter admission, validation, cleanup or a completed response.
        try:
            logger.warning(json.dumps(value, separators=(',', ':'), allow_nan=False))
        except Exception:
            pass
