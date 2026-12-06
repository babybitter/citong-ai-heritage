DO $$ DECLARE old_name text; BEGIN
 SELECT conname INTO STRICT old_name FROM pg_constraint
 WHERE conrelid='resource_authorizations'::regclass AND contype='c'
 AND pg_get_constraintdef(oid) LIKE '%ct_unique_known_values(allowed_actions%';
 EXECUTE format('ALTER TABLE resource_authorizations DROP CONSTRAINT %I',old_name);
END $$;
ALTER TABLE resource_authorizations ADD CONSTRAINT ck_resource_authorization_actions_v15
 CHECK(ct_unique_known_values(allowed_actions,ARRAY['condition.read','condition.create','condition.change.apply','asset.read','asset.maintain','task.read','capture.execute','observation.submit','observation.supplement','followup.feedback','evidence.read','evidence.redacted.read','evidence.history.read','evidence.download','evidence.export','analysis.request','suggestion.read','review.accept','review.evidence.request','review.decide','followup.close.administrative','followup.close.professional','sop.draft','sop.review','sop.publish','knowledge.draft','knowledge.search','knowledge.test','knowledge.review','knowledge.publish','report.draft','report.draft.read','report.review','report.publish','report.published.read','statistics.read','notification.read','audit.read'],true));
CREATE TABLE condition_command_key_identity (
 id boolean PRIMARY KEY DEFAULT true CHECK(id),
 material_commitment text NOT NULL CHECK(material_commitment ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE condition_operations (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id), component_id uuid NOT NULL,
 account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 command_kind text NOT NULL CHECK(command_kind IN ('candidate','create','link','unlink','correct','merge','split')),
 target_id uuid, key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
 request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 state text NOT NULL DEFAULT 'in_progress' CHECK(state IN ('in_progress','succeeded')),
 result jsonb, committed_event_id uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), UNIQUE(project_id,account_id,actor_subject_id,key_digest),
 FOREIGN KEY(project_id,component_id) REFERENCES heritage_assets(project_id,id),
 CHECK((command_kind IN ('create','link','merge'))=(target_id IS NULL)),
 CHECK(((state='in_progress' AND result IS NULL AND committed_event_id IS NULL) OR
        (state='succeeded' AND result IS NOT NULL AND jsonb_typeof(result)='object'
         AND octet_length(result::text)<=262144 AND committed_event_id IS NOT NULL)) IS TRUE)
);
CREATE TABLE condition_command_events (
 event_id uuid PRIMARY KEY, project_id uuid NOT NULL, operation_id uuid NOT NULL,
 request_id uuid NOT NULL, actor_account_id uuid NOT NULL REFERENCES accounts(id),
 actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id), membership_id uuid NOT NULL,
 authorization_version bigint NOT NULL,
 authorization_status text NOT NULL DEFAULT 'active' CHECK(authorization_status='active'),
 command_kind text NOT NULL CHECK(command_kind IN ('candidate','create','link','unlink','correct','merge','split')),
 event_type text NOT NULL CHECK(event_type IN ('committed','replayed')),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 2000 AND length(btrim(reason))>0),
 key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'),
 request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 causation_event_id uuid,
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object' AND octet_length(payload::text)<=262144),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,event_id), FOREIGN KEY(project_id,operation_id) REFERENCES condition_operations(project_id,id),
 FOREIGN KEY(project_id,causation_event_id) REFERENCES condition_command_events(project_id,event_id),
 FOREIGN KEY(project_id,membership_id,authorization_version,authorization_status,actor_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id),
 CHECK((event_type='replayed')=(causation_event_id IS NOT NULL))
);
ALTER TABLE condition_operations ADD CONSTRAINT fk_condition_operation_event
 FOREIGN KEY(project_id,committed_event_id) REFERENCES condition_command_events(project_id,event_id)
 DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE condition_authority_receipts (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, operation_id uuid NOT NULL,
 decision_id uuid NOT NULL, decision_version bigint NOT NULL CHECK(decision_version>0),
 expert_account_id uuid NOT NULL REFERENCES accounts(id), expert_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 review_assignment_id uuid NOT NULL, professional_scope text NOT NULL CHECK(length(btrim(professional_scope))>0 AND length(professional_scope)<=200),
 source_reference text NOT NULL CHECK(length(btrim(source_reference))>0 AND length(source_reference)<=256),
 authority_reason text NOT NULL CHECK(length(authority_reason) BETWEEN 1 AND 2000 AND length(btrim(authority_reason))>0),
 proposal_fingerprint text NOT NULL CHECK(proposal_fingerprint ~ '^[a-f0-9]{64}$'),
 valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL,
 consumed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object' AND octet_length(payload::text)<=262144),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), UNIQUE(operation_id), UNIQUE(project_id,decision_id,decision_version),
 FOREIGN KEY(project_id,operation_id) REFERENCES condition_operations(project_id,id),
 FOREIGN KEY(project_id,review_assignment_id) REFERENCES resource_authorizations(project_id,id),
 CHECK(valid_from<=consumed_at AND consumed_at<valid_until)
);

