CREATE TABLE observation_execution_bindings (
 project_id uuid NOT NULL, observation_id uuid NOT NULL, execution_id uuid NOT NULL,
 point_id uuid NOT NULL, point_version bigint NOT NULL CHECK(point_version>0),
 point_kind text NOT NULL DEFAULT 'point' CHECK(point_kind='point'),
 created_by_account_id uuid NOT NULL REFERENCES accounts(id), created_by_membership_id uuid NOT NULL,
 created_by_authorization_version bigint NOT NULL,
 created_by_authorization_status text NOT NULL DEFAULT 'active' CHECK(created_by_authorization_status='active'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 PRIMARY KEY(project_id,observation_id),
 FOREIGN KEY(project_id,observation_id) REFERENCES observations(project_id,id),
 FOREIGN KEY(project_id,execution_id) REFERENCES inspection_executions(project_id,id),
 FOREIGN KEY(project_id,point_id,point_version,point_kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind),
 FOREIGN KEY(project_id,created_by_membership_id,created_by_authorization_version,created_by_authorization_status,created_by_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id)
);
CREATE INDEX observation_bindings_execution ON observation_execution_bindings(project_id,execution_id,observation_id);

CREATE TABLE observation_command_key_identity (
 id boolean PRIMARY KEY DEFAULT true CHECK(id),
 material_commitment text NOT NULL CHECK(material_commitment ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE observation_operations (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 execution_id uuid NOT NULL, account_id uuid NOT NULL REFERENCES accounts(id),
 actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 command_kind text NOT NULL CHECK(command_kind IN ('create','revise','bind','request_supplement','submit_supplement')),
 target_id uuid, key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
 request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 state text NOT NULL DEFAULT 'in_progress' CHECK(state IN ('in_progress','succeeded')),
 result jsonb, committed_event_id uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), UNIQUE(project_id,account_id,actor_subject_id,key_digest),
 FOREIGN KEY(project_id,execution_id) REFERENCES inspection_executions(project_id,id),
 CHECK((command_kind='create')=(target_id IS NULL)),
 CHECK(((state='in_progress' AND result IS NULL AND committed_event_id IS NULL) OR
        (state='succeeded' AND result IS NOT NULL AND jsonb_typeof(result)='object'
         AND octet_length(result::text)<=262144 AND committed_event_id IS NOT NULL)) IS TRUE)
);
CREATE TABLE observation_command_events (
 event_id uuid PRIMARY KEY, project_id uuid NOT NULL, operation_id uuid NOT NULL,
 request_id uuid NOT NULL, actor_account_id uuid NOT NULL REFERENCES accounts(id),
 actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id), membership_id uuid NOT NULL,
 authorization_version bigint NOT NULL,
 authorization_status text NOT NULL DEFAULT 'active' CHECK(authorization_status='active'),
 event_type text NOT NULL CHECK(event_type IN ('committed','replayed')),
 command_kind text NOT NULL CHECK(command_kind IN ('create','revise','bind','request_supplement','submit_supplement')),
 execution_id uuid NOT NULL, observation_id uuid,
 before_version bigint CHECK(before_version>0), after_version bigint CHECK(after_version>0),
 execution_before_version bigint NOT NULL CHECK(execution_before_version>0),
 execution_after_version bigint NOT NULL CHECK(execution_after_version>0),
 reason text NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 2000),
 key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
 request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 causation_event_id uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,event_id),
 FOREIGN KEY(project_id,operation_id) REFERENCES observation_operations(project_id,id),
 FOREIGN KEY(project_id,observation_id,before_version) REFERENCES observation_versions(project_id,observation_id,version),
 FOREIGN KEY(project_id,observation_id,after_version) REFERENCES observation_versions(project_id,observation_id,version),
 FOREIGN KEY(project_id,execution_id,execution_before_version) REFERENCES inspection_execution_versions(project_id,execution_id,version),
 FOREIGN KEY(project_id,execution_id,execution_after_version) REFERENCES inspection_execution_versions(project_id,execution_id,version),
 FOREIGN KEY(project_id,causation_event_id) REFERENCES observation_command_events(project_id,event_id),
 FOREIGN KEY(project_id,membership_id,authorization_version,authorization_status,actor_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id),
 CHECK((event_type='replayed')=(causation_event_id IS NOT NULL)),
 CHECK(((command_kind IN ('create','revise','bind') AND observation_id IS NOT NULL AND after_version IS NOT NULL
          AND (command_kind='create')=(before_version IS NULL)) OR
        (command_kind IN ('request_supplement','submit_supplement') AND observation_id IS NULL AND before_version IS NULL AND after_version IS NULL)) IS TRUE)
);
ALTER TABLE observation_operations ADD CONSTRAINT fk_observation_operation_event
 FOREIGN KEY(project_id,committed_event_id) REFERENCES observation_command_events(project_id,event_id);

