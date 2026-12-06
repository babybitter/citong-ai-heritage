CREATE TABLE inspection_plans (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 code text NOT NULL CHECK(code ~ '^[A-Z0-9][A-Z0-9_-]{1,63}$'),
 responsible_account_id uuid NOT NULL REFERENCES accounts(id),
 responsible_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,code)
);
CREATE TABLE inspection_plan_versions (
 project_id uuid NOT NULL, plan_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 name text NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 200),
 scope_description text NOT NULL CHECK(length(trim(scope_description)) BETWEEN 1 AND 2000),
 assignee_account_id uuid NOT NULL REFERENCES accounts(id), assignee_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 assignee_membership_id uuid NOT NULL, due_at timestamptz NOT NULL,
 changed_by_account_id uuid NOT NULL REFERENCES accounts(id), changed_by_membership_id uuid NOT NULL,
 changed_by_authorization_version bigint NOT NULL, changed_by_authorization_status text NOT NULL DEFAULT 'active' CHECK(changed_by_authorization_status='active'),
 reason text NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 2000), changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 PRIMARY KEY(project_id,plan_id,version),
 FOREIGN KEY(project_id,plan_id) REFERENCES inspection_plans(project_id,id),
 FOREIGN KEY(project_id,assignee_membership_id,assignee_account_id) REFERENCES project_memberships(project_id,id,account_id),
 FOREIGN KEY(project_id,changed_by_membership_id,changed_by_authorization_version,changed_by_authorization_status,changed_by_account_id) REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id)
);
ALTER TABLE inspection_plans ADD CONSTRAINT fk_inspection_plan_head FOREIGN KEY(project_id,id,current_version) REFERENCES inspection_plan_versions(project_id,plan_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE inspection_plan_points (
 project_id uuid NOT NULL, plan_id uuid NOT NULL, plan_version bigint NOT NULL,
 position integer NOT NULL CHECK(position BETWEEN 1 AND 20), asset_id uuid NOT NULL, asset_version bigint NOT NULL, kind text NOT NULL DEFAULT 'point' CHECK(kind='point'),
 PRIMARY KEY(project_id,plan_id,plan_version,position), UNIQUE(project_id,plan_id,plan_version,asset_id),
 FOREIGN KEY(project_id,plan_id,plan_version) REFERENCES inspection_plan_versions(project_id,plan_id,version),
 FOREIGN KEY(project_id,asset_id,asset_version,kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind)
);
CREATE TABLE inspection_executions (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, plan_id uuid NOT NULL, plan_version bigint NOT NULL,
 current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,plan_id),
 FOREIGN KEY(project_id,plan_id,plan_version) REFERENCES inspection_plan_versions(project_id,plan_id,version)
);
CREATE TABLE inspection_execution_versions (
 project_id uuid NOT NULL, execution_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 state text NOT NULL CHECK(state IN ('draft','submitted','cancelled')),
 assignee_account_id uuid NOT NULL REFERENCES accounts(id), assignee_actor_id uuid NOT NULL REFERENCES actor_subjects(id), assignee_membership_id uuid NOT NULL,
 assignment_grant_id uuid NOT NULL, access_grant_id uuid NOT NULL,
 changed_by_account_id uuid NOT NULL REFERENCES accounts(id), changed_by_membership_id uuid NOT NULL,
 changed_by_authorization_version bigint NOT NULL, changed_by_authorization_status text NOT NULL DEFAULT 'active' CHECK(changed_by_authorization_status='active'),
 reason text NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 2000), changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 PRIMARY KEY(project_id,execution_id,version),
 FOREIGN KEY(project_id,execution_id) REFERENCES inspection_executions(project_id,id),
 FOREIGN KEY(project_id,assignee_membership_id,assignee_account_id) REFERENCES project_memberships(project_id,id,account_id),
 FOREIGN KEY(project_id,assignment_grant_id) REFERENCES resource_authorizations(project_id,id),
 FOREIGN KEY(project_id,access_grant_id) REFERENCES resource_authorizations(project_id,id),
 FOREIGN KEY(project_id,changed_by_membership_id,changed_by_authorization_version,changed_by_authorization_status,changed_by_account_id) REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id)
);
ALTER TABLE inspection_executions ADD CONSTRAINT fk_inspection_execution_head FOREIGN KEY(project_id,id,current_version) REFERENCES inspection_execution_versions(project_id,execution_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE inspection_submission_items (
 project_id uuid NOT NULL, execution_id uuid NOT NULL, execution_version bigint NOT NULL,
 point_id uuid NOT NULL, observation_id uuid NOT NULL, observation_version bigint NOT NULL,
 snapshot_id uuid NOT NULL, manifest_sha256 text NOT NULL CHECK(manifest_sha256 ~ '^[a-f0-9]{64}$'),
 PRIMARY KEY(project_id,execution_id,execution_version,point_id),
 FOREIGN KEY(project_id,execution_id,execution_version) REFERENCES inspection_execution_versions(project_id,execution_id,version),
 FOREIGN KEY(project_id,point_id) REFERENCES heritage_assets(project_id,id),
 FOREIGN KEY(project_id,observation_id,observation_version) REFERENCES observation_versions(project_id,observation_id,version),
 FOREIGN KEY(project_id,snapshot_id) REFERENCES evidence_snapshots(project_id,id)
);
CREATE TABLE inspection_authority_receipts (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, execution_id uuid NOT NULL, execution_version bigint NOT NULL,
 source_reference text NOT NULL CHECK(length(trim(source_reference)) BETWEEN 1 AND 256),
 expert_actor_id uuid NOT NULL REFERENCES actor_subjects(id), manager_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 proposal_sha256 text NOT NULL CHECK(proposal_sha256 ~ '^[a-f0-9]{64}$'),
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object' AND octet_length(snapshot::text)<=262144),
 valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL, consumed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(project_id,execution_id,execution_version) REFERENCES inspection_execution_versions(project_id,execution_id,version),
 CHECK(valid_from<=consumed_at AND consumed_at<valid_until)
);
CREATE TABLE inspection_command_key_identity (
 id boolean PRIMARY KEY DEFAULT true CHECK(id), material_commitment text NOT NULL CHECK(material_commitment ~ '^[a-f0-9]{64}$'), created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE inspection_operations (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id), account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 command_kind text NOT NULL CHECK(command_kind IN ('create','revise','start','assign','cancel','submit')),
 target_id uuid, key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'), request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 state text NOT NULL DEFAULT 'in_progress' CHECK(state IN ('in_progress','succeeded')),
 result jsonb, committed_event_id uuid, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,account_id,actor_subject_id,key_digest),
 FOREIGN KEY(project_id,committed_event_id) REFERENCES business_audit_events(project_id,event_id),
 CHECK((command_kind='create')=(target_id IS NULL)),
 CHECK(((state='in_progress' AND result IS NULL AND committed_event_id IS NULL) OR (state='succeeded' AND result IS NOT NULL AND jsonb_typeof(result)='object' AND octet_length(result::text)<=262144 AND committed_event_id IS NOT NULL)) IS TRUE)
);
CREATE TRIGGER stable_inspection_plans BEFORE INSERT OR UPDATE OR DELETE ON inspection_plans FOR EACH ROW EXECUTE FUNCTION ct_asset_identity_and_version();
CREATE TRIGGER stable_inspection_executions BEFORE INSERT OR UPDATE OR DELETE ON inspection_executions FOR EACH ROW EXECUTE FUNCTION ct_asset_identity_and_version();
CREATE TRIGGER immutable_inspection_plan_versions BEFORE UPDATE OR DELETE ON inspection_plan_versions FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_inspection_plan_points BEFORE UPDATE OR DELETE ON inspection_plan_points FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_inspection_execution_versions BEFORE UPDATE OR DELETE ON inspection_execution_versions FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_inspection_submission_items BEFORE UPDATE OR DELETE ON inspection_submission_items FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_inspection_authority_receipts BEFORE UPDATE OR DELETE ON inspection_authority_receipts FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_inspection_command_key_identity BEFORE UPDATE OR DELETE ON inspection_command_key_identity FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_plans BEFORE TRUNCATE ON inspection_plans FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_executions BEFORE TRUNCATE ON inspection_executions FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_plan_versions BEFORE TRUNCATE ON inspection_plan_versions FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_plan_points BEFORE TRUNCATE ON inspection_plan_points FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_execution_versions BEFORE TRUNCATE ON inspection_execution_versions FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_submission_items BEFORE TRUNCATE ON inspection_submission_items FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_authority_receipts BEFORE TRUNCATE ON inspection_authority_receipts FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_command_key_identity BEFORE TRUNCATE ON inspection_command_key_identity FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER no_truncate_inspection_operations BEFORE TRUNCATE ON inspection_operations FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();

