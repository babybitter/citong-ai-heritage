-- Every evidence identity is project-scoped and retained. No upload or field truth is seeded.
CREATE TABLE evidence_files (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL REFERENCES projects(id),
 creation_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
 file_kind text NOT NULL CHECK(file_kind IN ('original','derived','model_output')),
 sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'), byte_length bigint NOT NULL CHECK(byte_length>0),
 media_type text NOT NULL CHECK(media_type IN ('image/png','image/jpeg','image/webp','application/json')),
 width integer, height integer, exif_orientation integer,
 source_kind text NOT NULL CHECK(source_kind IN ('generated_fixture','user_provided','field_record')),
 source_reference text NOT NULL CHECK(length(trim(source_reference))>0),
 byte_state text NOT NULL CHECK(byte_state IN ('unverified','local_bytes_verified','storage_confirmed')),
 verification_reference text, storage_reference text, uploaded_at timestamptz,
 uploaded_time_source text NOT NULL DEFAULT 'unknown' CHECK(uploaded_time_source IN ('unknown','server_confirmed')),
 transform_kind text NOT NULL CHECK(transform_kind IN ('none','normalize_orientation','resize','redact','model_output')),
 transform_version text, transform_parameters jsonb NOT NULL DEFAULT '{}',
 model_run jsonb, expected_input_count integer NOT NULL CHECK(expected_input_count>=0),
 creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 author_account_id uuid NOT NULL, author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 UNIQUE(project_id,id),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id),
 CHECK(((media_type LIKE 'image/%' AND width>0 AND height>0 AND exif_orientation BETWEEN 1 AND 8) OR
 (media_type='application/json' AND width IS NULL AND height IS NULL AND exif_orientation IS NULL)) IS TRUE),
 CHECK(((byte_state='unverified' AND verification_reference IS NULL AND storage_reference IS NULL AND uploaded_at IS NULL AND uploaded_time_source='unknown') OR
 (byte_state='local_bytes_verified' AND length(trim(verification_reference))>0 AND storage_reference IS NULL AND uploaded_at IS NULL AND uploaded_time_source='unknown') OR
 (byte_state='storage_confirmed' AND length(trim(verification_reference))>0 AND length(trim(storage_reference))>0 AND uploaded_at IS NOT NULL AND uploaded_time_source='server_confirmed')) IS TRUE),
 CHECK(((file_kind='original' AND expected_input_count=0 AND transform_kind='none' AND transform_version IS NULL AND model_run IS NULL AND media_type LIKE 'image/%') OR
 (file_kind='derived' AND expected_input_count=1 AND transform_kind IN ('normalize_orientation','resize','redact') AND length(trim(transform_version))>0 AND model_run IS NULL AND media_type LIKE 'image/%' AND exif_orientation=1) OR
 (file_kind='model_output' AND expected_input_count>0 AND transform_kind='model_output' AND length(trim(transform_version))>0 AND media_type='application/json' AND
 jsonb_typeof(model_run)='object' AND length(trim(model_run->>'run_id'))>0 AND length(trim(model_run->>'model'))>0 AND length(trim(model_run->>'version'))>0 AND jsonb_typeof(model_run->'parameters')='object')) IS TRUE),
 CHECK(jsonb_typeof(transform_parameters)='object')
);
CREATE TABLE evidence_file_inputs (
 project_id uuid NOT NULL, output_file_id uuid NOT NULL, input_file_id uuid NOT NULL,
 input_role text NOT NULL CHECK(length(trim(input_role))>0), ordinal integer NOT NULL CHECK(ordinal>=0),
 PRIMARY KEY(project_id,output_file_id,input_file_id), UNIQUE(project_id,output_file_id,ordinal),
 FOREIGN KEY(project_id,output_file_id) REFERENCES evidence_files(project_id,id),
 FOREIGN KEY(project_id,input_file_id) REFERENCES evidence_files(project_id,id), CHECK(output_file_id<>input_file_id)
);
CREATE TABLE evidence_captures (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL,
 original_file_id uuid NOT NULL, asset_id uuid NOT NULL, asset_version bigint NOT NULL, asset_kind text NOT NULL,
 context_reference text NOT NULL CHECK(length(trim(context_reference))>0),
 captured_at timestamptz, capture_time_source text NOT NULL CHECK(capture_time_source IN ('unknown','exif','manual')),
 time_certainty text NOT NULL CHECK(time_certainty IN ('unknown','known','estimated')),
 privacy_state text NOT NULL CHECK(privacy_state IN ('unknown','reviewed_clear','restricted','redacted')),
 privacy_reference text NOT NULL CHECK(length(trim(privacy_reference))>0),
 allowed_uses text[] NOT NULL CHECK(ct_unique_known_values(allowed_uses,ARRAY['capture','store','review','report','train','public','third_party'],true)),
 authorization_reference text NOT NULL CHECK(length(trim(authorization_reference))>0),
 retention_basis text NOT NULL CHECK(length(trim(retention_basis))>0), retain_until timestamptz,
 limitations text NOT NULL CHECK(length(trim(limitations))>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 author_account_id uuid NOT NULL, author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 UNIQUE(project_id,id), UNIQUE(project_id,id,original_file_id),
 FOREIGN KEY(project_id,original_file_id) REFERENCES evidence_files(project_id,id),
 FOREIGN KEY(project_id,asset_id,asset_version,asset_kind) REFERENCES heritage_asset_versions(project_id,asset_id,version,kind),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id),
 CHECK(((captured_at IS NULL AND capture_time_source='unknown' AND time_certainty='unknown') OR
 (captured_at IS NOT NULL AND capture_time_source IN ('exif','manual') AND time_certainty IN ('known','estimated'))) IS TRUE)
);
CREATE TABLE evidence_coordinate_spaces (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL, working_image_id uuid NOT NULL, original_file_id uuid NOT NULL,
 frame text NOT NULL DEFAULT 'normalized_upright' CHECK(frame='normalized_upright'),
 transform_spec jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,id,working_image_id), UNIQUE(project_id,working_image_id),
 FOREIGN KEY(project_id,working_image_id) REFERENCES evidence_files(project_id,id),
 FOREIGN KEY(project_id,original_file_id) REFERENCES evidence_files(project_id,id)
);
CREATE TABLE evidence_annotations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL REFERENCES projects(id),
 current_version bigint NOT NULL DEFAULT 1 CHECK(current_version>0), created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id)
);
CREATE FUNCTION ct_evidence_geometry_valid(g jsonb) RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE p jsonb; q jsonb; n integer; i integer; j integer; a numeric[]; b numeric[]; c numeric[]; d numeric[]; area numeric:=0; c1 numeric; c2 numeric; c3 numeric; c4 numeric;
BEGIN
 IF jsonb_typeof(g)<>'object' THEN RETURN false; END IF;
 IF g->>'type'='rect' THEN
  p:=g->'coordinates';
  IF jsonb_typeof(p)<>'array' OR jsonb_array_length(p)<>4 THEN RETURN false; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(p) x WHERE jsonb_typeof(x)<>'number') THEN RETURN false; END IF;
  RETURN 0<=(p->>0)::numeric AND (p->>0)::numeric<(p->>2)::numeric AND (p->>2)::numeric<=1 AND
  0<=(p->>1)::numeric AND (p->>1)::numeric<(p->>3)::numeric AND (p->>3)::numeric<=1;
 ELSIF g->>'type'='polygon' THEN
  p:=g->'coordinates';
  IF jsonb_typeof(p)<>'array' THEN RETURN false; END IF;
  n:=jsonb_array_length(p); IF n<3 OR n>256 THEN RETURN false; END IF;
  FOR q IN SELECT value FROM jsonb_array_elements(p) LOOP
   IF jsonb_typeof(q)<>'array' OR jsonb_array_length(q)<>2 THEN RETURN false; END IF;
   IF jsonb_typeof(q->0)<>'number' OR jsonb_typeof(q->1)<>'number' THEN RETURN false; END IF;
   IF (q->>0)::numeric<0 OR (q->>0)::numeric>1 OR (q->>1)::numeric<0 OR (q->>1)::numeric>1 THEN RETURN false; END IF;
  END LOOP;
  IF (SELECT count(DISTINCT value) FROM jsonb_array_elements(p))<>n THEN RETURN false; END IF;
  FOR i IN 0..n-1 LOOP
   a:=ARRAY[(p->i->>0)::numeric,(p->i->>1)::numeric]; b:=ARRAY[(p->((i+1)%n)->>0)::numeric,(p->((i+1)%n)->>1)::numeric];
   area:=area+a[1]*b[2]-b[1]*a[2];
   FOR j IN i+1..n-1 LOOP
    IF j=i+1 OR (i=0 AND j=n-1) THEN CONTINUE; END IF;
    c:=ARRAY[(p->j->>0)::numeric,(p->j->>1)::numeric]; d:=ARRAY[(p->((j+1)%n)->>0)::numeric,(p->((j+1)%n)->>1)::numeric];
    c1:=(b[1]-a[1])*(c[2]-a[2])-(b[2]-a[2])*(c[1]-a[1]); c2:=(b[1]-a[1])*(d[2]-a[2])-(b[2]-a[2])*(d[1]-a[1]);
    c3:=(d[1]-c[1])*(a[2]-c[2])-(d[2]-c[2])*(a[1]-c[1]); c4:=(d[1]-c[1])*(b[2]-c[2])-(d[2]-c[2])*(b[1]-c[1]);
    IF c1*c2<=0 AND c3*c4<=0 AND greatest(least(a[1],b[1]),least(c[1],d[1]))<=least(greatest(a[1],b[1]),greatest(c[1],d[1])) AND
     greatest(least(a[2],b[2]),least(c[2],d[2]))<=least(greatest(a[2],b[2]),greatest(c[2],d[2])) THEN RETURN false; END IF;
   END LOOP;
  END LOOP;
  RETURN area<>0;
 END IF;
 RETURN false;
