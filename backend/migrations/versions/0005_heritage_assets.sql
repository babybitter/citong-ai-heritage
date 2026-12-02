-- T031 general heritage asset model. Real activation requires verified field inputs.
-- Physical identity is not an authorization grant and stores no project details.
CREATE TABLE heritage_places (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE heritage_assets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
  code text NOT NULL CHECK (code ~ '^[A-Z0-9][A-Z0-9_-]{1,63}$'),
  kind text NOT NULL CHECK (kind IN ('site','building','component','point')),
  place_id uuid REFERENCES heritage_places(id) ON DELETE RESTRICT,
  current_version bigint NOT NULL DEFAULT 1 CHECK (current_version > 0),
  created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (project_id,id),
  UNIQUE (project_id,code),
  UNIQUE (project_id,id,kind),
  CHECK ((kind='site') = (place_id IS NOT NULL))
);

CREATE TABLE heritage_asset_versions (
  project_id uuid NOT NULL,
  asset_id uuid NOT NULL,
  version bigint NOT NULL CHECK (version > 0),
  kind text NOT NULL,
  name text NOT NULL CHECK (length(trim(name)) > 0),
  status text NOT NULL CHECK (status IN ('draft','active','inactive','archived')),
  parent_id uuid,
  parent_version bigint,
  parent_kind text,
  location_description text,
  location_verification text NOT NULL DEFAULT 'unknown'
    CHECK (location_verification IN ('unknown','draft','confirmed')),
  recapture_requirements text,
  source_kind text NOT NULL CHECK (source_kind IN ('user_provided','design_fixture','field_verified')),
  source_reference text NOT NULL CHECK (length(trim(source_reference)) > 0),
  changed_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
  changed_by_membership_id uuid NOT NULL,
  changed_by_authorization_version bigint NOT NULL,
  changed_by_authorization_status text NOT NULL DEFAULT 'active' CHECK (changed_by_authorization_status='active'),
  reason text NOT NULL CHECK (length(trim(reason)) > 0),
  changed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (project_id,asset_id,version),
  UNIQUE (project_id,asset_id,version,kind),
  FOREIGN KEY (project_id,asset_id,kind) REFERENCES heritage_assets(project_id,id,kind) ON DELETE RESTRICT,
  FOREIGN KEY (project_id,changed_by_membership_id,changed_by_authorization_version,changed_by_authorization_status,changed_by_account_id)
    REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id) ON DELETE RESTRICT,
  FOREIGN KEY (project_id,parent_id,parent_version,parent_kind)
    REFERENCES heritage_asset_versions(project_id,asset_id,version,kind) ON DELETE RESTRICT,
  CHECK ((
    (kind='site' AND parent_id IS NULL AND parent_version IS NULL AND parent_kind IS NULL)
    OR (kind='building' AND parent_id IS NOT NULL AND parent_version IS NOT NULL AND parent_kind='site')
    OR (kind='component' AND parent_id IS NOT NULL AND parent_version IS NOT NULL AND parent_kind IN ('site','building'))
    OR (kind='point' AND parent_id IS NOT NULL AND parent_version IS NOT NULL AND parent_kind IN ('site','building','component'))
  ) IS TRUE),
  CHECK (kind <> 'point' OR status <> 'active' OR (
    location_verification='confirmed'
    AND location_description IS NOT NULL AND length(trim(location_description)) > 0
    AND recapture_requirements IS NOT NULL AND length(trim(recapture_requirements)) > 0
  ))
);

ALTER TABLE heritage_assets ADD CONSTRAINT fk_asset_current_version
  FOREIGN KEY (project_id,id,current_version)
  REFERENCES heritage_asset_versions(project_id,asset_id,version)
  DEFERRABLE INITIALLY DEFERRED;

CREATE FUNCTION ct_asset_identity_and_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='INSERT' THEN
    IF NEW.current_version <> 1 THEN
      RAISE EXCEPTION 'asset_initial_version_must_be_one' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
  END IF;
  IF TG_OP='DELETE' THEN
    RAISE EXCEPTION 'asset_identity_must_be_retained' USING ERRCODE='23514';
  END IF;
  IF (to_jsonb(NEW)-'current_version') <> (to_jsonb(OLD)-'current_version') THEN
    RAISE EXCEPTION 'asset_identity_is_immutable' USING ERRCODE='23514';
  END IF;
  IF NEW.current_version <> OLD.current_version+1 THEN
    RAISE EXCEPTION 'asset_version_must_advance_once' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER stable_asset_identity BEFORE INSERT OR UPDATE OR DELETE ON heritage_assets
  FOR EACH ROW EXECUTE FUNCTION ct_asset_identity_and_version();

CREATE FUNCTION ct_asset_version_published() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  current_revision bigint;
  previous_exists boolean;
BEGIN
  EXECUTE format('SELECT current_version FROM %I.heritage_assets WHERE project_id=$1 AND id=$2', TG_TABLE_SCHEMA)
    INTO current_revision USING NEW.project_id,NEW.asset_id;
  IF current_revision IS NULL OR current_revision < NEW.version THEN
    RAISE EXCEPTION 'asset_version_requires_atomic_pointer_update' USING ERRCODE='23514';
  END IF;
  IF NEW.version > 1 THEN
    EXECUTE format('SELECT EXISTS(SELECT 1 FROM %I.heritage_asset_versions WHERE project_id=$1 AND asset_id=$2 AND version=$3)', TG_TABLE_SCHEMA)
      INTO previous_exists USING NEW.project_id,NEW.asset_id,NEW.version-1;
    IF NOT previous_exists THEN
      RAISE EXCEPTION 'asset_previous_version_is_required' USING ERRCODE='23514';
    END IF;
  END IF;
  RETURN NEW;
END;
$$;
CREATE CONSTRAINT TRIGGER published_asset_version AFTER INSERT ON heritage_asset_versions
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_asset_version_published();

CREATE FUNCTION ct_keep_asset_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'asset_history_is_immutable' USING ERRCODE='23514';
END;
$$;
CREATE TRIGGER immutable_asset_version BEFORE UPDATE OR DELETE ON heritage_asset_versions
  FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();
CREATE TRIGGER immutable_place_identity BEFORE UPDATE OR DELETE ON heritage_places
  FOR EACH ROW EXECUTE FUNCTION ct_keep_asset_history();

CREATE VIEW current_heritage_assets AS
  SELECT a.id,a.project_id,a.code,a.kind,a.place_id,a.current_version,
         v.name,v.status,v.parent_id,v.parent_version,v.parent_kind,
         v.location_description,v.location_verification,v.recapture_requirements,
         v.source_kind,v.source_reference,v.changed_by_account_id,v.reason,v.changed_at
  FROM heritage_assets a JOIN heritage_asset_versions v
    ON v.project_id=a.project_id AND v.asset_id=a.id AND v.version=a.current_version;

COMMENT ON VIEW current_heritage_assets IS
  'Current display input only. Query requires T036 project authorization; lifecycle and professional validity are separate checks.';
