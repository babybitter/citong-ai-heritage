-- T036: no real credentials, qualifications, appointments or permissions are seeded.
ALTER TABLE membership_authorization_versions DROP CONSTRAINT ck_membership_explicit_actions;
ALTER TABLE membership_authorization_versions ADD CONSTRAINT ck_membership_explicit_actions
  CHECK (ct_unique_known_values(explicit_actions,
  ARRAY['capture.execute','evidence.download','evidence.export','asset.maintain','sop.draft','sop.publish','knowledge.publish','report.draft','report.publish'],true));

CREATE TABLE professional_qualifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
  verification_status text NOT NULL DEFAULT 'pending' CHECK (verification_status IN ('pending','verified','rejected')),
  scope_codes text[] NOT NULL DEFAULT ARRAY[]::text[] CHECK (array_position(scope_codes,NULL) IS NULL),
  proof_reference text,
  verified_by_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
  valid_from timestamptz,
  valid_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at timestamptz,
  supersedes_id uuid,
  UNIQUE (actor_subject_id,id),
  FOREIGN KEY (actor_subject_id,supersedes_id) REFERENCES professional_qualifications(actor_subject_id,id) ON DELETE RESTRICT,
  CHECK (revoked_at IS NULL OR revoked_at >= created_at),
  CHECK (verification_status <> 'verified' OR (
    proof_reference IS NOT NULL AND length(trim(proof_reference)) > 0
    AND verified_by_account_id IS NOT NULL AND valid_from IS NOT NULL
    AND valid_until IS NOT NULL AND valid_from < valid_until AND cardinality(scope_codes) > 0
  ))
);

CREATE TABLE project_appointments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
  actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
  qualification_id uuid NOT NULL,
  verification_status text NOT NULL DEFAULT 'pending' CHECK (verification_status IN ('pending','verified','rejected')),
  scope_codes text[] NOT NULL DEFAULT ARRAY[]::text[] CHECK (array_position(scope_codes,NULL) IS NULL),
  allowed_actions text[] NOT NULL DEFAULT ARRAY[]::text[],
  proof_reference text,
  verified_by_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
  valid_from timestamptz,
  valid_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at timestamptz,
  supersedes_id uuid,
  UNIQUE (project_id,id),
  FOREIGN KEY (actor_subject_id,qualification_id) REFERENCES professional_qualifications(actor_subject_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (project_id,supersedes_id) REFERENCES project_appointments(project_id,id) ON DELETE RESTRICT,
  CHECK (ct_unique_known_values(allowed_actions, ARRAY['review.accept','review.evidence.request','review.decide','followup.close.professional','sop.review','knowledge.review','report.review'],true)),
  CHECK (revoked_at IS NULL OR revoked_at >= created_at),
  CHECK (verification_status <> 'verified' OR (
    proof_reference IS NOT NULL AND length(trim(proof_reference)) > 0
    AND verified_by_account_id IS NOT NULL AND valid_from IS NOT NULL
    AND valid_until IS NOT NULL AND valid_from < valid_until
    AND cardinality(scope_codes) > 0 AND cardinality(allowed_actions) > 0
  ))
);