EXCEPTION WHEN OTHERS THEN RETURN false;
END;
$$;
CREATE TABLE evidence_annotation_versions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL, annotation_id uuid NOT NULL, version bigint NOT NULL CHECK(version>0),
 working_image_id uuid NOT NULL, coordinate_space_id uuid NOT NULL,
 geometry jsonb NOT NULL CHECK(ct_evidence_geometry_valid(geometry) IS TRUE),
 label text NOT NULL CHECK(length(trim(label))>0), origin_kind text NOT NULL CHECK(origin_kind IN ('human','model')),
 model_output_file_id uuid, reason text NOT NULL CHECK(length(trim(reason))>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 author_account_id uuid NOT NULL, author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 UNIQUE(project_id,id), UNIQUE(project_id,annotation_id,version),
 FOREIGN KEY(project_id,annotation_id) REFERENCES evidence_annotations(project_id,id),
 FOREIGN KEY(project_id,coordinate_space_id,working_image_id) REFERENCES evidence_coordinate_spaces(project_id,id,working_image_id),
 FOREIGN KEY(project_id,model_output_file_id) REFERENCES evidence_files(project_id,id),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id),
 CHECK((origin_kind='human' AND model_output_file_id IS NULL) OR (origin_kind='model' AND model_output_file_id IS NOT NULL))
);
ALTER TABLE evidence_annotations ADD CONSTRAINT fk_annotation_current FOREIGN KEY(project_id,id,current_version)
 REFERENCES evidence_annotation_versions(project_id,annotation_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE evidence_snapshots (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL REFERENCES projects(id),
 manifest jsonb NOT NULL CHECK(jsonb_typeof(manifest)='object'), manifest_sha256 text NOT NULL,
 reason text NOT NULL CHECK(length(trim(reason))>0), creating_transaction bigint NOT NULL DEFAULT txid_current() CHECK(creating_transaction=txid_current()),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 author_account_id uuid NOT NULL, author_membership_id uuid NOT NULL, author_authorization_version bigint NOT NULL,
 author_authorization_status text NOT NULL DEFAULT 'active' CHECK(author_authorization_status='active'),
 UNIQUE(project_id,id),
 FOREIGN KEY(project_id,author_membership_id,author_authorization_version,author_authorization_status,author_account_id)
 REFERENCES membership_authorization_versions(project_id,membership_id,version,status_snapshot,account_id)
);
CREATE TABLE evidence_snapshot_files (
 project_id uuid NOT NULL, snapshot_id uuid NOT NULL, file_id uuid NOT NULL, capture_id uuid NOT NULL,
 role text NOT NULL CHECK(role IN ('overall','context','detail','preview','analysis')),
 PRIMARY KEY(project_id,snapshot_id,file_id),
 FOREIGN KEY(project_id,snapshot_id) REFERENCES evidence_snapshots(project_id,id),
 FOREIGN KEY(project_id,file_id) REFERENCES evidence_files(project_id,id),
 FOREIGN KEY(project_id,capture_id) REFERENCES evidence_captures(project_id,id)
);
CREATE TABLE evidence_snapshot_annotations (
 project_id uuid NOT NULL, snapshot_id uuid NOT NULL, annotation_version_id uuid NOT NULL,
 PRIMARY KEY(project_id,snapshot_id,annotation_version_id),
 FOREIGN KEY(project_id,snapshot_id) REFERENCES evidence_snapshots(project_id,id),
 FOREIGN KEY(project_id,annotation_version_id) REFERENCES evidence_annotation_versions(project_id,id)
);

CREATE FUNCTION ct_evidence_input_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE output evidence_files; input evidence_files;
BEGIN
 SELECT * INTO output FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.output_file_id;
 SELECT * INTO input FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.input_file_id;
 IF output.creating_transaction IS DISTINCT FROM txid_current() OR output.creation_order<=input.creation_order THEN
  RAISE EXCEPTION 'evidence_inputs_require_new_output_and_earlier_source' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_evidence_file_complete() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE output evidence_files; input evidence_files; n integer;
BEGIN
 IF TG_TABLE_NAME='evidence_files' THEN output:=NEW;
 ELSE SELECT * INTO output FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.output_file_id; END IF;
 SELECT count(*) INTO n FROM evidence_file_inputs WHERE project_id=output.project_id AND output_file_id=output.id;
 IF n<>output.expected_input_count THEN RAISE EXCEPTION 'evidence_input_manifest_incomplete' USING ERRCODE='23514'; END IF;
 IF output.file_kind='derived' THEN
  SELECT f.* INTO input FROM evidence_files f JOIN evidence_file_inputs i ON i.project_id=f.project_id AND i.input_file_id=f.id WHERE i.project_id=output.project_id AND i.output_file_id=output.id;
  IF output.source_kind<>input.source_kind THEN RAISE EXCEPTION 'derived_source_kind_mismatch' USING ERRCODE='23514'; END IF;
  IF output.transform_kind='normalize_orientation' THEN
   IF input.file_kind<>'original' OR output.width<>(CASE WHEN input.exif_orientation>=5 THEN input.height ELSE input.width END) OR
    output.height<>(CASE WHEN input.exif_orientation>=5 THEN input.width ELSE input.height END) THEN
    RAISE EXCEPTION 'normalization_requires_original_dimensions' USING ERRCODE='23514'; END IF;
  ELSE
   IF input.file_kind<>'derived' OR input.exif_orientation<>1 OR output.width::bigint*input.height<>output.height::bigint*input.width OR
    (output.transform_kind='redact' AND (output.width<>input.width OR output.height<>input.height OR output.transform_parameters='{}')) THEN
    RAISE EXCEPTION 'derived_geometry_or_privacy_transform_invalid' USING ERRCODE='23514'; END IF;
  END IF;
 END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_evidence_space_valid() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE original evidence_files; work evidence_files; expected jsonb; lineage boolean;
BEGIN
 IF TG_TABLE_NAME='evidence_captures' THEN
  SELECT * INTO original FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.original_file_id;
  IF original.file_kind IS DISTINCT FROM 'original' THEN RAISE EXCEPTION 'capture_requires_original' USING ERRCODE='23514'; END IF;
  IF original.source_kind='generated_fixture' AND (NEW.captured_at IS NOT NULL OR NEW.capture_time_source<>'unknown') THEN
   RAISE EXCEPTION 'generated_fixture_has_no_field_capture_time' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 SELECT * INTO original FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.original_file_id;
 SELECT * INTO work FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.working_image_id;
 WITH RECURSIVE chain(id) AS (SELECT NEW.working_image_id UNION SELECT i.input_file_id FROM evidence_file_inputs i JOIN chain c ON i.output_file_id=c.id WHERE i.project_id=NEW.project_id)
 SELECT EXISTS(SELECT 1 FROM chain WHERE id=NEW.original_file_id) INTO lineage;
 expected:=jsonb_build_object('algorithm','exif-boundary-v1','orientation',original.exif_orientation,'raw_width',original.width,'raw_height',original.height,'working_width',work.width,'working_height',work.height);
 IF original.file_kind IS DISTINCT FROM 'original' OR work.file_kind IS DISTINCT FROM 'derived' OR NOT lineage OR NEW.transform_spec<>expected THEN
  RAISE EXCEPTION 'coordinate_space_requires_exact_upright_lineage' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_evidence_annotation_published() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE head bigint; output evidence_files;
BEGIN
 SELECT current_version INTO head FROM evidence_annotations WHERE project_id=NEW.project_id AND id=NEW.annotation_id;
 IF head IS NULL OR head<NEW.version OR (NEW.version>1 AND NOT EXISTS(SELECT 1 FROM evidence_annotation_versions WHERE project_id=NEW.project_id AND annotation_id=NEW.annotation_id AND version=NEW.version-1)) THEN
  RAISE EXCEPTION 'annotation_requires_contiguous_published_version' USING ERRCODE='23514'; END IF;
 IF NEW.origin_kind='model' THEN
  SELECT * INTO output FROM evidence_files WHERE project_id=NEW.project_id AND id=NEW.model_output_file_id;
  IF output.file_kind IS DISTINCT FROM 'model_output' OR NOT EXISTS(SELECT 1 FROM evidence_file_inputs WHERE project_id=NEW.project_id AND output_file_id=output.id AND input_file_id=NEW.working_image_id) THEN
   RAISE EXCEPTION 'annotation_model_output_requires_exact_working_input' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_evidence_child_transaction() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE tx bigint;
BEGIN
 SELECT creating_transaction INTO tx FROM evidence_snapshots WHERE project_id=NEW.project_id AND id=NEW.snapshot_id;
 IF tx IS DISTINCT FROM txid_current() THEN RAISE EXCEPTION 'snapshot_members_require_creating_transaction' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END;
$$;
CREATE FUNCTION ct_evidence_snapshot_hash() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN NEW.manifest_sha256:=encode(sha256(convert_to(NEW.manifest::text,'UTF8')),'hex'); RETURN NEW; END;
$$;
CREATE FUNCTION ct_evidence_snapshot_complete() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE snap evidence_snapshots; actual jsonb; item record; valid_lineage boolean;
BEGIN
 IF TG_TABLE_NAME='evidence_snapshots' THEN snap:=NEW;
 ELSE SELECT * INTO snap FROM evidence_snapshots WHERE project_id=NEW.project_id AND id=NEW.snapshot_id; END IF;
 SELECT jsonb_build_object('files',coalesce((SELECT jsonb_agg(jsonb_build_object('file_id',file_id,'capture_id',capture_id,'role',role) ORDER BY file_id::text) FROM evidence_snapshot_files WHERE project_id=snap.project_id AND snapshot_id=snap.id),'[]'::jsonb),
 'annotations',coalesce((SELECT jsonb_agg(annotation_version_id ORDER BY annotation_version_id::text) FROM evidence_snapshot_annotations WHERE project_id=snap.project_id AND snapshot_id=snap.id),'[]'::jsonb)) INTO actual;
 IF actual<>snap.manifest OR jsonb_array_length(actual->'files')=0 THEN RAISE EXCEPTION 'snapshot_exact_manifest_required' USING ERRCODE='23514'; END IF;
 FOR item IN SELECT sf.*,f.byte_state,c.original_file_id,c.allowed_uses,c.privacy_state FROM evidence_snapshot_files sf JOIN evidence_files f ON f.project_id=sf.project_id AND f.id=sf.file_id JOIN evidence_captures c ON c.project_id=sf.project_id AND c.id=sf.capture_id WHERE sf.project_id=snap.project_id AND sf.snapshot_id=snap.id LOOP
  WITH RECURSIVE chain(id) AS (SELECT item.file_id UNION SELECT i.input_file_id FROM evidence_file_inputs i JOIN chain c ON i.output_file_id=c.id WHERE i.project_id=snap.project_id)
  SELECT EXISTS(SELECT 1 FROM chain WHERE id=item.original_file_id) INTO valid_lineage;
  IF item.byte_state='unverified' OR NOT valid_lineage OR NOT (item.allowed_uses @> ARRAY['store','review']) OR item.privacy_state='unknown' OR
   EXISTS(SELECT 1 FROM evidence_file_inputs i WHERE i.project_id=snap.project_id AND i.output_file_id=item.file_id AND NOT EXISTS(SELECT 1 FROM evidence_snapshot_files sf WHERE sf.project_id=snap.project_id AND sf.snapshot_id=snap.id AND sf.file_id=i.input_file_id)) OR
   NOT EXISTS(SELECT 1 FROM evidence_snapshot_files WHERE project_id=snap.project_id AND snapshot_id=snap.id AND file_id=item.original_file_id AND capture_id=item.capture_id) THEN
   RAISE EXCEPTION 'snapshot_file_not_admissible_or_missing_original' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF EXISTS(SELECT 1 FROM evidence_snapshot_annotations sa JOIN evidence_annotation_versions av ON av.project_id=sa.project_id AND av.id=sa.annotation_version_id WHERE sa.project_id=snap.project_id AND sa.snapshot_id=snap.id AND
  (NOT EXISTS(SELECT 1 FROM evidence_snapshot_files sf WHERE sf.project_id=snap.project_id AND sf.snapshot_id=snap.id AND sf.file_id=av.working_image_id) OR
  (av.model_output_file_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM evidence_snapshot_files sf WHERE sf.project_id=snap.project_id AND sf.snapshot_id=snap.id AND sf.file_id=av.model_output_file_id)))) THEN
  RAISE EXCEPTION 'snapshot_annotation_requires_exact_files' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END;