CREATE TABLE inspection_supplement_receipts (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, execution_id uuid NOT NULL,
 request_record_id uuid NOT NULL, request_record_version bigint NOT NULL CHECK(request_record_version>0),
 review_assignment_id uuid NOT NULL,
 expert_account_id uuid NOT NULL REFERENCES accounts(id), expert_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 source_reference text NOT NULL CHECK(length(trim(source_reference)) BETWEEN 1 AND 256),
 submitted_version bigint NOT NULL CHECK(submitted_version>0),
 review_version bigint NOT NULL CHECK(review_version=submitted_version+1),
 returned_version bigint NOT NULL CHECK(returned_version=review_version+1),
 valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL,
 consumed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object' AND octet_length(payload::text)<=262144),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,execution_id,submitted_version), UNIQUE(project_id,request_record_id,request_record_version),
 FOREIGN KEY(project_id,execution_id,submitted_version) REFERENCES inspection_execution_versions(project_id,execution_id,version),
 FOREIGN KEY(project_id,execution_id,review_version) REFERENCES inspection_execution_versions(project_id,execution_id,version) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(project_id,execution_id,returned_version) REFERENCES inspection_execution_versions(project_id,execution_id,version) DEFERRABLE INITIALLY DEFERRED,
 CHECK(valid_from<=consumed_at AND consumed_at<valid_until)
);

CREATE FUNCTION ct_observation_execution_binding_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE bound observation_execution_bindings%ROWTYPE; current_observation observation_versions%ROWTYPE; execution inspection_execution_versions%ROWTYPE;
BEGIN
 IF TG_TABLE_NAME='observation_execution_bindings' THEN
  bound=NEW;
  SELECT v.* INTO current_observation FROM observation_versions v JOIN observations h
   ON (h.project_id,h.id,h.current_version)=(v.project_id,v.observation_id,v.version)
   WHERE v.project_id=bound.project_id AND v.observation_id=bound.observation_id;
 ELSE
  SELECT * INTO bound FROM observation_execution_bindings WHERE project_id=NEW.project_id AND observation_id=NEW.observation_id;
  IF NOT FOUND THEN RETURN NEW; END IF;
  current_observation=NEW;
 END IF;
 SELECT v.* INTO execution FROM inspection_execution_versions v JOIN inspection_executions h
  ON (h.project_id,h.id,h.current_version)=(v.project_id,v.execution_id,v.version)
  WHERE (h.project_id,h.id)=(bound.project_id,bound.execution_id) FOR SHARE OF h;
 IF current_observation.observation_id IS NULL OR
    execution.state NOT IN ('draft','needs_supplement') OR execution.execution_id IS NULL
    OR current_observation.author_account_id IS DISTINCT FROM execution.assignee_account_id
    OR (TG_TABLE_NAME='observation_execution_bindings' AND bound.created_by_account_id IS DISTINCT FROM execution.assignee_account_id)
    OR
    (current_observation.asset_id,current_observation.asset_version,current_observation.asset_kind)
     IS DISTINCT FROM (bound.point_id,bound.point_version,'point') OR NOT EXISTS(
   SELECT 1 FROM inspection_executions e JOIN inspection_plan_points p
    ON (p.project_id,p.plan_id,p.plan_version)=(e.project_id,e.plan_id,e.plan_version)
    WHERE (e.project_id,e.id,p.asset_id,p.asset_version)=(bound.project_id,bound.execution_id,bound.point_id,bound.point_version))
 THEN RAISE EXCEPTION 'observation_execution_binding_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_observation_execution_binding AFTER INSERT ON observation_execution_bindings
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_observation_execution_binding_guard();
CREATE CONSTRAINT TRIGGER validate_bound_observation_revision AFTER INSERT ON observation_versions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_observation_execution_binding_guard();

