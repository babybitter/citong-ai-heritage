-- No permission grants, accounts or business events are seeded by this migration.
ALTER TABLE membership_authorization_versions DROP CONSTRAINT ck_membership_explicit_actions;
ALTER TABLE membership_authorization_versions ADD CONSTRAINT ck_membership_explicit_actions
 CHECK(ct_unique_known_values(explicit_actions,ARRAY['capture.execute','evidence.download','evidence.export','asset.maintain','sop.draft','sop.publish','knowledge.publish','report.draft','report.publish','audit.read'],true));
DO $$ DECLARE old_name text; BEGIN
 SELECT conname INTO STRICT old_name FROM pg_constraint
 WHERE conrelid='resource_authorizations'::regclass AND contype='c'
 AND pg_get_constraintdef(oid) LIKE '%ct_unique_known_values(allowed_actions%';
 EXECUTE format('ALTER TABLE resource_authorizations DROP CONSTRAINT %I',old_name);
END $$;
ALTER TABLE resource_authorizations ADD CONSTRAINT ck_resource_authorization_actions_v10
 CHECK(ct_unique_known_values(allowed_actions,ARRAY['asset.read','asset.maintain','task.read','capture.execute','observation.submit','observation.supplement','followup.feedback','evidence.read','evidence.redacted.read','evidence.history.read','evidence.download','evidence.export','analysis.request','suggestion.read','review.accept','review.evidence.request','review.decide','followup.close.administrative','followup.close.professional','sop.draft','sop.review','sop.publish','knowledge.draft','knowledge.search','knowledge.test','knowledge.review','knowledge.publish','report.draft','report.draft.read','report.review','report.publish','report.published.read','statistics.read','notification.read','audit.read'],true));

CREATE TABLE business_audit_events (
 event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 schema_version text NOT NULL DEFAULT 'T039-v1' CHECK(schema_version='T039-v1'),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 project_id uuid REFERENCES projects(id) ON DELETE RESTRICT,
 actor_subject_id uuid REFERENCES actor_subjects(id) ON DELETE RESTRICT,
 actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
 event_type text NOT NULL CHECK(event_type IN ('upload.initialized','upload.confirmed','upload.cancelled','upload.rejected','idempotency.replayed','request.attempt','platform.security.denied','storage.cleanup.claimed','storage.cleanup.completed')),
 request_id uuid NOT NULL,
 correlation_id uuid NOT NULL,
 operation_id uuid,
 run_id uuid,
 attempt_id uuid,
 causation_event_id uuid REFERENCES business_audit_events(event_id) ON DELETE RESTRICT,
 object_id uuid,
 outcome text NOT NULL CHECK(outcome IN ('committed','replayed','denied','conflict','failed','in_progress')),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object' AND octet_length(payload::text)<=32768),
 UNIQUE(project_id,event_id),
 CHECK((run_id IS NULL)=(attempt_id IS NULL)),
 CHECK((event_type='platform.security.denied' AND project_id IS NULL AND actor_subject_id IS NULL AND actor_account_id IS NULL AND object_id IS NULL AND operation_id IS NULL AND outcome='denied')
    OR (event_type<>'platform.security.denied' AND project_id IS NOT NULL AND actor_subject_id IS NOT NULL AND actor_account_id IS NOT NULL AND object_id IS NOT NULL AND operation_id IS NOT NULL)),
 CHECK((event_type IN ('upload.initialized','upload.confirmed','upload.cancelled','storage.cleanup.claimed','storage.cleanup.completed') AND outcome='committed')
    OR (event_type='upload.rejected' AND outcome='failed')
    OR (event_type='idempotency.replayed' AND outcome='replayed' AND causation_event_id IS NOT NULL)
    OR (event_type='request.attempt' AND outcome IN ('denied','conflict','failed','in_progress'))
    OR (event_type='platform.security.denied' AND outcome='denied'))
);
CREATE INDEX ix_business_audit_project ON business_audit_events(project_id,event_id);
CREATE INDEX ix_business_audit_actor ON business_audit_events(project_id,actor_subject_id,event_id);
CREATE INDEX ix_business_audit_correlation ON business_audit_events(correlation_id);
CREATE INDEX ix_business_audit_operation ON business_audit_events(operation_id);
CREATE INDEX ix_business_audit_request ON business_audit_events(request_id);
CREATE INDEX ix_business_audit_run ON business_audit_events(run_id,attempt_id);
CREATE UNIQUE INDEX uq_business_audit_committed ON business_audit_events(project_id,operation_id,event_type) WHERE outcome='committed';