CREATE FUNCTION ct_inspection_revision_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE head bigint; previous_state text; actor uuid; expected_kind text; identity_id uuid;
BEGIN
 IF TG_TABLE_NAME='inspection_plan_versions' THEN
  SELECT current_version INTO head FROM inspection_plans WHERE project_id=NEW.project_id AND id=NEW.plan_id;
  IF head<NEW.version OR (NEW.version>1 AND NOT EXISTS(SELECT 1 FROM inspection_plan_versions WHERE project_id=NEW.project_id AND plan_id=NEW.plan_id AND version=NEW.version-1))
   OR (SELECT count(*) FROM inspection_plan_points WHERE project_id=NEW.project_id AND plan_id=NEW.plan_id AND plan_version=NEW.version) NOT BETWEEN 1 AND 20
  THEN RAISE EXCEPTION 'inspection_plan_revision_invalid' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM inspection_executions WHERE project_id=NEW.project_id AND plan_id=NEW.plan_id AND plan_version<>NEW.version) AND NEW.version=head
  THEN RAISE EXCEPTION 'started_plan_is_frozen' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT current_version INTO head FROM inspection_executions WHERE project_id=NEW.project_id AND id=NEW.execution_id;
  SELECT state INTO previous_state FROM inspection_execution_versions WHERE project_id=NEW.project_id AND execution_id=NEW.execution_id AND version=NEW.version-1;
  IF head<NEW.version OR (NEW.version=1 AND NEW.state<>'draft') OR (NEW.version>1 AND (previous_state IS NULL OR previous_state='cancelled' OR (previous_state='submitted' AND NEW.state<>'cancelled')))
  THEN RAISE EXCEPTION 'inspection_execution_transition_invalid' USING ERRCODE='23514'; END IF;
  IF NOT EXISTS(SELECT 1 FROM resource_authorizations WHERE project_id=NEW.project_id AND id=NEW.assignment_grant_id AND kind='assignment' AND membership_id=NEW.assignee_membership_id AND account_id=NEW.assignee_account_id AND resource_type='inspection' AND resource_id=NEW.execution_id)
   OR NOT EXISTS(SELECT 1 FROM resource_authorizations WHERE project_id=NEW.project_id AND id=NEW.access_grant_id AND kind='access_scope' AND membership_id=NEW.assignee_membership_id AND account_id=NEW.assignee_account_id AND resource_type='inspection' AND resource_id=NEW.execution_id)
  THEN RAISE EXCEPTION 'inspection_exact_assignment_required' USING ERRCODE='23514'; END IF;
 END IF;
 SELECT actor_subject_id INTO actor FROM accounts WHERE id=NEW.assignee_account_id;
 IF actor IS DISTINCT FROM NEW.assignee_actor_id THEN RAISE EXCEPTION 'inspection_assignee_actor_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_inspection_plan_revision AFTER INSERT ON inspection_plan_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_inspection_revision_guard();
