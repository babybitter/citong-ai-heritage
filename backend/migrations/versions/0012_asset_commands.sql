CREATE TABLE asset_command_key_identity (
 id boolean PRIMARY KEY DEFAULT true CHECK(id),
 material_commitment text NOT NULL CHECK(material_commitment ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER immutable_asset_command_key BEFORE UPDATE OR DELETE ON asset_command_key_identity FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_asset_command_key_truncate BEFORE TRUNCATE ON asset_command_key_identity FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TABLE asset_operations (
 id uuid PRIMARY KEY,
 project_id uuid NOT NULL REFERENCES projects(id),
 account_id uuid NOT NULL REFERENCES accounts(id),
 actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 command_kind text NOT NULL CHECK(command_kind IN ('create','revise','import')),
 target_asset_id uuid,
 key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
 request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 state text NOT NULL DEFAULT 'in_progress' CHECK(state IN ('in_progress','succeeded')),
 result jsonb,
 committed_event_id uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,account_id,actor_subject_id,key_digest),
 FOREIGN KEY(project_id,target_asset_id) REFERENCES heritage_assets(project_id,id),
 FOREIGN KEY(project_id,committed_event_id) REFERENCES business_audit_events(project_id,event_id),
 CHECK((command_kind='revise')=(target_asset_id IS NOT NULL)),
 CHECK(((state='in_progress' AND result IS NULL AND committed_event_id IS NULL) OR
       (state='succeeded' AND result IS NOT NULL AND jsonb_typeof(result)='object' AND octet_length(result::text)<=2097152 AND committed_event_id IS NOT NULL)) IS TRUE)
);
CREATE TABLE asset_activation_records (
 project_id uuid NOT NULL,
 asset_id uuid NOT NULL,
 asset_version bigint NOT NULL,
 confirmation_id uuid NOT NULL,
 expert_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 manager_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 proposal_sha256 text NOT NULL CHECK(proposal_sha256 ~ '^[a-f0-9]{64}$'),
 ancestor_versions jsonb NOT NULL CHECK(jsonb_typeof(ancestor_versions)='array' AND jsonb_array_length(ancestor_versions)<=3),
 source_reference text NOT NULL CHECK(length(trim(source_reference)) BETWEEN 1 AND 256),
 valid_from timestamptz NOT NULL,
 valid_until timestamptz NOT NULL,
 consumed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(project_id,asset_id,asset_version),
 FOREIGN KEY(project_id,asset_id,asset_version) REFERENCES heritage_asset_versions(project_id,asset_id,version),
 CHECK(valid_from<valid_until), CHECK(valid_from<=consumed_at AND consumed_at<valid_until)
);
CREATE FUNCTION ct_asset_activation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE item jsonb; next_parent uuid; current_parent uuid; current_status text; current_version bigint;
BEGIN
 IF NOT EXISTS(SELECT 1 FROM heritage_asset_versions v WHERE v.project_id=NEW.project_id AND v.asset_id=NEW.asset_id AND v.version=NEW.asset_version AND v.status='active' AND v.location_verification='confirmed' AND v.source_reference=NEW.source_reference)
 OR NOT EXISTS(SELECT 1 FROM actor_subjects WHERE id=NEW.expert_subject_id AND subject_kind='person' AND status='active')
 OR NOT EXISTS(SELECT 1 FROM actor_subjects WHERE id=NEW.manager_subject_id AND subject_kind='person' AND status='active')
 THEN RAISE EXCEPTION 'asset_activation_receipt_invalid' USING ERRCODE='23514'; END IF;
 SELECT parent_id INTO next_parent FROM heritage_asset_versions WHERE project_id=NEW.project_id AND asset_id=NEW.asset_id AND version=NEW.asset_version;
 FOR item IN SELECT jsonb_array_elements(NEW.ancestor_versions) LOOP
  IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(item))<>2
   OR NOT(item ? 'asset_id' AND item ? 'version')
   OR jsonb_typeof(item->'asset_id') IS DISTINCT FROM 'string' OR item->>'asset_id' !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
   OR jsonb_typeof(item->'version') IS DISTINCT FROM 'string' OR item->>'version' !~ '^[1-9][0-9]{0,18}$' OR (item->>'version')::numeric>9223372036854775807
  THEN RAISE EXCEPTION 'asset_activation_ancestor_shape_invalid' USING ERRCODE='23514'; END IF;
  IF next_parent IS DISTINCT FROM (item->>'asset_id')::uuid
  THEN RAISE EXCEPTION 'asset_activation_ancestor_chain_invalid' USING ERRCODE='23514'; END IF;
  SELECT parent_id,status,a.current_version INTO current_parent,current_status,current_version FROM heritage_assets a JOIN heritage_asset_versions v ON (v.project_id,v.asset_id,v.version)=(a.project_id,a.id,a.current_version) WHERE a.project_id=NEW.project_id AND a.id=next_parent;
  IF current_version IS NULL OR current_version<>(item->>'version')::bigint OR current_status<>'active'
  THEN RAISE EXCEPTION 'asset_activation_current_ancestor_invalid' USING ERRCODE='23514'; END IF;
  next_parent=current_parent;
 END LOOP;
 IF next_parent IS NOT NULL THEN RAISE EXCEPTION 'asset_activation_ancestor_missing' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_asset_activation BEFORE INSERT ON asset_activation_records FOR EACH ROW EXECUTE FUNCTION ct_asset_activation_guard();
