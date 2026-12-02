-- T030 permissions schema. Applied only by Alembic revision 0003.
CREATE FUNCTION ct_unique_known_values(items text[], allowed_items text[], allow_empty boolean)
RETURNS boolean LANGUAGE sql IMMUTABLE STRICT AS $$
  SELECT coalesce(array_ndims(items), 1) = 1
     AND array_position(items, NULL) IS NULL
     AND items <@ allowed_items
     AND (allow_empty OR cardinality(items) > 0)
     AND cardinality(items) = (SELECT count(DISTINCT item) FROM unnest(items) AS item)
$$;

CREATE TABLE organizations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code text NOT NULL UNIQUE CHECK (length(trim(code)) > 0),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','archived')),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE actor_subjects (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  subject_kind text NOT NULL CHECK (subject_kind IN ('person','service')),
  identity_state text NOT NULL DEFAULT 'unverified' CHECK (identity_state IN ('unverified','verified')),
  identity_reference text,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT ck_actor_subject_identity_reference CHECK
    (identity_state <> 'verified' OR (identity_reference IS NOT NULL AND length(trim(identity_reference)) > 0)),
  CONSTRAINT ck_service_not_verified_person CHECK
    (subject_kind = 'person' OR identity_state = 'unverified')
);

CREATE TABLE accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_subject_id uuid NOT NULL REFERENCES actor_subjects(id) ON DELETE RESTRICT,
  login_handle text NOT NULL UNIQUE CHECK (login_handle ~ '^[a-z0-9][a-z0-9_.-]{2,63}$'),
  display_name text NOT NULL CHECK (length(trim(display_name)) > 0),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  security_version bigint NOT NULL DEFAULT 1 CHECK (security_version > 0),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE organization_memberships (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  scope_code text NOT NULL CHECK (scope_code IN ('ORG_MEMBER','ORG_PROJECT_ADMIN')),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','revoked')),
  revision bigint NOT NULL DEFAULT 1 CHECK (revision > 0),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (organization_id, account_id),
  UNIQUE (organization_id, id)
);

CREATE TABLE projects (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
  code text NOT NULL CHECK (length(trim(code)) > 0),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','archived')),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (organization_id, code),
  UNIQUE (organization_id, id)
);

CREATE TABLE project_memberships (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','revoked')),
  authorization_version bigint NOT NULL DEFAULT 1 CHECK (authorization_version > 0),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (project_id, account_id),
  UNIQUE (project_id, id),
  UNIQUE (project_id, id, account_id)
);

CREATE TABLE membership_authorization_versions (
  project_id uuid NOT NULL,
  membership_id uuid NOT NULL,
  version bigint NOT NULL CHECK (version > 0),
  account_id uuid NOT NULL,
  status_snapshot text NOT NULL CHECK (status_snapshot IN ('active','suspended','revoked')),
  role_codes text[] NOT NULL,
  explicit_actions text[] NOT NULL DEFAULT ARRAY[]::text[],
  policy_version text NOT NULL DEFAULT 'T005-v1' CHECK (policy_version = 'T005-v1'),
  changed_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  reason text NOT NULL CHECK (length(trim(reason)) > 0),
  changed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (project_id, membership_id, version),
  UNIQUE (project_id, membership_id, version, status_snapshot, account_id),
  FOREIGN KEY (project_id, membership_id, account_id)
    REFERENCES project_memberships(project_id, id, account_id) ON DELETE RESTRICT,
  CONSTRAINT ck_membership_role_codes CHECK (ct_unique_known_values(
    role_codes,
    ARRAY['PROJECT_MANAGER','INSPECTOR','EXPERT','KNOWLEDGE_MANAGER','VIEWER'],
    status_snapshot <> 'active')),
  CONSTRAINT ck_membership_explicit_actions CHECK (ct_unique_known_values(
    explicit_actions,
    ARRAY['capture.execute','evidence.download','evidence.export','asset.maintain',
          'sop.draft','knowledge.publish','report.draft','report.publish'],
    true))
);

ALTER TABLE project_memberships ADD CONSTRAINT fk_member_current_authorization
  FOREIGN KEY (project_id,id,authorization_version,status,account_id)
  REFERENCES membership_authorization_versions
    (project_id,membership_id,version,status_snapshot,account_id)
  DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE platform_role_grants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  role_code text NOT NULL CHECK (role_code = 'PLATFORM_ADMIN'),
  granted_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  reason text NOT NULL CHECK (length(trim(reason)) > 0),
  granted_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at timestamptz,
  CHECK (revoked_at IS NULL OR revoked_at >= granted_at)
);
CREATE UNIQUE INDEX uq_active_platform_role ON platform_role_grants(account_id,role_code)
  WHERE revoked_at IS NULL;

CREATE FUNCTION ct_keep_authorization_history() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  RAISE EXCEPTION 'authorization_history_is_immutable' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER immutable_authorization_version BEFORE UPDATE OR DELETE
  ON membership_authorization_versions FOR EACH ROW EXECUTE FUNCTION ct_keep_authorization_history();