CREATE CONSTRAINT TRIGGER validate_inspection_execution_revision AFTER INSERT ON inspection_execution_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_inspection_revision_guard();

DO $$ DECLARE old_name text; BEGIN
 FOR old_name IN SELECT conname FROM pg_constraint WHERE conrelid='business_audit_events'::regclass AND contype='c' AND pg_get_constraintdef(oid) LIKE '%event_type%' LOOP
  EXECUTE format('ALTER TABLE business_audit_events DROP CONSTRAINT %I',old_name);
 END LOOP;
END $$;
ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_event_type_v13 CHECK(event_type IN ('upload.initialized','upload.confirmed','upload.cancelled','upload.rejected','idempotency.replayed','request.attempt','platform.security.denied','storage.cleanup.claimed','storage.cleanup.completed','asset.created','asset.revised','asset.imported','inspection.plan.created','inspection.plan.revised','inspection.started','inspection.assigned','inspection.cancelled','inspection.submitted'));
ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_identity_v13 CHECK((event_type='platform.security.denied' AND project_id IS NULL AND actor_subject_id IS NULL AND actor_account_id IS NULL AND object_id IS NULL AND operation_id IS NULL AND outcome='denied') OR (event_type<>'platform.security.denied' AND project_id IS NOT NULL AND actor_subject_id IS NOT NULL AND actor_account_id IS NOT NULL AND object_id IS NOT NULL AND operation_id IS NOT NULL));
ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_outcome_v13 CHECK((event_type IN ('upload.initialized','upload.confirmed','upload.cancelled','storage.cleanup.claimed','storage.cleanup.completed','asset.created','asset.revised','asset.imported','inspection.plan.created','inspection.plan.revised','inspection.started','inspection.assigned','inspection.cancelled','inspection.submitted') AND outcome='committed') OR (event_type='upload.rejected' AND outcome='failed') OR (event_type='idempotency.replayed' AND outcome='replayed' AND causation_event_id IS NOT NULL) OR (event_type='request.attempt' AND outcome IN ('denied','conflict','failed','in_progress')) OR (event_type='platform.security.denied' AND outcome='denied'));

