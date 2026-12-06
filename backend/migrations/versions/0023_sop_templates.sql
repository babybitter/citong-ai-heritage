CREATE TABLE sop_templates (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id), current_version bigint NOT NULL CHECK(current_version>0),
 UNIQUE(project_id,id)
);
CREATE TABLE sop_template_definitions (
 project_id uuid NOT NULL,template_id uuid NOT NULL,revision bigint NOT NULL CHECK(revision>0),definition jsonb NOT NULL,
 content_digest text NOT NULL CHECK(content_digest ~ '^[a-f0-9]{64}$'), author_account_id uuid NOT NULL REFERENCES accounts(id),author_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 PRIMARY KEY(project_id,template_id,revision),FOREIGN KEY(project_id,template_id) REFERENCES sop_templates(project_id,id),
 CHECK(jsonb_typeof(definition)='object' AND octet_length(definition::text)<=524288)
);
CREATE TABLE sop_template_events (
 id uuid PRIMARY KEY, project_id uuid NOT NULL,template_id uuid NOT NULL,version bigint NOT NULL CHECK(version>0),revision bigint NOT NULL,active_revision bigint,
 action text NOT NULL CHECK(action IN ('create','save','submit','approve','return','publish','disable')),
 state text NOT NULL CHECK(state IN ('draft','in_review','reviewed','published','disabled')), approval_event_id uuid REFERENCES sop_template_events(id),
 account_id uuid NOT NULL REFERENCES accounts(id),actor_id uuid NOT NULL REFERENCES actor_subjects(id),membership_id uuid NOT NULL,
 authorization_version bigint NOT NULL, authorization_input_ids uuid[] NOT NULL,request_id uuid NOT NULL,
 reason text NOT NULL CHECK(length(btrim(reason)) BETWEEN 1 AND 2000),impact_scope text NOT NULL CHECK(length(btrim(impact_scope)) BETWEEN 1 AND 2000),
 affected_bindings bigint NOT NULL CHECK(affected_bindings>=0),key_digest text NOT NULL CHECK(length(key_digest)=64),fingerprint text NOT NULL CHECK(length(fingerprint)=64),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,template_id,version),UNIQUE(project_id,account_id,actor_id,key_digest),
 FOREIGN KEY(project_id,template_id,revision) REFERENCES sop_template_definitions(project_id,template_id,revision),
 FOREIGN KEY(project_id,template_id,active_revision) REFERENCES sop_template_definitions(project_id,template_id,revision),
 FOREIGN KEY(project_id,membership_id,account_id) REFERENCES project_memberships(project_id,id,account_id)
);
ALTER TABLE sop_templates ADD CONSTRAINT sop_head_event FOREIGN KEY(project_id,id,current_version) REFERENCES sop_template_events(project_id,template_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE sop_instance_bindings (
 project_id uuid NOT NULL,instance_id uuid NOT NULL,template_id uuid NOT NULL,revision bigint NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(project_id,instance_id),
 FOREIGN KEY(project_id,template_id,revision) REFERENCES sop_template_definitions(project_id,template_id,revision)
);
CREATE FUNCTION ct_sop_head() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF TG_OP='DELETE' OR (TG_OP='INSERT' AND NEW.current_version<>1) OR
   (TG_OP='UPDATE' AND ((NEW.id,NEW.project_id) IS DISTINCT FROM (OLD.id,OLD.project_id) OR NEW.current_version<>OLD.current_version+1))
 THEN RAISE EXCEPTION 'sop_head_transition_invalid' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER sop_head BEFORE INSERT OR UPDATE OR DELETE ON sop_templates FOR EACH ROW EXECUTE FUNCTION ct_sop_head();
CREATE FUNCTION ct_sop_event() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE prior sop_template_events%ROWTYPE; content sop_template_definitions%ROWTYPE; approved sop_template_events%ROWTYPE;
BEGIN
 SELECT * INTO content FROM sop_template_definitions WHERE (project_id,template_id,revision)=(NEW.project_id,NEW.template_id,NEW.revision);
 IF NOT EXISTS(SELECT 1 FROM accounts a JOIN actor_subjects s ON s.id=a.actor_subject_id WHERE a.id=NEW.account_id AND s.id=NEW.actor_id AND s.subject_kind='person')
 OR NOT EXISTS(SELECT 1 FROM sop_templates h WHERE (h.project_id,h.id,h.current_version)=(NEW.project_id,NEW.template_id,NEW.version))
 THEN RAISE EXCEPTION 'sop_event_source_invalid' USING ERRCODE='23514'; END IF;
 IF NEW.action IN ('create','save') AND (content.creating_transaction<>txid_current() OR (content.author_account_id,content.author_actor_id) IS DISTINCT FROM (NEW.account_id,NEW.actor_id)) THEN RAISE EXCEPTION 'sop_content_author_invalid' USING ERRCODE='23514'; END IF;
 IF NEW.version=1 THEN
  IF (NEW.action,NEW.state,NEW.revision) IS DISTINCT FROM ('create','draft',1::bigint) OR NEW.active_revision IS NOT NULL OR NEW.approval_event_id IS NOT NULL THEN RAISE EXCEPTION 'sop_creation_invalid' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT * INTO prior FROM sop_template_events WHERE (project_id,template_id,version)=(NEW.project_id,NEW.template_id,NEW.version-1);
  IF prior.id IS NULL OR NOT (
   (NEW.action='save' AND prior.state IN ('draft','reviewed','published','disabled') AND NEW.state='draft' AND NEW.revision=prior.revision+1)
   OR (NEW.action='submit' AND prior.state='draft' AND NEW.state='in_review')
   OR (NEW.action='approve' AND prior.state='in_review' AND NEW.state='reviewed')
   OR (NEW.action='return' AND prior.state='in_review' AND NEW.state='draft')
   OR (NEW.action='publish' AND prior.state='reviewed' AND NEW.state='published' AND NEW.active_revision=NEW.revision AND NEW.approval_event_id=COALESCE(prior.approval_event_id,prior.id))
   OR (NEW.action='disable' AND prior.active_revision IS NOT NULL AND NEW.active_revision IS NULL AND NEW.state=CASE WHEN prior.state='published' THEN 'disabled' ELSE prior.state END))
   OR (NEW.action<>'save' AND NEW.revision<>prior.revision)
   OR (NEW.action NOT IN ('publish','disable') AND NEW.active_revision IS DISTINCT FROM prior.active_revision)
  THEN RAISE EXCEPTION 'sop_transition_invalid' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.action IN ('approve','return') AND EXISTS(SELECT 1 FROM sop_template_definitions d WHERE d.project_id=NEW.project_id AND d.template_id=NEW.template_id AND d.revision<=NEW.revision AND d.author_actor_id=NEW.actor_id)
 THEN RAISE EXCEPTION 'sop_independent_review_required' USING ERRCODE='23514'; END IF;
 IF NEW.action IN ('approve','return') AND NOT EXISTS(
   SELECT 1 FROM professional_qualifications q JOIN project_appointments a ON a.qualification_id=q.id AND a.actor_subject_id=q.actor_subject_id
   JOIN project_memberships m ON m.id=NEW.membership_id AND m.project_id=NEW.project_id AND m.account_id=NEW.account_id
   JOIN membership_authorization_versions v ON (v.project_id,v.membership_id,v.version)=(m.project_id,m.id,m.authorization_version)
   JOIN resource_authorizations g ON g.project_id=m.project_id AND g.membership_id=m.id AND g.account_id=m.account_id
   WHERE q.actor_subject_id=NEW.actor_id AND a.project_id=NEW.project_id AND q.id=ANY(NEW.authorization_input_ids)
   AND a.id=ANY(NEW.authorization_input_ids) AND g.id=ANY(NEW.authorization_input_ids) AND g.kind='assignment'
   AND ((g.resource_type='sop_template' AND g.resource_id=NEW.template_id) OR (g.resource_type='project' AND g.resource_id=NEW.project_id))
   AND m.status='active' AND v.version=NEW.authorization_version AND 'EXPERT'=ANY(v.role_codes)
   AND q.verification_status='verified' AND a.verification_status='verified' AND g.verification_status='verified'
   AND q.revoked_at IS NULL AND a.revoked_at IS NULL AND g.revoked_at IS NULL
   AND q.valid_from<=clock_timestamp() AND a.valid_from<=clock_timestamp() AND g.valid_from<=clock_timestamp()
   AND q.valid_until>clock_timestamp() AND a.valid_until>clock_timestamp() AND g.valid_until>clock_timestamp()
   AND (content.definition->>'professional_scope')=ANY(q.scope_codes) AND (content.definition->>'professional_scope')=ANY(a.scope_codes)
   AND 'sop.review'=ANY(a.allowed_actions) AND 'sop.review'=ANY(g.allowed_actions))
 THEN RAISE EXCEPTION 'sop_current_professional_authority_required' USING ERRCODE='23514'; END IF;
 IF NEW.action='publish' THEN
  SELECT * INTO approved FROM sop_template_events WHERE id=NEW.approval_event_id;
  IF (approved.project_id,approved.template_id,approved.revision,approved.action) IS DISTINCT FROM (NEW.project_id,NEW.template_id,NEW.revision,'approve') THEN RAISE EXCEPTION 'sop_exact_approval_required' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER sop_event BEFORE INSERT ON sop_template_events FOR EACH ROW EXECUTE FUNCTION ct_sop_event();
CREATE FUNCTION ct_sop_binding() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE enabled bigint;
BEGIN
 SELECT e.active_revision INTO enabled FROM sop_templates h JOIN sop_template_events e ON (e.project_id,e.template_id,e.version)=(h.project_id,h.id,h.current_version)
 WHERE h.project_id=NEW.project_id AND h.id=NEW.template_id FOR SHARE OF h;
 IF enabled IS DISTINCT FROM NEW.revision THEN RAISE EXCEPTION 'sop_version_not_enabled' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER sop_pinned BEFORE INSERT ON sop_instance_bindings FOR EACH ROW EXECUTE FUNCTION ct_sop_binding();
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['sop_template_definitions','sop_template_events','sop_instance_bindings'] LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable()','immutable_'||t,t);
 END LOOP;
 FOREACH t IN ARRAY ARRAY['sop_templates','sop_template_definitions','sop_template_events','sop_instance_bindings'] LOOP
  EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION ct_keep_asset_history()','preserve_'||t,t);
 END LOOP;
END $$;
