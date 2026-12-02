-- T032 metadata and immutable relationships. No uploaded file or professional approval is seeded.
CREATE TABLE observations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
 code text NOT NULL CHECK(length(trim(code))>0), current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(project_id,id), UNIQUE(project_id,code)
);
CREATE TABLE observation_versions (
 project_id uuid NOT NULL, observation_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 asset_id uuid NOT NULL, asset_version bigint NOT NULL, asset_kind text NOT NULL,
 observed_at timestamptz, time_certainty text NOT NULL CHECK(time_certainty IN ('known','estimated','unknown')),
 visible_description text NOT NULL CHECK(length(trim(visible_description))>0), limitations text NOT NULL,
 source_kind text NOT NULL CHECK(source_kind IN ('design_fixture','user_provided','field_record')),
 source_reference text NOT NULL CHECK(length(trim(source_reference))>0),
 evidence_snapshot_id uuid, evidence_state text NOT NULL DEFAULT 'pending_t033'
 CHECK(evidence_state='pending_t033'), CHECK(evidence_snapshot_id IS NULL),
 reason text NOT NULL CHECK(length(trim(reason))>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(project_id,observation_id,version),
 FOREIGN KEY(project_id,observation_id) REFERENCES observations(project_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,asset_id,asset_version,asset_kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind) ON DELETE RESTRICT,
 CHECK((time_certainty='unknown' AND observed_at IS NULL) OR (time_certainty IN ('known','estimated') AND observed_at IS NOT NULL)),
 author_account_id uuid NOT NULL,
 author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id) ON DELETE RESTRICT
);
ALTER TABLE observations ADD CONSTRAINT fk_observation_current FOREIGN KEY(project_id,id,current_version)
 REFERENCES observation_versions(project_id,observation_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE observation_candidates (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL,
 observation_id uuid NOT NULL, observation_version bigint NOT NULL,
 candidate_key text NOT NULL CHECK(length(trim(candidate_key))>0),
 origin_kind text NOT NULL CHECK(origin_kind IN ('human','model')), model_reference text,
 label_hint text, confidence numeric CHECK(confidence>=0 AND confidence<=1),
 x1 numeric, y1 numeric, x2 numeric, y2 numeric,
 CONSTRAINT ck_candidate_geometry_pending_t033 CHECK(x1 IS NULL AND y1 IS NULL AND x2 IS NULL AND y2 IS NULL),
 coordinate_frame text NOT NULL DEFAULT 'normalized_upright' CHECK(coordinate_frame='normalized_upright'),
 reason text NOT NULL CHECK(length(trim(reason))>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,observation_id,observation_version,candidate_key),
 FOREIGN KEY(project_id,observation_id,observation_version) REFERENCES observation_versions(project_id,observation_id,version) ON DELETE RESTRICT,
 CHECK((origin_kind='human' AND model_reference IS NULL) OR (origin_kind='model' AND model_reference IS NOT NULL AND length(trim(model_reference))>0)),
 CHECK(((x1 IS NULL AND y1 IS NULL AND x2 IS NULL AND y2 IS NULL) OR
 (x1 IS NOT NULL AND y1 IS NOT NULL AND x2 IS NOT NULL AND y2 IS NOT NULL AND 0<=x1 AND x1<x2 AND x2<=1 AND 0<=y1 AND y1<y2 AND y2<=1)) IS TRUE),
 author_account_id uuid NOT NULL,
 author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id) ON DELETE RESTRICT
);
CREATE TABLE condition_change_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
 event_kind text NOT NULL CHECK(event_kind IN ('create_condition','revise_condition','link','unlink','correct','merge','split')),
 reason text NOT NULL CHECK(length(trim(reason))>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 UNIQUE(project_id,id), author_account_id uuid NOT NULL,
 author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id) ON DELETE RESTRICT
);
CREATE TABLE conditions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL, code text NOT NULL CHECK(length(trim(code))>0),
 asset_id uuid NOT NULL, asset_version bigint NOT NULL, asset_kind text NOT NULL,
 created_event_id uuid NOT NULL, current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), UNIQUE(project_id,id), UNIQUE(project_id,code),
 FOREIGN KEY(project_id,asset_id,asset_version,asset_kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,created_event_id) REFERENCES condition_change_events(project_id,id) ON DELETE RESTRICT
);
CREATE TABLE condition_versions (
 project_id uuid NOT NULL, condition_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 title text NOT NULL CHECK(length(trim(title))>0), tracking_state text NOT NULL CHECK(tracking_state IN ('draft','tracking','inactive','archived','superseded')),
 event_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(project_id,condition_id,version),
 FOREIGN KEY(project_id,condition_id) REFERENCES conditions(project_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,event_id) REFERENCES condition_change_events(project_id,id) ON DELETE RESTRICT
);
ALTER TABLE conditions ADD CONSTRAINT fk_condition_current FOREIGN KEY(project_id,id,current_version)
 REFERENCES condition_versions(project_id,condition_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE candidate_condition_links (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL, candidate_id uuid NOT NULL, condition_id uuid NOT NULL,
 current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,id,condition_id), UNIQUE(project_id,candidate_id,condition_id),
 FOREIGN KEY(project_id,candidate_id) REFERENCES observation_candidates(project_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,condition_id) REFERENCES conditions(project_id,id) ON DELETE RESTRICT
);
CREATE TABLE candidate_condition_link_versions (
 project_id uuid NOT NULL, link_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 condition_id uuid NOT NULL, condition_version bigint NOT NULL,
 relation_state text NOT NULL CHECK(relation_state IN ('active','unlinked')),
 scope_basis text NOT NULL CHECK(length(trim(scope_basis))>0), event_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(project_id,link_id,version),
 FOREIGN KEY(project_id,link_id,condition_id) REFERENCES candidate_condition_links(project_id,id,condition_id) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,condition_id,condition_version) REFERENCES condition_versions(project_id,condition_id,version) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,event_id) REFERENCES condition_change_events(project_id,id) ON DELETE RESTRICT
);
ALTER TABLE candidate_condition_links ADD CONSTRAINT fk_condition_link_current FOREIGN KEY(project_id,id,current_version)
 REFERENCES candidate_condition_link_versions(project_id,link_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE condition_lineage_participants (
 project_id uuid NOT NULL, event_id uuid NOT NULL, condition_id uuid NOT NULL,
 participant_role text NOT NULL CHECK(participant_role IN ('source','target')),
 before_version bigint, after_version bigint NOT NULL,
 PRIMARY KEY(project_id,event_id,condition_id),
 FOREIGN KEY(project_id,event_id) REFERENCES condition_change_events(project_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,condition_id,before_version) REFERENCES condition_versions(project_id,condition_id,version) ON DELETE RESTRICT,
 FOREIGN KEY(project_id,condition_id,after_version) REFERENCES condition_versions(project_id,condition_id,version) ON DELETE RESTRICT,
 CHECK(((participant_role='source' AND before_version IS NOT NULL AND after_version=before_version+1) OR
 (participant_role='target' AND before_version IS NULL AND after_version=1)) IS TRUE)
);
CREATE FUNCTION ct_observation_history_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN RAISE EXCEPTION 'observation_condition_history_is_immutable' USING ERRCODE='23514'; END;
$$;
CREATE FUNCTION ct_observation_identity_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'observation_condition_identity_retained' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.current_version<>1 THEN RAISE EXCEPTION 'initial_version_must_be_one' USING ERRCODE='23514'; END IF;
 ELSE
  IF (to_jsonb(NEW)-'current_version')<>(to_jsonb(OLD)-'current_version') OR NEW.current_version<>OLD.current_version+1 THEN
   RAISE EXCEPTION 'stable_identity_and_single_version_increment_required' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_condition_event_same_transaction() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE transaction_id bigint;
BEGIN
 SELECT creating_transaction INTO transaction_id FROM condition_change_events WHERE project_id=NEW.project_id AND id=NEW.event_id;
 IF transaction_id IS NULL OR transaction_id<>txid_current() THEN
  RAISE EXCEPTION 'event_children_require_creating_transaction' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_observation_version_published() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE head_table text; key_name text; entity_id uuid; current_revision bigint; predecessor boolean; previous_state text; target_state text; target_version bigint;
BEGIN
 IF TG_TABLE_NAME='observation_versions' THEN head_table:='observations'; key_name:='observation_id'; entity_id:=NEW.observation_id;
 ELSIF TG_TABLE_NAME='condition_versions' THEN head_table:='conditions'; key_name:='condition_id'; entity_id:=NEW.condition_id;
 ELSE head_table:='candidate_condition_links'; key_name:='link_id'; entity_id:=NEW.link_id; END IF;
 EXECUTE format('SELECT current_version FROM %I.%I WHERE project_id=$1 AND id=$2',TG_TABLE_SCHEMA,head_table)
 INTO current_revision USING NEW.project_id,entity_id;
 IF current_revision IS NULL OR current_revision<NEW.version THEN RAISE EXCEPTION 'version_requires_atomic_pointer' USING ERRCODE='23514'; END IF;
 IF NEW.version>1 THEN
  EXECUTE format('SELECT EXISTS(SELECT 1 FROM %I.%I WHERE project_id=$1 AND %I=$2 AND version=$3)',TG_TABLE_SCHEMA,TG_TABLE_NAME,key_name)
  INTO predecessor USING NEW.project_id,entity_id,NEW.version-1;
  IF NOT predecessor THEN RAISE EXCEPTION 'version_requires_predecessor' USING ERRCODE='23514'; END IF;
 END IF;
 IF TG_TABLE_NAME='candidate_condition_link_versions' THEN
  IF NEW.version=1 AND NEW.relation_state<>'active' THEN RAISE EXCEPTION 'first_link_must_be_active' USING ERRCODE='23514'; END IF;
  IF NEW.version>1 THEN
   SELECT relation_state INTO previous_state FROM candidate_condition_link_versions WHERE project_id=NEW.project_id AND link_id=NEW.link_id AND version=NEW.version-1;
   IF previous_state=NEW.relation_state THEN RAISE EXCEPTION 'link_state_must_change' USING ERRCODE='23514'; END IF;
  END IF;
  IF NEW.version=current_revision AND NEW.relation_state='active' THEN
   SELECT current_version INTO target_version FROM conditions WHERE project_id=NEW.project_id AND id=NEW.condition_id FOR UPDATE;
   SELECT tracking_state INTO target_state FROM condition_versions WHERE project_id=NEW.project_id AND condition_id=NEW.condition_id AND version=target_version;
   IF target_version<>NEW.condition_version THEN RAISE EXCEPTION 'new_link_requires_current_condition_version' USING ERRCODE='23514'; END IF;
   IF target_state NOT IN ('draft','tracking') THEN RAISE EXCEPTION 'new_active_link_requires_trackable_condition' USING ERRCODE='23514'; END IF;
  END IF;
 ELSIF TG_TABLE_NAME='condition_versions' THEN
  IF NEW.tracking_state='superseded' AND NEW.version=current_revision THEN
  IF EXISTS(SELECT 1 FROM candidate_condition_links l JOIN candidate_condition_link_versions v ON v.project_id=l.project_id AND v.link_id=l.id AND v.version=l.current_version WHERE l.project_id=NEW.project_id AND l.condition_id=NEW.condition_id AND v.relation_state='active') THEN
   RAISE EXCEPTION 'superseded_condition_has_active_links' USING ERRCODE='23514';
  END IF;
  END IF;
 END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_condition_event_complete() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE event_data record; nc integer; nl integer; np integer; na integer; nu integer; ns integer; nt integer;
BEGIN
 IF TG_TABLE_NAME='condition_change_events' THEN event_data:=NEW;
 ELSE SELECT * INTO event_data FROM condition_change_events WHERE project_id=NEW.project_id AND id=NEW.event_id; END IF;
 SELECT count(*) INTO nc FROM condition_versions WHERE project_id=event_data.project_id AND event_id=event_data.id;
 SELECT count(*),count(*) FILTER(WHERE relation_state='active'),count(*) FILTER(WHERE relation_state='unlinked') INTO nl,na,nu FROM candidate_condition_link_versions WHERE project_id=event_data.project_id AND event_id=event_data.id;
 SELECT count(*),count(*) FILTER(WHERE participant_role='source'),count(*) FILTER(WHERE participant_role='target') INTO np,ns,nt FROM condition_lineage_participants WHERE project_id=event_data.project_id AND event_id=event_data.id;
 IF event_data.event_kind IN ('create_condition','revise_condition') THEN
  IF nc<>1 OR nl<>0 OR np<>0 OR EXISTS(
   SELECT 1 FROM condition_versions v JOIN conditions c ON c.project_id=v.project_id AND c.id=v.condition_id
   WHERE v.project_id=event_data.project_id AND v.event_id=event_data.id AND (v.tracking_state='superseded' OR
   (event_data.event_kind='create_condition' AND (v.version<>1 OR c.created_event_id<>event_data.id)) OR
   (event_data.event_kind='revise_condition' AND v.version=1))) THEN
   RAISE EXCEPTION 'condition_event_shape_invalid' USING ERRCODE='23514'; END IF;
 ELSIF event_data.event_kind IN ('link','unlink','correct') THEN
  IF nc<>0 OR np<>0 OR (event_data.event_kind='link' AND (nl<>1 OR na<>1)) OR
   (event_data.event_kind='unlink' AND (nl<>1 OR nu<>1)) OR (event_data.event_kind='correct' AND (nl<>2 OR na<>1 OR nu<>1)) THEN
   RAISE EXCEPTION 'association_event_shape_invalid' USING ERRCODE='23514'; END IF;
  IF event_data.event_kind='correct' AND EXISTS(
   SELECT 1 FROM candidate_condition_link_versions a JOIN candidate_condition_links la ON la.project_id=a.project_id AND la.id=a.link_id
   JOIN candidate_condition_link_versions b ON b.project_id=a.project_id AND b.event_id=a.event_id AND b.relation_state='unlinked'
   JOIN candidate_condition_links lb ON lb.project_id=b.project_id AND lb.id=b.link_id
   WHERE a.project_id=event_data.project_id AND a.event_id=event_data.id AND a.relation_state='active' AND (la.candidate_id<>lb.candidate_id OR la.condition_id=lb.condition_id)) THEN
   RAISE EXCEPTION 'correction_requires_same_candidate_different_condition' USING ERRCODE='23514'; END IF;
 ELSE
  IF (event_data.event_kind='merge' AND (ns<2 OR nt<>1)) OR (event_data.event_kind='split' AND (ns<>1 OR nt<2)) OR nc<>np OR na<nt OR nu<ns THEN
   RAISE EXCEPTION 'lineage_event_cardinality_invalid' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM condition_lineage_participants p JOIN conditions c ON c.project_id=p.project_id AND c.id=p.condition_id
   JOIN condition_versions v ON v.project_id=p.project_id AND v.condition_id=p.condition_id AND v.version=p.after_version
   LEFT JOIN condition_versions prior ON prior.project_id=p.project_id AND prior.condition_id=p.condition_id AND prior.version=p.before_version
   WHERE p.project_id=event_data.project_id AND p.event_id=event_data.id AND (v.event_id<>event_data.id OR c.current_version<>p.after_version OR
   (p.participant_role='source' AND (v.tracking_state<>'superseded' OR prior.tracking_state NOT IN ('draft','tracking'))) OR
   (p.participant_role='target' AND (c.created_event_id<>event_data.id OR v.tracking_state NOT IN ('draft','tracking'))))) THEN
   RAISE EXCEPTION 'lineage_versions_invalid' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM condition_versions v WHERE v.project_id=event_data.project_id AND v.event_id=event_data.id AND NOT EXISTS(
   SELECT 1 FROM condition_lineage_participants p WHERE p.project_id=v.project_id AND p.event_id=v.event_id AND p.condition_id=v.condition_id AND p.after_version=v.version)) THEN
   RAISE EXCEPTION 'lineage_version_missing_participant' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM candidate_condition_link_versions v JOIN candidate_condition_links l ON l.project_id=v.project_id AND l.id=v.link_id
   WHERE v.project_id=event_data.project_id AND v.event_id=event_data.id AND NOT EXISTS(SELECT 1 FROM condition_lineage_participants p
   WHERE p.project_id=v.project_id AND p.event_id=v.event_id AND p.condition_id=l.condition_id AND
   ((v.relation_state='unlinked' AND p.participant_role='source') OR (v.relation_state='active' AND p.participant_role='target' AND v.condition_version=p.after_version)))) THEN
   RAISE EXCEPTION 'lineage_link_has_wrong_endpoint' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM condition_lineage_participants p WHERE p.project_id=event_data.project_id AND p.event_id=event_data.id AND NOT EXISTS(
   SELECT 1 FROM candidate_condition_link_versions v JOIN candidate_condition_links l ON l.project_id=v.project_id AND l.id=v.link_id
   WHERE v.project_id=p.project_id AND v.event_id=p.event_id AND l.condition_id=p.condition_id AND
   ((p.participant_role='source' AND v.relation_state='unlinked') OR (p.participant_role='target' AND v.relation_state='active')))) THEN
   RAISE EXCEPTION 'lineage_participant_missing_links' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT 1 FROM candidate_condition_link_versions a JOIN candidate_condition_links la ON la.project_id=a.project_id AND la.id=a.link_id
   WHERE a.project_id=event_data.project_id AND a.event_id=event_data.id AND NOT EXISTS(
   SELECT 1 FROM candidate_condition_link_versions b JOIN candidate_condition_links lb ON lb.project_id=b.project_id AND lb.id=b.link_id
   WHERE b.project_id=a.project_id AND b.event_id=a.event_id AND lb.candidate_id=la.candidate_id AND b.relation_state<>a.relation_state)) THEN
   RAISE EXCEPTION 'lineage_candidates_must_be_preserved' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER stable_observations BEFORE INSERT OR UPDATE OR DELETE ON observations FOR EACH ROW EXECUTE FUNCTION ct_observation_identity_guard();