CREATE OR REPLACE FUNCTION ct_validate_business_audit() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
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
 OR NOT ct_unique_known_values(ARRAY(SELECT jsonb_array_elements_text(summary->'changed_fields')),ARRAY['state','version','evidence_id','evidence_snapshot_id','original_file_id','derived_file_id','storage_state','privacy_status','source_kind','allowed_uses','name','parent','location','recapture_requirements'],true)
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
  IF summary->item<>'null'::jsonb AND (jsonb_typeof(summary->item)<>'string' OR NOT (summary->>item)=ANY(ARRAY['receiving','staged','recoverable_failure','initialized','uploading','uploaded','validating','confirmed','cancelled','rejected','expired','in_progress','recovering','succeeded','failed','draft','active','inactive','archived','submitted']))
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
 OR (NEW.payload->>'fingerprint_version' IS NOT NULL AND NEW.payload->>'fingerprint_version' NOT IN ('T037-v1','T040-v1','T045-v1','T047-v1'))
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
  IF NOT ((NEW.payload->>'action'='capture.execute' AND NEW.payload->>'object_kind'='upload' AND NEW.event_type NOT LIKE 'asset.%' AND NEW.event_type NOT LIKE 'inspection.%')
    OR (NEW.payload->>'action'='asset.maintain' AND NEW.payload->>'object_kind'='asset' AND NEW.event_type IN ('asset.created','asset.revised','idempotency.replayed'))
    OR (NEW.payload->>'action'='asset.maintain' AND NEW.payload->>'object_kind'='asset_import' AND NEW.event_type IN ('asset.imported','idempotency.replayed'))
    OR (NEW.payload->>'action'='inspection.plan.maintain' AND NEW.payload->>'object_kind'='inspection_plan' AND NEW.event_type IN ('inspection.plan.created','inspection.plan.revised','idempotency.replayed'))
    OR (NEW.payload->>'object_kind'='inspection' AND ((NEW.payload->>'action'='inspection.start' AND NEW.event_type IN ('inspection.started','idempotency.replayed')) OR (NEW.payload->>'action'='inspection.assign' AND NEW.event_type IN ('inspection.assigned','idempotency.replayed')) OR (NEW.payload->>'action'='inspection.cancel' AND NEW.event_type IN ('inspection.cancelled','idempotency.replayed')) OR (NEW.payload->>'action'='observation.submit' AND NEW.event_type IN ('inspection.submitted','idempotency.replayed'))))) IS TRUE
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
 IF NEW.payload->>'action'='asset.maintain' THEN
  IF NEW.payload->>'fingerprint_version' IS DISTINCT FROM 'T045-v1' OR NEW.payload->>'idempotency_key_digest' IS NULL
     OR actor_kind<>'person' OR NEW.payload->'evidence_snapshot_refs'<>'[]'::jsonb
     OR (summary->>'evidence_count')::integer<>0
  THEN RAISE EXCEPTION 'asset_audit_domain_invalid' USING ERRCODE='23514'; END IF;
  IF NEW.payload->>'object_kind'='asset' AND NOT EXISTS(
    SELECT 1 FROM heritage_asset_versions v WHERE v.project_id=NEW.project_id AND v.asset_id=NEW.object_id AND v.version=(NEW.payload->>'after_version')::bigint)
  THEN RAISE EXCEPTION 'asset_audit_revision_missing' USING ERRCODE='23514'; END IF;
  IF NEW.payload->>'object_kind'='asset_import' AND NOT EXISTS(
    SELECT 1 FROM asset_operations o WHERE o.project_id=NEW.project_id AND o.id=NEW.object_id AND o.command_kind='import')
  THEN RAISE EXCEPTION 'asset_audit_import_missing' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements_text(summary->'changed_fields') f WHERE NOT f=ANY(ARRAY['state','version','source_kind','name','parent','location','recapture_requirements']))
  OR EXISTS(SELECT 1 FROM jsonb_each_text(summary) e WHERE e.key IN ('from_state','to_state') AND e.value IS NOT NULL AND NOT e.value=ANY(ARRAY['draft','active','inactive','archived','succeeded']))
  THEN RAISE EXCEPTION 'asset_audit_summary_invalid' USING ERRCODE='23514'; END IF;
 ELSIF NEW.payload->>'action' IN ('inspection.plan.maintain','inspection.start','inspection.assign','inspection.cancel','observation.submit') THEN
  IF NEW.payload->>'fingerprint_version' IS DISTINCT FROM 'T047-v1' OR NEW.payload->>'idempotency_key_digest' IS NULL OR actor_kind<>'person'
    OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(summary->'changed_fields') f WHERE NOT f=ANY(ARRAY['state','version']))
    OR EXISTS(SELECT 1 FROM jsonb_each_text(summary) e WHERE e.key IN ('from_state','to_state') AND e.value IS NOT NULL AND NOT e.value=ANY(ARRAY['draft','submitted','cancelled']))
    OR (NEW.payload->>'action'<>'observation.submit' AND (NEW.payload->'evidence_snapshot_refs'<>'[]'::jsonb OR (summary->>'evidence_count')::integer<>0))
  THEN RAISE EXCEPTION 'inspection_audit_domain_invalid' USING ERRCODE='23514'; END IF;
  IF (NEW.payload->>'object_kind'='inspection_plan' AND NOT EXISTS(SELECT 1 FROM inspection_plan_versions WHERE project_id=NEW.project_id AND plan_id=NEW.object_id AND version=(NEW.payload->>'after_version')::bigint))
    OR (NEW.payload->>'object_kind'='inspection' AND NOT EXISTS(SELECT 1 FROM inspection_execution_versions WHERE project_id=NEW.project_id AND execution_id=NEW.object_id AND version=(NEW.payload->>'after_version')::bigint))
  THEN RAISE EXCEPTION 'inspection_audit_revision_missing' USING ERRCODE='23514'; END IF;
 ELSIF NEW.payload->>'action'='capture.execute' THEN
  IF EXISTS(SELECT 1 FROM jsonb_array_elements_text(summary->'changed_fields') f WHERE f=ANY(ARRAY['name','parent','location','recapture_requirements']))
  OR EXISTS(SELECT 1 FROM jsonb_each_text(summary) e WHERE e.key IN ('from_state','to_state') AND e.value=ANY(ARRAY['draft','active','inactive','archived']))
  OR NEW.payload->>'fingerprint_version' IN ('T045-v1','T047-v1') OR EXISTS(SELECT 1 FROM jsonb_each_text(summary) e WHERE e.key IN ('from_state','to_state') AND e.value='submitted')
  THEN RAISE EXCEPTION 'upload_audit_domain_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.causation_event_id IS NOT NULL THEN
  SELECT * INTO STRICT prior FROM business_audit_events WHERE event_id=NEW.causation_event_id;
  IF prior.project_id IS DISTINCT FROM NEW.project_id OR prior.operation_id IS DISTINCT FROM NEW.operation_id OR prior.object_id IS DISTINCT FROM NEW.object_id
     OR (NEW.event_type='idempotency.replayed' AND prior.outcome<>'committed')
  THEN RAISE EXCEPTION 'audit_causation_scope_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;


