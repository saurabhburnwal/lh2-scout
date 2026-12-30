CREATE TABLE IF NOT EXISTS runs (
 id text PRIMARY KEY,
 trigger text NOT NULL,
 revision text NOT NULL,
 started_at timestamptz NOT NULL DEFAULT now(),
 ended_at timestamptz,
 status text NOT NULL DEFAULT 'running',
 stage text NOT NULL DEFAULT 'Reading Sheet',
 new_rows int NOT NULL DEFAULT 0,
 skipped int NOT NULL DEFAULT 0,
 failed int NOT NULL DEFAULT 0,
 synced int NOT NULL DEFAULT 0,
 model_calls int NOT NULL DEFAULT 0,
 opportunities int NOT NULL DEFAULT 0,
 error text
);
CREATE TABLE IF NOT EXISTS assessments (
 research_key text PRIMARY KEY,
 id uuid UNIQUE NOT NULL DEFAULT gen_random_uuid(),
 company text NOT NULL,
 domain text NOT NULL,
 country text NOT NULL,
 status text NOT NULL,
 reason text NOT NULL DEFAULT '',
 opportunities jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_array_length(opportunities) <= 3),
 primary_index int,
 abstention jsonb,
 updated_at timestamptz NOT NULL DEFAULT now(),
 next_retry timestamptz,
 failures int NOT NULL DEFAULT 0,
 CHECK ((primary_index IS NULL AND jsonb_array_length(opportunities)=0)
     OR (primary_index IS NOT NULL AND primary_index=0 AND jsonb_array_length(opportunities)>0))
);
CREATE TABLE IF NOT EXISTS sheet_rows (
 sheet_id text NOT NULL,
 uid uuid NOT NULL,
 fingerprint text NOT NULL,
 research_key text REFERENCES assessments,
 state text NOT NULL DEFAULT 'pending',
 attempts int NOT NULL DEFAULT 0,
 next_retry timestamptz,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(sheet_id,uid)
);
CREATE INDEX IF NOT EXISTS sheet_rows_fingerprint ON sheet_rows(fingerprint);
CREATE TABLE IF NOT EXISTS model_attempts (
 research_key text PRIMARY KEY REFERENCES assessments,
 owner text NOT NULL REFERENCES runs,
 reserved_at timestamptz NOT NULL DEFAULT now(),
 dispatched_at timestamptz,
 received_at timestamptz,
 requests int NOT NULL DEFAULT 0 CHECK (requests IN (0,1)),
 state text NOT NULL DEFAULT 'RESERVED',
 provider_id text,
 model text NOT NULL,
 payload text
);
CREATE TABLE IF NOT EXISTS evidence (
 research_key text NOT NULL REFERENCES assessments,
 id text NOT NULL,
 url text NOT NULL,
 publisher text NOT NULL,
 source_group text NOT NULL,
 passage text NOT NULL,
 method text NOT NULL,
 fetched_at timestamptz NOT NULL,
 content_hash text NOT NULL,
 interaction text,
 page_text text NOT NULL,
 PRIMARY KEY(research_key,id)
);
CREATE OR REPLACE VIEW public_attempts AS
 SELECT research_key, owner, requests, state, model, dispatched_at, received_at
 FROM model_attempts;
CREATE OR REPLACE VIEW public_evidence AS
 SELECT research_key,id,url,publisher,source_group,passage,method,fetched_at,content_hash,interaction
 FROM evidence;
