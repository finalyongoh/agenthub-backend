-- Disposable integration fixture matching AgentTrace's table contracts.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE repository_snapshots (
    snapshot_id uuid PRIMARY KEY,
    repository_id uuid NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    commit_sha varchar(40) NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE agenttrace_repository_analyses (
                analysis_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                repository_id uuid NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
                snapshot_id uuid NOT NULL REFERENCES repository_snapshots(snapshot_id) ON DELETE CASCADE,
                analysis_version varchar(50) NOT NULL,
                status varchar(40) NOT NULL,
                agent_type varchar(30) NOT NULL DEFAULT 'Unknown',
                result_json jsonb NOT NULL,
                model_name varchar(120),
                prompt_version varchar(80),
                analysis_completed_at timestamptz,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (repository_id, snapshot_id, analysis_version),
                CONSTRAINT chk_agenttrace_repository_analyses_status CHECK (status IN ('completed', 'completed_with_limitations')),
                CONSTRAINT chk_agenttrace_repository_analyses_agent_type CHECK (
                    agent_type IN ('MCP', 'Skill', 'Eval', 'ToolUse', 'Framework', 'Other', 'Unknown')
                )
            );

CREATE TABLE analysis_reports (
                report_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                analysis_id uuid NOT NULL REFERENCES agenttrace_repository_analyses(analysis_id) ON DELETE CASCADE,
                lang varchar(10) NOT NULL,
                title varchar(255) NOT NULL,
                body_markdown text NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (analysis_id, lang)
            );

CREATE TABLE source_chunks (
                chunk_id varchar(64) PRIMARY KEY,
                snapshot_id uuid NOT NULL REFERENCES repository_snapshots(snapshot_id) ON DELETE CASCADE,
                file_path text NOT NULL,
                content text NOT NULL,
                start_line integer,
                end_line integer,
                symbol text,
                content_hash varchar(120) NOT NULL,
                chunk_type varchar(30) NOT NULL DEFAULT 'code',
                embedding vector(1536),
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT chk_source_chunks_type CHECK (chunk_type IN ('code', 'doc', 'config', 'other'))
            );