CREATE FUNCTION ct_validate_business_audit() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE item text; actor_kind text; refs jsonb; summary jsonb; entry jsonb; prior business_audit_events%ROWTYPE;
BEGIN
 IF (SELECT count(*) FROM jsonb_object_keys(NEW.payload))<>28
 THEN RAISE EXCEPTION 'audit_payload_incomplete' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT 1 FROM jsonb_object_keys(NEW.payload) k WHERE NOT k=ANY(ARRAY['event_type','request_id','correlation_id','project_id','actor_subject_id','actor_account_id','actor_kind','initiator_account_id','service_account_id','action','object_kind','object_id','before_version','after_version','expected_version','operation_id','run_id','attempt_id','causation_event_id','outcome','reason_code','change_summary','evidence_snapshot_refs','authorization_context_refs','idempotency_key_digest','idempotency_key_id','request_fingerprint','fingerprint_version']))
 THEN RAISE EXCEPTION 'audit_payload_fields_invalid' USING ERRCODE='23514'; END IF;
 FOREACH item IN ARRAY ARRAY['project_id','actor_subject_id','actor_account_id','event_type','request_id','correlation_id','operation_id','run_id','attempt_id','causation_event_id','object_id','outcome'] LOOP
  IF (to_jsonb(NEW)->item) IS DISTINCT FROM (NEW.payload->item)
  THEN RAISE EXCEPTION 'audit_projection_mismatch' USING ERRCODE='23514'; END IF;
 END LOOP;
 actor_kind=NEW.payload->>'actor_kind';
 refs=NEW.payload->'authorization_context_refs'; summary=NEW.payload->'change_summary';
 FOREACH item IN ARRAY ARRAY['actor_kind','action','reason_code'] LOOP
  IF jsonb_typeof(NEW.payload->item) IS DISTINCT FROM 'string'
  THEN RAISE EXCEPTION 'audit_string_type_required' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOREACH item IN ARRAY ARRAY['initiator_account_id','service_account_id','object_kind','before_version','after_version','expected_version','idempotency_key_digest','idempotency_key_id','request_fingerprint','fingerprint_version'] LOOP
  IF NEW.payload->item<>'null'::jsonb AND jsonb_typeof(NEW.payload->item) IS DISTINCT FROM 'string'
  THEN RAISE EXCEPTION 'audit_nullable_string_type_required' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF jsonb_typeof(refs) IS DISTINCT FROM 'object' OR jsonb_typeof(summary) IS DISTINCT FROM 'object'
 OR EXISTS(SELECT 1 FROM jsonb_object_keys(refs) k WHERE NOT k=ANY(ARRAY['membership_id','authorization_version','policy_version','input_record_ids']))
 OR EXISTS(SELECT 1 FROM jsonb_object_keys(summary) k WHERE NOT k=ANY(ARRAY['changed_fields','from_state','to_state','evidence_count']))
 THEN RAISE EXCEPTION 'audit_structured_refs_invalid' USING ERRCODE='23514'; END IF;
 IF (SELECT count(*) FROM jsonb_object_keys(refs))<>4 OR (SELECT count(*) FROM jsonb_object_keys(summary))<>4
 OR jsonb_typeof(summary->'changed_fields') IS DISTINCT FROM 'array'
 OR jsonb_array_length(summary->'changed_fields')>10
 OR NOT ct_unique_known_values(ARRAY(SELECT jsonb_array_elements_text(summary->'changed_fields')),ARRAY['state','version','evidence_id','evidence_snapshot_id','original_file_id','derived_file_id','storage_state','privacy_status','source_kind','allowed_uses'],true)
 OR jsonb_typeof(summary->'evidence_count') IS DISTINCT FROM 'number'
 OR (summary->>'evidence_count') !~ '^[0-9]{1,4}$' OR (summary->>'evidence_count')::integer>1000
 OR jsonb_typeof(refs->'input_record_ids') IS DISTINCT FROM 'array' OR jsonb_array_length(refs->'input_record_ids')>100
 OR jsonb_typeof(NEW.payload->'evidence_snapshot_refs') IS DISTINCT FROM 'array' OR jsonb_array_length(NEW.payload->'evidence_snapshot_refs')>20
 THEN RAISE EXCEPTION 'audit_structured_values_invalid' USING ERRCODE='23514'; END IF;
 FOREACH item IN ARRAY ARRAY['membership_id','authorization_version','policy_version'] LOOP
  IF refs->item<>'null'::jsonb AND jsonb_typeof(refs->item) IS DISTINCT FROM 'string'
  THEN RAISE EXCEPTION 'audit_authorization_string_required' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF refs->>'authorization_version' IS NOT NULL AND ((refs->>'authorization_version') !~ '^[1-9][0-9]{0,18}$' OR (refs->>'authorization_version')::numeric>9223372036854775807)
 THEN RAISE EXCEPTION 'audit_authorization_version_invalid' USING ERRCODE='23514'; END IF;
 IF refs->>'membership_id' IS NOT NULL AND (refs->>'membership_id') !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
 THEN RAISE EXCEPTION 'audit_membership_id_invalid' USING ERRCODE='23514'; END IF;
 FOR entry IN SELECT jsonb_array_elements(summary->'changed_fields') LOOP
  IF jsonb_typeof(entry) IS DISTINCT FROM 'string'
  THEN RAISE EXCEPTION 'audit_changed_field_type_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOR entry IN SELECT jsonb_array_elements(refs->'input_record_ids') LOOP
  IF jsonb_typeof(entry) IS DISTINCT FROM 'string' OR (entry #>> '{}') !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
  THEN RAISE EXCEPTION 'audit_input_id_type_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOREACH item IN ARRAY ARRAY['from_state','to_state'] LOOP
  IF summary->item<>'null'::jsonb AND (jsonb_typeof(summary->item)<>'string' OR NOT (summary->>item)=ANY(ARRAY['receiving','staged','recoverable_failure','initialized','uploading','uploaded','validating','confirmed','cancelled','rejected','expired','in_progress','recovering','succeeded','failed']))
  THEN RAISE EXCEPTION 'audit_state_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF ((NEW.payload->>'reason_code')=ANY(ARRAY['ALLOWED','CONFIRMED','CANCELLED','REPLAYED','IN_PROGRESS','AUTH_FORBIDDEN','AUTH_SESSION_INVALID','AUTH_CSRF_REJECTED','AUTH_ORIGIN_REJECTED','REQUEST_VALIDATION_FAILED','RESOURCE_VERSION_CONFLICT','RESOURCE_UNAVAILABLE','AUTHORIZATION_CONTEXT_UNAVAILABLE','AUTHORIZATION_ACTION_UNAVAILABLE','AUTH_REQUEST_TOO_LARGE','AUTH_CONTENT_TYPE_REJECTED','AUTH_INVALID_CREDENTIALS','AUTH_RATE_LIMITED','AUTH_INTERNAL_ERROR','AUTH_UNAVAILABLE','STORAGE_UNAVAILABLE','CONTENT_REJECTED','HASH_MISMATCH','INTENT_EXPIRED','IDEMPOTENCY_CONFLICT','INTERNAL_FAILURE','MODEL_UNAVAILABLE','CLEANUP_CLAIMED','CLEANUP_COMPLETED'])) IS DISTINCT FROM TRUE
 THEN RAISE EXCEPTION 'audit_reason_code_invalid' USING ERRCODE='23514'; END IF;
 FOREACH item IN ARRAY ARRAY['before_version','after_version','expected_version'] LOOP
  IF NEW.payload->item<>'null'::jsonb AND (jsonb_typeof(NEW.payload->item)<>'string' OR (NEW.payload->>item) !~ '^[1-9][0-9]{0,18}$' OR (NEW.payload->>item)::numeric>9223372036854775807)
  THEN RAISE EXCEPTION 'audit_version_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF NEW.outcome='committed' AND NEW.payload->>'after_version' IS NULL
 THEN RAISE EXCEPTION 'audit_committed_version_required' USING ERRCODE='23514'; END IF;
 FOREACH item IN ARRAY ARRAY['idempotency_key_digest','request_fingerprint'] LOOP
  IF NEW.payload->item<>'null'::jsonb AND (jsonb_typeof(NEW.payload->item)<>'string' OR (NEW.payload->>item) !~ '^[a-f0-9]{64}$')
  THEN RAISE EXCEPTION 'audit_digest_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF (NEW.payload->>'idempotency_key_digest' IS NULL)<>(NEW.payload->>'idempotency_key_id' IS NULL)
 OR (NEW.payload->>'request_fingerprint' IS NULL)<>(NEW.payload->>'fingerprint_version' IS NULL)
 OR (NEW.payload->>'idempotency_key_id' IS NOT NULL AND (NEW.payload->>'idempotency_key_id') !~ '^[a-zA-Z0-9_-]{1,32}$')
 OR (NEW.payload->>'fingerprint_version' IS NOT NULL AND NEW.payload->>'fingerprint_version' NOT IN ('T037-v1','T040-v1'))
 THEN RAISE EXCEPTION 'audit_digest_version_invalid' USING ERRCODE='23514'; END IF;
 FOR entry IN SELECT jsonb_array_elements(NEW.payload->'evidence_snapshot_refs') LOOP
  IF jsonb_typeof(entry)<>'object' OR (SELECT count(*) FROM jsonb_object_keys(entry))<>2
   OR NOT (entry ? 'snapshot_id' AND entry ? 'manifest_sha256')
   OR jsonb_typeof(entry->'snapshot_id') IS DISTINCT FROM 'string' OR (entry->>'snapshot_id') !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
   OR jsonb_typeof(entry->'manifest_sha256') IS DISTINCT FROM 'string' OR (entry->>'manifest_sha256') !~ '^[a-f0-9]{64}$'
   OR NOT EXISTS(SELECT 1 FROM evidence_snapshots s WHERE s.project_id=NEW.project_id AND s.id=(entry->>'snapshot_id')::uuid AND s.manifest_sha256=entry->>'manifest_sha256')
  THEN RAISE EXCEPTION 'audit_snapshot_reference_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF jsonb_array_length(refs->'input_record_ids')<>(SELECT count(DISTINCT v) FROM jsonb_array_elements_text(refs->'input_record_ids') v)
 THEN RAISE EXCEPTION 'audit_reference_duplicate' USING ERRCODE='23514'; END IF;
 FOR item IN SELECT jsonb_array_elements_text(refs->'input_record_ids') LOOP
  IF NOT EXISTS(SELECT 1 FROM professional_qualifications q WHERE q.id=item::uuid AND q.actor_subject_id=NEW.actor_subject_id)
   AND NOT EXISTS(SELECT 1 FROM project_appointments a WHERE a.id=item::uuid AND a.project_id=NEW.project_id AND a.actor_subject_id=NEW.actor_subject_id)
   AND NOT EXISTS(SELECT 1 FROM resource_authorizations g WHERE g.id=item::uuid AND g.project_id=NEW.project_id AND (g.kind='data_use' OR g.account_id=NEW.actor_account_id))
  THEN RAISE EXCEPTION 'audit_authorization_reference_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF NEW.event_type='platform.security.denied' THEN
  IF actor_kind IS DISTINCT FROM 'unresolved' OR NEW.payload->>'action' IS DISTINCT FROM 'unregistered'
  OR refs IS DISTINCT FROM '{"membership_id": null,"authorization_version": null,"policy_version": null,"input_record_ids": []}'::jsonb
  OR summary IS DISTINCT FROM '{"changed_fields": [],"from_state": null,"to_state": null,"evidence_count": 0}'::jsonb
  OR NEW.payload->'evidence_snapshot_refs' IS DISTINCT FROM '[]'::jsonb
  OR EXISTS(SELECT 1 FROM jsonb_each(NEW.payload) p WHERE p.key=ANY(ARRAY['initiator_account_id','service_account_id','before_version','after_version','expected_version','run_id','attempt_id','causation_event_id','object_kind','idempotency_key_digest','idempotency_key_id','request_fingerprint','fingerprint_version']) AND p.value<>'null'::jsonb)
  THEN RAISE EXCEPTION 'audit_unresolved_identity_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  IF NEW.payload->>'action' IS DISTINCT FROM 'capture.execute' OR NEW.payload->>'object_kind' IS DISTINCT FROM 'upload'
  OR NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id WHERE a.id=NEW.actor_account_id AND s.id=NEW.actor_subject_id AND s.subject_kind='person')
  OR NOT EXISTS(SELECT 1 FROM membership_authorization_versions v WHERE v.project_id=NEW.project_id AND v.account_id=NEW.actor_account_id AND v.membership_id=(refs->>'membership_id')::uuid AND v.version=(refs->>'authorization_version')::bigint AND v.policy_version=refs->>'policy_version')
  THEN RAISE EXCEPTION 'audit_responsibility_reference_invalid' USING ERRCODE='23514'; END IF;
  IF actor_kind='person' THEN
   IF NEW.payload->>'initiator_account_id' IS NOT NULL OR NEW.payload->>'service_account_id' IS NOT NULL
   THEN RAISE EXCEPTION 'audit_human_service_mismatch' USING ERRCODE='23514'; END IF;
  ELSIF actor_kind='service' THEN
   IF NEW.payload->>'initiator_account_id' IS DISTINCT FROM NEW.actor_account_id::text
    OR NEW.payload->>'service_account_id'=NEW.actor_account_id::text OR NEW.run_id IS NULL
    OR NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id WHERE a.id=(NEW.payload->>'service_account_id')::uuid AND s.subject_kind='service')
   THEN RAISE EXCEPTION 'audit_service_chain_invalid' USING ERRCODE='23514'; END IF;
  ELSE RAISE EXCEPTION 'audit_actor_kind_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.causation_event_id IS NOT NULL THEN
  SELECT * INTO STRICT prior FROM business_audit_events WHERE event_id=NEW.causation_event_id;
  IF prior.project_id IS DISTINCT FROM NEW.project_id OR prior.operation_id IS DISTINCT FROM NEW.operation_id OR prior.object_id IS DISTINCT FROM NEW.object_id
     OR (NEW.event_type='idempotency.replayed' AND prior.outcome<>'committed')
  THEN RAISE EXCEPTION 'audit_causation_scope_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_business_audit BEFORE INSERT ON business_audit_events FOR EACH ROW EXECUTE FUNCTION ct_validate_business_audit();
CREATE FUNCTION ct_business_audit_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'business_audit_is_immutable' USING ERRCODE='23514'; END $$;
CREATE TRIGGER keep_business_audit BEFORE UPDATE OR DELETE ON business_audit_events FOR EACH ROW EXECUTE FUNCTION ct_business_audit_immutable();
CREATE TRIGGER keep_business_audit_truncate BEFORE TRUNCATE ON business_audit_events FOR EACH STATEMENT EXECUTE FUNCTION ct_business_audit_immutable();
