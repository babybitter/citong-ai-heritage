-- T040 adjacent migration 0011. No business records or secret key materials seeded.
-- All object IO runs outside transactions. This registry is the exact-key fence.
CREATE TABLE storage_key_epochs (
 name text PRIMARY KEY CHECK(name='upload'), epoch bigint NOT NULL CHECK(epoch>0),
 active_key_id text NOT NULL CHECK(active_key_id ~ '^[A-Za-z0-9_-]{1,32}$'),
 required_key_ids text[] NOT NULL CHECK(cardinality(required_key_ids)>0),
 key_commitments jsonb NOT NULL CHECK(jsonb_typeof(key_commitments)='object'),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(active_key_id=ANY(required_key_ids))
);
CREATE FUNCTION ct_storage_key_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE k text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'key_retention_required' USING ERRCODE='23514'; END IF;
 FOREACH k IN ARRAY NEW.required_key_ids LOOP
  IF (NEW.key_commitments->>k) IS NULL OR (NEW.key_commitments->>k) !~ '^[a-f0-9]{64}$' THEN
   RAISE EXCEPTION 'key_material_commitment_required' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF TG_OP='UPDATE' THEN
  IF NEW.epoch<>OLD.epoch+1 OR NOT OLD.required_key_ids<@NEW.required_key_ids THEN
   RAISE EXCEPTION 'key_epoch_must_advance_without_retiring_replay_keys' USING ERRCODE='23514'; END IF;
  FOREACH k IN ARRAY OLD.required_key_ids LOOP
   IF OLD.key_commitments->>k IS DISTINCT FROM NEW.key_commitments->>k THEN
    RAISE EXCEPTION 'key_id_material_is_immutable' USING ERRCODE='23514'; END IF;
  END LOOP;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER storage_key_guard BEFORE INSERT OR UPDATE OR DELETE ON storage_key_epochs FOR EACH ROW EXECUTE FUNCTION ct_storage_key_guard();