$$;

CREATE TRIGGER evidence_inputs_order BEFORE INSERT ON evidence_file_inputs FOR EACH ROW EXECUTE FUNCTION ct_evidence_input_guard();
CREATE CONSTRAINT TRIGGER evidence_file_complete AFTER INSERT ON evidence_files DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_file_complete();
CREATE CONSTRAINT TRIGGER evidence_input_complete AFTER INSERT ON evidence_file_inputs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_file_complete();
CREATE TRIGGER evidence_capture_original BEFORE INSERT ON evidence_captures FOR EACH ROW EXECUTE FUNCTION ct_evidence_space_valid();
CREATE TRIGGER evidence_space_lineage BEFORE INSERT ON evidence_coordinate_spaces FOR EACH ROW EXECUTE FUNCTION ct_evidence_space_valid();
CREATE TRIGGER evidence_annotation_identity BEFORE INSERT OR UPDATE OR DELETE ON evidence_annotations FOR EACH ROW EXECUTE FUNCTION ct_observation_identity_guard();
CREATE CONSTRAINT TRIGGER evidence_annotation_published AFTER INSERT ON evidence_annotation_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_annotation_published();
CREATE TRIGGER evidence_snapshot_hash BEFORE INSERT ON evidence_snapshots FOR EACH ROW EXECUTE FUNCTION ct_evidence_snapshot_hash();
CREATE TRIGGER evidence_snapshot_file_tx BEFORE INSERT ON evidence_snapshot_files FOR EACH ROW EXECUTE FUNCTION ct_evidence_child_transaction();
CREATE TRIGGER evidence_snapshot_annotation_tx BEFORE INSERT ON evidence_snapshot_annotations FOR EACH ROW EXECUTE FUNCTION ct_evidence_child_transaction();
CREATE CONSTRAINT TRIGGER evidence_snapshot_complete AFTER INSERT ON evidence_snapshots DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_snapshot_complete();
CREATE CONSTRAINT TRIGGER evidence_snapshot_file_complete AFTER INSERT ON evidence_snapshot_files DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_snapshot_complete();
CREATE CONSTRAINT TRIGGER evidence_snapshot_annotation_complete AFTER INSERT ON evidence_snapshot_annotations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_snapshot_complete();
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['evidence_files','evidence_file_inputs','evidence_captures','evidence_coordinate_spaces','evidence_annotation_versions','evidence_snapshots','evidence_snapshot_files','evidence_snapshot_annotations'] LOOP
  EXECUTE format('CREATE TRIGGER immutable_evidence BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable()',t);
 END LOOP;