CREATE FUNCTION ct_advance_membership_version() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.authorization_version <> 1 THEN
      RAISE EXCEPTION 'membership_initial_version_must_be_one' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.id <> OLD.id OR NEW.project_id <> OLD.project_id OR NEW.account_id <> OLD.account_id
     OR NEW.created_at <> OLD.created_at THEN
    RAISE EXCEPTION 'membership_identity_is_immutable' USING ERRCODE = '23514';
  END IF;
  IF NEW.authorization_version <> OLD.authorization_version + 1 THEN
    RAISE EXCEPTION 'membership_version_must_advance_once' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER monotonic_membership_version BEFORE INSERT OR UPDATE ON project_memberships
  FOR EACH ROW EXECUTE FUNCTION ct_advance_membership_version();

CREATE FUNCTION ct_authorization_version_is_published() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE current_version bigint;
BEGIN
  SELECT authorization_version INTO current_version FROM project_memberships
    WHERE project_id = NEW.project_id AND id = NEW.membership_id;
  IF current_version IS NULL OR current_version < NEW.version THEN
    RAISE EXCEPTION 'authorization_version_requires_atomic_member_pointer_update' USING ERRCODE = '23514';
  END IF;
  IF NEW.version > 1 AND NOT EXISTS (
    SELECT 1 FROM membership_authorization_versions
      WHERE project_id = NEW.project_id AND membership_id = NEW.membership_id
        AND account_id = NEW.account_id AND version = NEW.version - 1
  ) THEN
    RAISE EXCEPTION 'authorization_version_requires_predecessor' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE CONSTRAINT TRIGGER published_authorization_version AFTER INSERT
  ON membership_authorization_versions DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION ct_authorization_version_is_published();

CREATE FUNCTION ct_guard_account_identity() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF NEW.id <> OLD.id OR NEW.actor_subject_id <> OLD.actor_subject_id
     OR NEW.login_handle <> OLD.login_handle OR NEW.created_at <> OLD.created_at THEN
    RAISE EXCEPTION 'account_identity_is_immutable' USING ERRCODE = '23514';
  END IF;
  IF NEW.status <> OLD.status AND NEW.security_version <> OLD.security_version + 1 THEN
    RAISE EXCEPTION 'account_status_requires_new_security_version' USING ERRCODE = '23514';
  END IF;
  IF NEW.security_version < OLD.security_version OR NEW.security_version > OLD.security_version + 1 THEN
    RAISE EXCEPTION 'account_security_version_invalid' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER stable_account_identity BEFORE UPDATE ON accounts
  FOR EACH ROW EXECUTE FUNCTION ct_guard_account_identity();

CREATE FUNCTION ct_guard_project_identity() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF NEW.id <> OLD.id OR NEW.organization_id <> OLD.organization_id OR NEW.created_at <> OLD.created_at THEN
    RAISE EXCEPTION 'project_identity_and_organization_are_immutable' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER stable_project_identity BEFORE UPDATE ON projects
  FOR EACH ROW EXECUTE FUNCTION ct_guard_project_identity();

CREATE FUNCTION ct_guard_subject_identity() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF NEW.id <> OLD.id OR NEW.subject_kind <> OLD.subject_kind OR NEW.created_at <> OLD.created_at THEN
    RAISE EXCEPTION 'actor_subject_identity_is_immutable' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER stable_actor_subject BEFORE UPDATE ON actor_subjects
  FOR EACH ROW EXECUTE FUNCTION ct_guard_subject_identity();

CREATE FUNCTION ct_revoke_platform_grant_only() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'platform_grant_history_is_immutable' USING ERRCODE = '23514';
  END IF;
  IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
     OR (to_jsonb(NEW) - 'revoked_at') <> (to_jsonb(OLD) - 'revoked_at') THEN
    RAISE EXCEPTION 'platform_grant_may_only_be_revoked_once' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER platform_grant_history BEFORE UPDATE OR DELETE ON platform_role_grants
  FOR EACH ROW EXECUTE FUNCTION ct_revoke_platform_grant_only();

CREATE VIEW active_project_role_bindings AS
SELECT m.project_id, m.id AS membership_id, m.account_id, a.actor_subject_id,
       s.subject_kind, s.identity_state, v.version AS authorization_version,
       roles.role_code, v.explicit_actions, v.policy_version
FROM project_memberships m
JOIN accounts a ON a.id = m.account_id
JOIN actor_subjects s ON s.id = a.actor_subject_id
JOIN projects p ON p.id = m.project_id
JOIN organizations o ON o.id = p.organization_id
JOIN membership_authorization_versions v
  ON v.project_id = m.project_id AND v.membership_id = m.id
 AND v.version = m.authorization_version AND v.account_id = m.account_id
CROSS JOIN LATERAL unnest(v.role_codes) AS roles(role_code)
WHERE m.status = 'active' AND a.status = 'active' AND s.status = 'active'
  AND p.status = 'active' AND o.status = 'active';

COMMENT ON VIEW active_project_role_bindings IS
  'Active role input only: NOT a professional approval or complete access decision. T036 must check task assignment, qualification, self-review, state and data permission.';