CREATE TABLE upload_intents (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 context_kind text NOT NULL CHECK(context_kind ~ '^[a-z][a-z0-9_]{0,31}$'), context_id uuid NOT NULL,
 context_version bigint NOT NULL CHECK(context_version>0),
 asset_id uuid NOT NULL, asset_version bigint NOT NULL, asset_kind text NOT NULL,
 expected_sha256 text NOT NULL CHECK(expected_sha256 ~ '^[a-f0-9]{64}$'),
 byte_length bigint NOT NULL CHECK(byte_length BETWEEN 1 AND 20971520),
 media_type text NOT NULL CHECK(media_type IN ('image/png','image/jpeg','image/webp')),
 capture_claim jsonb NOT NULL CHECK(jsonb_typeof(capture_claim)='object'),
 version bigint NOT NULL DEFAULT 1 CHECK(version>0), generation bigint NOT NULL DEFAULT 0 CHECK(generation>=0),
 state text NOT NULL DEFAULT 'initialized' CHECK(state IN ('initialized','receiving','staged','confirmed','cancelled','expired','recoverable_failure','rejected')),
 lease_id uuid, lease_until timestamptz, hold boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
 UNIQUE(project_id,id),
 FOREIGN KEY(project_id,asset_id,asset_version,asset_kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind),
 CHECK(expires_at>created_at), CHECK((lease_id IS NULL)=(lease_until IS NULL))
);
CREATE TABLE storage_objects (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, upload_id uuid NOT NULL,
 generation bigint NOT NULL CHECK(generation>0), representation text NOT NULL CHECK(representation IN ('original','normalized','thumbnail')),
 state text NOT NULL DEFAULT 'reserved' CHECK(state IN ('reserved','verified','registered','cleanup_claimed','deleted','integrity_fault')),
 sha256 text NOT NULL CHECK(sha256 ~ '^[a-f0-9]{64}$'), byte_length bigint NOT NULL CHECK(byte_length BETWEEN 1 AND 20971520),
 media_type text NOT NULL CHECK(media_type IN ('image/png','image/jpeg','image/webp')),
 object_version_id text, receipt jsonb, file_id uuid,
 cleanup_id uuid, hold boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 integrity_fault_code text CHECK(integrity_fault_code IN ('STORAGE_OBJECT_MISSING','STORAGE_OBJECT_BINDING_MISMATCH','UPLOAD_HASH_MISMATCH','UPLOAD_SIZE_MISMATCH')),
 integrity_fault_at timestamptz,
 UNIQUE(project_id,id), UNIQUE(project_id,upload_id,generation,representation), UNIQUE(project_id,file_id),
 FOREIGN KEY(project_id,upload_id) REFERENCES upload_intents(project_id,id),
 FOREIGN KEY(project_id,file_id) REFERENCES evidence_files(project_id,id),
 CHECK((state='registered' AND file_id IS NOT NULL AND receipt IS NOT NULL AND cleanup_id IS NULL)
    OR (state<>'registered' AND file_id IS NULL)),
 CHECK(state<>'cleanup_claimed' OR cleanup_id IS NOT NULL),
 CHECK(state NOT IN ('verified','registered') OR (receipt IS NOT NULL AND jsonb_typeof(receipt)='object'))
 ,CHECK((integrity_fault_code IS NULL)=(integrity_fault_at IS NULL))
);
CREATE TABLE upload_operations (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 action text NOT NULL CHECK(action='capture.execute'),
 target_kind text NOT NULL CHECK(target_kind IN ('upload_collection','upload_intent')), target_id uuid NOT NULL,
 context_kind text NOT NULL, context_id uuid NOT NULL,
 key_id text NOT NULL, key_epoch bigint NOT NULL CHECK(key_epoch>0),
 key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
 canonical_version text NOT NULL CHECK(canonical_version='T037-v1'),
 fingerprint text NOT NULL CHECK(fingerprint ~ '^[a-f0-9]{64}$'),
 state text NOT NULL CHECK(state IN ('in_progress','succeeded','rejected','expired')),
 result jsonb, result_upload_id uuid, committed_event_id uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), replay_until timestamptz NOT NULL,
 tombstone_until timestamptz NOT NULL,
 UNIQUE(project_id,id),
 UNIQUE(project_id,actor_subject_id,account_id,action,target_kind,target_id,key_id,key_digest),
 FOREIGN KEY(project_id,result_upload_id) REFERENCES upload_intents(project_id,id),
 FOREIGN KEY(project_id,committed_event_id) REFERENCES business_audit_events(project_id,event_id),
 CHECK(created_at<replay_until AND replay_until<tombstone_until),
 CHECK((state='succeeded' AND result IS NOT NULL AND jsonb_typeof(result)='object' AND result_upload_id IS NOT NULL AND committed_event_id IS NOT NULL)
    OR (state<>'succeeded' AND result IS NULL))
);
CREATE TABLE evidence_download_grants (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 file_id uuid NOT NULL, capture_id uuid NOT NULL, object_id uuid NOT NULL,
 generation bigint NOT NULL CHECK(generation>0), sha256 text NOT NULL CHECK(sha256 ~ '^[a-f0-9]{64}$'),
 representation text NOT NULL CHECK(representation IN ('original','normalized','thumbnail')),
 key_id text NOT NULL, nonce_sha256 text NOT NULL CHECK(nonce_sha256 ~ '^[a-f0-9]{64}$'),
 issued_at timestamptz NOT NULL, expires_at timestamptz NOT NULL, revoked_at timestamptz,
 UNIQUE(project_id,id), FOREIGN KEY(project_id,file_id) REFERENCES evidence_files(project_id,id),
 FOREIGN KEY(project_id,capture_id) REFERENCES evidence_captures(project_id,id),
 FOREIGN KEY(project_id,object_id) REFERENCES storage_objects(project_id,id),
 CHECK(expires_at>issued_at AND expires_at<=issued_at+interval '300 seconds')
);
CREATE FUNCTION ct_upload_intent_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'upload_intent_retention_required' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id) THEN
   RAISE EXCEPTION 'upload_actor_account_mismatch' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF (to_jsonb(NEW)-ARRAY['version','generation','state','lease_id','lease_until','hold']) IS DISTINCT FROM
    (to_jsonb(OLD)-ARRAY['version','generation','state','lease_id','lease_until','hold']) OR NEW.version<>OLD.version+1 OR NEW.generation<OLD.generation THEN
  RAISE EXCEPTION 'upload_identity_immutable_or_cas_invalid' USING ERRCODE='23514'; END IF;
 IF OLD.state IN ('confirmed','cancelled','expired','rejected') AND NEW.state<>OLD.state THEN
  RAISE EXCEPTION 'upload_terminal_state_immutable' USING ERRCODE='23514'; END IF;
 IF NEW.hold AND NOT OLD.hold AND EXISTS(SELECT 1 FROM storage_objects WHERE project_id=OLD.project_id AND upload_id=OLD.id AND state IN ('cleanup_claimed','deleted')) THEN
  RAISE EXCEPTION 'hold_after_cleanup_claim_conflict' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER upload_intent_guard BEFORE INSERT OR UPDATE OR DELETE ON upload_intents FOR EACH ROW EXECUTE FUNCTION ct_upload_intent_guard();
