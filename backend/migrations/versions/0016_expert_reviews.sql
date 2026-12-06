DO $$ DECLARE old_name text; BEGIN
 SELECT conname INTO STRICT old_name FROM pg_constraint
 WHERE conrelid='resource_authorizations'::regclass AND contype='c'
 AND pg_get_constraintdef(oid) LIKE '%ct_unique_known_values(allowed_actions%';
 EXECUTE format('ALTER TABLE resource_authorizations DROP CONSTRAINT %I',old_name);
END $$;
ALTER TABLE resource_authorizations ADD CONSTRAINT ck_resource_authorization_actions_v16
 CHECK(ct_unique_known_values(allowed_actions,ARRAY['review.assign','review.read','review.dispute','condition.read','condition.create','condition.change.apply','asset.read','asset.maintain','task.read','capture.execute','observation.submit','observation.supplement','followup.feedback','evidence.read','evidence.redacted.read','evidence.history.read','evidence.download','evidence.export','analysis.request','suggestion.read','review.accept','review.evidence.request','review.decide','followup.close.administrative','followup.close.professional','sop.draft','sop.review','sop.publish','knowledge.draft','knowledge.search','knowledge.test','knowledge.review','knowledge.publish','report.draft','report.draft.read','report.review','report.publish','report.published.read','statistics.read','notification.read','audit.read'],true));

