CREATE TABLE knowledge_documents (
 id uuid PRIMARY KEY,project_id uuid NOT NULL REFERENCES projects(id),code text NOT NULL CHECK(length(code) BETWEEN 1 AND 96),
 quarantined_source boolean NOT NULL,revision bigint NOT NULL CHECK(revision>0),created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(project_id,id), UNIQUE(project_id,code)
);
CREATE TABLE knowledge_editions (
 project_id uuid NOT NULL,document_id uuid NOT NULL,version bigint NOT NULL CHECK(version>0),edition text NOT NULL,title text NOT NULL,
 source_reference text NOT NULL,rights_reference text NOT NULL,professional_scope text NOT NULL,materials text[] NOT NULL CHECK(cardinality(materials)>0),
 applicability text NOT NULL,original_text text NOT NULL CHECK(octet_length(original_text)<=524288),source_sha256 text NOT NULL CHECK(length(source_sha256)=64),
 fingerprint text NOT NULL CHECK(length(fingerprint)=64),valid_from timestamptz NOT NULL,valid_until timestamptz, CHECK(valid_until IS NULL OR valid_until>valid_from),
 author_account_id uuid NOT NULL REFERENCES accounts(id),author_actor_id uuid NOT NULL REFERENCES actor_subjects(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(project_id,document_id,version),UNIQUE(project_id,document_id,edition),
 FOREIGN KEY(project_id,document_id) REFERENCES knowledge_documents(project_id,id)
);
CREATE TABLE knowledge_fragments (
 project_id uuid NOT NULL,document_id uuid NOT NULL,version bigint NOT NULL,ordinal integer NOT NULL CHECK(ordinal>0),
 start_offset integer NOT NULL CHECK(start_offset>=0),end_offset integer NOT NULL CHECK(end_offset>start_offset),
 page_from integer NOT NULL CHECK(page_from>0),page_to integer NOT NULL CHECK(page_to>=page_from),paragraph integer NOT NULL CHECK(paragraph>0),text text NOT NULL,
 PRIMARY KEY(project_id,document_id,version,ordinal),CHECK(char_length(text)=end_offset-start_offset),
 FOREIGN KEY(project_id,document_id,version) REFERENCES knowledge_editions(project_id,document_id,version)
);
CREATE TABLE knowledge_events (
 project_id uuid NOT NULL,document_id uuid NOT NULL,revision bigint NOT NULL CHECK(revision>0),version bigint NOT NULL,
 state text NOT NULL CHECK(state IN ('quarantined','draft','in_review','reviewed','effective','withdrawn')),
 basis text NOT NULL CHECK(length(btrim(basis))>0),actor_id uuid NOT NULL REFERENCES actor_subjects(id),account_id uuid NOT NULL REFERENCES accounts(id),
 operation_id uuid NOT NULL UNIQUE,request_id uuid NOT NULL,key_digest text NOT NULL CHECK(length(key_digest)=64),fingerprint text NOT NULL CHECK(length(fingerprint)=64),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),PRIMARY KEY(project_id,document_id,revision),UNIQUE(project_id,account_id,key_digest),
 FOREIGN KEY(project_id,document_id,version) REFERENCES knowledge_editions(project_id,document_id,version)
);
ALTER TABLE knowledge_documents ADD CONSTRAINT fk_knowledge_head FOREIGN KEY(project_id,id,revision)
 REFERENCES knowledge_events(project_id,document_id,revision) DEFERRABLE INITIALLY DEFERRED;
CREATE TRIGGER immutable_knowledge_edition BEFORE UPDATE OR DELETE ON knowledge_editions FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_knowledge_fragment BEFORE UPDATE OR DELETE ON knowledge_fragments FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE TRIGGER immutable_knowledge_event BEFORE UPDATE OR DELETE ON knowledge_events FOR EACH ROW EXECUTE FUNCTION ct_observation_history_immutable();
CREATE FUNCTION ct_knowledge_head_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN IF TG_OP='DELETE' OR NEW.revision<>OLD.revision+1 OR (to_jsonb(NEW)-'revision')<>(to_jsonb(OLD)-'revision')
 THEN RAISE EXCEPTION 'immutable_knowledge_identity' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
CREATE TRIGGER knowledge_head_guard BEFORE UPDATE OR DELETE ON knowledge_documents FOR EACH ROW EXECUTE FUNCTION ct_knowledge_head_guard();
CREATE INDEX ix_knowledge_event_version ON knowledge_events(project_id,document_id,version,revision DESC);
CREATE FUNCTION ct_knowledge_fragment_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE original text;
BEGIN
 SELECT original_text INTO STRICT original FROM knowledge_editions WHERE project_id=NEW.project_id AND document_id=NEW.document_id AND version=NEW.version;
 IF NEW.text IS DISTINCT FROM substring(original FROM NEW.start_offset+1 FOR NEW.end_offset-NEW.start_offset)
 THEN RAISE EXCEPTION 'knowledge_fragment_source_mismatch' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER knowledge_fragment_guard BEFORE INSERT ON knowledge_fragments FOR EACH ROW EXECUTE FUNCTION ct_knowledge_fragment_guard();
CREATE FUNCTION ct_knowledge_event_guard() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE doc knowledge_documents%ROWTYPE; prior knowledge_events%ROWTYPE;
BEGIN
 SELECT * INTO STRICT doc FROM knowledge_documents WHERE project_id=NEW.project_id AND id=NEW.document_id;
 IF doc.revision<>NEW.revision OR NOT EXISTS(SELECT 1 FROM accounts WHERE id=NEW.account_id AND actor_subject_id=NEW.actor_id)
 THEN RAISE EXCEPTION 'knowledge_event_identity_or_head' USING ERRCODE='23514'; END IF;
 SELECT * INTO prior FROM knowledge_events WHERE project_id=NEW.project_id AND document_id=NEW.document_id AND version=NEW.version ORDER BY revision DESC LIMIT 1;
 IF NOT (CASE
    WHEN prior.revision IS NULL THEN NEW.state=(CASE WHEN doc.quarantined_source THEN 'quarantined' ELSE 'draft' END)
       AND EXISTS(SELECT 1 FROM knowledge_fragments WHERE project_id=NEW.project_id AND document_id=NEW.document_id AND version=NEW.version)
       AND EXISTS(SELECT 1 FROM knowledge_editions WHERE project_id=NEW.project_id AND document_id=NEW.document_id AND version=NEW.version AND author_actor_id=NEW.actor_id)
    WHEN doc.quarantined_source THEN false
    WHEN prior.state='draft' THEN NEW.state='in_review'
    WHEN prior.state='in_review' THEN NEW.state='reviewed' AND NOT EXISTS(
       SELECT 1 FROM knowledge_editions WHERE project_id=NEW.project_id AND document_id=NEW.document_id AND version<=NEW.version AND author_actor_id=NEW.actor_id)
    WHEN prior.state='reviewed' THEN NEW.state='effective'
    WHEN prior.state='effective' THEN NEW.state='withdrawn'
    ELSE false END)
 THEN RAISE EXCEPTION 'knowledge_state_transition' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER knowledge_event_guard BEFORE INSERT ON knowledge_events FOR EACH ROW EXECUTE FUNCTION ct_knowledge_event_guard();