CREATE TRIGGER stable_conditions BEFORE INSERT OR UPDATE OR DELETE ON conditions FOR EACH ROW EXECUTE FUNCTION ct_observation_identity_guard();
CREATE TRIGGER stable_candidate_condition_links BEFORE INSERT OR UPDATE OR DELETE ON candidate_condition_links FOR EACH ROW EXECUTE FUNCTION ct_observation_identity_guard();
CREATE TRIGGER immutable_observation_versions BEFORE UPDATE OR DELETE ON observation_versions FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_observation_candidates BEFORE UPDATE OR DELETE ON observation_candidates FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_condition_change_events BEFORE UPDATE OR DELETE ON condition_change_events FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_condition_versions BEFORE UPDATE OR DELETE ON condition_versions FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_candidate_condition_link_versions BEFORE UPDATE OR DELETE ON candidate_condition_link_versions FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_condition_lineage_participants BEFORE UPDATE OR DELETE ON condition_lineage_participants FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE CONSTRAINT TRIGGER published_observation_versions AFTER INSERT ON observation_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_observation_version_published();
CREATE CONSTRAINT TRIGGER published_condition_versions AFTER INSERT ON condition_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_observation_version_published();
CREATE CONSTRAINT TRIGGER published_candidate_condition_link_versions AFTER INSERT ON candidate_condition_link_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_observation_version_published();
CREATE TRIGGER same_transaction_condition_versions BEFORE INSERT ON condition_versions FOR EACH ROW EXECUTE FUNCTION ct_condition_event_same_transaction();
CREATE TRIGGER same_transaction_candidate_condition_link_versions BEFORE INSERT ON candidate_condition_link_versions FOR EACH ROW EXECUTE FUNCTION ct_condition_event_same_transaction();
CREATE TRIGGER same_transaction_condition_lineage_participants BEFORE INSERT ON condition_lineage_participants FOR EACH ROW EXECUTE FUNCTION ct_condition_event_same_transaction();
CREATE CONSTRAINT TRIGGER complete_condition_event AFTER INSERT ON condition_change_events DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_condition_event_complete();
CREATE CONSTRAINT TRIGGER complete_event_condition_versions AFTER INSERT ON condition_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_condition_event_complete();
CREATE CONSTRAINT TRIGGER complete_event_candidate_condition_link_versions AFTER INSERT ON candidate_condition_link_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_condition_event_complete();
CREATE CONSTRAINT TRIGGER complete_event_condition_lineage_participants AFTER INSERT ON condition_lineage_participants DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_condition_event_complete();
