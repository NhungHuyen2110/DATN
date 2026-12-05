"""Add three persistent Atelier tables, leaving the 0018 baseline intact.

Frozen schema: do not import application models here.
Downgrade refuses nonempty Atelier tables; archive preserves ledger/audit data.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy import Text

revision = '20261203_0019'
down_revision = '20261201_0018'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('atelier_designs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('intent_revision', sa.Integer(), nullable=False),
    sa.Column('requirements_snapshot', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=False),
    sa.Column('requirements_sha256', sa.String(length=64), nullable=False),
    sa.Column('category_id', sa.Integer(), nullable=False),
    sa.Column('material_id', sa.Integer(), nullable=True),
    sa.Column('gemstone_id', sa.Integer(), nullable=True),
    sa.Column('stone_free', sa.Boolean(), nullable=False),
    sa.Column('validated_proposal', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('proposal_schema_version', sa.String(length=64), nullable=True),
    sa.Column('proposal_sha256', sa.String(length=64), nullable=True),
    sa.Column('validation_version', sa.String(length=64), nullable=True),
    sa.Column('validated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('selected_generation_id', sa.Uuid(), nullable=True),
    sa.Column('estimated_price_vnd', sa.Numeric(precision=38, scale=2), nullable=True),
    sa.Column('confirmed_price_vnd', sa.Numeric(precision=38, scale=2), nullable=True),
    sa.Column('pricing_snapshot', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('confirmed_pricing_snapshot', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('priced_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='preparing', nullable=False),
    sa.Column('submission_snapshot', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('submission_revision', sa.Integer(), server_default='0', nullable=False),
    sa.Column('submission_history', postgresql.JSONB(none_as_null=True, astext_type=Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reviewed_by', sa.Integer(), nullable=True),
    sa.Column('reviewed_role', sa.String(length=30), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('review_note', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(estimated_price_vnd IS NULL OR (estimated_price_vnd >= 0 AND estimated_price_vnd < 'Infinity'::numeric)) AND (confirmed_price_vnd IS NULL OR (confirmed_price_vnd >= 0 AND confirmed_price_vnd < 'Infinity'::numeric))", name='ck_atelier_design_prices'),
    sa.CheckConstraint("(pricing_snapshot IS NULL OR (jsonb_typeof(pricing_snapshot) = 'object' AND octet_length(pricing_snapshot::text) <= 32768)) AND (confirmed_pricing_snapshot IS NULL OR (jsonb_typeof(confirmed_pricing_snapshot) = 'object' AND octet_length(confirmed_pricing_snapshot::text) <= 32768))", name='ck_atelier_pricing_json'),
    sa.CheckConstraint("(submission_snapshot IS NULL AND submitted_at IS NULL) OR (submission_snapshot IS NOT NULL AND jsonb_typeof(submission_snapshot) = 'object' AND octet_length(submission_snapshot::text) <= 262144 AND submitted_at IS NOT NULL AND selected_generation_id IS NOT NULL AND validated_proposal IS NOT NULL)", name='ck_atelier_submission_complete'),
    sa.CheckConstraint("(validated_proposal IS NULL AND proposal_schema_version IS NULL AND proposal_sha256 IS NULL AND validation_version IS NULL AND validated_at IS NULL) OR (validated_proposal IS NOT NULL AND jsonb_typeof(validated_proposal) = 'object' AND octet_length(validated_proposal::text) <= 262144 AND proposal_schema_version IS NOT NULL AND length(trim(proposal_schema_version)) > 0 AND proposal_sha256 IS NOT NULL AND proposal_sha256 ~ '^[0-9a-f]{64}$' AND validation_version IS NOT NULL AND length(trim(validation_version)) > 0 AND validated_at IS NOT NULL)", name='ck_atelier_proposal_complete'),
    sa.CheckConstraint("jsonb_typeof(requirements_snapshot) = 'object' AND octet_length(requirements_snapshot::text) <= 65536", name='ck_atelier_requirements_json'),
    sa.CheckConstraint("requirements_sha256 ~ '^[0-9a-f]{64}$'", name='ck_atelier_requirements_hash'),
    sa.CheckConstraint("status <> 'archived' OR archived_at IS NOT NULL", name='ck_atelier_archived_at'),
    sa.CheckConstraint("status IN ('preparing','ready','submitted','approved','rejected','archived','failed')", name='ck_atelier_design_status'),
    sa.CheckConstraint("(confirmed_price_vnd IS NULL) = (confirmed_pricing_snapshot IS NULL) AND (status <> 'approved' OR (confirmed_price_vnd IS NOT NULL AND reviewed_by IS NOT NULL AND reviewed_role = 'admin' AND reviewed_at IS NOT NULL))", name='ck_atelier_official_price'),
    sa.CheckConstraint("status NOT IN ('approved','rejected') OR reviewed_by IS NOT NULL", name='ck_atelier_review_required'),
    sa.CheckConstraint("status NOT IN ('ready','submitted','approved','rejected') OR validated_proposal IS NOT NULL", name='ck_atelier_design_validated'),
    sa.CheckConstraint("status NOT IN ('submitted','approved','rejected') OR submission_snapshot IS NOT NULL", name='ck_atelier_submission_required'),
    sa.CheckConstraint('(estimated_price_vnd IS NULL OR pricing_snapshot IS NOT NULL) AND (confirmed_price_vnd IS NULL OR confirmed_pricing_snapshot IS NOT NULL)', name='ck_atelier_price_basis'),
    sa.CheckConstraint('(reviewed_by IS NULL AND reviewed_role IS NULL AND reviewed_at IS NULL AND review_note IS NULL) OR (reviewed_by IS NOT NULL AND reviewed_role IS NOT NULL AND length(trim(reviewed_role)) > 0 AND reviewed_at IS NOT NULL)', name='ck_atelier_review_complete'),
    sa.CheckConstraint('NOT stone_free OR gemstone_id IS NULL', name='ck_atelier_stone_free'),
    sa.CheckConstraint('intent_revision >= 1', name='ck_atelier_design_revision'),
    sa.CheckConstraint('review_note IS NULL OR length(review_note) <= 2000', name='ck_atelier_review_note'),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['gemstone_id'], ['gemstones.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['material_id'], ['materials.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['reviewed_by'], ['users.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'user_id', name='uq_atelier_design_owner')
    )
    op.create_index('ix_atelier_design_history', 'atelier_designs', ['user_id', sa.literal_column('created_at DESC'), 'id'], unique=False)
    op.create_index('ix_atelier_design_review', 'atelier_designs', ['status', 'submitted_at', 'id'], unique=False)
    op.create_index('ix_atelier_design_selection', 'atelier_designs', ['selected_generation_id', 'id', 'user_id'], unique=False)
    op.create_table('atelier_generation_runs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('design_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('operation', sa.String(length=24), nullable=False),
    sa.Column('parent_run_id', sa.Uuid(), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128), nullable=False),
    sa.Column('request_sha256', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('processing_stage', sa.String(length=16), server_default='queued', nullable=False),
    sa.Column('stage_updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('validated_prompt', sa.Text(), nullable=True),
    sa.Column('prompt_sha256', sa.String(length=64), nullable=True),
    sa.Column('proposal_sha256', sa.String(length=64), nullable=True),
    sa.Column('generation_parameters', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('image_path', sa.String(length=512), nullable=True),
    sa.Column('image_mime', sa.String(length=32), nullable=True),
    sa.Column('image_bytes', sa.BigInteger(), nullable=True),
    sa.Column('width', sa.Integer(), nullable=True),
    sa.Column('height', sa.Integer(), nullable=True),
    sa.Column('image_sha256', sa.String(length=64), nullable=True),
    sa.Column('image_phash', sa.String(length=256), nullable=True),
    sa.Column('phash_version', sa.String(length=64), nullable=True),
    sa.Column('compared_run_id', sa.Uuid(), nullable=True),
    sa.Column('similarity_result', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('rating', sa.Integer(), nullable=True),
    sa.Column('feedback_comment', sa.Text(), nullable=True),
    sa.Column('feedback_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('latency_ms', sa.BigInteger(), nullable=True),
    sa.Column('safe_error_code', sa.String(length=32), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(compared_run_id IS NULL AND similarity_result IS NULL) OR (compared_run_id IS NOT NULL AND kind = 'image' AND status = 'succeeded' AND similarity_result IS NOT NULL AND jsonb_typeof(similarity_result) = 'object' AND octet_length(similarity_result::text) <= 16384)", name='ck_atelier_run_similarity'),
    sa.CheckConstraint("(image_path IS NULL AND image_mime IS NULL AND image_bytes IS NULL AND width IS NULL AND height IS NULL AND image_sha256 IS NULL AND image_phash IS NULL AND phash_version IS NULL) OR (kind = 'image' AND status = 'succeeded' AND image_path IS NOT NULL AND length(trim(image_path)) > 0 AND image_path !~ '(^/|^[A-Za-z][A-Za-z0-9+.-]*:|(^|/)\\.\\.(/|$)|[\\\\])' AND image_mime IS NOT NULL AND image_mime IN ('image/png','image/jpeg','image/webp') AND image_bytes IS NOT NULL AND image_bytes > 0 AND width IS NOT NULL AND width > 0 AND height IS NOT NULL AND height > 0 AND image_sha256 IS NOT NULL AND image_sha256 ~ '^[0-9a-f]{64}$' AND image_phash IS NOT NULL AND length(trim(image_phash)) BETWEEN 1 AND 256 AND phash_version IS NOT NULL AND length(trim(phash_version)) > 0)", name='ck_atelier_run_asset'),
    sa.CheckConstraint("(kind = 'content' AND operation = 'content_generate' AND parent_run_id IS NULL) OR (kind = 'image' AND operation IN ('image_generate','image_regenerate') AND parent_run_id IS NOT NULL)", name='ck_atelier_run_operation'),
    sa.CheckConstraint("(rating IS NULL AND feedback_comment IS NULL AND feedback_at IS NULL) OR (rating IS NOT NULL AND rating BETWEEN 1 AND 5 AND feedback_at IS NOT NULL AND kind = 'image' AND status = 'succeeded' AND (feedback_comment IS NULL OR length(feedback_comment) <= 2000))", name='ck_atelier_run_feedback'),
    sa.CheckConstraint("kind <> 'image' OR status <> 'succeeded' OR image_path IS NOT NULL", name='ck_atelier_image_success'),
    sa.CheckConstraint("length(trim(idempotency_key)) > 0 AND request_sha256 ~ '^[0-9a-f]{64}$'", name='ck_atelier_run_request'),
    sa.CheckConstraint("processing_stage IN ('queued','reservation','retrieval','dispatch','provider','validation','storage','completed','failed','unknown','cancelled')", name='ck_atelier_run_stage'),
    sa.CheckConstraint("safe_error_code IS NULL OR safe_error_code IN ('provider_error','provider_timeout','outcome_unknown','validation_failed','storage_failed','admission_denied','cancelled','internal_error')", name='ck_atelier_run_error'),
    sa.CheckConstraint("status IN ('queued','reserved','running','succeeded','failed','unknown','cancelled')", name='ck_atelier_run_status'),
    sa.CheckConstraint("status NOT IN ('succeeded','failed','cancelled') OR finished_at IS NOT NULL", name='ck_atelier_run_finished'),
    sa.CheckConstraint('(kind = \'content\' AND validated_prompt IS NULL AND prompt_sha256 IS NULL AND proposal_sha256 IS NULL AND generation_parameters IS NULL) OR (kind = \'image\' AND validated_prompt IS NOT NULL AND length(trim(validated_prompt)) BETWEEN 1 AND 16000 AND prompt_sha256 IS NOT NULL AND prompt_sha256 ~ \'^[0-9a-f]{64}$\' AND proposal_sha256 IS NOT NULL AND proposal_sha256 ~ \'^[0-9a-f]{64}$\' AND generation_parameters IS NOT NULL AND jsonb_typeof(generation_parameters) = \'object\' AND octet_length(generation_parameters::text) <= 16384 AND generation_parameters @> \'{"count": 1}\'::jsonb)', name='ck_atelier_run_prompt'),
    sa.CheckConstraint('finished_at IS NULL OR started_at IS NULL OR finished_at >= started_at', name='ck_atelier_run_times'),
    sa.CheckConstraint('latency_ms IS NULL OR latency_ms >= 0', name='ck_atelier_run_latency'),
    sa.CheckConstraint('version >= 1', name='ck_atelier_run_version'),
    sa.ForeignKeyConstraint(['compared_run_id', 'design_id', 'user_id'], ['atelier_generation_runs.id', 'atelier_generation_runs.design_id', 'atelier_generation_runs.user_id'], name='fk_atelier_run_compared', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['design_id', 'user_id'], ['atelier_designs.id', 'atelier_designs.user_id'], name='fk_atelier_run_design', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['parent_run_id', 'design_id', 'user_id'], ['atelier_generation_runs.id', 'atelier_generation_runs.design_id', 'atelier_generation_runs.user_id'], name='fk_atelier_run_parent', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('design_id', 'version', name='uq_atelier_run_version'),
    sa.UniqueConstraint('id', 'design_id', 'user_id', name='uq_atelier_run_owner'),
    sa.UniqueConstraint('user_id', 'operation', 'idempotency_key', name='uq_atelier_run_idempotency')
    )
    op.create_index('ix_atelier_run_compared', 'atelier_generation_runs', ['compared_run_id', 'design_id', 'user_id'], unique=False)
    op.create_index('ix_atelier_run_history', 'atelier_generation_runs', ['design_id', 'created_at', 'id'], unique=False)
    op.create_index('ix_atelier_run_parent', 'atelier_generation_runs', ['parent_run_id', 'design_id', 'user_id'], unique=False)
    op.create_index('uq_atelier_active_run_user', 'atelier_generation_runs', ['user_id'], unique=True, postgresql_where=sa.text("status IN ('queued','reserved','running','unknown')"))
    op.create_table('atelier_ai_usage',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('design_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('model', sa.String(length=160), nullable=False),
    sa.Column('provider_request_id', sa.String(length=256), nullable=True),
    sa.Column('invocation_state', sa.String(length=24), server_default='not_attempted', nullable=False),
    sa.Column('status', sa.String(length=16), server_default='reserved', nullable=False),
    sa.Column('input_tokens', sa.BigInteger(), nullable=True),
    sa.Column('output_tokens', sa.BigInteger(), nullable=True),
    sa.Column('total_tokens', sa.BigInteger(), nullable=True),
    sa.Column('reasoning_tokens', sa.BigInteger(), nullable=True),
    sa.Column('neurons', sa.Numeric(precision=30, scale=8), nullable=True),
    sa.Column('usage_basis', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=False),
    sa.Column('usage_details', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('pricing_snapshot', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=True),
    sa.Column('estimated_cost', sa.Numeric(precision=30, scale=12), nullable=True),
    sa.Column('actual_cost', sa.Numeric(precision=30, scale=12), nullable=True),
    sa.Column('cost_currency', sa.String(length=3), nullable=True),
    sa.Column('cost_basis', sa.String(length=24), server_default='unknown', nullable=False),
    sa.Column('reservation_units', postgresql.JSONB(none_as_null=True, astext_type=Text()), nullable=False),
    sa.Column('reservation_basis', sa.String(length=256), nullable=False),
    sa.Column('quota_window_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('quota_window_end', sa.DateTime(timezone=True), nullable=False),
    sa.Column('policy_version', sa.String(length=64), nullable=False),
    sa.Column('reservation_expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('reservation_settled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reserved_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('dispatch_claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('dispatch_claim_token', sa.Uuid(), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('latency_ms', sa.BigInteger(), nullable=True),
    sa.Column('safe_error_code', sa.String(length=32), nullable=True),
    sa.CheckConstraint("(estimated_cost IS NULL OR (estimated_cost >= 0 AND estimated_cost < 'Infinity'::numeric)) AND (actual_cost IS NULL OR (actual_cost >= 0 AND actual_cost < 'Infinity'::numeric))", name='ck_atelier_usage_cost'),
    sa.CheckConstraint("(input_tokens IS NULL OR input_tokens >= 0) AND (output_tokens IS NULL OR output_tokens >= 0) AND (total_tokens IS NULL OR total_tokens >= 0) AND (reasoning_tokens IS NULL OR reasoning_tokens >= 0) AND (neurons IS NULL OR (neurons >= 0 AND neurons < 'Infinity'::numeric))", name='ck_atelier_usage_metrics'),
    sa.CheckConstraint("(input_tokens IS NULL) = (usage_basis->>'input_tokens' = 'unknown') AND (output_tokens IS NULL) = (usage_basis->>'output_tokens' = 'unknown') AND (total_tokens IS NULL) = (usage_basis->>'total_tokens' = 'unknown') AND (reasoning_tokens IS NULL) = (usage_basis->>'reasoning_tokens' = 'unknown') AND (neurons IS NULL) = (usage_basis->>'neurons' = 'unknown')", name='ck_atelier_metric_basis'),
    sa.CheckConstraint("(invocation_state <> 'outcome_unknown' OR (status = 'unknown' AND reservation_settled_at IS NULL)) AND (status <> 'unknown' OR invocation_state = 'outcome_unknown')", name='ck_atelier_unknown_hold'),
    sa.CheckConstraint("(invocation_state = 'not_attempted' AND dispatch_claimed_at IS NULL AND dispatch_claim_token IS NULL AND provider_request_id IS NULL) OR (invocation_state <> 'not_attempted' AND dispatch_claimed_at IS NOT NULL AND dispatch_claim_token IS NOT NULL)", name='ck_atelier_dispatch_claim'),
    sa.CheckConstraint("(usage_details IS NULL OR (jsonb_typeof(usage_details) = 'object' AND octet_length(usage_details::text) <= 32768)) AND (pricing_snapshot IS NULL OR (jsonb_typeof(pricing_snapshot) = 'object' AND octet_length(pricing_snapshot::text) <= 32768))", name='ck_atelier_usage_json'),
    sa.CheckConstraint("NOT (reservation_units ? 'cost') OR cost_currency IS NOT NULL", name='ck_atelier_reservation_currency'),
    sa.CheckConstraint("cost_basis IN ('unknown','estimated','provider_reported') AND (actual_cost IS NULL OR cost_basis = 'provider_reported') AND (cost_basis <> 'provider_reported' OR actual_cost IS NOT NULL) AND (estimated_cost IS NULL OR pricing_snapshot IS NOT NULL) AND (actual_cost IS NULL OR pricing_snapshot IS NOT NULL) AND ((estimated_cost IS NULL AND actual_cost IS NULL) OR cost_currency IS NOT NULL)", name='ck_atelier_cost_basis'),
    sa.CheckConstraint("invocation_state IN ('not_attempted','dispatch_claimed','response_received','outcome_unknown')", name='ck_atelier_invocation_state'),
    sa.CheckConstraint("provider <> 'groq' OR input_tokens IS NULL OR output_tokens IS NULL OR total_tokens IS NULL OR total_tokens::numeric = input_tokens::numeric + output_tokens::numeric", name='ck_atelier_groq_total'),
    sa.CheckConstraint("provider IN ('groq','cloudflare') AND length(trim(model)) > 0", name='ck_atelier_usage_provider'),
    sa.CheckConstraint("reservation_settled_at IS NULL OR (status IN ('succeeded','failed','cancelled') AND invocation_state IN ('not_attempted','response_received'))", name='ck_atelier_reservation_settlement'),
    sa.CheckConstraint("safe_error_code IS NULL OR safe_error_code IN ('provider_error','provider_timeout','outcome_unknown','validation_failed','storage_failed','admission_denied','cancelled','internal_error')", name='ck_atelier_usage_error'),
    sa.CheckConstraint("status <> 'cancelled' OR invocation_state = 'not_attempted'", name='ck_atelier_usage_cancelled'),
    sa.CheckConstraint("status <> 'succeeded' OR invocation_state = 'response_received'", name='ck_atelier_usage_success'),
    sa.CheckConstraint("status IN ('reserved','succeeded','failed','unknown','cancelled')", name='ck_atelier_usage_status'),
    sa.CheckConstraint("status NOT IN ('succeeded','failed','cancelled') OR finished_at IS NOT NULL", name='ck_atelier_usage_finished'),
    sa.CheckConstraint('(latency_ms IS NULL OR latency_ms >= 0) AND (finished_at IS NULL OR finished_at >= reserved_at) AND (dispatch_claimed_at IS NULL OR dispatch_claimed_at >= reserved_at)', name='ck_atelier_usage_times'),
    sa.CheckConstraint('jsonb_typeof(reservation_units) = \'object\' AND reservation_units <> \'{}\'::jsonb AND (reservation_units - ARRAY[\'calls\',\'tokens\',\'neurons\',\'cost\']) = \'{}\'::jsonb AND NOT jsonb_path_exists(reservation_units, \'$.* ? (@.type() != "number" || @ <= 0)\') AND length(trim(reservation_basis)) > 0 AND length(trim(policy_version)) > 0', name='ck_atelier_reservation_bound'),
    sa.CheckConstraint('jsonb_typeof(usage_basis) = \'object\' AND usage_basis ?& ARRAY[\'input_tokens\',\'output_tokens\',\'total_tokens\',\'reasoning_tokens\',\'neurons\'] AND (usage_basis - ARRAY[\'input_tokens\',\'output_tokens\',\'total_tokens\',\'reasoning_tokens\',\'neurons\']) = \'{}\'::jsonb AND NOT jsonb_path_exists(usage_basis, \'$.* ? (@ != "provider_reported" && @ != "estimated" && @ != "unknown")\') AND NOT jsonb_path_exists(usage_basis, \'$.* ? (@.type() != "string")\')', name='ck_atelier_usage_basis'),
    sa.CheckConstraint('quota_window_end > quota_window_start AND reservation_expires_at > reserved_at AND (reservation_settled_at IS NULL OR reservation_settled_at >= reserved_at)', name='ck_atelier_reservation_times'),
    sa.CheckConstraint('reasoning_tokens IS NULL OR output_tokens IS NULL OR reasoning_tokens <= output_tokens', name='ck_atelier_reasoning_subset'),
    sa.ForeignKeyConstraint(['run_id', 'design_id', 'user_id'], ['atelier_generation_runs.id', 'atelier_generation_runs.design_id', 'atelier_generation_runs.user_id'], name='fk_atelier_usage_run', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('run_id', name='uq_atelier_usage_run')
    )
    op.create_index('ix_atelier_usage_analytics', 'atelier_ai_usage', ['provider', 'model', 'status', 'reserved_at'], unique=False)
    op.create_index('ix_atelier_usage_outstanding', 'atelier_ai_usage', ['provider', 'user_id', 'reserved_at'], unique=False, postgresql_where=sa.text('reservation_settled_at IS NULL'))
    op.create_index('ix_atelier_usage_owner_history', 'atelier_ai_usage', ['user_id', sa.literal_column('reserved_at DESC'), 'id'], unique=False)
    op.create_index('ix_atelier_usage_provider_window', 'atelier_ai_usage', ['provider', 'quota_window_start', 'invocation_state'], unique=False)
    op.create_foreign_key('fk_atelier_selected_run', 'atelier_designs', 'atelier_generation_runs', ['selected_generation_id', 'id', 'user_id'], ['id', 'design_id', 'user_id'], ondelete='RESTRICT', initially='IMMEDIATE', deferrable=True, use_alter=True)

    op.create_check_constraint('ck_atelier_submission_history', 'atelier_designs',
        "submission_revision >= 0 AND ((submission_snapshot IS NULL AND submission_revision = 0) OR (submission_snapshot IS NOT NULL AND submission_revision >= 1)) AND CASE WHEN jsonb_typeof(submission_history) = 'array' THEN jsonb_array_length(submission_history) = greatest(submission_revision - 1, 0) AND octet_length(submission_history::text) <= 1048576 ELSE false END")
    _install_triggers()


def _install_triggers():
    # Capture the installation schema. Test schemas never resolve serving tables.
    op.execute(r"""