CREATE TABLE resource_authorizations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
  kind text NOT NULL CHECK (kind IN ('assignment','access_scope','data_use','service_scope')),
  membership_id uuid,
  account_id uuid,
  resource_type text NOT NULL CHECK (resource_type ~ '^[a-z][a-z0-9_]{0,31}$'),
  resource_id uuid NOT NULL,
  verification_status text NOT NULL DEFAULT 'pending' CHECK (verification_status IN ('pending','verified','rejected')),
  allowed_actions text[] NOT NULL DEFAULT ARRAY[]::text[],
  data_classes text[] NOT NULL DEFAULT ARRAY[]::text[],
  allowed_purposes text[] NOT NULL DEFAULT ARRAY[]::text[],
  proof_reference text,
  verified_by_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
  valid_from timestamptz,
  valid_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at timestamptz,
  supersedes_id uuid,
  UNIQUE (project_id,id),
  FOREIGN KEY (project_id,membership_id,account_id) REFERENCES project_memberships(project_id,id,account_id) ON DELETE RESTRICT,
  FOREIGN KEY (project_id,supersedes_id) REFERENCES resource_authorizations(project_id,id) ON DELETE RESTRICT,
  CHECK ((kind='data_use' AND membership_id IS NULL AND account_id IS NULL)
      OR (kind<>'data_use' AND membership_id IS NOT NULL AND account_id IS NOT NULL)),
  CHECK (resource_type <> 'project' OR resource_id=project_id),
  CHECK (ct_unique_known_values(allowed_actions, ARRAY['asset.read','asset.maintain','task.read','capture.execute','observation.submit','observation.supplement','followup.feedback','evidence.read','evidence.redacted.read','evidence.history.read','evidence.download','evidence.export','analysis.request','suggestion.read','review.accept','review.evidence.request','review.decide','followup.close.administrative','followup.close.professional','sop.draft','sop.review','sop.publish','knowledge.draft','knowledge.search','knowledge.test','knowledge.review','knowledge.publish','report.draft','report.draft.read','report.review','report.publish','report.published.read','statistics.read','notification.read'],true)),
  CHECK (ct_unique_known_values(data_classes, ARRAY['metadata','redacted','restricted'],true)),
  CHECK (ct_unique_known_values(allowed_purposes, ARRAY['inspection','review','download','export','analysis','report','knowledge','training','public','third_party'],true)),
  CHECK (revoked_at IS NULL OR revoked_at >= created_at),
  CHECK (verification_status <> 'verified' OR (
    proof_reference IS NOT NULL AND length(trim(proof_reference)) > 0
    AND verified_by_account_id IS NOT NULL AND valid_from IS NOT NULL
    AND valid_until IS NOT NULL AND valid_from < valid_until
    AND cardinality(allowed_actions) > 0 AND cardinality(data_classes) > 0
    AND (kind <> 'data_use' OR cardinality(allowed_purposes) > 0)
  ))
);
CREATE INDEX ix_resource_authorizations_scope ON resource_authorizations(project_id,membership_id,resource_type,resource_id);

CREATE TABLE service_credentials (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  token_digest text NOT NULL UNIQUE CHECK (token_digest ~ '^[a-f0-9]{64}$'),
  valid_from timestamptz NOT NULL,
  valid_until timestamptz NOT NULL CHECK (valid_until > valid_from),
  issued_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  reason text NOT NULL CHECK (length(trim(reason))>0),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at timestamptz CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

CREATE TABLE authorization_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  request_id uuid NOT NULL,
  actor_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
  service_account_id uuid REFERENCES accounts(id) ON DELETE RESTRICT,
  project_id uuid REFERENCES projects(id) ON DELETE RESTRICT,
  action text NOT NULL CHECK (action ~ '^[a-z][a-z_.]{0,63}$'),
  outcome text NOT NULL CHECK (outcome IN ('allow','deny')),
  reason_code text NOT NULL CHECK (reason_code ~ '^[A-Z][A-Z_]{0,63}$'),
  resource_id uuid,
  decision_context jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(decision_context)='array'),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_authorization_events_request ON authorization_events(request_id);

CREATE FUNCTION ct_authorization_input_revoke_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN
    RAISE EXCEPTION 'authorization_input_history_is_immutable' USING ERRCODE='23514';
  END IF;
  IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
     OR (to_jsonb(NEW)-'revoked_at') <> (to_jsonb(OLD)-'revoked_at') THEN
    RAISE EXCEPTION 'authorization_input_can_only_be_revoked_once' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER keep_qualification_record BEFORE UPDATE OR DELETE ON professional_qualifications FOR EACH ROW EXECUTE FUNCTION ct_authorization_input_revoke_only();
CREATE TRIGGER keep_appointment_record BEFORE UPDATE OR DELETE ON project_appointments FOR EACH ROW EXECUTE FUNCTION ct_authorization_input_revoke_only();
CREATE TRIGGER keep_resource_authorization BEFORE UPDATE OR DELETE ON resource_authorizations FOR EACH ROW EXECUTE FUNCTION ct_authorization_input_revoke_only();
CREATE TRIGGER keep_service_credential BEFORE UPDATE OR DELETE ON service_credentials FOR EACH ROW EXECUTE FUNCTION ct_authorization_input_revoke_only();

CREATE FUNCTION ct_authorization_event_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'authorization_event_is_immutable' USING ERRCODE='23514';
END;
$$;
CREATE TRIGGER keep_authorization_event BEFORE UPDATE OR DELETE ON authorization_events FOR EACH ROW EXECUTE FUNCTION ct_authorization_event_immutable();