CREATE TRIGGER immutable_asset_activation BEFORE UPDATE OR DELETE ON asset_activation_records FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_asset_activation_truncate BEFORE TRUNCATE ON asset_activation_records FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE FUNCTION ct_asset_snapshot_matches(snapshot jsonb, expected_project uuid) RETURNS boolean LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE actual jsonb; recorded_at timestamptz;
BEGIN
 IF jsonb_typeof(snapshot) IS DISTINCT FROM 'object' OR snapshot->>'project_id' IS DISTINCT FROM expected_project::text
 THEN RETURN false; END IF;
 SELECT (to_jsonb(v)-'changed_at') || jsonb_build_object('code',a.code,'place_id',a.place_id,
  'version',v.version::text,'parent_version',v.parent_version::text,
  'changed_by_authorization_version',v.changed_by_authorization_version::text), v.changed_at
 INTO actual,recorded_at FROM heritage_asset_versions v JOIN heritage_assets a ON (a.project_id,a.id)=(v.project_id,v.asset_id)
 WHERE v.project_id=expected_project AND v.asset_id::text=snapshot->>'asset_id' AND v.version::text=snapshot->>'version';
 IF actual IS NULL OR (snapshot-'changed_at') IS DISTINCT FROM actual OR jsonb_typeof(snapshot->'changed_at') IS DISTINCT FROM 'string'
 THEN RETURN false; END IF;
 RETURN ((snapshot->>'changed_at')::timestamptz=recorded_at) IS TRUE;
 EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN RETURN false;