CREATE TABLE expert_review_key_identity (
 id boolean PRIMARY KEY DEFAULT true CHECK(id),
 material_commitment text NOT NULL CHECK(material_commitment ~ '^[a-f0-9]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE expert_reviews (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 kind text NOT NULL CHECK(kind IN ('inspection','condition')),
 execution_id uuid, component_id uuid,
 current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0),
 predecessor_review_id uuid, predecessor_version bigint CHECK(predecessor_version>0), predecessor_decision_id uuid,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current(),
 UNIQUE(project_id,id),
 FOREIGN KEY(project_id,execution_id) REFERENCES inspection_executions(project_id,id),
 FOREIGN KEY(project_id,component_id) REFERENCES heritage_assets(project_id,id),
 CHECK((kind='inspection' AND execution_id IS NOT NULL AND component_id IS NULL)
    OR (kind='condition' AND component_id IS NOT NULL AND execution_id IS NULL)),
 CHECK((predecessor_review_id IS NULL AND predecessor_version IS NULL AND predecessor_decision_id IS NULL)
    OR (predecessor_review_id IS NOT NULL AND predecessor_version IS NOT NULL AND predecessor_decision_id IS NOT NULL)),
 CHECK(predecessor_review_id IS DISTINCT FROM id)
);
CREATE TABLE expert_review_versions (
 project_id uuid NOT NULL, review_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 state text NOT NULL CHECK(state IN ('assigned','in_review','confirmed','corrected','false_positive','needs_evidence','disputed')),
 submitted_version bigint CHECK(submitted_version>0), inspection_version bigint CHECK(inspection_version>0), dispatch_receipt_id uuid,
 expert_account_id uuid NOT NULL REFERENCES accounts(id), expert_actor_id uuid NOT NULL REFERENCES actor_subjects(id), expert_membership_id uuid NOT NULL,
 professional_scope text NOT NULL CHECK(length(btrim(professional_scope))>0 AND length(professional_scope)<=128),
 review_assignment_id uuid NOT NULL, review_access_id uuid NOT NULL, consumption_assignment_id uuid NOT NULL,
 valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL CHECK(valid_from<valid_until),
 evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='object' AND octet_length(evidence::text)<=1048576),
 evidence_fingerprint text NOT NULL CHECK(evidence_fingerprint ~ '^[a-f0-9]{64}$'),
 condition_command jsonb CHECK(condition_command IS NULL OR (jsonb_typeof(condition_command)='object' AND octet_length(condition_command::text)<=1048576)),
 excluded_actor_ids uuid[] NOT NULL CHECK(cardinality(excluded_actor_ids)>0 AND array_position(excluded_actor_ids,NULL) IS NULL),
 decision_id uuid, operation_id uuid NOT NULL,
 changed_by_account_id uuid NOT NULL REFERENCES accounts(id), changed_by_actor_id uuid NOT NULL REFERENCES actor_subjects(id), changed_by_membership_id uuid NOT NULL,
 changed_by_authorization_version bigint NOT NULL, changed_by_authorization_status text NOT NULL DEFAULT 'active' CHECK(changed_by_authorization_status='active'),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 2000 AND length(btrim(reason))>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 PRIMARY KEY(project_id,review_id,version), UNIQUE(project_id,operation_id),
 FOREIGN KEY(project_id,review_id) REFERENCES expert_reviews(project_id,id),
 FOREIGN KEY(project_id,expert_membership_id,expert_account_id) REFERENCES project_memberships(project_id,id,account_id),
 FOREIGN KEY(project_id,review_assignment_id) REFERENCES resource_authorizations(project_id,id),
 FOREIGN KEY(project_id,review_access_id) REFERENCES resource_authorizations(project_id,id),
 FOREIGN KEY(project_id,consumption_assignment_id) REFERENCES resource_authorizations(project_id,id),
 FOREIGN KEY(project_id,changed_by_membership_id,changed_by_authorization_version,changed_by_authorization_status,changed_by_account_id)
  REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id),
 CHECK((state IN ('confirmed','corrected','false_positive','needs_evidence','disputed'))=(decision_id IS NOT NULL))
);
CREATE TABLE expert_review_decisions (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, review_id uuid NOT NULL, review_version bigint NOT NULL CHECK(review_version>0), operation_id uuid NOT NULL,
 outcome text NOT NULL CHECK(outcome IN ('confirmed','corrected','false_positive','needs_evidence')),
 opinion text NOT NULL CHECK(length(opinion) BETWEEN 1 AND 2000 AND length(btrim(opinion))>0),
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 2000 AND length(btrim(reason))>0),
 missing_items jsonb NOT NULL CHECK(jsonb_typeof(missing_items)='array' AND jsonb_array_length(missing_items)<=20 AND octet_length(missing_items::text)<=65536),
 expert_account_id uuid NOT NULL REFERENCES accounts(id), expert_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 professional_scope text NOT NULL CHECK(length(btrim(professional_scope))>0 AND length(professional_scope)<=128),
 review_assignment_id uuid NOT NULL, consumption_assignment_id uuid NOT NULL,
 authorization_input_ids uuid[] NOT NULL CHECK(cardinality(authorization_input_ids)>0 AND array_position(authorization_input_ids,NULL) IS NULL),
 evidence_fingerprint text NOT NULL CHECK(evidence_fingerprint ~ '^[a-f0-9]{64}$'),
 valid_from timestamptz NOT NULL, valid_until timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), UNIQUE(project_id,review_id,review_version), UNIQUE(project_id,operation_id),
 FOREIGN KEY(project_id,review_id,review_version) REFERENCES expert_review_versions(project_id,review_id,version) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(project_id,review_assignment_id) REFERENCES resource_authorizations(project_id,id),
 FOREIGN KEY(project_id,consumption_assignment_id) REFERENCES resource_authorizations(project_id,id),
 CHECK(valid_from<=created_at AND created_at<valid_until),
 CHECK((outcome='needs_evidence')=(jsonb_array_length(missing_items)>0))
);
CREATE TABLE expert_review_operations (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id), account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 key_digest text NOT NULL CHECK(key_digest ~ '^[a-f0-9]{64}$'), request_fingerprint text NOT NULL CHECK(request_fingerprint ~ '^[a-f0-9]{64}$'),
 command_kind text NOT NULL CHECK(command_kind IN ('assign_inspection','assign_condition','reassign','accept','decide','request_evidence','dispute','second_opinion')),
 target_id uuid, review_id uuid NOT NULL, review_version bigint NOT NULL CHECK(review_version>0), request_id uuid NOT NULL,
 reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 2000 AND length(btrim(reason))>0),
 result jsonb NOT NULL CHECK(jsonb_typeof(result)='object' AND octet_length(result::text)<=1048576),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), UNIQUE(project_id,account_id,actor_subject_id,key_digest), UNIQUE(project_id,review_id,review_version),
 FOREIGN KEY(project_id,review_id,review_version) REFERENCES expert_review_versions(project_id,review_id,version) DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE expert_review_replays (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, operation_id uuid NOT NULL, request_id uuid NOT NULL,
 account_id uuid NOT NULL REFERENCES accounts(id), actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), FOREIGN KEY(project_id,operation_id) REFERENCES expert_review_operations(project_id,id)
);
CREATE TABLE review_dispatch_receipts (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, review_id uuid NOT NULL, execution_id uuid NOT NULL,
 review_version bigint NOT NULL CHECK(review_version>0), submitted_version bigint NOT NULL CHECK(submitted_version>0),
 review_execution_version bigint NOT NULL CHECK(review_execution_version=submitted_version+1), operation_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), UNIQUE(project_id,execution_id,submitted_version), UNIQUE(project_id,review_id,review_version),
 FOREIGN KEY(project_id,review_id,review_version) REFERENCES expert_review_versions(project_id,review_id,version) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(project_id,execution_id,submitted_version) REFERENCES inspection_execution_versions(project_id,execution_id,version),
 FOREIGN KEY(project_id,execution_id,review_execution_version) REFERENCES inspection_execution_versions(project_id,execution_id,version) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(project_id,operation_id) REFERENCES expert_review_operations(project_id,id) DEFERRABLE INITIALLY DEFERRED
);
ALTER TABLE expert_reviews ADD CONSTRAINT fk_expert_review_head FOREIGN KEY(project_id,id,current_version) REFERENCES expert_review_versions(project_id,review_id,version) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE expert_reviews ADD CONSTRAINT fk_expert_review_predecessor FOREIGN KEY(project_id,predecessor_review_id,predecessor_version) REFERENCES expert_review_versions(project_id,review_id,version);
ALTER TABLE expert_reviews ADD CONSTRAINT fk_expert_review_predecessor_decision FOREIGN KEY(project_id,predecessor_decision_id) REFERENCES expert_review_decisions(project_id,id);
ALTER TABLE expert_review_versions ADD CONSTRAINT fk_expert_review_version_decision FOREIGN KEY(project_id,decision_id) REFERENCES expert_review_decisions(project_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE expert_review_versions ADD CONSTRAINT fk_expert_review_version_operation FOREIGN KEY(project_id,operation_id) REFERENCES expert_review_operations(project_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE expert_review_versions ADD CONSTRAINT fk_expert_review_version_dispatch FOREIGN KEY(project_id,dispatch_receipt_id) REFERENCES review_dispatch_receipts(project_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE expert_review_decisions ADD CONSTRAINT fk_expert_review_decision_operation FOREIGN KEY(project_id,operation_id) REFERENCES expert_review_operations(project_id,id) DEFERRABLE INITIALLY DEFERRED;
CREATE TRIGGER stable_expert_review_head BEFORE INSERT OR UPDATE OR DELETE ON expert_reviews FOR EACH ROW EXECUTE FUNCTION ct_asset_identity_and_version();
DO $$ DECLARE relation text; BEGIN
 FOR relation IN SELECT unnest(ARRAY['expert_review_key_identity','expert_review_versions','expert_review_decisions','expert_review_operations','expert_review_replays','review_dispatch_receipts']) LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history()', 'immutable_'||relation,relation);
 END LOOP;
 FOR relation IN SELECT unnest(ARRAY['expert_reviews','expert_review_key_identity','expert_review_versions','expert_review_decisions','expert_review_operations','expert_review_replays','review_dispatch_receipts']) LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history()', 'no_truncate_'||relation,relation);
 END LOOP;
END $$;

CREATE FUNCTION ct_expert_review_evidence_matches(v expert_review_versions,h expert_reviews) RETURNS boolean
 LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE item jsonb; items jsonb; sources uuid[];
BEGIN
 IF v.evidence->>'project_id' IS DISTINCT FROM v.project_id::text
  OR v.evidence->>'fingerprint' IS DISTINCT FROM v.evidence_fingerprint
  OR v.evidence->'evidence_ready' IS DISTINCT FROM 'true'::jsonb
  OR jsonb_typeof(v.evidence->'observations') IS DISTINCT FROM 'array'
  OR jsonb_array_length(v.evidence->'observations') NOT BETWEEN 1 AND 200
  OR jsonb_typeof(v.evidence->'objects') IS DISTINCT FROM 'array'
  OR jsonb_array_length(v.evidence->'objects')<1
  OR jsonb_typeof(v.evidence->'author_actor_ids') IS DISTINCT FROM 'array'
 THEN RETURN false; END IF;
 SELECT array_agg(x::uuid ORDER BY x) INTO sources FROM jsonb_array_elements_text(v.evidence->'author_actor_ids') x;
 IF sources IS NULL OR NOT (sources <@ v.excluded_actor_ids)
  OR EXISTS(SELECT 1 FROM unnest(v.excluded_actor_ids) s WHERE NOT EXISTS(SELECT 1 FROM actor_subjects a WHERE a.id=s))
 THEN RETURN false; END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(v.evidence->'observations') LOOP
  IF NOT EXISTS(SELECT 1 FROM observation_versions o JOIN evidence_snapshots s ON (s.project_id,s.id)=(o.project_id,o.evidence_snapshot_id)
    WHERE o.project_id=v.project_id AND o.observation_id=(item->>'observation_id')::uuid AND o.version=(item->>'version')::bigint
     AND s.id=(item->>'snapshot_id')::uuid AND s.manifest_sha256=item->>'manifest_sha256'
     AND o.asset_id=(item->>'point_id')::uuid AND o.asset_version=(item->>'point_version')::bigint)
   OR EXISTS(SELECT 1 FROM observation_versions o JOIN accounts a ON a.id=o.author_account_id
     WHERE o.project_id=v.project_id AND o.observation_id=(item->>'observation_id')::uuid AND o.version<=(item->>'version')::bigint
      AND NOT(a.actor_subject_id=ANY(v.excluded_actor_ids)))
   OR EXISTS(SELECT 1 FROM accounts a WHERE NOT(a.actor_subject_id=ANY(v.excluded_actor_ids)) AND a.id IN (
      SELECT s.author_account_id FROM evidence_snapshots s WHERE s.project_id=v.project_id AND s.id=(item->>'snapshot_id')::uuid
      UNION SELECT c.author_account_id FROM evidence_snapshot_files f JOIN evidence_captures c ON (c.project_id,c.id)=(f.project_id,f.capture_id) WHERE f.project_id=v.project_id AND f.snapshot_id=(item->>'snapshot_id')::uuid
      UNION SELECT e.author_account_id FROM evidence_snapshot_files f JOIN evidence_files e ON (e.project_id,e.id)=(f.project_id,f.file_id) WHERE f.project_id=v.project_id AND f.snapshot_id=(item->>'snapshot_id')::uuid))
  THEN RETURN false; END IF;
 END LOOP;
 FOR item IN SELECT * FROM jsonb_array_elements(v.evidence->'objects') LOOP
  IF item->>'project_id' IS DISTINCT FROM v.project_id::text OR NOT EXISTS(
   SELECT 1 FROM storage_objects s WHERE s.project_id=v.project_id AND s.id=(item->>'id')::uuid
    AND s.generation=(item->>'generation')::bigint AND s.sha256=item->>'sha256'
    AND s.byte_length=(item->>'byte_length')::bigint AND s.media_type=item->>'media_type'
    AND s.object_version_id IS NOT DISTINCT FROM item->>'object_version_id') THEN RETURN false; END IF;
 END LOOP;
 IF h.kind='inspection' THEN
  SELECT jsonb_agg(jsonb_build_array(i.point_id,i.observation_id,i.observation_version,i.snapshot_id,i.manifest_sha256) ORDER BY i.point_id)
   INTO items FROM inspection_submission_items i WHERE (i.project_id,i.execution_id,i.execution_version)=(v.project_id,h.execution_id,v.submitted_version);
  IF items IS NULL OR v.evidence->>'kind' IS DISTINCT FROM 'inspection'
   OR v.evidence->>'execution_id' IS DISTINCT FROM h.execution_id::text
   OR v.evidence->>'submitted_version' IS DISTINCT FROM v.submitted_version::text
   OR v.evidence->'return_proposal'->>'project_id' IS DISTINCT FROM v.project_id::text
   OR v.evidence->'return_proposal'->>'execution_id' IS DISTINCT FROM h.execution_id::text
   OR v.evidence->'return_proposal'->>'submitted_version' IS DISTINCT FROM v.submitted_version::text
   OR v.evidence->'return_proposal'->'submitted_items' IS DISTINCT FROM items
   OR jsonb_array_length(v.evidence->'observations')<>jsonb_array_length(items)
   OR EXISTS(SELECT 1 FROM inspection_submission_items i WHERE (i.project_id,i.execution_id,i.execution_version)=(v.project_id,h.execution_id,v.submitted_version)
     AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.evidence->'observations') x
       WHERE x->>'point_id'=i.point_id::text AND x->>'observation_id'=i.observation_id::text AND x->>'version'=i.observation_version::text
        AND x->>'snapshot_id'=i.snapshot_id::text AND x->>'manifest_sha256'=i.manifest_sha256))
   OR EXISTS(SELECT 1 FROM inspection_execution_versions i JOIN accounts a ON a.id=i.changed_by_account_id
      WHERE i.project_id=v.project_id AND i.execution_id=h.execution_id AND i.version<=v.submitted_version
       AND i.state IN ('draft','submitted') AND NOT(a.actor_subject_id=ANY(v.excluded_actor_ids)))
  THEN RETURN false; END IF;
 ELSE
  IF v.evidence->>'component_id' IS DISTINCT FROM h.component_id::text
   OR v.evidence->>'command_kind' IS DISTINCT FROM v.condition_command->>'kind'
   OR (v.condition_command->>'kind') NOT IN ('link','unlink','correct','merge','split')
   OR v.condition_command->'body'->>'component_id' IS DISTINCT FROM h.component_id::text
   OR jsonb_typeof(v.evidence->'conditions') IS DISTINCT FROM 'array'
   OR jsonb_typeof(v.evidence->'links') IS DISTINCT FROM 'array'
   OR jsonb_typeof(v.evidence->'candidates') IS DISTINCT FROM 'array'
   OR NOT EXISTS(SELECT 1 FROM heritage_asset_versions WHERE project_id=v.project_id AND asset_id=h.component_id AND version=(v.evidence->>'component_version')::bigint AND kind='component')
  THEN RETURN false; END IF;
  FOR item IN SELECT * FROM jsonb_array_elements(v.evidence->'conditions') LOOP
   IF NOT EXISTS(SELECT 1 FROM conditions c JOIN condition_versions r ON (r.project_id,r.condition_id)=(c.project_id,c.id)
     WHERE c.project_id=v.project_id AND c.id=(item->>'id')::uuid AND c.asset_id=h.component_id AND r.version=(item->>'version')::bigint)
   THEN RETURN false; END IF;
  END LOOP;
  FOR item IN SELECT * FROM jsonb_array_elements(v.evidence->'candidates') LOOP
   IF NOT EXISTS(SELECT 1 FROM observation_candidates c WHERE c.project_id=v.project_id AND c.id=(item->>'id')::uuid
     AND c.observation_id=(item->>'observation_id')::uuid AND c.observation_version=(item->>'observation_version')::bigint)
   THEN RETURN false; END IF;
  END LOOP;
  FOR item IN SELECT * FROM jsonb_array_elements(v.evidence->'links') LOOP
   IF NOT EXISTS(SELECT 1 FROM candidate_condition_link_versions l WHERE l.project_id=v.project_id AND l.link_id=(item->>'link_id')::uuid AND l.version=(item->>'version')::bigint)
   THEN RETURN false; END IF;
  END LOOP;
 END IF;
 RETURN true;
EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN RETURN false;
END $$;

CREATE FUNCTION ct_expert_review_version_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE h expert_reviews%ROWTYPE; p expert_review_versions%ROWTYPE; op expert_review_operations%ROWTYPE;
 dispatch review_dispatch_receipts%ROWTYPE; predecessor expert_review_versions%ROWTYPE; predecessor_head expert_reviews%ROWTYPE;
BEGIN
 SELECT * INTO h FROM expert_reviews WHERE (project_id,id)=(NEW.project_id,NEW.review_id);
 SELECT * INTO p FROM expert_review_versions WHERE (project_id,review_id,version)=(NEW.project_id,NEW.review_id,NEW.version-1);
 SELECT * INTO op FROM expert_review_operations WHERE (project_id,id)=(NEW.project_id,NEW.operation_id);
 IF h.id IS NULL OR h.current_version<NEW.version OR op.id IS NULL
  OR (op.review_id,op.review_version,op.account_id,op.actor_subject_id,op.reason,op.creating_transaction) IS DISTINCT FROM
     (NEW.review_id,NEW.version,NEW.changed_by_account_id,NEW.changed_by_actor_id,NEW.reason,NEW.creating_transaction)
  OR NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id WHERE a.id=NEW.expert_account_id AND s.id=NEW.expert_actor_id AND s.subject_kind='person')
  OR NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id WHERE a.id=NEW.changed_by_account_id AND s.id=NEW.changed_by_actor_id AND s.subject_kind='person')
  OR NEW.expert_actor_id=ANY(NEW.excluded_actor_ids)
  OR NOT ct_expert_review_evidence_matches(NEW,h)
 THEN RAISE EXCEPTION 'expert_review_version_scope_invalid' USING ERRCODE='23514'; END IF;
 IF NOT EXISTS(SELECT 1 FROM resource_authorizations g WHERE (g.project_id,g.id,g.membership_id,g.account_id,g.resource_type,g.resource_id,g.kind)=
    (NEW.project_id,NEW.review_assignment_id,NEW.expert_membership_id,NEW.expert_account_id,'expert_review',NEW.review_id,'assignment'))
  OR NOT EXISTS(SELECT 1 FROM resource_authorizations g WHERE (g.project_id,g.id,g.membership_id,g.account_id,g.resource_type,g.resource_id,g.kind)=
    (NEW.project_id,NEW.review_access_id,NEW.expert_membership_id,NEW.expert_account_id,'expert_review',NEW.review_id,'access_scope'))
  OR NOT EXISTS(SELECT 1 FROM resource_authorizations g WHERE (g.project_id,g.id,g.membership_id,g.account_id,g.kind)=
    (NEW.project_id,NEW.consumption_assignment_id,NEW.expert_membership_id,NEW.expert_account_id,'assignment')
     AND g.resource_type=CASE h.kind WHEN 'inspection' THEN 'inspection' ELSE 'condition_scope' END AND g.resource_id=COALESCE(h.execution_id,h.component_id))
 THEN RAISE EXCEPTION 'expert_review_assignment_invalid' USING ERRCODE='23514'; END IF;
 IF NEW.version=1 THEN
  IF NEW.state<>'assigned' OR h.creating_transaction<>NEW.creating_transaction
   OR op.command_kind<>(CASE WHEN h.predecessor_review_id IS NOT NULL THEN 'second_opinion' WHEN h.kind='inspection' THEN 'assign_inspection' ELSE 'assign_condition' END)
  THEN RAISE EXCEPTION 'expert_review_initial_state_invalid' USING ERRCODE='23514'; END IF;
  IF h.predecessor_review_id IS NOT NULL THEN
   SELECT * INTO predecessor FROM expert_review_versions WHERE (project_id,review_id,version)=(h.project_id,h.predecessor_review_id,h.predecessor_version);
   SELECT * INTO predecessor_head FROM expert_reviews WHERE (project_id,id)=(h.project_id,h.predecessor_review_id);
   IF predecessor.state IS DISTINCT FROM 'disputed' OR predecessor.decision_id IS DISTINCT FROM h.predecessor_decision_id
    OR predecessor_head.current_version IS DISTINCT FROM h.predecessor_version
    OR (predecessor_head.kind,predecessor_head.execution_id,predecessor_head.component_id) IS DISTINCT FROM (h.kind,h.execution_id,h.component_id)
    OR predecessor.expert_actor_id=NEW.expert_actor_id
    OR (predecessor.submitted_version,predecessor.inspection_version,predecessor.dispatch_receipt_id,predecessor.evidence,predecessor.condition_command)
      IS DISTINCT FROM (NEW.submitted_version,NEW.inspection_version,NEW.dispatch_receipt_id,NEW.evidence,NEW.condition_command)
    OR NOT(NEW.excluded_actor_ids @> array_append(predecessor.excluded_actor_ids,predecessor.expert_actor_id)
      AND NEW.excluded_actor_ids <@ array_append(predecessor.excluded_actor_ids,predecessor.expert_actor_id))
   THEN RAISE EXCEPTION 'expert_review_second_opinion_invalid' USING ERRCODE='23514'; END IF;
  END IF;
 ELSE
  IF p.review_id IS NULL OR NOT(
   (op.command_kind='accept' AND p.state='assigned' AND NEW.state='in_review')
   OR (op.command_kind='decide' AND p.state='in_review' AND NEW.state IN ('confirmed','corrected','false_positive'))
   OR (op.command_kind='request_evidence' AND p.state='in_review' AND NEW.state='needs_evidence' AND h.kind='inspection')
   OR (op.command_kind='dispute' AND p.state IN ('confirmed','corrected','false_positive') AND NEW.state='disputed' AND NEW.decision_id=p.decision_id)
   OR (op.command_kind='reassign' AND NEW.state='assigned' AND (
     (p.state IN ('assigned','in_review') AND NEW.expert_actor_id<>p.expert_actor_id AND NEW.evidence=p.evidence AND NEW.condition_command IS NOT DISTINCT FROM p.condition_command
       AND (NEW.submitted_version,NEW.inspection_version,NEW.dispatch_receipt_id) IS NOT DISTINCT FROM (p.submitted_version,p.inspection_version,p.dispatch_receipt_id))
     OR (p.state='needs_evidence' AND h.kind='inspection' AND NEW.submitted_version>p.submitted_version AND NEW.dispatch_receipt_id<>p.dispatch_receipt_id))))
  THEN RAISE EXCEPTION 'expert_review_transition_invalid' USING ERRCODE='23514'; END IF;
  IF NOT(NEW.excluded_actor_ids @> p.excluded_actor_ids) THEN
   RAISE EXCEPTION 'expert_review_previous_authors_required' USING ERRCODE='23514'; END IF;
  IF op.command_kind<>'reassign' AND
   (NEW.submitted_version,NEW.inspection_version,NEW.dispatch_receipt_id,NEW.expert_account_id,NEW.expert_actor_id,NEW.expert_membership_id,NEW.professional_scope,NEW.review_assignment_id,NEW.review_access_id,NEW.consumption_assignment_id,NEW.valid_from,NEW.valid_until,NEW.evidence,NEW.evidence_fingerprint,NEW.condition_command,NEW.excluded_actor_ids)
   IS DISTINCT FROM
   (p.submitted_version,p.inspection_version,p.dispatch_receipt_id,p.expert_account_id,p.expert_actor_id,p.expert_membership_id,p.professional_scope,p.review_assignment_id,p.review_access_id,p.consumption_assignment_id,p.valid_from,p.valid_until,p.evidence,p.evidence_fingerprint,p.condition_command,p.excluded_actor_ids)
  THEN RAISE EXCEPTION 'expert_review_source_changed_without_assignment' USING ERRCODE='23514'; END IF;
 END IF;
 IF op.command_kind IN ('accept','decide','request_evidence') AND
  (NEW.changed_by_account_id,NEW.changed_by_actor_id) IS DISTINCT FROM (NEW.expert_account_id,NEW.expert_actor_id)
 THEN RAISE EXCEPTION 'expert_review_assigned_expert_required' USING ERRCODE='23514'; END IF;
 IF NEW.state IN ('confirmed','corrected','false_positive','needs_evidence') AND NOT EXISTS(
  SELECT 1 FROM expert_review_decisions d WHERE (d.project_id,d.id,d.review_id,d.review_version,d.operation_id,d.outcome,d.creating_transaction)=
   (NEW.project_id,NEW.decision_id,NEW.review_id,NEW.version,NEW.operation_id,NEW.state,NEW.creating_transaction))
 THEN RAISE EXCEPTION 'expert_review_new_decision_required' USING ERRCODE='23514'; END IF;
 IF h.kind='inspection' THEN
  SELECT * INTO dispatch FROM review_dispatch_receipts WHERE (project_id,id)=(NEW.project_id,NEW.dispatch_receipt_id);
  IF NEW.condition_command IS NOT NULL OR dispatch.id IS NULL
   OR (dispatch.execution_id,dispatch.submitted_version,dispatch.review_execution_version) IS DISTINCT FROM (h.execution_id,NEW.submitted_version,NEW.inspection_version)
   OR (dispatch.review_id<>h.id AND NOT EXISTS(SELECT 1 FROM expert_review_versions pv
     WHERE (pv.project_id,pv.review_id,pv.version)=(h.project_id,h.predecessor_review_id,h.predecessor_version) AND pv.dispatch_receipt_id=dispatch.id))
  THEN RAISE EXCEPTION 'expert_review_dispatch_required' USING ERRCODE='23514'; END IF;
 ELSIF NEW.submitted_version IS NOT NULL OR NEW.inspection_version IS NOT NULL OR NEW.dispatch_receipt_id IS NOT NULL OR NEW.condition_command IS NULL THEN
  RAISE EXCEPTION 'expert_review_condition_source_invalid' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_expert_review_version AFTER INSERT ON expert_review_versions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_expert_review_version_guard();