CREATE FUNCTION atelier_design_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE target atelier_generation_runs%ROWTYPE;
BEGIN
    -- History is trigger-owned. Each rejected submission can be superseded only
    -- by an atomic new submission; the complete previous quote/image/review stays.
    IF TG_OP = 'INSERT' THEN
        IF NEW.confirmed_price_vnd IS NOT NULL OR NEW.confirmed_pricing_snapshot IS NOT NULL THEN
            RAISE EXCEPTION 'Official price requires submitted-to-approved review' USING ERRCODE = '23514';
        END IF;
        IF NEW.submission_history <> '[]'::jsonb OR NEW.submission_revision <> 0 THEN
            RAISE EXCEPTION 'Submission history is database-owned' USING ERRCODE = '23514';
        END IF;
        IF NEW.submission_snapshot IS NOT NULL THEN NEW.submission_revision := 1; END IF;
    ELSE
        IF NEW.submission_history IS DISTINCT FROM OLD.submission_history OR
           NEW.submission_revision IS DISTINCT FROM OLD.submission_revision THEN
            RAISE EXCEPTION 'Submission history is append-only and database-owned' USING ERRCODE = '23514';
        END IF;
        IF OLD.submission_snapshot IS NULL AND NEW.submission_snapshot IS NOT NULL THEN
            NEW.submission_revision := 1;
        ELSIF OLD.status = 'rejected' AND NEW.status = 'submitted' THEN
            IF NEW.submission_snapshot IS NOT DISTINCT FROM OLD.submission_snapshot OR
               NEW.submitted_at IS NOT DISTINCT FROM OLD.submitted_at OR
               NEW.reviewed_by IS NOT NULL OR NEW.reviewed_role IS NOT NULL OR
               NEW.reviewed_at IS NOT NULL OR NEW.review_note IS NOT NULL OR
               NEW.confirmed_price_vnd IS NOT NULL OR NEW.confirmed_pricing_snapshot IS NOT NULL THEN
                RAISE EXCEPTION 'Resubmission requires a new snapshot/time and cleared review' USING ERRCODE = '23514';
            END IF;
            NEW.submission_revision := OLD.submission_revision + 1;
            NEW.submission_history := OLD.submission_history || jsonb_build_array(
                jsonb_build_object('revision', OLD.submission_revision,
                    'submission_snapshot', OLD.submission_snapshot, 'submitted_at', OLD.submitted_at,
                    'selected_generation_id', OLD.selected_generation_id,
                    'proposal_sha256', OLD.proposal_sha256,
                    'estimated_price_vnd', OLD.estimated_price_vnd, 'confirmed_price_vnd', OLD.confirmed_price_vnd,
                    'pricing_snapshot', OLD.pricing_snapshot, 'confirmed_pricing_snapshot', OLD.confirmed_pricing_snapshot,
                    'priced_at', OLD.priced_at, 'reviewed_by', OLD.reviewed_by,
                    'reviewed_role', OLD.reviewed_role, 'reviewed_at', OLD.reviewed_at, 'review_note', OLD.review_note));
        END IF;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF ROW(NEW.id, NEW.user_id, NEW.intent_revision, NEW.requirements_snapshot,
               NEW.requirements_sha256, NEW.category_id, NEW.stone_free, NEW.created_at)
           IS DISTINCT FROM
           ROW(OLD.id, OLD.user_id, OLD.intent_revision, OLD.requirements_snapshot,
               OLD.requirements_sha256, OLD.category_id, OLD.stone_free, OLD.created_at) THEN
            RAISE EXCEPTION 'Atelier requirements are immutable' USING ERRCODE = '23514';
        END IF;
        IF ROW(NEW.material_id, NEW.gemstone_id) IS DISTINCT FROM ROW(OLD.material_id, OLD.gemstone_id) AND NOT (
            OLD.validated_proposal IS NULL AND NEW.validated_proposal IS NOT NULL AND
            (OLD.material_id IS NULL OR OLD.material_id = NEW.material_id) AND
            (OLD.gemstone_id IS NULL OR OLD.gemstone_id = NEW.gemstone_id)) THEN
            RAISE EXCEPTION 'Taxonomy can only fill unspecified values at final validation' USING ERRCODE = '23514';
        END IF;
        IF OLD.validated_proposal IS NOT NULL AND
           ROW(NEW.validated_proposal, NEW.proposal_sha256, NEW.proposal_schema_version,
               NEW.validation_version, NEW.validated_at) IS DISTINCT FROM
           ROW(OLD.validated_proposal, OLD.proposal_sha256, OLD.proposal_schema_version,
               OLD.validation_version, OLD.validated_at) THEN
            RAISE EXCEPTION 'Atelier validated proposal is immutable' USING ERRCODE = '23514';
        END IF;
        IF OLD.submitted_at IS NOT NULL AND NEW.submission_revision = OLD.submission_revision AND
           ROW(NEW.selected_generation_id, NEW.estimated_price_vnd,
               NEW.pricing_snapshot, NEW.priced_at,
               NEW.submission_snapshot, NEW.submitted_at) IS DISTINCT FROM
           ROW(OLD.selected_generation_id, OLD.estimated_price_vnd,
               OLD.pricing_snapshot, OLD.priced_at,
               OLD.submission_snapshot, OLD.submitted_at) THEN
            RAISE EXCEPTION 'Atelier submitted selection and quote are immutable' USING ERRCODE = '23514';
        END IF;
        IF ROW(NEW.confirmed_price_vnd, NEW.confirmed_pricing_snapshot) IS DISTINCT FROM
           ROW(OLD.confirmed_price_vnd, OLD.confirmed_pricing_snapshot) AND NOT (
             OLD.status = 'submitted' AND NEW.status = 'approved' AND
             OLD.confirmed_price_vnd IS NULL AND OLD.confirmed_pricing_snapshot IS NULL AND
             NEW.confirmed_price_vnd IS NOT NULL AND NEW.confirmed_pricing_snapshot IS NOT NULL AND
             NEW.reviewed_role = 'admin' AND NEW.reviewed_by IS NOT NULL AND NEW.reviewed_at IS NOT NULL) AND NOT (
             NEW.submission_revision > OLD.submission_revision AND NEW.status = 'submitted' AND
             NEW.confirmed_price_vnd IS NULL AND NEW.confirmed_pricing_snapshot IS NULL) THEN
            RAISE EXCEPTION 'Official price is write-once at approval' USING ERRCODE = '23514';
        END IF;
        IF OLD.reviewed_at IS NOT NULL AND NEW.submission_revision = OLD.submission_revision AND
           ROW(NEW.reviewed_by, NEW.reviewed_role, NEW.reviewed_at, NEW.review_note)
           IS DISTINCT FROM ROW(OLD.reviewed_by, OLD.reviewed_role, OLD.reviewed_at, OLD.review_note) THEN
            RAISE EXCEPTION 'Atelier review is immutable' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.selected_generation_id IS NOT NULL THEN
        SELECT * INTO target FROM atelier_generation_runs
          WHERE id = NEW.selected_generation_id AND design_id = NEW.id AND user_id = NEW.user_id
          FOR SHARE;
        IF NOT FOUND OR target.kind <> 'image' OR target.status <> 'succeeded' OR target.image_path IS NULL THEN
            RAISE EXCEPTION 'Selected run must be a successful image of this design/owner' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$