CREATE FUNCTION ct_inspection_snapshot_matches(snapshot jsonb, expected_project uuid, is_plan boolean) RETURNS boolean LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE actual jsonb; created timestamptz; changed timestamptz; due timestamptz; points jsonb;
BEGIN
 IF jsonb_typeof(snapshot) IS DISTINCT FROM 'object' OR snapshot->>'project_id' IS DISTINCT FROM expected_project::text THEN RETURN false; END IF;
 IF is_plan THEN
  SELECT (to_jsonb(h)||to_jsonb(v))-ARRAY['creating_transaction','current_version','changed_by_authorization_status','created_at','changed_at','due_at'],h.created_at,v.changed_at,v.due_at,
    (SELECT jsonb_agg(jsonb_build_object('asset_id',q.asset_id,'asset_version',q.asset_version::text) ORDER BY q.position) FROM inspection_plan_points q WHERE q.project_id=v.project_id AND q.plan_id=v.plan_id AND q.plan_version=v.version)
   INTO actual,created,changed,due,points FROM inspection_plans h JOIN inspection_plan_versions v ON (v.project_id,v.plan_id)=(h.project_id,h.id)
   WHERE h.project_id=expected_project AND h.id::text=snapshot->>'id' AND v.version::text=snapshot->>'version';
 ELSE
  SELECT ((to_jsonb(h)||to_jsonb(v))-ARRAY['creating_transaction','current_version','changed_by_authorization_status','assignment_grant_id','access_grant_id','created_at','changed_at'])||jsonb_build_object('responsible_account_id',p.responsible_account_id,'responsible_actor_id',p.responsible_actor_id),h.created_at,v.changed_at,pv.due_at,
    (SELECT jsonb_agg(jsonb_build_object('asset_id',q.asset_id,'asset_version',q.asset_version::text) ORDER BY q.position) FROM inspection_plan_points q WHERE (q.project_id,q.plan_id,q.plan_version)=(h.project_id,h.plan_id,h.plan_version))
   INTO actual,created,changed,due,points FROM inspection_executions h JOIN inspection_execution_versions v ON (v.project_id,v.execution_id)=(h.project_id,h.id)
   JOIN inspection_plans p ON (p.project_id,p.id)=(h.project_id,h.plan_id) JOIN inspection_plan_versions pv ON (pv.project_id,pv.plan_id,pv.version)=(h.project_id,h.plan_id,h.plan_version)
   WHERE h.project_id=expected_project AND h.id::text=snapshot->>'id' AND v.version::text=snapshot->>'version';
  actual=actual||jsonb_build_object('plan_version',actual->>'plan_version');
 END IF;
 actual=actual||jsonb_build_object('version',actual->>'version','changed_by_authorization_version',actual->>'changed_by_authorization_version','points',points);
 IF actual IS NULL OR (snapshot-ARRAY['created_at','changed_at','due_at']) IS DISTINCT FROM actual OR jsonb_typeof(snapshot->'created_at') IS DISTINCT FROM 'string' OR jsonb_typeof(snapshot->'changed_at') IS DISTINCT FROM 'string' OR jsonb_typeof(snapshot->'due_at') IS DISTINCT FROM 'string' THEN RETURN false; END IF;
 RETURN ((snapshot->>'created_at')::timestamptz=created AND (snapshot->>'changed_at')::timestamptz=changed AND (snapshot->>'due_at')::timestamptz=due) IS TRUE;
 EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN RETURN false;