CREATE FUNCTION ct_review_dispatch_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE v expert_review_versions%ROWTYPE; h expert_reviews%ROWTYPE; submitted inspection_execution_versions%ROWTYPE; routed inspection_execution_versions%ROWTYPE;
BEGIN
 SELECT * INTO v FROM expert_review_versions WHERE (project_id,review_id,version)=(NEW.project_id,NEW.review_id,NEW.review_version);
 SELECT * INTO h FROM expert_reviews WHERE (project_id,id)=(NEW.project_id,NEW.review_id);
 SELECT * INTO submitted FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version);
 SELECT * INTO routed FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.review_execution_version);
 IF v.state IS DISTINCT FROM 'assigned' OR h.kind IS DISTINCT FROM 'inspection' OR h.execution_id IS DISTINCT FROM NEW.execution_id
  OR (v.dispatch_receipt_id,v.submitted_version,v.inspection_version,v.operation_id,v.creating_transaction) IS DISTINCT FROM
     (NEW.id,NEW.submitted_version,NEW.review_execution_version,NEW.operation_id,NEW.creating_transaction)
  OR submitted.state IS DISTINCT FROM 'submitted' OR routed.state IS DISTINCT FROM 'awaiting_review'
  OR routed.creating_transaction IS DISTINCT FROM NEW.creating_transaction
  OR (routed.assignee_account_id,routed.assignee_actor_id,routed.assignee_membership_id,routed.assignment_grant_id,routed.access_grant_id)
     IS DISTINCT FROM (submitted.assignee_account_id,submitted.assignee_actor_id,submitted.assignee_membership_id,submitted.assignment_grant_id,submitted.access_grant_id)
  OR (routed.changed_by_account_id,routed.changed_by_membership_id,routed.changed_by_authorization_version,routed.reason)
     IS DISTINCT FROM (v.changed_by_account_id,v.changed_by_membership_id,v.changed_by_authorization_version,v.reason)
  OR NOT EXISTS(SELECT 1 FROM expert_review_operations o WHERE (o.project_id,o.id)=(NEW.project_id,NEW.operation_id) AND o.command_kind IN ('assign_inspection','reassign'))
 THEN RAISE EXCEPTION 'review_dispatch_receipt_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_review_dispatch AFTER INSERT ON review_dispatch_receipts
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_review_dispatch_guard();