CREATE FUNCTION ct_observation_command_snapshot_matches(value jsonb, project uuid, execution uuid, command text) RETURNS boolean LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE inspection inspection_execution_versions%ROWTYPE; observation observation_versions%ROWTYPE; bound observation_execution_bindings%ROWTYPE;
BEGIN
 IF jsonb_typeof(value) IS DISTINCT FROM 'object' OR value->>'project_id' IS DISTINCT FROM project::text
    OR value->>'execution_id' IS DISTINCT FROM execution::text
    OR jsonb_typeof(value->'execution_version') IS DISTINCT FROM 'string'
    OR (value->>'execution_version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE THEN RETURN false; END IF;
 SELECT * INTO inspection FROM inspection_execution_versions
  WHERE project_id=project AND execution_id=execution AND version=(value->>'execution_version')::bigint;
 IF inspection.execution_id IS NULL THEN RETURN false; END IF;
 IF command IN ('create','revise','bind') THEN
  IF jsonb_typeof(value->'observation_id') IS DISTINCT FROM 'string' OR jsonb_typeof(value->'version') IS DISTINCT FROM 'string'
   OR (value->>'version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE THEN RETURN false; END IF;
  SELECT * INTO observation FROM observation_versions
   WHERE project_id=project AND observation_id=(value->>'observation_id')::uuid AND version=(value->>'version')::bigint;
  SELECT * INTO bound FROM observation_execution_bindings
   WHERE project_id=project AND observation_id=(value->>'observation_id')::uuid AND execution_id=execution;
  IF observation.observation_id IS NULL OR bound.observation_id IS NULL THEN RETURN false; END IF;
  IF value ? 'point_id' AND value->>'point_id' IS DISTINCT FROM bound.point_id::text THEN RETURN false; END IF;
  IF value ? 'point_version' AND value->>'point_version' IS DISTINCT FROM bound.point_version::text THEN RETURN false; END IF;
  IF value ? 'visible_description' AND value->>'visible_description' IS DISTINCT FROM observation.visible_description THEN RETURN false; END IF;
  IF value ? 'description' AND value->>'description' IS DISTINCT FROM observation.visible_description THEN RETURN false; END IF;
  IF value ? 'limitations' AND value->>'limitations' IS DISTINCT FROM observation.limitations THEN RETURN false; END IF;
  IF value ? 'source_kind' AND value->>'source_kind' IS DISTINCT FROM observation.source_kind THEN RETURN false; END IF;
  IF value ? 'source_reference' AND value->>'source_reference' IS DISTINCT FROM observation.source_reference THEN RETURN false; END IF;
  IF value ? 'evidence_snapshot_id' AND value->>'evidence_snapshot_id' IS DISTINCT FROM observation.evidence_snapshot_id::text THEN RETURN false; END IF;
  IF value ? 'evidence_state' AND value->>'evidence_state' IS DISTINCT FROM
   (CASE observation.evidence_state WHEN 'pending_t033' THEN 'unbound' ELSE observation.evidence_state END) THEN RETURN false; END IF;
  IF value ? 'snapshot_id' AND value->>'snapshot_id' IS DISTINCT FROM observation.evidence_snapshot_id::text THEN RETURN false; END IF;
  IF value ? 'manifest_sha256' AND value->>'manifest_sha256' IS DISTINCT FROM
   (SELECT manifest_sha256 FROM evidence_snapshots WHERE (project_id,id)=(project,observation.evidence_snapshot_id)) THEN RETURN false; END IF;
  IF value ? 'time_certainty' AND value->>'time_certainty' IS DISTINCT FROM observation.time_certainty THEN RETURN false; END IF;
  IF value ? 'observed_at' AND (value->>'observed_at')::timestamptz IS DISTINCT FROM observation.observed_at THEN RETURN false; END IF;
  IF value ? 'reason' AND value->>'reason' IS DISTINCT FROM observation.reason THEN RETURN false; END IF;
  IF value ? 'author_account_id' AND value->>'author_account_id' IS DISTINCT FROM observation.author_account_id::text THEN RETURN false; END IF;
  IF value ? 'created_at' AND (value->>'created_at')::timestamptz IS DISTINCT FROM observation.created_at THEN RETURN false; END IF;
 ELSE
  IF value->>'state' IS DISTINCT FROM inspection.state OR inspection.state IS DISTINCT FROM
    (CASE command WHEN 'request_supplement' THEN 'needs_supplement' WHEN 'submit_supplement' THEN 'submitted' ELSE NULL END)
  THEN RETURN false; END IF;
 END IF;
 RETURN true;
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range OR invalid_datetime_format OR datetime_field_overflow THEN RETURN false;
END $$;

CREATE FUNCTION ct_observation_command_event_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE operation observation_operations%ROWTYPE; prior observation_command_events%ROWTYPE;
BEGIN
 SELECT * INTO operation FROM observation_operations WHERE (project_id,id)=(NEW.project_id,NEW.operation_id);
 IF operation.id IS NULL OR (operation.execution_id,operation.account_id,operation.actor_subject_id,operation.command_kind,operation.key_digest,operation.request_fingerprint)
  IS DISTINCT FROM (NEW.execution_id,NEW.actor_account_id,NEW.actor_subject_id,NEW.command_kind,NEW.key_digest,NEW.request_fingerprint)
  OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.actor_account_id AND actor_subject_id=NEW.actor_subject_id)
 THEN RAISE EXCEPTION 'observation_event_operation_mismatch' USING ERRCODE='23514'; END IF;
 IF NEW.event_type='committed' THEN
  IF operation.state<>'in_progress' OR operation.creating_transaction<>txid_current()
   OR EXISTS(SELECT 1 FROM observation_command_events WHERE operation_id=NEW.operation_id AND event_type='committed')
  THEN RAISE EXCEPTION 'observation_event_commit_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT * INTO prior FROM observation_command_events WHERE event_id=NEW.causation_event_id;
  IF operation.state<>'succeeded' OR operation.committed_event_id IS DISTINCT FROM prior.event_id OR prior.event_type IS DISTINCT FROM 'committed'
   OR (prior.project_id,prior.operation_id,prior.execution_id,prior.observation_id,prior.before_version,prior.after_version,prior.execution_before_version,prior.execution_after_version)
   IS DISTINCT FROM (NEW.project_id,NEW.operation_id,NEW.execution_id,NEW.observation_id,NEW.before_version,NEW.after_version,NEW.execution_before_version,NEW.execution_after_version)
  THEN RAISE EXCEPTION 'observation_event_replay_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.command_kind IN ('create','revise','bind') AND (
   NEW.execution_after_version<>NEW.execution_before_version OR NOT EXISTS(
    SELECT 1 FROM observation_execution_bindings WHERE (project_id,observation_id,execution_id)=(NEW.project_id,NEW.observation_id,NEW.execution_id)))
 THEN RAISE EXCEPTION 'observation_event_binding_invalid' USING ERRCODE='23514'; END IF;
 IF (NEW.command_kind='request_supplement' AND NEW.execution_after_version<>NEW.execution_before_version+2)
  OR (NEW.command_kind='submit_supplement' AND NEW.execution_after_version<>NEW.execution_before_version+1)
  OR (NEW.command_kind IN ('revise','bind') AND NEW.after_version<=NEW.before_version)
 THEN RAISE EXCEPTION 'observation_event_versions_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_observation_command_event BEFORE INSERT ON observation_command_events
 FOR EACH ROW EXECUTE FUNCTION ct_observation_command_event_guard();