END $$;

-- Replace only T032's placeholder checks; existing pending rows remain untouched.
DO $$ DECLARE c record; BEGIN
 FOR c IN SELECT conname FROM pg_constraint WHERE conrelid='observation_versions'::regclass AND contype='c' AND
  (pg_get_constraintdef(oid) LIKE '%evidence_state%' OR pg_get_constraintdef(oid) LIKE '%evidence_snapshot_id%') LOOP
  EXECUTE format('ALTER TABLE observation_versions DROP CONSTRAINT %I',c.conname);
 END LOOP;
END $$;
ALTER TABLE observation_versions ADD CONSTRAINT ck_observation_evidence_binding CHECK(
 (evidence_state='pending_t033' AND evidence_snapshot_id IS NULL) OR (evidence_state='bound' AND evidence_snapshot_id IS NOT NULL)),
 ADD CONSTRAINT fk_observation_evidence_snapshot FOREIGN KEY(project_id,evidence_snapshot_id) REFERENCES evidence_snapshots(project_id,id),
 ADD CONSTRAINT uq_observation_evidence_snapshot UNIQUE(project_id,observation_id,version,evidence_snapshot_id);
ALTER TABLE observation_candidates DROP CONSTRAINT ck_candidate_geometry_pending_t033,
 ADD COLUMN evidence_snapshot_id uuid, ADD COLUMN working_image_id uuid, ADD COLUMN coordinate_space_id uuid,
 ADD CONSTRAINT fk_candidate_observation_snapshot FOREIGN KEY(project_id,observation_id,observation_version,evidence_snapshot_id) REFERENCES observation_versions(project_id,observation_id,version,evidence_snapshot_id),
 ADD CONSTRAINT fk_candidate_evidence_space FOREIGN KEY(project_id,coordinate_space_id,working_image_id) REFERENCES evidence_coordinate_spaces(project_id,id,working_image_id),
 ADD CONSTRAINT ck_candidate_evidence_geometry CHECK(((x1 IS NULL AND y1 IS NULL AND x2 IS NULL AND y2 IS NULL AND evidence_snapshot_id IS NULL AND working_image_id IS NULL AND coordinate_space_id IS NULL) OR
 (x1 IS NOT NULL AND y1 IS NOT NULL AND x2 IS NOT NULL AND y2 IS NOT NULL AND evidence_snapshot_id IS NOT NULL AND working_image_id IS NOT NULL AND coordinate_space_id IS NOT NULL)) IS TRUE);