CREATE FUNCTION ct_expert_review_decision_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE v expert_review_versions%ROWTYPE; h expert_reviews%ROWTYPE; item jsonb; input uuid; action text; missing jsonb;
BEGIN
 SELECT * INTO v FROM expert_review_versions WHERE (project_id,review_id,version)=(NEW.project_id,NEW.review_id,NEW.review_version);
 SELECT * INTO h FROM expert_reviews WHERE (project_id,id)=(NEW.project_id,NEW.review_id);
 action=CASE NEW.outcome WHEN 'needs_evidence' THEN 'review.evidence.request' ELSE 'review.decide' END;
 IF v.review_id IS NULL OR
  (v.decision_id,v.state,v.operation_id,v.expert_account_id,v.expert_actor_id,v.professional_scope,v.review_assignment_id,v.consumption_assignment_id,v.evidence_fingerprint,v.valid_until,v.reason,v.creating_transaction)
  IS DISTINCT FROM
  (NEW.id,NEW.outcome,NEW.operation_id,NEW.expert_account_id,NEW.expert_actor_id,NEW.professional_scope,NEW.review_assignment_id,NEW.consumption_assignment_id,NEW.evidence_fingerprint,NEW.valid_until,NEW.reason,NEW.creating_transaction)
  OR NEW.valid_from<v.valid_from
  OR (v.changed_by_account_id,v.changed_by_actor_id) IS DISTINCT FROM (NEW.expert_account_id,NEW.expert_actor_id)
  OR NEW.expert_actor_id=ANY(v.excluded_actor_ids)
  OR NOT(NEW.authorization_input_ids @> ARRAY[NEW.review_assignment_id,NEW.consumption_assignment_id])
 THEN RAISE EXCEPTION 'expert_review_decision_binding_invalid' USING ERRCODE='23514'; END IF;
 FOREACH input IN ARRAY NEW.authorization_input_ids LOOP
  IF NOT EXISTS(SELECT 1 FROM professional_qualifications q WHERE q.id=input AND q.actor_subject_id=NEW.expert_actor_id)
   AND NOT EXISTS(SELECT 1 FROM project_appointments a WHERE a.id=input AND a.project_id=NEW.project_id AND a.actor_subject_id=NEW.expert_actor_id)
   AND NOT EXISTS(SELECT 1 FROM resource_authorizations g WHERE g.id=input AND g.project_id=NEW.project_id AND (g.kind='data_use' OR g.account_id=NEW.expert_account_id))
  THEN RAISE EXCEPTION 'expert_review_authorization_reference_invalid' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF NOT EXISTS(SELECT 1 FROM professional_qualifications q JOIN project_appointments a ON a.qualification_id=q.id AND a.actor_subject_id=q.actor_subject_id
   WHERE q.id=ANY(NEW.authorization_input_ids) AND a.id=ANY(NEW.authorization_input_ids)
    AND q.actor_subject_id=NEW.expert_actor_id AND a.project_id=NEW.project_id
    AND q.verification_status='verified' AND a.verification_status='verified'
    AND NEW.professional_scope=ANY(q.scope_codes) AND NEW.professional_scope=ANY(a.scope_codes) AND action=ANY(a.allowed_actions)
    AND q.valid_from<=NEW.created_at AND NEW.created_at<q.valid_until AND a.valid_from<=NEW.created_at AND NEW.created_at<a.valid_until
    AND (q.revoked_at IS NULL OR q.revoked_at>NEW.created_at) AND (a.revoked_at IS NULL OR a.revoked_at>NEW.created_at))
 THEN RAISE EXCEPTION 'expert_review_qualification_reference_required' USING ERRCODE='23514'; END IF;
 IF NEW.outcome='needs_evidence' THEN
  IF h.kind<>'inspection' THEN RAISE EXCEPTION 'expert_review_supplement_requires_inspection' USING ERRCODE='23514'; END IF;
  FOR item IN SELECT * FROM jsonb_array_elements(NEW.missing_items) LOOP
   IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR (SELECT count(*) FROM jsonb_object_keys(item))<>2
    OR NOT(item ?& ARRAY['point_id','requirement']) OR jsonb_typeof(item->'requirement') IS DISTINCT FROM 'string'
    OR length(item->>'requirement') NOT BETWEEN 1 AND 400 OR btrim(item->>'requirement')=''
    OR NOT EXISTS(SELECT 1 FROM inspection_submission_items i WHERE (i.project_id,i.execution_id,i.execution_version)=(NEW.project_id,h.execution_id,v.submitted_version) AND i.point_id::text=item->>'point_id')
   THEN RAISE EXCEPTION 'expert_review_missing_item_invalid' USING ERRCODE='23514'; END IF;
  END LOOP;
  IF (SELECT count(DISTINCT x->>'point_id') FROM jsonb_array_elements(NEW.missing_items) x)<>jsonb_array_length(NEW.missing_items)
  THEN RAISE EXCEPTION 'expert_review_missing_item_duplicate' USING ERRCODE='23514'; END IF;
  SELECT jsonb_agg((x->>'point_id')||': '||(x->>'requirement') ORDER BY ord) INTO missing FROM jsonb_array_elements(NEW.missing_items) WITH ORDINALITY t(x,ord);
  IF NOT EXISTS(SELECT 1 FROM inspection_supplement_receipts r WHERE
   (r.project_id,r.execution_id,r.submitted_version,r.review_version,r.returned_version,r.request_record_id,r.request_record_version,r.review_assignment_id,r.expert_account_id,r.expert_actor_id,r.creating_transaction)
   =(NEW.project_id,h.execution_id,v.submitted_version,v.inspection_version,v.inspection_version+1,NEW.id,NEW.review_version,NEW.consumption_assignment_id,NEW.expert_account_id,NEW.expert_actor_id,NEW.creating_transaction)
    AND r.payload->'missing_items'=missing AND r.payload->>'authority_reason'=NEW.reason)
  THEN RAISE EXCEPTION 'expert_review_supplement_atomicity_required' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_expert_review_decision AFTER INSERT ON expert_review_decisions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_expert_review_decision_guard();