CREATE FUNCTION ct_observation_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE event observation_command_events%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'observation_operation_retained' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'in_progress' OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id)
  THEN RAISE EXCEPTION 'observation_operation_identity_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  IF OLD.state<>'in_progress' OR NEW.state<>'succeeded' OR (to_jsonb(NEW)-ARRAY['state','result','committed_event_id'])
   IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','result','committed_event_id'])
  THEN RAISE EXCEPTION 'observation_operation_transition_invalid' USING ERRCODE='23514'; END IF;
  IF NEW.result IS NULL OR jsonb_typeof(NEW.result) IS DISTINCT FROM 'object'
   OR (SELECT count(*) FROM jsonb_object_keys(NEW.result))<>4 OR NOT (NEW.result ?& ARRAY['operation_id','state','outcome','result'])
   OR NEW.result->>'operation_id' IS DISTINCT FROM NEW.id::text OR NEW.result->>'state' IS DISTINCT FROM 'succeeded'
   OR NEW.result->>'outcome' IS DISTINCT FROM (CASE NEW.command_kind WHEN 'create' THEN 'created' ELSE 'updated' END)
   OR ct_observation_command_snapshot_matches(NEW.result->'result',NEW.project_id,NEW.execution_id,NEW.command_kind) IS DISTINCT FROM TRUE
   OR (NEW.command_kind IN ('revise','bind') AND NEW.target_id::text IS DISTINCT FROM NEW.result->'result'->>'observation_id')
   OR (NEW.command_kind IN ('request_supplement','submit_supplement') AND NEW.target_id IS DISTINCT FROM NEW.execution_id)
  THEN RAISE EXCEPTION 'observation_operation_result_invalid' USING ERRCODE='23514'; END IF;
  SELECT * INTO event FROM observation_command_events WHERE event_id=NEW.committed_event_id;
  IF event.event_id IS NULL OR event.event_type IS DISTINCT FROM 'committed'
   OR (event.project_id,event.operation_id,event.execution_id,event.actor_account_id,event.actor_subject_id,event.command_kind,event.key_digest,event.request_fingerprint)
   IS DISTINCT FROM (NEW.project_id,NEW.id,NEW.execution_id,NEW.account_id,NEW.actor_subject_id,NEW.command_kind,NEW.key_digest,NEW.request_fingerprint)
   OR event.execution_after_version::text IS DISTINCT FROM NEW.result->'result'->>'execution_version'
   OR (NEW.command_kind IN ('create','revise','bind') AND (event.observation_id::text,event.after_version::text)
     IS DISTINCT FROM (NEW.result->'result'->>'observation_id',NEW.result->'result'->>'version'))
  THEN RAISE EXCEPTION 'observation_operation_event_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_observation_operation BEFORE INSERT OR UPDATE OR DELETE ON observation_operations
 FOR EACH ROW EXECUTE FUNCTION ct_observation_operation_guard();