CREATE FUNCTION ct_storage_object_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE f evidence_files;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'object_registry_retention_required' USING ERRCODE='23514'; END IF;
 IF TG_OP='UPDATE' THEN
  IF (to_jsonb(NEW)-ARRAY['state','object_version_id','receipt','file_id','cleanup_id','hold','integrity_fault_code','integrity_fault_at']) IS DISTINCT FROM
     (to_jsonb(OLD)-ARRAY['state','object_version_id','receipt','file_id','cleanup_id','hold','integrity_fault_code','integrity_fault_at']) THEN
   RAISE EXCEPTION 'object_identity_immutable' USING ERRCODE='23514'; END IF;
  IF OLD.state='registered' AND (NEW.state<>'registered' OR NEW.file_id IS DISTINCT FROM OLD.file_id OR NEW.receipt IS DISTINCT FROM OLD.receipt OR NEW.object_version_id IS DISTINCT FROM OLD.object_version_id) THEN
   RAISE EXCEPTION 'registered_object_immutable' USING ERRCODE='23514'; END IF;
  IF OLD.receipt IS NOT NULL AND (NEW.receipt IS DISTINCT FROM OLD.receipt OR NEW.object_version_id IS DISTINCT FROM OLD.object_version_id) THEN
   RAISE EXCEPTION 'object_verification_receipt_immutable' USING ERRCODE='23514'; END IF;
  IF OLD.integrity_fault_code IS NOT NULL AND (NEW.integrity_fault_code IS DISTINCT FROM OLD.integrity_fault_code OR NEW.integrity_fault_at IS DISTINCT FROM OLD.integrity_fault_at) THEN
   RAISE EXCEPTION 'integrity_fault_requires_separate_recovery_record' USING ERRCODE='23514'; END IF;
  IF OLD.state IN ('cleanup_claimed','deleted') AND NEW.state NOT IN ('cleanup_claimed','deleted') THEN
   RAISE EXCEPTION 'cleanup_fence_immutable' USING ERRCODE='23514'; END IF;
  IF NEW.hold AND NOT OLD.hold AND OLD.state IN ('cleanup_claimed','deleted') THEN
   RAISE EXCEPTION 'hold_after_cleanup_claim_conflict' USING ERRCODE='23514'; END IF;
  IF NEW.state='cleanup_claimed' AND (NEW.hold OR OLD.file_id IS NOT NULL) THEN
   RAISE EXCEPTION 'retained_object_not_cleanable' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.file_id IS NOT NULL THEN
  SELECT * INTO f FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.file_id;
  IF f.id IS NULL OR (f.sha256,f.byte_length,f.media_type) IS DISTINCT FROM (NEW.sha256,NEW.byte_length,NEW.media_type)
   OR f.storage_reference<>'storage-object:'||NEW.id::text OR f.byte_state<>'storage_confirmed' THEN
   RAISE EXCEPTION 'object_file_binding_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER storage_object_guard BEFORE INSERT OR UPDATE OR DELETE ON storage_objects FOR EACH ROW EXECUTE FUNCTION ct_storage_object_guard();