CREATE FUNCTION ct_expert_review_operation_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE v expert_review_versions%ROWTYPE; h expert_reviews%ROWTYPE; expected jsonb; execution_version bigint;
BEGIN
 IF TG_TABLE_NAME='expert_review_replays' THEN
  IF NOT EXISTS(SELECT 1 FROM expert_review_operations o WHERE (o.project_id,o.id,o.account_id,o.actor_subject_id)=(NEW.project_id,NEW.operation_id,NEW.account_id,NEW.actor_subject_id))
  THEN RAISE EXCEPTION 'expert_review_replay_identity_invalid' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 SELECT * INTO v FROM expert_review_versions WHERE (project_id,review_id,version)=(NEW.project_id,NEW.review_id,NEW.review_version);
 SELECT * INTO h FROM expert_reviews WHERE (project_id,id)=(NEW.project_id,NEW.review_id);
 IF v.review_id IS NULL OR (v.operation_id,v.changed_by_account_id,v.changed_by_actor_id,v.reason,v.creating_transaction) IS DISTINCT FROM (NEW.id,NEW.account_id,NEW.actor_subject_id,NEW.reason,NEW.creating_transaction)
  OR NEW.target_id IS DISTINCT FROM (CASE NEW.command_kind WHEN 'assign_inspection' THEN h.execution_id WHEN 'assign_condition' THEN h.component_id WHEN 'second_opinion' THEN h.predecessor_review_id ELSE h.id END)
 THEN RAISE EXCEPTION 'expert_review_operation_binding_invalid' USING ERRCODE='23514'; END IF;
 IF h.kind='inspection' THEN
  SELECT current_version INTO execution_version FROM inspection_executions WHERE (project_id,id)=(NEW.project_id,h.execution_id);
  IF NEW.command_kind='request_evidence' AND execution_version IS DISTINCT FROM v.inspection_version+1
  THEN RAISE EXCEPTION 'expert_review_operation_execution_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 expected=jsonb_build_object('operation_id',NEW.id,'state','succeeded','result',jsonb_build_object(
   'project_id',NEW.project_id,'review_id',NEW.review_id,'version',NEW.review_version::text,'state',v.state,'decision_id',v.decision_id,
   'execution_id',h.execution_id,'execution_version',execution_version::text,'relationship_applied',false));
 IF NEW.result IS DISTINCT FROM expected THEN RAISE EXCEPTION 'expert_review_operation_result_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER validate_expert_review_operation AFTER INSERT ON expert_review_operations
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_expert_review_operation_guard();
CREATE TRIGGER validate_expert_review_replay BEFORE INSERT ON expert_review_replays
 FOR EACH ROW EXECUTE FUNCTION ct_expert_review_operation_guard();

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
     OR (previous_state='submitted' AND NEW.state='awaiting_review' AND (EXISTS(
       SELECT 1 FROM inspection_supplement_receipts r WHERE (r.project_id,r.execution_id,r.submitted_version,r.review_version)=(NEW.project_id,NEW.execution_id,NEW.version-1,NEW.version) AND r.creating_transaction=NEW.creating_transaction) OR EXISTS(
       SELECT 1 FROM review_dispatch_receipts r WHERE (r.project_id,r.execution_id,r.submitted_version,r.review_execution_version)=(NEW.project_id,NEW.execution_id,NEW.version-1,NEW.version) AND r.creating_transaction=NEW.creating_transaction)))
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