CREATE FUNCTION ct_condition_component_at(project uuid, asset uuid, revision bigint) RETURNS uuid
 LANGUAGE sql STABLE SET search_path FROM CURRENT AS $$
 WITH RECURSIVE lineage AS (
  SELECT asset_id,version,kind,parent_id,parent_version,0 AS depth FROM heritage_asset_versions
   WHERE project_id=project AND asset_id=asset AND version=revision
  UNION ALL
  SELECT v.asset_id,v.version,v.kind,v.parent_id,v.parent_version,l.depth+1
   FROM lineage l JOIN heritage_asset_versions v ON (v.project_id,v.asset_id,v.version)=(project,l.parent_id,l.parent_version)
   WHERE l.depth<8
 ) SELECT asset_id FROM lineage WHERE kind='component' ORDER BY depth LIMIT 1
$$;

CREATE FUNCTION ct_condition_command_result_matches(value jsonb, operation condition_operations)
 RETURNS boolean LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE candidate observation_candidates%ROWTYPE; observed observation_versions%ROWTYPE;
 domain condition_change_events%ROWTYPE; expected jsonb; actual jsonb; element jsonb; event_uuid uuid;
BEGIN
 IF jsonb_typeof(value) IS DISTINCT FROM 'object'
  OR value->>'project_id' IS DISTINCT FROM operation.project_id::text
  OR value->>'component_id' IS DISTINCT FROM operation.component_id::text
 THEN RETURN false; END IF;
 IF operation.command_kind='candidate' THEN
  IF (SELECT count(*) FROM jsonb_object_keys(value))<>5
   OR NOT value ?& ARRAY['project_id','component_id','candidate_id','observation_id','observation_version'] THEN RETURN false; END IF;
  IF jsonb_typeof(value->'observation_version') IS DISTINCT FROM 'string'
   OR (value->>'observation_version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE THEN RETURN false; END IF;
  SELECT * INTO candidate FROM observation_candidates WHERE project_id=operation.project_id AND id=(value->>'candidate_id')::uuid;
  SELECT * INTO observed FROM observation_versions WHERE (project_id,observation_id,version)=
   (operation.project_id,candidate.observation_id,candidate.observation_version);
  IF candidate.id IS NULL OR observed.observation_id IS NULL
   OR candidate.observation_id::text IS DISTINCT FROM value->>'observation_id'
   OR candidate.observation_id IS DISTINCT FROM operation.target_id
   OR candidate.observation_version::text IS DISTINCT FROM value->>'observation_version'
   OR candidate.author_account_id IS DISTINCT FROM operation.account_id
   OR candidate.origin_kind<>'human' OR candidate.model_reference IS NOT NULL OR candidate.confidence IS NOT NULL
   OR candidate.x1 IS NOT NULL OR candidate.y1 IS NOT NULL OR candidate.x2 IS NOT NULL OR candidate.y2 IS NOT NULL
   OR ct_condition_component_at(operation.project_id,observed.asset_id,observed.asset_version) IS DISTINCT FROM operation.component_id
  THEN RETURN false; END IF;
  RETURN true;
 END IF;
 event_uuid=(value->>'event_id')::uuid;
 SELECT * INTO domain FROM condition_change_events WHERE project_id=operation.project_id AND id=event_uuid;
 IF domain.id IS NULL OR domain.author_account_id IS DISTINCT FROM operation.account_id
  OR domain.creating_transaction IS DISTINCT FROM operation.creating_transaction
  OR domain.event_kind IS DISTINCT FROM (CASE operation.command_kind WHEN 'create' THEN 'create_condition' ELSE operation.command_kind END)
 THEN RETURN false; END IF;
 IF EXISTS(SELECT 1 FROM conditions c WHERE c.project_id=operation.project_id AND
   (EXISTS(SELECT 1 FROM condition_versions v WHERE (v.project_id,v.condition_id,v.event_id)=(c.project_id,c.id,event_uuid)) OR
    EXISTS(SELECT 1 FROM candidate_condition_links l JOIN candidate_condition_link_versions v ON (v.project_id,v.link_id)=(l.project_id,l.id)
     WHERE (l.project_id,l.condition_id,v.event_id)=(c.project_id,c.id,event_uuid)))
   AND ct_condition_component_at(c.project_id,c.asset_id,c.asset_version) IS DISTINCT FROM operation.component_id)
 THEN RETURN false; END IF;
 IF operation.command_kind='create' THEN
  IF (SELECT count(*) FROM jsonb_object_keys(value))<>5
   OR NOT value ?& ARRAY['project_id','component_id','condition_id','version','event_id'] THEN RETURN false; END IF;
  RETURN (jsonb_typeof(value->'version')='string' AND value->>'version'='1' AND EXISTS(
   SELECT 1 FROM conditions c JOIN condition_versions v ON (v.project_id,v.condition_id)=(c.project_id,c.id)
   WHERE c.project_id=operation.project_id AND c.id=(value->>'condition_id')::uuid
    AND c.created_event_id=event_uuid AND v.event_id=event_uuid AND v.version=1 AND v.tracking_state='tracking')) IS TRUE;
 END IF;
 IF (SELECT count(*) FROM jsonb_object_keys(value))<>7
  OR NOT value ?& ARRAY['project_id','component_id','event_id','condition_versions','link_versions','participants','authority_receipt_id']
  OR jsonb_typeof(value->'condition_versions') IS DISTINCT FROM 'array'
  OR jsonb_typeof(value->'link_versions') IS DISTINCT FROM 'array'
  OR jsonb_typeof(value->'participants') IS DISTINCT FROM 'array'
  OR NOT EXISTS(SELECT 1 FROM condition_authority_receipts r WHERE r.project_id=operation.project_id
    AND r.operation_id=operation.id AND r.id=(value->>'authority_receipt_id')::uuid
    AND r.creating_transaction=operation.creating_transaction)
 THEN RETURN false; END IF;
 IF operation.command_kind IN ('unlink','correct') AND NOT EXISTS(
   SELECT 1 FROM candidate_condition_link_versions WHERE project_id=operation.project_id AND event_id=event_uuid
    AND link_id=operation.target_id AND relation_state='unlinked') THEN RETURN false; END IF;
 IF operation.command_kind='split' AND NOT EXISTS(
   SELECT 1 FROM condition_lineage_participants WHERE project_id=operation.project_id AND event_id=event_uuid
    AND condition_id=operation.target_id AND participant_role='source') THEN RETURN false; END IF;
 FOR element IN SELECT jsonb_array_elements(value->'condition_versions') LOOP
  IF jsonb_typeof(element) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(element))<>2
   OR NOT element ?& ARRAY['condition_id','version'] OR jsonb_typeof(element->'condition_id') IS DISTINCT FROM 'string'
   OR jsonb_typeof(element->'version') IS DISTINCT FROM 'string'
   OR (element->>'version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE THEN RETURN false; END IF;
 END LOOP;
 SELECT coalesce(jsonb_agg(jsonb_build_object('condition_id',condition_id,'version',version::text) ORDER BY condition_id::text,version),'[]'::jsonb)
  INTO expected FROM condition_versions WHERE project_id=operation.project_id AND event_id=event_uuid;
 SELECT coalesce(jsonb_agg(e ORDER BY e->>'condition_id',(e->>'version')::bigint),'[]'::jsonb)
  INTO actual FROM jsonb_array_elements(value->'condition_versions') e;
 IF actual IS DISTINCT FROM expected THEN RETURN false; END IF;
 FOR element IN SELECT jsonb_array_elements(value->'link_versions') LOOP
  IF jsonb_typeof(element) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(element))<>2
   OR NOT element ?& ARRAY['link_id','version'] OR jsonb_typeof(element->'link_id') IS DISTINCT FROM 'string'
   OR jsonb_typeof(element->'version') IS DISTINCT FROM 'string'
   OR (element->>'version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE THEN RETURN false; END IF;
 END LOOP;
 SELECT coalesce(jsonb_agg(jsonb_build_object('link_id',link_id,'version',version::text) ORDER BY link_id::text,version),'[]'::jsonb)
  INTO expected FROM candidate_condition_link_versions WHERE project_id=operation.project_id AND event_id=event_uuid;
 SELECT coalesce(jsonb_agg(e ORDER BY e->>'link_id',(e->>'version')::bigint),'[]'::jsonb)
  INTO actual FROM jsonb_array_elements(value->'link_versions') e;
 IF actual IS DISTINCT FROM expected THEN RETURN false; END IF;
 FOR element IN SELECT jsonb_array_elements(value->'participants') LOOP
  IF jsonb_typeof(element) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(element))<>4
   OR NOT element ?& ARRAY['condition_id','role','before_version','after_version']
   OR jsonb_typeof(element->'condition_id') IS DISTINCT FROM 'string'
   OR jsonb_typeof(element->'after_version') IS DISTINCT FROM 'string'
   OR (element->>'after_version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE
   OR (element->'before_version'<>'null'::jsonb AND (jsonb_typeof(element->'before_version') IS DISTINCT FROM 'string'
      OR (element->>'before_version' ~ '^[1-9][0-9]{0,18}$') IS DISTINCT FROM TRUE)) THEN RETURN false; END IF;
 END LOOP;
 SELECT coalesce(jsonb_agg(jsonb_build_object('condition_id',condition_id,'role',participant_role,
   'before_version',before_version::text,'after_version',after_version::text) ORDER BY condition_id::text),'[]'::jsonb)
  INTO expected FROM condition_lineage_participants WHERE project_id=operation.project_id AND event_id=event_uuid;
 SELECT coalesce(jsonb_agg(e ORDER BY e->>'condition_id'),'[]'::jsonb) INTO actual FROM jsonb_array_elements(value->'participants') e;
 RETURN actual IS NOT DISTINCT FROM expected;
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN RETURN false;
END $$;

CREATE FUNCTION ct_condition_command_event_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE operation condition_operations%ROWTYPE; prior condition_command_events%ROWTYPE; domain condition_change_events%ROWTYPE;
BEGIN
 SELECT * INTO operation FROM condition_operations WHERE (project_id,id)=(NEW.project_id,NEW.operation_id);
 IF operation.id IS NULL OR (operation.account_id,operation.actor_subject_id,operation.command_kind,operation.key_digest,operation.request_fingerprint)
  IS DISTINCT FROM (NEW.actor_account_id,NEW.actor_subject_id,NEW.command_kind,NEW.key_digest,NEW.request_fingerprint)
  OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.actor_account_id AND actor_subject_id=NEW.actor_subject_id)
  OR (SELECT count(*) FROM jsonb_object_keys(NEW.payload))<>1 OR NOT NEW.payload ? 'result'
  OR ct_condition_command_result_matches(NEW.payload->'result',operation) IS DISTINCT FROM TRUE
 THEN RAISE EXCEPTION 'condition_command_event_mismatch' USING ERRCODE='23514'; END IF;
 IF NEW.event_type='committed' THEN
  IF operation.state<>'in_progress' OR operation.creating_transaction<>txid_current()
   OR EXISTS(SELECT 1 FROM condition_command_events WHERE operation_id=NEW.operation_id AND event_type='committed')
  THEN RAISE EXCEPTION 'condition_command_event_commit_invalid' USING ERRCODE='23514'; END IF;
  IF operation.command_kind='candidate' THEN
   IF NOT EXISTS(SELECT 1 FROM observation_candidates c WHERE c.project_id=operation.project_id AND c.id=(NEW.payload->'result'->>'candidate_id')::uuid
     AND c.xmin::text::bigint=mod(operation.creating_transaction,4294967296)
     AND (c.author_account_id,c.author_membership_id,c.author_authorization_version,c.reason)=(NEW.actor_account_id,NEW.membership_id,NEW.authorization_version,NEW.reason))
   THEN RAISE EXCEPTION 'condition_candidate_command_origin_invalid' USING ERRCODE='23514'; END IF;
  ELSE
   SELECT * INTO domain FROM condition_change_events WHERE project_id=NEW.project_id AND id=(NEW.payload->'result'->>'event_id')::uuid;
   IF (domain.author_account_id,domain.author_membership_id,domain.author_authorization_version,domain.reason)
    IS DISTINCT FROM (NEW.actor_account_id,NEW.membership_id,NEW.authorization_version,NEW.reason)
   THEN RAISE EXCEPTION 'condition_command_domain_author_invalid' USING ERRCODE='23514'; END IF;
  END IF;
 ELSE
  SELECT * INTO prior FROM condition_command_events WHERE event_id=NEW.causation_event_id;
  IF operation.state<>'succeeded' OR operation.committed_event_id IS DISTINCT FROM prior.event_id OR prior.event_type IS DISTINCT FROM 'committed'
   OR (prior.project_id,prior.operation_id,prior.command_kind,prior.reason,prior.payload)
    IS DISTINCT FROM (NEW.project_id,NEW.operation_id,NEW.command_kind,NEW.reason,NEW.payload)
  THEN RAISE EXCEPTION 'condition_command_event_replay_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_condition_command_event BEFORE INSERT ON condition_command_events
 FOR EACH ROW EXECUTE FUNCTION ct_condition_command_event_guard();

