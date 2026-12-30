-- The owner runs this file in one transaction. Wait for active workers to finish.
SELECT pg_advisory_xact_lock(27392654);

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
 research_key text NOT NULL REFERENCES assessments,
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
CREATE OR REPLACE VIEW public_evidence AS
 SELECT research_key,id,url,publisher,source_group,passage,method,fetched_at,content_hash,interaction
 FROM evidence;

-- Additive upgrade. Existing reservations and assessments keep their identities.
ALTER TABLE assessments ADD COLUMN IF NOT EXISTS collection jsonb NOT NULL DEFAULT '{}';
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS http_status int;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS retry_after int;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS elapsed_ms int;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS stage text;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS receipt bytea;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS deferred int NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS provider_health (
 provider text NOT NULL,
 model text NOT NULL,
 streak int NOT NULL DEFAULT 0,
 next_eligible timestamptz,
 PRIMARY KEY(provider,model)
);
CREATE TABLE IF NOT EXISTS collection_history (
 research_key text NOT NULL REFERENCES assessments,
 run_id text NOT NULL REFERENCES runs,
 collected_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL,
 reason text NOT NULL,
 diagnostics jsonb NOT NULL,
 next_retry timestamptz,
 PRIMARY KEY (research_key, run_id)
);
CREATE TABLE IF NOT EXISTS sheet_snapshots (
 sheet_id text PRIMARY KEY,
 read_at timestamptz NOT NULL DEFAULT now(),
 -- One key per input UUID. Duplicate keys intentionally count alias rows.
 keys text[] NOT NULL
);
CREATE OR REPLACE VIEW public_membership WITH (security_barrier=true) AS
 SELECT read_at, k.research_key, count(k.research_key)::int AS row_count
 FROM sheet_snapshots s LEFT JOIN LATERAL unnest(s.keys) k(research_key) ON true
 WHERE encode(sha256(convert_to(s.sheet_id, 'UTF8')), 'hex') =
       current_setting('scout.workbook', true)
 GROUP BY read_at, k.research_key;
-- Keep every HTTP reservation, including the original one on upgraded databases.
-- The range and composite key bound a research key to three slots for its lifetime.
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS attempt_no smallint NOT NULL
 DEFAULT 1 CHECK (attempt_no BETWEEN 1 AND 3);
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS generated boolean;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS packet_digest text;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS error_kind text;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS retry_eligible boolean NOT NULL DEFAULT false;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS next_retry timestamptz;
ALTER TABLE model_attempts ADD COLUMN IF NOT EXISTS authorized_at timestamptz;
DO $$
BEGIN
 IF EXISTS (SELECT FROM pg_constraint WHERE conrelid='model_attempts'::regclass
            AND contype='p' AND cardinality(conkey)=1) THEN
   ALTER TABLE model_attempts DROP CONSTRAINT model_attempts_pkey;
 END IF;
 IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='model_attempts'::regclass
                AND contype='p') THEN
   ALTER TABLE model_attempts ADD PRIMARY KEY (research_key,attempt_no);
 END IF;
 IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='model_attempts'::regclass
                AND conname='retry_requires_failure') THEN
   ALTER TABLE model_attempts ADD CONSTRAINT retry_requires_failure CHECK (
    NOT retry_eligible OR (
     attempt_no<3 AND requests=1 AND dispatched_at IS NOT NULL AND next_retry IS NOT NULL
     AND state='PROVIDER_ERROR' AND error_kind='transient' AND http_status IN (429,500,502,503,504)
     AND generated IS NOT TRUE AND payload IS NULL AND packet_digest IS NOT NULL
    ) IS TRUE);
 END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS one_slot_per_scan ON model_attempts(research_key,owner);
-- Never allow a second reservation alongside a success, ambiguous outcome or active slot.
CREATE UNIQUE INDEX IF NOT EXISTS one_non_error_attempt ON model_attempts(research_key)
 WHERE state <> 'PROVIDER_ERROR' OR generated IS TRUE;

-- Historical counters were not recorded independently. Unknown stays NULL.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS successful_generations int;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS validated_assessments int;
ALTER TABLE runs ALTER COLUMN successful_generations SET DEFAULT 0;
ALTER TABLE runs ALTER COLUMN validated_assessments SET DEFAULT 0;
UPDATE model_attempts SET generated=true WHERE generated IS NULL AND state='VALIDATED';
-- Legacy errors are held. Backfill only exact reason strings emitted by the old worker.
UPDATE model_attempts m SET error_kind='legacy',
 http_status=coalesce(m.http_status,substring(a.reason FROM
    '^Provider HTTP ([0-9]{3})[.] (?:Review manually|Attempt spent)[.]$')::int)
 FROM assessments a WHERE a.research_key=m.research_key AND m.state='PROVIDER_ERROR'
 AND m.attempt_no=1 AND m.error_kind IS NULL;

CREATE OR REPLACE VIEW public_attempt_history AS
 SELECT research_key,owner,attempt_no,requests,state,model,dispatched_at,received_at,
        http_status,retry_after,elapsed_ms,stage,generated,error_kind,retry_eligible,next_retry
 FROM model_attempts;

-- Retain exactly one summary per company and the original column ordering on upgrades.
CREATE OR REPLACE VIEW public_attempts AS
 SELECT DISTINCT ON (research_key) research_key,owner,
        (sum(requests) OVER per_key)::int AS requests,state,model,dispatched_at,received_at,
        http_status,retry_after,elapsed_ms,stage,attempt_no,error_kind,retry_eligible,next_retry,
        (sum(generated::int) OVER per_key)::int AS successful_generations,
        (sum((state='VALIDATED')::int) OVER per_key)::int AS validated_assessments
 FROM public_attempt_history
 WINDOW per_key AS (PARTITION BY research_key)
 ORDER BY research_key,attempt_no DESC;

-- Store a replaced, unspent collection packet before refreshing it.
CREATE TABLE IF NOT EXISTS collection_archive (
 research_key text NOT NULL REFERENCES assessments,
 run_id text NOT NULL REFERENCES runs,
 prior_status text NOT NULL,
 prior_reason text NOT NULL,
 prior_diagnostics jsonb NOT NULL,
 prior_retry timestamptz,
 prior_evidence jsonb,
 PRIMARY KEY (research_key,run_id)
);