CREATE OR REPLACE FUNCTION ct_inspection_supplement_receipt_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE submitted inspection_execution_versions%ROWTYPE; review inspection_execution_versions%ROWTYPE; returned inspection_execution_versions%ROWTYPE; items jsonb;
BEGIN
 SELECT * INTO submitted FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version);
 SELECT * INTO review FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.review_version);
 SELECT * INTO returned FROM inspection_execution_versions WHERE (project_id,execution_id,version)=(NEW.project_id,NEW.execution_id,NEW.returned_version);
 IF submitted.state IS DISTINCT FROM 'submitted' OR review.state IS DISTINCT FROM 'awaiting_review' OR returned.state IS DISTINCT FROM 'needs_supplement'
  OR returned.creating_transaction IS DISTINCT FROM NEW.creating_transaction
  OR ((review.creating_transaction IS DISTINCT FROM NEW.creating_transaction OR EXISTS(
    SELECT 1 FROM review_dispatch_receipts r WHERE (r.project_id,r.execution_id,r.submitted_version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version))) AND NOT EXISTS(
    SELECT 1 FROM review_dispatch_receipts dispatch
    JOIN expert_reviews h ON h.project_id=dispatch.project_id AND h.execution_id=dispatch.execution_id
    JOIN expert_review_versions v ON (v.project_id,v.review_id,v.version)=(h.project_id,h.id,h.current_version)
    JOIN expert_review_decisions d ON (d.project_id,d.id)=(v.project_id,v.decision_id)
    WHERE (dispatch.project_id,dispatch.execution_id,dispatch.submitted_version,dispatch.review_execution_version)=(NEW.project_id,NEW.execution_id,NEW.submitted_version,NEW.review_version)
     AND v.dispatch_receipt_id=dispatch.id AND v.state='needs_evidence' AND d.outcome='needs_evidence'
     AND (NEW.valid_from,NEW.valid_until)=(d.valid_from,d.valid_until)
     AND NEW.source_reference='expert-review:'||h.id::text||'/decision:'||d.id::text
     AND NEW.payload->'authority_record'->>'request_record_id'=d.id::text
     AND NEW.payload->'authority_record'->>'request_record_version'=d.review_version::text
     AND NEW.payload->'authority_record'->>'review_assignment_id'=d.consumption_assignment_id::text
     AND NEW.payload->'authority_record'->>'expert_account_id'=d.expert_account_id::text
     AND NEW.payload->'authority_record'->>'expert_actor_id'=d.expert_actor_id::text
     AND NEW.payload->'authority_record'->>'professional_scope'=d.professional_scope
     AND NEW.payload->'authority_record'->>'source_reference'=NEW.source_reference
     AND NEW.payload->'authority_record'->'missing_items'=NEW.payload->'missing_items'
     AND NEW.payload->'authority_record'->'revoked'='false'::jsonb
     AND (NEW.payload->'authority_record'->>'valid_from')::timestamptz=d.valid_from
     AND (NEW.payload->'authority_record'->>'valid_until')::timestamptz=d.valid_until
     AND NEW.payload->'authority_record'->'proposal'->>'project_id'=NEW.project_id::text
     AND NEW.payload->'authority_record'->'proposal'->>'execution_id'=NEW.execution_id::text
     AND NEW.payload->'authority_record'->'proposal'->>'submitted_version'=NEW.submitted_version::text
     AND NEW.payload->'authority_record'->'proposal'->'submitted_items'=v.evidence->'return_proposal'->'submitted_items'
     AND NEW.payload->'authority_record'->'proposal'->'author_actor_ids'=v.evidence->'return_proposal'->'author_actor_ids'
     AND (d.id,d.review_version,d.consumption_assignment_id,d.expert_account_id,d.expert_actor_id,d.creating_transaction,v.creating_transaction)
       =(NEW.request_record_id,NEW.request_record_version,NEW.review_assignment_id,NEW.expert_account_id,NEW.expert_actor_id,NEW.creating_transaction,NEW.creating_transaction)))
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