""")
    op.execute(r"""
CREATE FUNCTION atelier_run_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE parent atelier_generation_runs%ROWTYPE;
        compared atelier_generation_runs%ROWTYPE;
        design atelier_designs%ROWTYPE;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF ROW(NEW.id, NEW.design_id, NEW.user_id, NEW.kind, NEW.operation,
               NEW.parent_run_id, NEW.version, NEW.idempotency_key, NEW.request_sha256,
               NEW.validated_prompt, NEW.prompt_sha256, NEW.proposal_sha256,
               NEW.generation_parameters, NEW.created_at) IS DISTINCT FROM
           ROW(OLD.id, OLD.design_id, OLD.user_id, OLD.kind, OLD.operation,
               OLD.parent_run_id, OLD.version, OLD.idempotency_key, OLD.request_sha256,
               OLD.validated_prompt, OLD.prompt_sha256, OLD.proposal_sha256,
               OLD.generation_parameters, OLD.created_at) THEN
            RAISE EXCEPTION 'Atelier run identity and request are immutable' USING ERRCODE = '23514';
        END IF;
        IF OLD.status IN ('succeeded','failed','cancelled') AND
           (to_jsonb(NEW) - ARRAY['rating','feedback_comment','feedback_at']) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['rating','feedback_comment','feedback_at']) THEN
            RAISE EXCEPTION 'Atelier terminal output is immutable' USING ERRCODE = '23514';
        END IF;
        IF OLD.status = 'unknown' AND NEW.status NOT IN ('unknown','succeeded','failed') THEN
            RAISE EXCEPTION 'Unknown run requires reconciliation, not redispatch' USING ERRCODE = '23514';
        END IF;
        IF OLD.rating IS NOT NULL AND
           ROW(NEW.rating, NEW.feedback_comment, NEW.feedback_at) IS DISTINCT FROM
           ROW(OLD.rating, OLD.feedback_comment, OLD.feedback_at) THEN
            RAISE EXCEPTION 'Atelier feedback is write-once' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.parent_run_id IS NOT NULL THEN
        SELECT * INTO parent FROM atelier_generation_runs
          WHERE id = NEW.parent_run_id AND design_id = NEW.design_id AND user_id = NEW.user_id FOR SHARE;
        IF NOT FOUND OR parent.status <> 'succeeded' OR parent.version >= NEW.version OR
           (NEW.operation = 'image_generate' AND parent.kind <> 'content') OR
           (NEW.operation = 'image_regenerate' AND parent.kind <> 'image') THEN
            RAISE EXCEPTION 'Invalid Atelier parent kind, outcome or version' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.kind = 'image' THEN
        SELECT * INTO design FROM atelier_designs
          WHERE id = NEW.design_id AND user_id = NEW.user_id FOR SHARE;
        IF NOT FOUND OR design.validated_proposal IS NULL OR
           NEW.proposal_sha256 IS DISTINCT FROM design.proposal_sha256 THEN
            RAISE EXCEPTION 'Image requires the stored validated proposal' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.compared_run_id IS NOT NULL THEN
        SELECT * INTO compared FROM atelier_generation_runs
          WHERE id = NEW.compared_run_id AND design_id = NEW.design_id AND user_id = NEW.user_id FOR SHARE;
        IF NOT FOUND OR compared.kind <> 'image' OR compared.status <> 'succeeded' OR compared.version >= NEW.version THEN
            RAISE EXCEPTION 'Comparison requires an earlier successful image of this design/owner' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$