CREATE FUNCTION ct_condition_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE event condition_command_events%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'condition_operation_retained' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'in_progress'
   OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_subject_id)
   OR NOT EXISTS(SELECT 1 FROM heritage_assets WHERE project_id=NEW.project_id AND id=NEW.component_id AND kind='component')
  THEN RAISE EXCEPTION 'condition_operation_identity_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  IF OLD.state<>'in_progress' OR NEW.state<>'succeeded' OR NEW.creating_transaction<>txid_current()
   OR (to_jsonb(NEW)-ARRAY['state','result','committed_event_id']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','result','committed_event_id'])
  THEN RAISE EXCEPTION 'condition_operation_transition_invalid' USING ERRCODE='23514'; END IF;
  IF NEW.result IS NULL OR jsonb_typeof(NEW.result) IS DISTINCT FROM 'object'
   OR (SELECT count(*) FROM jsonb_object_keys(NEW.result))<>3 OR NOT NEW.result ?& ARRAY['operation_id','state','result']
   OR NEW.result->>'operation_id' IS DISTINCT FROM NEW.id::text OR NEW.result->>'state' IS DISTINCT FROM 'succeeded'
   OR ct_condition_command_result_matches(NEW.result->'result',NEW) IS DISTINCT FROM TRUE
  THEN RAISE EXCEPTION 'condition_operation_result_invalid' USING ERRCODE='23514'; END IF;
  SELECT * INTO event FROM condition_command_events WHERE event_id=NEW.committed_event_id;
  IF event.event_id IS NULL OR event.event_type IS DISTINCT FROM 'committed'
   OR (event.project_id,event.operation_id,event.actor_account_id,event.actor_subject_id,event.command_kind,event.key_digest,event.request_fingerprint,event.payload->'result')
    IS DISTINCT FROM (NEW.project_id,NEW.id,NEW.account_id,NEW.actor_subject_id,NEW.command_kind,NEW.key_digest,NEW.request_fingerprint,NEW.result->'result')
  THEN RAISE EXCEPTION 'condition_operation_event_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_condition_operation BEFORE INSERT OR UPDATE OR DELETE ON condition_operations
 FOR EACH ROW EXECUTE FUNCTION ct_condition_operation_guard();

CREATE FUNCTION ct_condition_final_command_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE operation condition_operations%ROWTYPE; receipts integer;
BEGIN
 SELECT * INTO operation FROM condition_operations WHERE id=NEW.id;
 SELECT count(*) INTO receipts FROM condition_authority_receipts WHERE operation_id=operation.id;
 IF operation.state IS DISTINCT FROM 'succeeded'
  OR ct_condition_command_result_matches(operation.result->'result',operation) IS DISTINCT FROM TRUE
  OR receipts<>(CASE WHEN operation.command_kind IN ('candidate','create') THEN 0 ELSE 1 END)
 THEN RAISE EXCEPTION 'condition_committed_result_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_condition_final_command AFTER INSERT OR UPDATE ON condition_operations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_condition_final_command_guard();

CREATE FUNCTION ct_condition_authority_receipt_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE operation condition_operations%ROWTYPE; proposed jsonb; authority jsonb; element jsonb; domain_uuid uuid;
BEGIN
 SELECT * INTO operation FROM condition_operations WHERE (project_id,id)=(NEW.project_id,NEW.operation_id);
 proposed=NEW.payload->'proposal'; authority=NEW.payload->'authority_record';
 IF operation.id IS NULL OR operation.command_kind NOT IN ('link','unlink','correct','merge','split')
  OR operation.creating_transaction<>NEW.creating_transaction OR operation.creating_transaction<>txid_current()
  OR operation.state IS DISTINCT FROM 'succeeded'
  OR operation.result->'result'->>'authority_receipt_id' IS DISTINCT FROM NEW.id::text
  OR jsonb_typeof(proposed) IS DISTINCT FROM 'object' OR jsonb_typeof(authority) IS DISTINCT FROM 'object'
  OR proposed->>'project_id' IS DISTINCT FROM NEW.project_id::text
  OR proposed->>'component_id' IS DISTINCT FROM operation.component_id::text
  OR proposed->>'command_kind' IS DISTINCT FROM operation.command_kind
  OR proposed->>'request_fingerprint' IS DISTINCT FROM operation.request_fingerprint
  OR proposed->>'fingerprint' IS DISTINCT FROM NEW.proposal_fingerprint
  OR authority->>'decision_id' IS DISTINCT FROM NEW.decision_id::text
  OR authority->>'decision_version' IS DISTINCT FROM NEW.decision_version::text
  OR authority->>'expert_account_id' IS DISTINCT FROM NEW.expert_account_id::text
  OR authority->>'expert_actor_id' IS DISTINCT FROM NEW.expert_actor_id::text
  OR authority->>'review_assignment_id' IS DISTINCT FROM NEW.review_assignment_id::text
  OR authority->>'professional_scope' IS DISTINCT FROM NEW.professional_scope
  OR authority->>'source_reference' IS DISTINCT FROM NEW.source_reference
  OR authority->>'authority_reason' IS DISTINCT FROM NEW.authority_reason
  OR NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id
     WHERE a.id=NEW.expert_account_id AND s.id=NEW.expert_actor_id AND a.status='active' AND s.status='active' AND s.subject_kind='person')
  OR NOT EXISTS(SELECT 1 FROM resource_authorizations r WHERE (r.project_id,r.id)=(NEW.project_id,NEW.review_assignment_id)
     AND r.kind='assignment' AND r.account_id=NEW.expert_account_id)
 THEN RAISE EXCEPTION 'condition_authority_receipt_invalid' USING ERRCODE='23514'; END IF;
 FOREACH element IN ARRAY ARRAY[proposed->'conditions',proposed->'links',proposed->'observations',proposed->'candidates',proposed->'author_actor_ids'] LOOP
  IF jsonb_typeof(element) IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'condition_authority_proposal_incomplete' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF jsonb_array_length(proposed->'observations')=0 OR jsonb_array_length(proposed->'candidates')=0 OR jsonb_array_length(proposed->'author_actor_ids')=0
  OR EXISTS(SELECT 1 FROM jsonb_array_elements(proposed->'author_actor_ids') a WHERE jsonb_typeof(a)<>'string'
       OR (a #>> '{}') !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')
  OR proposed->'author_actor_ids' @> jsonb_build_array(NEW.expert_actor_id::text)
 THEN RAISE EXCEPTION 'condition_authority_authors_invalid' USING ERRCODE='23514'; END IF;
 domain_uuid=(operation.result->'result'->>'event_id')::uuid;
 IF EXISTS(SELECT 1 FROM candidate_condition_link_versions v JOIN candidate_condition_links l ON (l.project_id,l.id)=(v.project_id,v.link_id)
   JOIN observation_candidates c ON (c.project_id,c.id)=(l.project_id,l.candidate_id)
   JOIN observation_versions o ON (o.project_id,o.observation_id)=(c.project_id,c.observation_id) AND o.version<=c.observation_version
   JOIN accounts a ON a.id=o.author_account_id
   WHERE v.project_id=NEW.project_id AND v.event_id=domain_uuid AND a.actor_subject_id=NEW.expert_actor_id)
 THEN RAISE EXCEPTION 'condition_authority_reviewer_not_independent' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_condition_authority_receipt AFTER INSERT ON condition_authority_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_condition_authority_receipt_guard();

DO $$ DECLARE relation text; BEGIN
 FOR relation IN SELECT unnest(ARRAY['condition_command_key_identity','condition_command_events','condition_authority_receipts']) LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable()', 'immutable_'||relation,relation);
 END LOOP;
 FOR relation IN SELECT unnest(ARRAY['condition_command_key_identity','condition_operations','condition_command_events','condition_authority_receipts']) LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION ct_observation_history_immutable()', 'no_truncate_'||relation,relation);
 END LOOP;
END $$;