CREATE FUNCTION ct_evidence_observation_binding() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
 IF NEW.evidence_snapshot_id IS NULL THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='observation_versions' THEN
  IF EXISTS(SELECT 1 FROM evidence_snapshot_files sf JOIN evidence_captures c ON c.project_id=sf.project_id AND c.id=sf.capture_id WHERE sf.project_id=NEW.project_id AND sf.snapshot_id=NEW.evidence_snapshot_id AND
   (c.asset_id<>NEW.asset_id OR c.asset_version<>NEW.asset_version OR c.asset_kind<>NEW.asset_kind)) THEN
   RAISE EXCEPTION 'observation_snapshot_asset_context_mismatch' USING ERRCODE='23514'; END IF;
 ELSE
  IF NOT EXISTS(SELECT 1 FROM evidence_snapshot_files WHERE project_id=NEW.project_id AND snapshot_id=NEW.evidence_snapshot_id AND file_id=NEW.working_image_id) THEN
   RAISE EXCEPTION 'candidate_working_image_missing_from_snapshot' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END;
$$;
CREATE CONSTRAINT TRIGGER bound_observation_evidence AFTER INSERT ON observation_versions DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_observation_binding();
CREATE CONSTRAINT TRIGGER bound_candidate_evidence AFTER INSERT ON observation_candidates DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ct_evidence_observation_binding();