""")
    op.execute(r"""
CREATE FUNCTION atelier_usage_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.invocation_state <> 'not_attempted' OR NEW.status <> 'reserved' OR NEW.reservation_settled_at IS NOT NULL THEN
            RAISE EXCEPTION 'Persist a reservation before claiming dispatch' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF ROW(NEW.id, NEW.run_id, NEW.design_id, NEW.user_id, NEW.provider, NEW.model,
           NEW.reservation_units, NEW.reservation_basis, NEW.quota_window_start,
           NEW.quota_window_end, NEW.policy_version, NEW.reservation_expires_at, NEW.reserved_at)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.run_id, OLD.design_id, OLD.user_id, OLD.provider, OLD.model,
           OLD.reservation_units, OLD.reservation_basis, OLD.quota_window_start,
           OLD.quota_window_end, OLD.policy_version, OLD.reservation_expires_at, OLD.reserved_at) THEN
        RAISE EXCEPTION 'Atelier invocation and quota reservation are immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.dispatch_claimed_at IS NOT NULL AND
       ROW(NEW.dispatch_claimed_at, NEW.dispatch_claim_token) IS DISTINCT FROM
       ROW(OLD.dispatch_claimed_at, OLD.dispatch_claim_token) THEN
        RAISE EXCEPTION 'Atelier dispatch claim is one-use' USING ERRCODE = '23514';
    END IF;
    IF OLD.provider_request_id IS NOT NULL AND NEW.provider_request_id IS DISTINCT FROM OLD.provider_request_id THEN
        RAISE EXCEPTION 'Provider request identity is immutable' USING ERRCODE = '23514';
    END IF;
    IF (OLD.invocation_state = 'not_attempted' AND NEW.invocation_state NOT IN ('not_attempted','dispatch_claimed')) OR
       (OLD.invocation_state = 'dispatch_claimed' AND NEW.invocation_state NOT IN ('dispatch_claimed','response_received','outcome_unknown')) OR
       (OLD.invocation_state = 'outcome_unknown' AND NEW.invocation_state NOT IN ('outcome_unknown','response_received')) OR
       (OLD.invocation_state = 'response_received' AND NEW.invocation_state <> 'response_received') THEN
        RAISE EXCEPTION 'Invalid Atelier invocation transition' USING ERRCODE = '23514';
    END IF;
    IF OLD.reservation_settled_at IS NOT NULL AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Settled Atelier usage is immutable' USING ERRCODE = '23514';
    END IF;
    IF OLD.status IN ('failed','cancelled','succeeded') AND NEW.invocation_state = 'dispatch_claimed' THEN
        RAISE EXCEPTION 'Terminal usage cannot dispatch' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