CREATE FUNCTION ct_observation_final_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE operation observation_operations%ROWTYPE;
BEGIN
 SELECT * INTO operation FROM observation_operations WHERE id=NEW.id;
 IF operation.state IS DISTINCT FROM 'succeeded'
  OR ct_observation_command_snapshot_matches(operation.result->'result',operation.project_id,operation.execution_id,operation.command_kind) IS DISTINCT FROM TRUE
 THEN RAISE EXCEPTION 'observation_committed_result_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_observation_final_operation AFTER INSERT OR UPDATE ON observation_operations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_observation_final_operation_guard();

CREATE FUNCTION ct_inspection_supplement_receipt_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE submitted inspection_execution_versions%ROWTYPE; review inspection_execution_versions%ROWTYPE; returned inspection_execution_versions%ROWTYPE; items jsonb;
BEGIN
 SELECT * INTO submitted FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version);
 SELECT * INTO review FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.review_version);
 SELECT * INTO returned FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.returned_version);
 IF submitted.state IS DISTINCT FROM 'submitted' OR review.state IS DISTINCT FROM 'awaiting_review' OR returned.state IS DISTINCT FROM 'needs_supplement'
  OR review.creating_transaction IS DISTINCT FROM NEW.creating_transaction OR returned.creating_transaction IS DISTINCT FROM NEW.creating_transaction
  OR NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id WHERE a.id=NEW.expert_account_id AND s.id=NEW.expert_actor_id AND s.subject_kind='person' AND s.status='active' AND a.status='active')
  OR NEW.expert_actor_id=submitted.assignee_actor_id
 THEN RAISE EXCEPTION 'inspection_supplement_receipt_scope_invalid' USING ERRCODE='23514'; END IF;
 IF EXISTS(
  SELECT 1 FROM inspection_submission_items i JOIN observation_versions o ON (o.project_id,o.observation_id)=(i.project_id,i.observation_id)
  JOIN accounts a ON a.id=o.author_account_id WHERE (i.project_id,i.execution_id,i.execution_version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version) AND a.actor_subject_id=NEW.expert_actor_id)
 THEN RAISE EXCEPTION 'inspection_supplement_reviewer_not_independent' USING ERRCODE='23514'; END IF;
 SELECT jsonb_agg(jsonb_build_object('point_id',i.point_id,'observation_id',i.observation_id,'observation_version',i.observation_version::text,'snapshot_id',i.snapshot_id,'manifest_sha256',i.manifest_sha256) ORDER BY i.point_id::text)
 INTO items FROM inspection_submission_items i WHERE (i.project_id,i.execution_id,i.execution_version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version);
 IF items IS NULL OR NEW.payload->'submitted_items' IS DISTINCT FROM items
  OR jsonb_typeof(NEW.payload->'submitted_version') IS DISTINCT FROM 'string'
  OR jsonb_typeof(NEW.payload->'request_record_version') IS DISTINCT FROM 'string'
  OR NEW.payload->>'project_id' IS DISTINCT FROM NEW.project_id::text OR NEW.payload->>'execution_id' IS DISTINCT FROM NEW.execution_id::text
  OR NEW.payload->>'submitted_version' IS DISTINCT FROM NEW.submitted_version::text
  OR NEW.payload->>'request_record_id' IS DISTINCT FROM NEW.request_record_id::text OR NEW.payload->>'request_record_version' IS DISTINCT FROM NEW.request_record_version::text
  OR NEW.payload->>'review_assignment_id' IS DISTINCT FROM NEW.review_assignment_id::text
  OR NEW.payload->>'expert_account_id' IS DISTINCT FROM NEW.expert_account_id::text OR NEW.payload->>'expert_actor_id' IS DISTINCT FROM NEW.expert_actor_id::text
  OR NEW.payload->>'source_reference' IS DISTINCT FROM NEW.source_reference
  OR jsonb_typeof(NEW.payload->'authority_reason') IS DISTINCT FROM 'string'
  OR length(NEW.payload->>'authority_reason') NOT BETWEEN 1 AND 2000
  OR btrim(NEW.payload->>'authority_reason')=''
  OR NEW.payload->'authority_record'->'authority_reason' IS DISTINCT FROM NEW.payload->'authority_reason'
 THEN RAISE EXCEPTION 'inspection_supplement_receipt_payload_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_inspection_supplement_receipt AFTER INSERT ON inspection_supplement_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_inspection_supplement_receipt_guard();