END $$;
CREATE FUNCTION ct_asset_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE event business_audit_events%ROWTYPE; item jsonb; field jsonb; success_count integer=0; failure_count integer=0;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'asset_operation_retained' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'in_progress' OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id)
  THEN RAISE EXCEPTION 'asset_operation_identity_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  IF OLD.state<>'in_progress' OR NEW.state<>'succeeded' OR (to_jsonb(NEW)-ARRAY['state','result','committed_event_id'])<>(to_jsonb(OLD)-ARRAY['state','result','committed_event_id'])
  THEN RAISE EXCEPTION 'asset_operation_transition_invalid' USING ERRCODE='23514'; END IF;
  IF NEW.result IS NULL OR jsonb_typeof(NEW.result) IS DISTINCT FROM 'object'
    OR NEW.result->>'operation_id' IS DISTINCT FROM NEW.id::text OR NEW.result->>'state' IS DISTINCT FROM 'succeeded'
  THEN RAISE EXCEPTION 'asset_operation_result_invalid' USING ERRCODE='23514'; END IF;
  SELECT * INTO event FROM business_audit_events WHERE event_id=NEW.committed_event_id;
  IF event.event_id IS NULL OR event.project_id IS DISTINCT FROM NEW.project_id OR event.operation_id IS DISTINCT FROM NEW.id
    OR event.actor_account_id IS DISTINCT FROM NEW.account_id OR event.actor_subject_id IS DISTINCT FROM NEW.actor_subject_id
    OR event.outcome IS DISTINCT FROM 'committed' OR event.payload->>'idempotency_key_digest' IS DISTINCT FROM NEW.key_digest
    OR event.payload->>'request_fingerprint' IS DISTINCT FROM NEW.request_fingerprint
    OR event.event_type IS DISTINCT FROM (CASE NEW.command_kind WHEN 'create' THEN 'asset.created' WHEN 'revise' THEN 'asset.revised' ELSE 'asset.imported' END)
  THEN RAISE EXCEPTION 'asset_operation_event_invalid' USING ERRCODE='23514'; END IF;
  IF NEW.command_kind IN ('create','revise') THEN
   IF (SELECT count(*) FROM jsonb_object_keys(NEW.result))<>3 OR NOT ct_asset_snapshot_matches(NEW.result->'result',NEW.project_id)
     OR event.object_id::text IS DISTINCT FROM NEW.result->'result'->>'asset_id'
     OR event.payload->>'after_version' IS DISTINCT FROM NEW.result->'result'->>'version'
     OR (NEW.command_kind='revise' AND NEW.target_asset_id::text IS DISTINCT FROM NEW.result->'result'->>'asset_id')
   THEN RAISE EXCEPTION 'asset_operation_snapshot_invalid' USING ERRCODE='23514'; END IF;
  ELSE
   IF (SELECT count(*) FROM jsonb_object_keys(NEW.result))<>5 OR event.object_id IS DISTINCT FROM NEW.id
     OR jsonb_typeof(NEW.result->'rows') IS DISTINCT FROM 'array'
     OR jsonb_typeof(NEW.result->'succeeded_count') IS DISTINCT FROM 'number' OR jsonb_typeof(NEW.result->'failed_count') IS DISTINCT FROM 'number'
   THEN RAISE EXCEPTION 'asset_import_result_invalid' USING ERRCODE='23514'; END IF;
   IF jsonb_array_length(NEW.result->'rows') NOT BETWEEN 1 AND 100
     OR jsonb_array_length(NEW.result->'rows')<>(SELECT count(DISTINCT r->>'row_number') FROM jsonb_array_elements(NEW.result->'rows') r)
   THEN RAISE EXCEPTION 'asset_import_rows_invalid' USING ERRCODE='23514'; END IF;
   FOR item IN SELECT jsonb_array_elements(NEW.result->'rows') LOOP
    IF jsonb_typeof(item) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'asset_import_row_invalid' USING ERRCODE='23514'; END IF;
    IF (SELECT count(*) FROM jsonb_object_keys(item))<>3 OR NOT(item ? 'row_number' AND item ? 'result' AND item ? 'error')
      OR jsonb_typeof(item->'row_number') IS DISTINCT FROM 'number' OR item->>'row_number' !~ '^[1-9][0-9]{0,6}$'
    THEN RAISE EXCEPTION 'asset_import_row_invalid' USING ERRCODE='23514'; END IF;
    IF (item->>'row_number')::integer>1000000 THEN RAISE EXCEPTION 'asset_import_row_invalid' USING ERRCODE='23514'; END IF;
    IF item->'error'='null'::jsonb THEN
     IF NOT ct_asset_snapshot_matches(item->'result',NEW.project_id) THEN RAISE EXCEPTION 'asset_import_snapshot_invalid' USING ERRCODE='23514'; END IF;
     success_count=success_count+1;
    ELSE
     IF item->'result'<>'null'::jsonb OR jsonb_typeof(item->'error') IS DISTINCT FROM 'object'
     THEN RAISE EXCEPTION 'asset_import_error_invalid' USING ERRCODE='23514'; END IF;
     IF (SELECT count(*) FROM jsonb_object_keys(item->'error'))<>2
       OR ((item->'error'->>'code')=ANY(ARRAY['REQUEST_VALIDATION_FAILED','ASSET_CODE_CONFLICT','ASSET_PARENT_INVALID','ASSET_ANCESTOR_INACTIVE','RESOURCE_VERSION_CONFLICT','RESOURCE_UNAVAILABLE','ASSET_ACTIVATION_UNAVAILABLE','ASSET_CONFIRMATION_INVALID'])) IS DISTINCT FROM TRUE
       OR jsonb_typeof(item->'error'->'fields') IS DISTINCT FROM 'array'
     THEN RAISE EXCEPTION 'asset_import_error_invalid' USING ERRCODE='23514'; END IF;
     IF jsonb_array_length(item->'error'->'fields') NOT BETWEEN 1 AND 20
     THEN RAISE EXCEPTION 'asset_import_fields_invalid' USING ERRCODE='23514'; END IF;
     FOR field IN SELECT jsonb_array_elements(item->'error'->'fields') LOOP
      IF jsonb_typeof(field) IS DISTINCT FROM 'string' OR ((field #>> '{}')=ANY(ARRAY['request','code','kind','name','status','parent_id','parent_version','place_id','location_description','recapture_requirements','source_reference','reason'])) IS DISTINCT FROM TRUE
      THEN RAISE EXCEPTION 'asset_import_fields_invalid' USING ERRCODE='23514'; END IF;
     END LOOP;
     failure_count=failure_count+1;
    END IF;
   END LOOP;
   IF NEW.result->'succeeded_count' IS DISTINCT FROM to_jsonb(success_count) OR NEW.result->'failed_count' IS DISTINCT FROM to_jsonb(failure_count)
   THEN RAISE EXCEPTION 'asset_import_counts_invalid' USING ERRCODE='23514'; END IF;
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER asset_operation_guard BEFORE INSERT OR UPDATE OR DELETE ON asset_operations FOR EACH ROW EXECUTE FUNCTION ct_asset_operation_guard();
CREATE TRIGGER asset_operation_no_truncate BEFORE TRUNCATE ON asset_operations FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
DO $$ DECLARE old_name text; BEGIN
 FOR old_name IN SELECT conname FROM pg_constraint WHERE conrelid='business_audit_events'::regclass AND contype='c' AND pg_get_constraintdef(oid) LIKE '%event_type%' LOOP
  EXECUTE format('ALTER TABLE business_audit_events DROP CONSTRAINT %I',old_name);
 END LOOP;
END $$;
ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_event_type_v12 CHECK(event_type IN ('upload.initialized','upload.confirmed','upload.cancelled','upload.rejected','idempotency.replayed','request.attempt','platform.security.denied','storage.cleanup.claimed','storage.cleanup.completed','asset.created','asset.revised','asset.imported'));
ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_identity_v12 CHECK((event_type='platform.security.denied' AND project_id IS NULL AND actor_subject_id IS NULL AND actor_account_id IS NULL AND object_id IS NULL AND operation_id IS NULL AND outcome='denied') OR (event_type<>'platform.security.denied' AND project_id IS NOT NULL AND actor_subject_id IS NOT NULL AND actor_account_id IS NOT NULL AND object_id IS NOT NULL AND operation_id IS NOT NULL));
ALTER TABLE business_audit_events ADD CONSTRAINT ck_audit_outcome_v12 CHECK((event_type IN ('upload.initialized','upload.confirmed','upload.cancelled','storage.cleanup.claimed','storage.cleanup.completed','asset.created','asset.revised','asset.imported') AND outcome='committed') OR (event_type='upload.rejected' AND outcome='failed') OR (event_type='idempotency.replayed' AND outcome='replayed' AND causation_event_id IS NOT NULL) OR (event_type='request.attempt' AND outcome IN ('denied','conflict','failed','in_progress')) OR (event_type='platform.security.denied' AND outcome='denied'));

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
  IF summary->item<>'null'::jsonb AND (jsonb_typeof(summary->item)<>'string' OR NOT (summary->>item)=ANY(ARRAY['receiving','staged','recoverable_failure','initialized','uploading','uploaded','validating','confirmed','cancelled','rejected','expired','in_progress','recovering','succeeded','failed','draft','active','inactive','archived']))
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
 OR (NEW.payload->>'fingerprint_version' IS NOT NULL AND NEW.payload->>'fingerprint_version' NOT IN ('T037-v1','T040-v1','T045-v1'))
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
  IF NOT ((NEW.payload->>'action'='capture.execute' AND NEW.payload->>'object_kind'='upload' AND NEW.event_type NOT LIKE 'asset.%')
    OR (NEW.payload->>'action'='asset.maintain' AND NEW.payload->>'object_kind'='asset' AND NEW.event_type IN ('asset.created','asset.revised','idempotency.replayed'))
    OR (NEW.payload->>'action'='asset.maintain' AND NEW.payload->>'object_kind'='asset_import' AND NEW.event_type IN ('asset.imported','idempotency.replayed'))) IS TRUE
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
 ELSIF NEW.payload->>'action'='capture.execute' THEN
  IF EXISTS(SELECT 1 FROM jsonb_array_elements_text(summary->'changed_fields') f WHERE f=ANY(ARRAY['name','parent','location','recapture_requirements']))
  OR EXISTS(SELECT 1 FROM jsonb_each_text(summary) e WHERE e.key IN ('from_state','to_state') AND e.value=ANY(ARRAY['draft','active','inactive','archived']))
  OR NEW.payload->>'fingerprint_version'='T045-v1'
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