END $$;
CREATE FUNCTION ct_inspection_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE event business_audit_events%ROWTYPE; expected_event text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'inspection_operation_retained' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'in_progress' OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id) THEN RAISE EXCEPTION 'inspection_operation_identity_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  IF OLD.state<>'in_progress' OR NEW.state<>'succeeded' OR (to_jsonb(NEW)-ARRAY['state','result','committed_event_id']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','result','committed_event_id']) THEN RAISE EXCEPTION 'inspection_operation_transition_invalid' USING ERRCODE='23514'; END IF;
  expected_event=CASE NEW.command_kind WHEN 'create' THEN 'inspection.plan.created' WHEN 'revise' THEN 'inspection.plan.revised' WHEN 'start' THEN 'inspection.started' WHEN 'assign' THEN 'inspection.assigned' WHEN 'cancel' THEN 'inspection.cancelled' ELSE 'inspection.submitted' END;
  IF NEW.result IS NULL OR jsonb_typeof(NEW.result) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(NEW.result))<>4 OR NEW.result->>'operation_id' IS DISTINCT FROM NEW.id::text OR NEW.result->>'state' IS DISTINCT FROM 'succeeded'
    OR ((NEW.result->>'outcome')=ANY(ARRAY['created','updated','already_started'])) IS DISTINCT FROM TRUE
    OR NOT ct_inspection_snapshot_matches(NEW.result->'result',NEW.project_id,NEW.command_kind IN ('create','revise'))
    OR (NEW.command_kind<>'create' AND NEW.target_id::text IS DISTINCT FROM CASE WHEN NEW.command_kind='start' THEN NEW.result->'result'->>'plan_id' ELSE NEW.result->'result'->>'id' END)
  THEN RAISE EXCEPTION 'inspection_operation_result_invalid' USING ERRCODE='23514'; END IF;
  SELECT * INTO event FROM business_audit_events WHERE event_id=NEW.committed_event_id;
  IF event.event_id IS NULL OR event.project_id IS DISTINCT FROM NEW.project_id OR event.operation_id IS DISTINCT FROM NEW.id OR event.actor_account_id IS DISTINCT FROM NEW.account_id OR event.actor_subject_id IS DISTINCT FROM NEW.actor_subject_id
    OR event.event_type IS DISTINCT FROM expected_event OR event.outcome IS DISTINCT FROM 'committed' OR event.object_id::text IS DISTINCT FROM NEW.result->'result'->>'id' OR event.payload->>'after_version' IS DISTINCT FROM NEW.result->'result'->>'version'
    OR event.payload->>'idempotency_key_digest' IS DISTINCT FROM NEW.key_digest OR event.payload->>'request_fingerprint' IS DISTINCT FROM NEW.request_fingerprint
  THEN RAISE EXCEPTION 'inspection_operation_event_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_inspection_operation BEFORE INSERT OR UPDATE OR DELETE ON inspection_operations FOR EACH ROW EXECUTE FUNCTION ct_inspection_operation_guard();