DO $$ DECLARE relation text; constraint_name text; BEGIN
 FOR relation IN SELECT unnest(ARRAY['observation_execution_bindings','observation_command_key_identity','observation_command_events','inspection_supplement_receipts']) LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history()', 'immutable_'||relation,relation);
 END LOOP;
 FOR relation IN SELECT unnest(ARRAY['observation_execution_bindings','observation_command_key_identity','observation_operations','observation_command_events','inspection_supplement_receipts']) LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history()', 'no_truncate_'||relation,relation);
 END LOOP;
 FOR constraint_name IN SELECT conname FROM pg_constraint WHERE conrelid='inspection_execution_versions'::regclass AND contype='c' AND pg_get_constraintdef(oid) LIKE '%state%' LOOP
  EXECUTE format('ALTER TABLE inspection_execution_versions DROP CONSTRAINT %I',constraint_name);
 END LOOP;
END $$;
ALTER TABLE inspection_execution_versions ADD CONSTRAINT ck_inspection_state_v14
 CHECK(state IN ('draft','submitted','awaiting_review','needs_supplement','cancelled'));


CREATE OR REPLACE FUNCTION ct_inspection_revision_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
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
  IF head IS NULL OR head<NEW.version OR (NEW.version=1 AND NEW.state<>'draft') OR (NEW.version>1 AND (
     (previous_state='draft' AND NEW.state IN ('draft','submitted','cancelled'))
     OR (previous_state='submitted' AND NEW.state='cancelled')
     OR (previous_state='submitted' AND NEW.state='awaiting_review' AND EXISTS(
       SELECT 1 FROM inspection_supplement_receipts r WHERE (r.project_id,r.execution_id,r.submitted_version,r.review_version)=(NEW.project_id,NEW.execution_id,NEW.version-1,NEW.version) AND r.creating_transaction=NEW.creating_transaction))
     OR (previous_state='awaiting_review' AND NEW.state='cancelled')
     OR (previous_state='awaiting_review' AND NEW.state='needs_supplement' AND EXISTS(
       SELECT 1 FROM inspection_supplement_receipts r WHERE (r.project_id,r.execution_id,r.review_version,r.returned_version)=(NEW.project_id,NEW.execution_id,NEW.version-1,NEW.version) AND r.creating_transaction=NEW.creating_transaction))
     OR (previous_state='needs_supplement' AND NEW.state IN ('submitted','cancelled'))
   ) IS DISTINCT FROM TRUE)
  THEN RAISE EXCEPTION 'inspection_execution_transition_invalid' USING ERRCODE='23514'; END IF;
  IF NEW.version>1 AND (NEW.state IN ('awaiting_review','needs_supplement') OR previous_state='needs_supplement') AND EXISTS(
    SELECT 1 FROM inspection_execution_versions v WHERE (v.project_id,v.execution_id,v.version)=(NEW.project_id,NEW.execution_id,NEW.version-1)
    AND (v.assignee_account_id,v.assignee_actor_id,v.assignee_membership_id) IS DISTINCT FROM
        (NEW.assignee_account_id,NEW.assignee_actor_id,NEW.assignee_membership_id))
  THEN RAISE EXCEPTION 'inspection_supplement_assignment_changed' USING ERRCODE='23514'; END IF;
  IF previous_state='needs_supplement' AND NEW.state='submitted' AND EXISTS(
    SELECT 1 FROM inspection_execution_versions v WHERE (v.project_id,v.execution_id,v.version)=(NEW.project_id,NEW.execution_id,NEW.version-1)
    AND (v.assignment_grant_id,v.access_grant_id) IS DISTINCT FROM (NEW.assignment_grant_id,NEW.access_grant_id))
  THEN RAISE EXCEPTION 'inspection_supplement_grants_changed_at_submission' USING ERRCODE='23514'; END IF;
  IF NOT EXISTS(SELECT 1 FROM resource_authorizations WHERE project_id=NEW.project_id AND id=NEW.assignment_grant_id AND kind='assignment' AND membership_id=NEW.assignee_membership_id AND account_id=NEW.assignee_account_id AND resource_type='inspection' AND resource_id=NEW.execution_id)
   OR NOT EXISTS(SELECT 1 FROM resource_authorizations WHERE project_id=NEW.project_id AND id=NEW.access_grant_id AND kind='access_scope' AND membership_id=NEW.assignee_membership_id AND account_id=NEW.assignee_account_id AND resource_type='inspection' AND resource_id=NEW.execution_id)
  THEN RAISE EXCEPTION 'inspection_exact_assignment_required' USING ERRCODE='23514'; END IF;
 END IF;
 SELECT actor_subject_id INTO actor FROM accounts WHERE id=NEW.assignee_account_id;
 IF actor IS DISTINCT FROM NEW.assignee_actor_id THEN RAISE EXCEPTION 'inspection_assignee_actor_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION ct_inspection_receipt_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE execution inspection_executions%ROWTYPE; revision inspection_execution_versions%ROWTYPE; proposal jsonb; context jsonb; point_count integer;
