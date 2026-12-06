CREATE TABLE followup_key_identity (
 id boolean PRIMARY KEY CHECK(id), commitment text NOT NULL CHECK(length(commitment)=64)
);
CREATE TABLE followup_tasks (
 id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES projects(id),
 condition_id uuid NOT NULL, condition_version bigint NOT NULL,
 point_id uuid NOT NULL, point_version bigint NOT NULL, point_kind text NOT NULL DEFAULT 'point' CHECK(point_kind='point'),
 predecessor_id uuid, baseline jsonb, requirements jsonb NOT NULL CHECK(jsonb_typeof(requirements)='array' AND jsonb_array_length(requirements) BETWEEN 1 AND 20),
 purpose text NOT NULL CHECK(purpose IN ('recapture','remeasure')), instructions text NOT NULL,
 professional_scope text NOT NULL, manager_account_id uuid NOT NULL REFERENCES accounts(id), manager_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0),
 UNIQUE(project_id,id), UNIQUE(project_id,predecessor_id),
 FOREIGN KEY(project_id,condition_id,condition_version) REFERENCES condition_versions(project_id,condition_id,version),
 FOREIGN KEY(project_id,point_id,point_version,point_kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind),
 FOREIGN KEY(project_id,predecessor_id) REFERENCES followup_tasks(project_id,id)
);
CREATE TABLE followup_task_versions (
 project_id uuid NOT NULL, followup_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 state text NOT NULL CHECK(state IN ('unclaimed','in_progress','feedback_submitted','awaiting_acceptance','professionally_checked','closed','cancelled')),
 operation text NOT NULL CHECK(operation IN ('create','reopen','reassign','start','feedback','route','accept','return','close','cancel')),
 assignee_account_id uuid NOT NULL REFERENCES accounts(id), assignee_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 due_at timestamptz NOT NULL, expert_account_id uuid REFERENCES accounts(id), expert_actor_id uuid REFERENCES actor_subjects(id),
 feedback jsonb, missing_views text[] NOT NULL, acceptance jsonb,
 changed_by_account_id uuid NOT NULL REFERENCES accounts(id), changed_by_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 reason text NOT NULL CHECK(length(btrim(reason))>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(project_id,followup_id,version), FOREIGN KEY(project_id,followup_id) REFERENCES followup_tasks(project_id,id),
 CHECK((expert_account_id IS NULL)=(expert_actor_id IS NULL)),
 CHECK(state NOT IN ('feedback_submitted','awaiting_acceptance','professionally_checked','closed') OR feedback IS NOT NULL),
 CHECK(state NOT IN ('awaiting_acceptance','professionally_checked','closed') OR expert_actor_id IS NOT NULL),
 CHECK(state NOT IN ('professionally_checked','closed') OR (acceptance IS NOT NULL AND cardinality(missing_views)=0 AND expert_actor_id<>assignee_actor_id))
);
ALTER TABLE followup_tasks ADD CONSTRAINT fk_followup_head FOREIGN KEY(project_id,id,current_version)
 REFERENCES followup_task_versions(project_id,followup_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE followup_operations (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, account_id uuid NOT NULL REFERENCES accounts(id),
 actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id), key_digest text NOT NULL CHECK(length(key_digest)=64),
 fingerprint text NOT NULL CHECK(length(fingerprint)=64), request_id uuid NOT NULL,
 followup_id uuid NOT NULL, version bigint NOT NULL, result jsonb NOT NULL,
 UNIQUE(project_id,account_id,actor_subject_id,key_digest), UNIQUE(project_id,followup_id,version),
 FOREIGN KEY(project_id,followup_id,version) REFERENCES followup_task_versions(project_id,followup_id,version)
);
CREATE TRIGGER immutable_followup_version BEFORE UPDATE OR DELETE ON followup_task_versions
 FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_followup_operation BEFORE UPDATE OR DELETE ON followup_operations
 FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE FUNCTION ct_followup_head_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR NEW.current_version<>OLD.current_version+1 OR
    (to_jsonb(NEW)-'current_version')<>(to_jsonb(OLD)-'current_version')
 THEN RAISE EXCEPTION 'followup_head_immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER followup_head_guard BEFORE UPDATE OR DELETE ON followup_tasks
 FOR EACH ROW EXECUTE FUNCTION ct_followup_head_guard();
ALTER TABLE followup_task_versions ADD CONSTRAINT fk_followup_operation
 FOREIGN KEY(project_id,followup_id,version) REFERENCES followup_operations(project_id,followup_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE FUNCTION ct_followup_transition_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE prior followup_task_versions%ROWTYPE; task followup_tasks%ROWTYPE;
BEGIN
 SELECT * INTO STRICT task FROM followup_tasks WHERE project_id=NEW.project_id AND id=NEW.followup_id;
 IF NEW.version<>task.current_version OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.changed_by_account_id AND actor_subject_id=NEW.changed_by_actor_id)
 OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.assignee_account_id AND actor_subject_id=NEW.assignee_actor_id)
 OR task.manager_actor_id=NEW.assignee_actor_id
 THEN RAISE EXCEPTION 'invalid_followup_binding' USING ERRCODE='23514'; END IF;
 IF NEW.version=1 THEN
   IF NEW.state<>'unclaimed' OR NEW.operation<>(CASE WHEN task.predecessor_id IS NULL THEN 'create' ELSE 'reopen' END)
   THEN RAISE EXCEPTION 'invalid_followup_initial_state' USING ERRCODE='23514'; END IF;
   RETURN NEW;
 END IF;
 SELECT * INTO STRICT prior FROM followup_task_versions WHERE project_id=NEW.project_id AND followup_id=NEW.followup_id AND version=NEW.version-1;
 IF NOT (CASE NEW.operation
   WHEN 'reassign' THEN prior.state IN ('unclaimed','in_progress') AND NEW.state='unclaimed'
   WHEN 'start' THEN prior.state='unclaimed' AND NEW.state='in_progress'
   WHEN 'feedback' THEN prior.state='in_progress' AND NEW.state='feedback_submitted'
   WHEN 'route' THEN prior.state='feedback_submitted' AND NEW.state='awaiting_acceptance'
   WHEN 'accept' THEN prior.state='awaiting_acceptance' AND NEW.state='professionally_checked' AND NEW.changed_by_actor_id=prior.expert_actor_id
   WHEN 'return' THEN prior.state IN ('awaiting_acceptance','professionally_checked') AND NEW.state='in_progress' AND NEW.acceptance IS NULL
   WHEN 'close' THEN prior.state='professionally_checked' AND NEW.state='closed' AND NEW.changed_by_actor_id=task.manager_actor_id
     AND NEW.acceptance IS NOT DISTINCT FROM prior.acceptance AND NEW.feedback IS NOT DISTINCT FROM prior.feedback
   WHEN 'cancel' THEN prior.state IN ('unclaimed','in_progress','feedback_submitted','awaiting_acceptance') AND NEW.state='cancelled'
   ELSE false END)
 THEN RAISE EXCEPTION 'invalid_followup_state_transition' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER followup_transition_guard BEFORE INSERT ON followup_task_versions
 FOR EACH ROW EXECUTE FUNCTION ct_followup_transition_guard();