CREATE FUNCTION ct_inspection_submission_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE item inspection_submission_items%ROWTYPE; head inspection_executions%ROWTYPE; expected_count integer; actual_count integer; required_roles text[];
BEGIN
 IF NEW.state<>'submitted' THEN RETURN NEW; END IF;
 SELECT * INTO head FROM inspection_executions WHERE project_id=NEW.project_id AND id=NEW.execution_id;
 SELECT count(*) INTO expected_count FROM inspection_plan_points WHERE (project_id,plan_id,plan_version)=(head.project_id,head.plan_id,head.plan_version);
 SELECT count(*) INTO actual_count FROM inspection_submission_items WHERE (project_id,execution_id,execution_version)=(NEW.project_id,NEW.execution_id,NEW.version);
 IF expected_count=0 OR expected_count<>actual_count THEN RAISE EXCEPTION 'inspection_submission_coverage_incomplete' USING ERRCODE='23514'; END IF;
 FOR item IN SELECT * FROM inspection_submission_items WHERE (project_id,execution_id,execution_version)=(NEW.project_id,NEW.execution_id,NEW.version) LOOP
  IF NOT EXISTS(SELECT 1 FROM inspection_plan_points p JOIN observation_versions o ON (o.project_id,o.asset_id,o.asset_version)=(p.project_id,p.asset_id,p.asset_version) JOIN observations oh ON (oh.project_id,oh.id,oh.current_version)=(o.project_id,o.observation_id,o.version) JOIN evidence_snapshots s ON (s.project_id,s.id)=(o.project_id,o.evidence_snapshot_id)
    WHERE (p.project_id,p.plan_id,p.plan_version,p.asset_id)=(head.project_id,head.plan_id,head.plan_version,item.point_id)
    AND (o.observation_id,o.version,o.evidence_state,o.author_account_id)=(item.observation_id,item.observation_version,'bound',NEW.assignee_account_id) AND s.id=item.snapshot_id AND s.manifest_sha256=item.manifest_sha256)
  THEN RAISE EXCEPTION 'inspection_submission_snapshot_invalid' USING ERRCODE='23514'; END IF;
  SELECT array_agg(DISTINCT role) INTO required_roles FROM evidence_snapshot_files WHERE project_id=NEW.project_id AND snapshot_id=item.snapshot_id;
  IF (required_roles @> ARRAY['overall','context','detail']) IS DISTINCT FROM TRUE OR EXISTS(
    SELECT 1 FROM evidence_snapshot_files f JOIN evidence_captures c ON (c.project_id,c.id)=(f.project_id,f.capture_id)
    LEFT JOIN storage_objects s ON s.project_id=c.project_id AND s.file_id=c.original_file_id LEFT JOIN upload_intents u ON (u.project_id,u.id)=(s.project_id,s.upload_id)
    WHERE f.project_id=NEW.project_id AND f.snapshot_id=item.snapshot_id AND (s.state IS DISTINCT FROM 'registered' OR u.state IS DISTINCT FROM 'confirmed' OR u.context_kind IS DISTINCT FROM 'inspection' OR u.context_id IS DISTINCT FROM NEW.execution_id OR u.context_version IS DISTINCT FROM NEW.version-1 OR u.account_id IS DISTINCT FROM NEW.assignee_account_id OR u.actor_subject_id IS DISTINCT FROM NEW.assignee_actor_id OR c.asset_id IS DISTINCT FROM item.point_id))
  THEN RAISE EXCEPTION 'inspection_submission_confirmed_storage_required' USING ERRCODE='23514'; END IF;
 END LOOP;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_inspection_submission AFTER INSERT ON inspection_execution_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_inspection_submission_guard();

CREATE FUNCTION ct_inspection_append_scope() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE parent_transaction bigint;
BEGIN
 IF TG_TABLE_NAME='inspection_plan_points' THEN
  SELECT creating_transaction INTO parent_transaction FROM inspection_plan_versions WHERE (project_id,plan_id,version)=(NEW.project_id,NEW.plan_id,NEW.plan_version);
 ELSE
  SELECT creating_transaction INTO parent_transaction FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.execution_version);
 END IF;
 IF parent_transaction IS DISTINCT FROM txid_current() THEN RAISE EXCEPTION 'inspection_historical_append_forbidden' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER scope_inspection_plan_point BEFORE INSERT ON inspection_plan_points FOR EACH ROW EXECUTE FUNCTION ct_inspection_append_scope();