BEGIN
 SELECT * INTO execution FROM inspection_executions WHERE (project_id,id)=(NEW.project_id,NEW.execution_id);
 SELECT * INTO revision FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.execution_version);
 proposal=NEW.snapshot->'proposal';
 IF jsonb_typeof(proposal) IS DISTINCT FROM 'object' OR proposal->>'project_id' IS DISTINCT FROM NEW.project_id::text OR proposal->>'execution_id' IS DISTINCT FROM NEW.execution_id::text
  OR proposal->>'plan_id' IS DISTINCT FROM execution.plan_id::text OR proposal->>'plan_version' IS DISTINCT FROM execution.plan_version::text
  OR proposal->>'assignee_account_id' IS DISTINCT FROM revision.assignee_account_id::text OR proposal->>'assignee_actor_id' IS DISTINCT FROM revision.assignee_actor_id::text
  OR proposal->>'execution_version' IS DISTINCT FROM (CASE revision.state WHEN 'draft' THEN revision.version WHEN 'needs_supplement' THEN revision.version WHEN 'submitted' THEN revision.version-1 ELSE NULL END)::text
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


CREATE OR REPLACE FUNCTION ct_inspection_submission_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE item inspection_submission_items%ROWTYPE; head inspection_executions%ROWTYPE; expected_count integer; actual_count integer; required_roles text[]; previous_state text; receipt inspection_supplement_receipts%ROWTYPE;
BEGIN
 IF NEW.state<>'submitted' THEN RETURN NEW; END IF;
 SELECT * INTO head FROM inspection_executions WHERE project_id=NEW.project_id AND id=NEW.execution_id;
 SELECT count(*) INTO expected_count FROM inspection_plan_points WHERE (project_id,plan_id,plan_version)=(head.project_id,head.plan_id,head.plan_version);
 SELECT count(*) INTO actual_count FROM inspection_submission_items WHERE (project_id,execution_id,execution_version)=(NEW.project_id,NEW.execution_id,NEW.version);
 IF expected_count=0 OR expected_count<>actual_count THEN RAISE EXCEPTION 'inspection_submission_coverage_incomplete' USING ERRCODE='23514'; END IF;
 SELECT state INTO previous_state FROM inspection_execution_versions
  WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.version-1);
 IF previous_state='needs_supplement' THEN
  SELECT * INTO receipt FROM inspection_supplement_receipts
   WHERE (project_id,execution_id,returned_version)=(NEW.project_id,NEW.execution_id,NEW.version-1);
  IF receipt.id IS NULL OR NOT EXISTS(
   SELECT 1 FROM inspection_submission_items fresh
    JOIN inspection_submission_items original ON (original.project_id,original.execution_id,original.point_id)=(fresh.project_id,fresh.execution_id,fresh.point_id)
    JOIN observation_execution_bindings binding ON (binding.project_id,binding.observation_id,binding.execution_id,binding.point_id)=(fresh.project_id,fresh.observation_id,fresh.execution_id,fresh.point_id)
    WHERE (fresh.project_id,fresh.execution_id,fresh.execution_version)=(NEW.project_id,NEW.execution_id,NEW.version)
     AND original.execution_version=receipt.submitted_version
     AND ((fresh.observation_id=original.observation_id AND fresh.observation_version>original.observation_version)
      OR (fresh.observation_id<>original.observation_id AND binding.created_at>=receipt.consumed_at)))
  THEN RAISE EXCEPTION 'inspection_supplement_requires_new_observation_revision' USING ERRCODE='23514'; END IF;
 END IF;
 FOR item IN SELECT * FROM inspection_submission_items WHERE (project_id,execution_id,execution_version)=(NEW.project_id,NEW.execution_id,NEW.version) LOOP
  IF NOT EXISTS(SELECT 1 FROM inspection_plan_points p JOIN observation_versions o ON (o.project_id,o.asset_id,o.asset_version)=(p.project_id,p.asset_id,p.asset_version) JOIN observations oh ON (oh.project_id,oh.id,oh.current_version)=(o.project_id,o.observation_id,o.version) JOIN evidence_snapshots s ON (s.project_id,s.id)=(o.project_id,o.evidence_snapshot_id)
    WHERE (p.project_id,p.plan_id,p.plan_version,p.asset_id)=(head.project_id,head.plan_id,head.plan_version,item.point_id)
    AND (o.observation_id,o.version,o.evidence_state,o.author_account_id)=(item.observation_id,item.observation_version,'bound',NEW.assignee_account_id) AND s.id=item.snapshot_id AND s.manifest_sha256=item.manifest_sha256)
  THEN RAISE EXCEPTION 'inspection_submission_snapshot_invalid' USING ERRCODE='23514'; END IF;
  SELECT array_agg(DISTINCT role) INTO required_roles FROM evidence_snapshot_files WHERE project_id=NEW.project_id AND snapshot_id=item.snapshot_id;
  IF (required_roles @> ARRAY['overall','context','detail']) IS DISTINCT FROM TRUE OR EXISTS(
    SELECT 1 FROM evidence_snapshot_files f JOIN evidence_captures c ON (c.project_id,c.id)=(f.project_id,f.capture_id)
    LEFT JOIN storage_objects s ON s.project_id=c.project_id AND s.file_id=c.original_file_id LEFT JOIN upload_intents u ON (u.project_id,u.id)=(s.project_id,s.upload_id)
    WHERE f.project_id=NEW.project_id AND f.snapshot_id=item.snapshot_id AND (s.state IS DISTINCT FROM 'registered' OR u.state IS DISTINCT FROM 'confirmed' OR u.context_kind IS DISTINCT FROM 'inspection' OR u.context_id IS DISTINCT FROM NEW.execution_id OR (u.context_version IS DISTINCT FROM NEW.version-1 AND NOT EXISTS(
      SELECT 1 FROM inspection_supplement_receipts r
       JOIN inspection_execution_versions prior ON (prior.project_id,prior.execution_id,prior.version)=(r.project_id,r.execution_id,r.returned_version)
       JOIN inspection_submission_items old_item ON (old_item.project_id,old_item.execution_id,old_item.execution_version)=(r.project_id,r.execution_id,r.submitted_version)
       JOIN observation_execution_bindings binding ON (binding.project_id,binding.observation_id,binding.execution_id,binding.point_id)=(old_item.project_id,old_item.observation_id,old_item.execution_id,old_item.point_id)
       JOIN evidence_snapshot_files old_file ON (old_file.project_id,old_file.snapshot_id)=(old_item.project_id,old_item.snapshot_id)
       JOIN evidence_captures old_capture ON (old_capture.project_id,old_capture.id)=(old_file.project_id,old_file.capture_id)
       JOIN storage_objects old_object ON (old_object.project_id,old_object.file_id)=(old_capture.project_id,old_capture.original_file_id)
       JOIN upload_intents old_upload ON (old_upload.project_id,old_upload.id)=(old_object.project_id,old_object.upload_id)
       WHERE (r.project_id,r.execution_id,r.returned_version)=(NEW.project_id,NEW.execution_id,NEW.version-1)
        AND prior.state='needs_supplement' AND old_item.point_id=item.point_id AND old_item.observation_id=item.observation_id
        AND (old_file.file_id,old_file.capture_id)=(f.file_id,f.capture_id)
        AND (old_upload.context_kind,old_upload.context_id,old_upload.account_id,old_upload.actor_subject_id)
         =('inspection',NEW.execution_id,NEW.assignee_account_id,NEW.assignee_actor_id)
        AND old_object.state='registered' AND old_upload.state='confirmed'
        AND u.context_version=old_upload.context_version)) OR u.account_id IS DISTINCT FROM NEW.assignee_account_id OR u.actor_subject_id IS DISTINCT FROM NEW.assignee_actor_id OR c.asset_id IS DISTINCT FROM item.point_id))
  THEN RAISE EXCEPTION 'inspection_submission_confirmed_storage_required' USING ERRCODE='23514'; END IF;
 END LOOP;
 RETURN NEW;
END $$;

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
  IF summary->item<>'null'::jsonb AND (jsonb_typeof(summary->item)<>'string' OR NOT (
   (summary->>item)=ANY(ARRAY['receiving','staged','recoverable_failure','initialized','uploading','uploaded','validating','confirmed','cancelled','rejected','expired','in_progress','recovering','succeeded','failed','draft','active','inactive','archived','submitted'])
   OR (NEW.payload->>'action'='inspection.cancel' AND item='from_state' AND (summary->>item)=ANY(ARRAY['awaiting_review','needs_supplement']))))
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
    OR EXISTS(SELECT 1 FROM jsonb_each_text(summary) e WHERE e.key IN ('from_state','to_state') AND e.value IS NOT NULL
      AND NOT (e.value=ANY(ARRAY['draft','submitted','cancelled'])
       OR (NEW.payload->>'action'='inspection.cancel' AND e.key='from_state' AND e.value=ANY(ARRAY['awaiting_review','needs_supplement']))))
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
