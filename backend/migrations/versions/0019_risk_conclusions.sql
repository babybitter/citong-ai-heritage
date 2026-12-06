CREATE TABLE human_risk_opinions (
 project_id uuid NOT NULL, decision_id uuid NOT NULL, observation_id uuid NOT NULL, observation_version bigint NOT NULL,
 snapshot_id uuid NOT NULL, candidate_id uuid, assessment text NOT NULL CHECK(assessment IN ('undetermined','needs_retest','confirmed_issue','false_positive')),
 risk_opinion text NOT NULL CHECK(length(btrim(risk_opinion)) BETWEEN 1 AND 2000),
 basis text NOT NULL CHECK(length(btrim(basis)) BETWEEN 1 AND 2000),
 change_description text CHECK(length(btrim(change_description)) BETWEEN 1 AND 2000),
 PRIMARY KEY(project_id,decision_id,observation_id,observation_version),
 FOREIGN KEY(project_id,decision_id) REFERENCES expert_review_decisions(project_id,id),
 FOREIGN KEY(project_id,observation_id,observation_version,snapshot_id) REFERENCES observation_versions(project_id,observation_id,version,evidence_snapshot_id),
 FOREIGN KEY(project_id,candidate_id) REFERENCES observation_candidates(project_id,id)
);
CREATE FUNCTION ct_human_risk_source() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF NOT EXISTS(
   SELECT 1 FROM expert_review_decisions d
   JOIN expert_review_versions v ON (v.project_id,v.review_id,v.version,v.decision_id)=(d.project_id,d.review_id,d.review_version,d.id)
   JOIN actor_subjects a ON a.id=d.expert_actor_id AND a.subject_kind='person'
   WHERE d.project_id=NEW.project_id AND d.id=NEW.decision_id AND d.creating_transaction=txid_current()
   AND (d.outcome='false_positive')=(NEW.assessment='false_positive')
   AND EXISTS(SELECT 1 FROM jsonb_array_elements(v.evidence->'observations') s WHERE
      s->>'observation_id'=NEW.observation_id::text AND s->>'version'=NEW.observation_version::text AND s->>'snapshot_id'=NEW.snapshot_id::text)
 ) OR (NEW.candidate_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM observation_candidates c WHERE
 (c.project_id,c.id,c.observation_id,c.observation_version)=(NEW.project_id,NEW.candidate_id,NEW.observation_id,NEW.observation_version)))
 THEN RAISE EXCEPTION 'human_risk_requires_exact_current_signed_source' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER human_risk_source BEFORE INSERT ON human_risk_opinions FOR EACH ROW EXECUTE FUNCTION ct_human_risk_source();
CREATE INDEX ix_human_risk_source ON human_risk_opinions(project_id,observation_id,observation_version);

CREATE TABLE risk_model_runs (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, observation_id uuid NOT NULL, observation_version bigint NOT NULL,
 snapshot_id uuid NOT NULL, run_key text NOT NULL CHECK(length(btrim(run_key)) BETWEEN 1 AND 160),
 model_name text NOT NULL CHECK(length(btrim(model_name)) BETWEEN 1 AND 160), model_version text NOT NULL CHECK(length(btrim(model_version)) BETWEEN 1 AND 160),
 run_state text NOT NULL CHECK(run_state IN ('completed','failed','inconclusive')),
 input_quality text NOT NULL CHECK(input_quality IN ('unknown','usable','insufficient')),
 result_file_id uuid, candidate_ids uuid[] NOT NULL CHECK(cardinality(candidate_ids)<=200), failure_reason text CHECK(length(btrim(failure_reason)) BETWEEN 1 AND 2000),
 service_account_id uuid NOT NULL REFERENCES accounts(id), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,run_key),
 FOREIGN KEY(project_id,observation_id,observation_version,snapshot_id) REFERENCES observation_versions(project_id,observation_id,version,evidence_snapshot_id),
 FOREIGN KEY(project_id,result_file_id) REFERENCES evidence_files(project_id,id),
 CHECK((run_state='failed' AND result_file_id IS NULL AND cardinality(candidate_ids)=0 AND failure_reason IS NOT NULL)
    OR (run_state IN ('completed','inconclusive') AND result_file_id IS NOT NULL AND failure_reason IS NULL))
);
CREATE INDEX ix_risk_model_source ON risk_model_runs(project_id,observation_id,observation_version,created_at);
CREATE FUNCTION ct_risk_model_source() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id
 JOIN project_memberships m ON m.account_id=a.id JOIN projects p ON p.id=m.project_id JOIN organizations org ON org.id=p.organization_id
 WHERE a.id=NEW.service_account_id AND s.subject_kind='service' AND a.status='active' AND s.status='active'
 AND m.project_id=NEW.project_id AND m.status='active' AND p.status='active' AND org.status='active')
 OR (NEW.result_file_id IS NOT NULL AND NOT EXISTS(
  SELECT 1 FROM evidence_files f WHERE f.project_id=NEW.project_id AND f.id=NEW.result_file_id AND f.file_kind='model_output'
  AND f.byte_state IN ('local_bytes_verified','storage_confirmed') AND f.model_run->>'run_id'=NEW.run_key
  AND f.model_run->>'model'=NEW.model_name AND f.model_run->>'version'=NEW.model_version
  AND EXISTS(SELECT 1 FROM evidence_file_inputs i WHERE (i.project_id,i.output_file_id)=(f.project_id,f.id))
  AND NOT EXISTS(SELECT 1 FROM evidence_file_inputs i WHERE (i.project_id,i.output_file_id)=(f.project_id,f.id) AND NOT EXISTS(
   SELECT 1 FROM evidence_snapshot_files sf WHERE (sf.project_id,sf.snapshot_id,sf.file_id)=(f.project_id,NEW.snapshot_id,i.input_file_id)))))
 OR (SELECT count(DISTINCT c.id) FROM unnest(NEW.candidate_ids) k JOIN observation_candidates c ON c.id=k
  WHERE (c.project_id,c.observation_id,c.observation_version)=(NEW.project_id,NEW.observation_id,NEW.observation_version)
   AND c.origin_kind='model' AND c.model_reference=NEW.run_key)<>cardinality(NEW.candidate_ids)
 OR EXISTS(SELECT 1 FROM observation_candidates c WHERE (c.project_id,c.observation_id,c.observation_version)=(NEW.project_id,NEW.observation_id,NEW.observation_version)
   AND c.origin_kind='model' AND c.model_reference=NEW.run_key AND NOT(c.id=ANY(NEW.candidate_ids)))
 THEN RAISE EXCEPTION 'risk_model_source_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER risk_model_source BEFORE INSERT ON risk_model_runs FOR EACH ROW EXECUTE FUNCTION ct_risk_model_source();
CREATE TRIGGER immutable_human_risk BEFORE UPDATE OR DELETE ON human_risk_opinions FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_model_risk BEFORE UPDATE OR DELETE ON risk_model_runs FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER keep_human_risk BEFORE TRUNCATE ON human_risk_opinions FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER keep_model_risk BEFORE TRUNCATE ON risk_model_runs FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history();