CREATE FUNCTION ct_upload_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE k storage_key_epochs;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'operation_retention_required' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id) THEN
   RAISE EXCEPTION 'operation_actor_account_mismatch' USING ERRCODE='23514'; END IF;
  SELECT * INTO k FROM storage_key_epochs WHERE name='upload' FOR SHARE;
  IF k.epoch IS DISTINCT FROM NEW.key_epoch OR k.active_key_id IS DISTINCT FROM NEW.key_id THEN
   RAISE EXCEPTION 'idempotency_key_epoch_stale' USING ERRCODE='23514'; END IF;
 ELSIF (to_jsonb(NEW)-ARRAY['state','result','result_upload_id','committed_event_id']) IS DISTINCT FROM
       (to_jsonb(OLD)-ARRAY['state','result','result_upload_id','committed_event_id']) OR OLD.state IN ('succeeded','rejected','expired') THEN
  RAISE EXCEPTION 'operation_result_immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER upload_operation_guard BEFORE INSERT OR UPDATE OR DELETE ON upload_operations FOR EACH ROW EXECUTE FUNCTION ct_upload_operation_guard();
CREATE FUNCTION ct_download_grant_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id) THEN
   RAISE EXCEPTION 'grant_actor_account_mismatch' USING ERRCODE='23514'; END IF;
  IF NOT EXISTS(WITH RECURSIVE inputs(id) AS (SELECT NEW.file_id UNION SELECT i.input_file_id FROM evidence_file_inputs i JOIN inputs p ON i.output_file_id=p.id WHERE i.project_id=NEW.project_id)
    SELECT 1 FROM storage_objects o JOIN evidence_captures c ON c.project_id=o.project_id AND c.id=NEW.capture_id
    WHERE o.project_id=NEW.project_id AND o.id=NEW.object_id AND o.file_id=NEW.file_id AND o.generation=NEW.generation
     AND o.sha256=NEW.sha256 AND o.representation=NEW.representation AND o.state='registered' AND c.original_file_id IN (SELECT id FROM inputs)) THEN
   RAISE EXCEPTION 'grant_exact_object_capture_binding_invalid' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-'revoked_at') IS DISTINCT FROM (to_jsonb(OLD)-'revoked_at') OR OLD.revoked_at IS NOT NULL THEN
  RAISE EXCEPTION 'download_grant_immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER download_grant_guard BEFORE INSERT OR UPDATE OR DELETE ON evidence_download_grants FOR EACH ROW EXECUTE FUNCTION ct_download_grant_guard();

-- Retained tombstones and operation results cannot be purged by ordinary SQL
-- TRUNCATE; explicit future retention tooling must be separately reviewed.
CREATE FUNCTION ct_storage_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'storage_retention_required' USING ERRCODE='23514'; END $$;
CREATE TRIGGER storage_key_no_truncate BEFORE TRUNCATE ON storage_key_epochs FOR EACH STATEMENT EXECUTE FUNCTION ct_storage_no_truncate();
CREATE TRIGGER upload_intent_no_truncate BEFORE TRUNCATE ON upload_intents FOR EACH STATEMENT EXECUTE FUNCTION ct_storage_no_truncate();
CREATE TRIGGER storage_object_no_truncate BEFORE TRUNCATE ON storage_objects FOR EACH STATEMENT EXECUTE FUNCTION ct_storage_no_truncate();
CREATE TRIGGER upload_operation_no_truncate BEFORE TRUNCATE ON upload_operations FOR EACH STATEMENT EXECUTE FUNCTION ct_storage_no_truncate();
CREATE TRIGGER download_grant_no_truncate BEFORE TRUNCATE ON evidence_download_grants FOR EACH STATEMENT EXECUTE FUNCTION ct_storage_no_truncate();
