-- Missing metadata means unknown. No old project is backfilled as real.
CREATE TABLE project_source_metadata (
 project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE RESTRICT,
 classification text NOT NULL CHECK(classification IN
   ('unknown','unverified','simulated','pilot_candidate','field_verified')),
 source_reference text NOT NULL CHECK(length(trim(source_reference))>0),
 provenance_sha256 text NOT NULL CHECK(length(provenance_sha256)=64 AND provenance_sha256 ~ '^[a-f0-9]{64}$'),
 verification_reference text,
 seed_dataset_key text,
 created_by_account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,seed_dataset_key),
 CHECK(((classification='field_verified' AND verification_reference IS NOT NULL AND length(trim(verification_reference))>0)
   OR (classification<>'field_verified' AND verification_reference IS NULL)) IS TRUE),
 CHECK(seed_dataset_key IS NULL OR (classification='simulated' AND seed_dataset_key ~ '^[a-z][a-z0-9_.-]{2,63}$'))
);

CREATE TABLE seed_import_receipts (
 id uuid PRIMARY KEY,
 project_id uuid NOT NULL,
 dataset_key text NOT NULL,
 dataset_version text NOT NULL CHECK(length(trim(dataset_version))>0),
 source_manifest_sha256 text NOT NULL CHECK(length(source_manifest_sha256)=64 AND source_manifest_sha256 ~ '^[a-f0-9]{64}$'),
 result_manifest jsonb NOT NULL CHECK(jsonb_typeof(result_manifest)='object'),
 result_sha256 text NOT NULL CHECK(length(result_sha256)=64),
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,dataset_key),
 FOREIGN KEY(project_id,dataset_key) REFERENCES project_source_metadata(project_id,seed_dataset_key) ON DELETE RESTRICT
);

CREATE FUNCTION ct_seed_receipt_hash() RETURNS trigger LANGUAGE plpgsql
SET search_path FROM CURRENT AS $$
DECLARE item jsonb; asset_kind text;
BEGIN
 IF jsonb_typeof(NEW.result_manifest->'objects') IS DISTINCT FROM 'object'
    OR jsonb_typeof(NEW.result_manifest->'state') IS DISTINCT FROM 'object'
    OR NEW.result_manifest->'objects'='{}'::jsonb THEN
   RAISE EXCEPTION 'seed_receipt_requires_object_mapping_and_state' USING ERRCODE='23514';
 END IF;
 FOR item IN SELECT value FROM jsonb_each(NEW.result_manifest->'objects') LOOP
   FOREACH asset_kind IN ARRAY ARRAY['site','component','point'] LOOP
     IF NOT EXISTS(SELECT 1 FROM heritage_assets WHERE project_id=NEW.project_id
       AND id=(item->>asset_kind)::uuid AND kind=asset_kind) THEN
       RAISE EXCEPTION 'seed_receipt_mapping_must_belong_to_project' USING ERRCODE='23514';
     END IF;
   END LOOP;
   IF NOT EXISTS(SELECT 1 FROM observations WHERE project_id=NEW.project_id AND id=(item->>'observation')::uuid)
      OR NOT EXISTS(SELECT 1 FROM heritage_assets WHERE project_id=NEW.project_id
         AND id=(item->>'site')::uuid AND place_id=(item->>'place')::uuid) THEN
     RAISE EXCEPTION 'seed_receipt_mapping_must_belong_to_project' USING ERRCODE='23514';
   END IF;
 END LOOP;
 NEW.result_sha256=encode(sha256(convert_to(NEW.result_manifest::text,'UTF8')),'hex');
 RETURN NEW;
END;
$$;
CREATE TRIGGER server_seed_receipt_hash BEFORE INSERT ON seed_import_receipts
 FOR EACH ROW EXECUTE FUNCTION ct_seed_receipt_hash();

CREATE FUNCTION ct_keep_seed_provenance() RETURNS trigger LANGUAGE plpgsql
SET search_path FROM CURRENT AS $$
BEGIN
 RAISE EXCEPTION 'project_source_and_seed_receipt_are_immutable' USING ERRCODE='23514';
END;
$$;
CREATE TRIGGER immutable_project_source BEFORE UPDATE OR DELETE ON project_source_metadata
 FOR EACH ROW EXECUTE FUNCTION ct_keep_seed_provenance();
CREATE TRIGGER immutable_seed_receipt BEFORE UPDATE OR DELETE ON seed_import_receipts
 FOR EACH ROW EXECUTE FUNCTION ct_keep_seed_provenance();

COMMENT ON TABLE project_source_metadata IS
 'Origin scope only, never an authorization or EX approval. T041 offers no promotion. T045/T096 must design a retained verification version mechanism; simulated origin never becomes field truth.';
COMMENT ON TABLE seed_import_receipts IS
 'Importer provenance only. Same-transaction seed and receipt, exact live-row drift checks are mandatory. JSON mappings never replace domain project foreign keys.';