CREATE TRIGGER scope_inspection_submission_item BEFORE INSERT ON inspection_submission_items FOR EACH ROW EXECUTE FUNCTION ct_inspection_append_scope();
CREATE TRIGGER scope_inspection_authority_receipt BEFORE INSERT ON inspection_authority_receipts FOR EACH ROW EXECUTE FUNCTION ct_inspection_append_scope();
CREATE FUNCTION ct_inspection_final_snapshot_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE current_operation inspection_operations%ROWTYPE;
BEGIN
 SELECT * INTO current_operation FROM inspection_operations WHERE id=NEW.id;
 IF current_operation.state='succeeded' AND NOT ct_inspection_snapshot_matches(current_operation.result->'result',current_operation.project_id,current_operation.command_kind IN ('create','revise'))
 THEN RAISE EXCEPTION 'inspection_committed_snapshot_changed' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_inspection_final_snapshot AFTER INSERT OR UPDATE ON inspection_operations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_inspection_final_snapshot_guard();

CREATE FUNCTION ct_inspection_receipt_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE execution inspection_executions%ROWTYPE; revision inspection_execution_versions%ROWTYPE; proposal jsonb; context jsonb; point_count integer;
BEGIN
 SELECT * INTO execution FROM inspection_executions WHERE (project_id,id)=(NEW.project_id,NEW.execution_id);
 SELECT * INTO revision FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.execution_version);
 proposal=NEW.snapshot->'proposal';
 IF jsonb_typeof(proposal) IS DISTINCT FROM 'object' OR proposal->>'project_id' IS DISTINCT FROM NEW.project_id::text OR proposal->>'execution_id' IS DISTINCT FROM NEW.execution_id::text
  OR proposal->>'plan_id' IS DISTINCT FROM execution.plan_id::text OR proposal->>'plan_version' IS DISTINCT FROM execution.plan_version::text
  OR proposal->>'assignee_account_id' IS DISTINCT FROM revision.assignee_account_id::text OR proposal->>'assignee_actor_id' IS DISTINCT FROM revision.assignee_actor_id::text
  OR proposal->>'execution_version' IS DISTINCT FROM (CASE revision.state WHEN 'draft' THEN revision.version WHEN 'submitted' THEN revision.version-1 ELSE NULL END)::text
  OR NEW.snapshot->>'expert_actor_id' IS DISTINCT FROM NEW.expert_actor_id::text OR NEW.snapshot->>'manager_actor_id' IS DISTINCT FROM NEW.manager_actor_id::text OR NEW.snapshot->>'source_reference' IS DISTINCT FROM NEW.source_reference
  OR NEW.snapshot->'revoked' IS DISTINCT FROM 'false'::jsonb
  OR NOT EXISTS(SELECT 1 FROM actor_subjects WHERE id=NEW.expert_actor_id AND subject_kind='person' AND status='active')
  OR NOT EXISTS(SELECT 1 FROM actor_subjects WHERE id=NEW.manager_actor_id AND subject_kind='person' AND status='active')
 THEN RAISE EXCEPTION 'inspection_authority_receipt_scope_invalid' USING ERRCODE='23514'; END IF;
 SELECT count(*) INTO point_count FROM inspection_plan_points WHERE (project_id,plan_id,plan_version)=(execution.project_id,execution.plan_id,execution.plan_version);
 IF jsonb_typeof(NEW.snapshot->'contexts') IS DISTINCT FROM 'array' OR jsonb_array_length(NEW.snapshot->'contexts')<>point_count OR point_count<>(SELECT count(DISTINCT c->'asset'->>'asset_id') FROM jsonb_array_elements(NEW.snapshot->'contexts') c)
 THEN RAISE EXCEPTION 'inspection_authority_receipt_points_invalid' USING ERRCODE='23514'; END IF;
 FOR context IN SELECT jsonb_array_elements(NEW.snapshot->'contexts') LOOP
  IF NOT EXISTS(SELECT 1 FROM inspection_plan_points WHERE (project_id,plan_id,plan_version)=(execution.project_id,execution.plan_id,execution.plan_version) AND asset_id::text=context->'asset'->>'asset_id' AND asset_version::text=context->'asset'->>'version')
   OR context->'asset'->>'kind' IS DISTINCT FROM 'point' OR ((context->>'privacy_state')=ANY(ARRAY['reviewed_clear','redacted'])) IS DISTINCT FROM TRUE
   OR (context->'allowed_uses' @> '["capture","store","review"]'::jsonb) IS DISTINCT FROM TRUE
  THEN RAISE EXCEPTION 'inspection_authority_receipt_context_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_inspection_authority_receipt BEFORE INSERT ON inspection_authority_receipts FOR EACH ROW EXECUTE FUNCTION ct_inspection_receipt_guard();