""")
    op.execute(r"""
CREATE FUNCTION atelier_preserve_audit() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    RAISE EXCEPTION 'Archive Atelier records; destructive deletion is disabled' USING ERRCODE = '23514';
END $$
""")
    for table, guard in (
        ('atelier_designs', 'atelier_design_guard'),
        ('atelier_generation_runs', 'atelier_run_guard'),
        ('atelier_ai_usage', 'atelier_usage_guard'),
    ):
        op.execute(f'CREATE TRIGGER {guard} BEFORE INSERT OR UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION {guard}()')
        op.execute(f'CREATE TRIGGER atelier_preserve_audit BEFORE DELETE OR TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION atelier_preserve_audit()')


def downgrade():
    # Additive upgrade is reversible only before customer/ledger data exists.
    # Check all tables before any DDL; never CASCADE or silently discard history.
    op.execute("""
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM atelier_designs) OR
       EXISTS (SELECT 1 FROM atelier_generation_runs) OR
       EXISTS (SELECT 1 FROM atelier_ai_usage) THEN
        RAISE EXCEPTION 'Nonempty Atelier foundation: preserve data and roll back application code instead';
    END IF;
END $$
""")
    op.drop_constraint('fk_atelier_selected_run', 'atelier_designs', type_='foreignkey')
    op.drop_table('atelier_ai_usage')
    op.drop_table('atelier_generation_runs')
    op.drop_table('atelier_designs')
    for function in ('atelier_design_guard', 'atelier_run_guard', 'atelier_usage_guard', 'atelier_preserve_audit'):
        op.execute(f'DROP FUNCTION {function}()')
