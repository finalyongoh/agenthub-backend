-- Initial shared schema captured from Hibernate and AgentTrace on disposable PostgreSQL 16.
-- Existing databases require explicit schemaAdopt validation before baseline adoption.

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

COMMENT ON EXTENSION vector IS 'vector data type and ivfflat and hnsw access methods';

CREATE TABLE public.agenttrace_repository_analyses (
    analysis_id uuid DEFAULT gen_random_uuid() NOT NULL,
    repository_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    analysis_version character varying(50) NOT NULL,
    status character varying(40) NOT NULL,
    agent_type character varying(30) DEFAULT 'Unknown'::character varying NOT NULL,
    result_json jsonb NOT NULL,
    model_name character varying(120),
    prompt_version character varying(80),
    analysis_completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_agenttrace_repository_analyses_agent_type CHECK (((agent_type)::text = ANY ((ARRAY['MCP'::character varying, 'Skill'::character varying, 'Eval'::character varying, 'ToolUse'::character varying, 'Framework'::character varying, 'Other'::character varying, 'Unknown'::character varying])::text[]))),
    CONSTRAINT chk_agenttrace_repository_analyses_status CHECK (((status)::text = ANY ((ARRAY['completed'::character varying, 'completed_with_limitations'::character varying])::text[])))
);

CREATE TABLE public.analysis_jobs (
    job_id uuid DEFAULT gen_random_uuid() NOT NULL,
    analysis_id uuid,
    repository_id uuid NOT NULL,
    snapshot_id uuid NOT NULL,
    analysis_version character varying(50) NOT NULL,
    status character varying(30) NOT NULL,
    error_message text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    heartbeat_at timestamp with time zone
);

CREATE TABLE public.analysis_reports (
    report_id uuid DEFAULT gen_random_uuid() NOT NULL,
    analysis_id uuid NOT NULL,
    lang character varying(10) NOT NULL,
    title character varying(255) NOT NULL,
    body_markdown text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.batch_sync_logs (
    id uuid NOT NULL,
    agent_related_count integer NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    ended_at timestamp(6) with time zone,
    error_message text,
    failed_count integer NOT NULL,
    job_name character varying(100) NOT NULL,
    readme_fetched_count integer NOT NULL,
    saved_count integer NOT NULL,
    searched_count integer NOT NULL,
    skipped_count integer NOT NULL,
    started_at timestamp(6) with time zone NOT NULL,
    status character varying(20) NOT NULL,
    CONSTRAINT batch_sync_logs_status_check CHECK (((status)::text = ANY ((ARRAY['STARTED'::character varying, 'COMPLETED'::character varying, 'FAILED'::character varying])::text[])))
);

CREATE TABLE public.content_indices (
    index_id uuid DEFAULT gen_random_uuid() NOT NULL,
    snapshot_id uuid NOT NULL,
    chunking_version character varying(50) NOT NULL,
    embedding_model character varying(100) NOT NULL,
    embedding_dimension integer NOT NULL,
    index_version character varying(50) NOT NULL,
    status character varying(30) DEFAULT 'PENDING'::character varying NOT NULL,
    error_message text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_content_indices_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'BUILDING'::character varying, 'COMPLETED'::character varying, 'FAILED'::character varying])::text[])))
);

CREATE TABLE public.content_reports (
    report_id uuid NOT NULL,
    category character varying(80) NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    reason text NOT NULL,
    status character varying(20) NOT NULL,
    target_id uuid NOT NULL,
    target_type character varying(40) NOT NULL,
    reporter_id uuid NOT NULL,
    CONSTRAINT content_reports_status_check CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'REVIEWED'::character varying, 'REJECTED'::character varying, 'RESOLVED'::character varying])::text[]))),
    CONSTRAINT content_reports_target_type_check CHECK (((target_type)::text = ANY ((ARRAY['POST'::character varying, 'POST_COMMENT'::character varying, 'DISCUSSION'::character varying, 'DISCUSSION_COMMENT'::character varying, 'REPOSITORY_ANALYSIS'::character varying])::text[])))
);

CREATE TABLE public.discussion_comments (
    comment_id uuid NOT NULL,
    body text NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    discussion_id uuid NOT NULL,
    user_id uuid NOT NULL
);

CREATE TABLE public.discussion_likes (
    like_id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    discussion_id uuid NOT NULL,
    user_id uuid NOT NULL
);

CREATE TABLE public.post_comments (
    comment_id uuid NOT NULL,
    body text NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    post_id uuid NOT NULL,
    user_id uuid NOT NULL
);

CREATE TABLE public.post_likes (
    like_id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    post_id uuid NOT NULL,
    user_id uuid NOT NULL
);

CREATE TABLE public.posts (
    post_id uuid NOT NULL,
    body text NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    image_filename character varying(100),
    status character varying(20) NOT NULL,
    title character varying(200) NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL,
    user_id uuid NOT NULL,
    CONSTRAINT posts_status_check CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'HIDDEN'::character varying, 'DELETED'::character varying])::text[])))
);

CREATE TABLE public.repositories (
    id uuid NOT NULL,
    agent_category character varying(50),
    is_agent_related boolean NOT NULL,
    agent_score integer NOT NULL,
    archived boolean NOT NULL,
    clone_url character varying(500),
    created_at timestamp(6) with time zone NOT NULL,
    default_branch character varying(100),
    description text,
    description_ko text,
    fork boolean NOT NULL,
    forks integer NOT NULL,
    full_name character varying(300) NOT NULL,
    github_created_at timestamp(6) with time zone,
    github_id bigint NOT NULL,
    github_updated_at timestamp(6) with time zone,
    homepage character varying(500),
    html_url character varying(500),
    language character varying(100),
    last_fetched_at timestamp(6) with time zone,
    license character varying(200),
    name character varying(150) NOT NULL,
    open_issues integer NOT NULL,
    owner character varying(150) NOT NULL,
    pushed_at timestamp(6) with time zone,
    readme_summary character varying(500),
    stars integer NOT NULL,
    topics text,
    updated_at timestamp(6) with time zone NOT NULL,
    watchers integer NOT NULL
);

CREATE TABLE public.repository_analyses (
    id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    error_message text,
    repository_id uuid NOT NULL,
    requested_at timestamp(6) with time zone NOT NULL,
    result_json jsonb,
    snapshot_id uuid,
    status character varying(40) NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL
);

CREATE TABLE public.repository_bookmarks (
    id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    repository_id uuid NOT NULL,
    user_id uuid NOT NULL
);

CREATE TABLE public.repository_change_logs (
    id uuid NOT NULL,
    change_type character varying(50) NOT NULL,
    detected_at timestamp(6) with time zone NOT NULL,
    field_name character varying(100) NOT NULL,
    new_sha text,
    new_value text,
    old_sha text,
    old_value text,
    repository_id uuid NOT NULL
);

CREATE TABLE public.repository_discussions (
    discussion_id uuid NOT NULL,
    body text NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    image_filename character varying(100),
    repository_id uuid NOT NULL,
    status character varying(20) NOT NULL,
    title character varying(200) NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL,
    user_id uuid NOT NULL,
    CONSTRAINT repository_discussions_status_check CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'HIDDEN'::character varying, 'DELETED'::character varying])::text[])))
);

CREATE TABLE public.repository_file_trees (
    id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    fetched_at timestamp(6) with time zone NOT NULL,
    path_count integer NOT NULL,
    tree_json text NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL,
    repository_id uuid NOT NULL
);

CREATE TABLE public.repository_metric_snapshots (
    id uuid NOT NULL,
    captured_on date NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    forks integer NOT NULL,
    open_issues integer NOT NULL,
    pushed_at timestamp(6) with time zone,
    stars integer NOT NULL,
    watchers integer NOT NULL,
    repository_id uuid NOT NULL
);

CREATE TABLE public.repository_notifications (
    id uuid NOT NULL,
    change_key character varying(200) NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    message character varying(500) NOT NULL,
    new_sha character varying(100),
    old_sha character varying(100),
    is_read boolean NOT NULL,
    read_at timestamp(6) with time zone,
    type character varying(50) NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL,
    repository_id uuid NOT NULL,
    user_id uuid NOT NULL
);

CREATE TABLE public.repository_readmes (
    id uuid NOT NULL,
    content text,
    content_length integer NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    fetched_at timestamp(6) with time zone NOT NULL,
    path character varying(200) NOT NULL,
    sha character varying(100),
    is_truncated boolean NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL,
    repository_id uuid NOT NULL
);

CREATE TABLE public.repository_snapshots (
    snapshot_id uuid NOT NULL,
    repository_id uuid NOT NULL,
    commit_sha character varying(40) NOT NULL,
    stars integer DEFAULT 0,
    forks integer DEFAULT 0,
    open_issues integer DEFAULT 0,
    watchers integer DEFAULT 0,
    captured_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.source_chunks (
    chunk_id character varying(64) NOT NULL,
    snapshot_id uuid NOT NULL,
    file_path text NOT NULL,
    content text NOT NULL,
    start_line integer,
    end_line integer,
    symbol text,
    content_hash character varying(120) NOT NULL,
    chunk_type character varying(30) DEFAULT 'code'::character varying NOT NULL,
    embedding public.vector(1536),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT chk_source_chunks_type CHECK (((chunk_type)::text = ANY ((ARRAY['code'::character varying, 'doc'::character varying, 'config'::character varying, 'other'::character varying])::text[])))
);

CREATE TABLE public.trend_reports (
    id uuid NOT NULL,
    content_json text NOT NULL,
    error_message text,
    generated_at timestamp(6) with time zone NOT NULL,
    model_name character varying(100),
    period_end date NOT NULL,
    period_start date NOT NULL,
    prompt_version character varying(100),
    status character varying(20) NOT NULL,
    title character varying(300) NOT NULL,
    CONSTRAINT trend_reports_status_check CHECK (((status)::text = ANY ((ARRAY['PUBLISHED'::character varying, 'FAILED'::character varying])::text[])))
);

CREATE TABLE public.user_social_accounts (
    social_account_id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    provider character varying(20) NOT NULL,
    provider_id character varying(255) NOT NULL,
    user_id uuid NOT NULL,
    CONSTRAINT user_social_accounts_provider_check CHECK (((provider)::text = ANY ((ARRAY['GOOGLE'::character varying, 'GITHUB'::character varying])::text[])))
);

CREATE TABLE public.users (
    user_id uuid NOT NULL,
    created_at timestamp(6) with time zone NOT NULL,
    email character varying(255) NOT NULL,
    nickname character varying(100) NOT NULL,
    password character varying(255) NOT NULL,
    profile_image_filename character varying(255),
    role character varying(20) NOT NULL,
    status character varying(20) NOT NULL,
    updated_at timestamp(6) with time zone NOT NULL,
    CONSTRAINT users_role_check CHECK (((role)::text = ANY ((ARRAY['USER'::character varying, 'ADMIN'::character varying])::text[]))),
    CONSTRAINT users_status_check CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'RESTRICTED'::character varying, 'DELETED'::character varying])::text[])))
);

ALTER TABLE ONLY public.agenttrace_repository_analyses
    ADD CONSTRAINT agenttrace_repository_analyse_repository_id_snapshot_id_ana_key UNIQUE (repository_id, snapshot_id, analysis_version);

ALTER TABLE ONLY public.agenttrace_repository_analyses
    ADD CONSTRAINT agenttrace_repository_analyses_pkey PRIMARY KEY (analysis_id);

ALTER TABLE ONLY public.analysis_jobs
    ADD CONSTRAINT analysis_jobs_pkey PRIMARY KEY (job_id);

ALTER TABLE ONLY public.analysis_reports
    ADD CONSTRAINT analysis_reports_analysis_id_lang_key UNIQUE (analysis_id, lang);

ALTER TABLE ONLY public.analysis_reports
    ADD CONSTRAINT analysis_reports_pkey PRIMARY KEY (report_id);

ALTER TABLE ONLY public.batch_sync_logs
    ADD CONSTRAINT batch_sync_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.content_indices
    ADD CONSTRAINT content_indices_pkey PRIMARY KEY (index_id);

ALTER TABLE ONLY public.content_indices
    ADD CONSTRAINT content_indices_snapshot_id_chunking_version_embedding_mode_key UNIQUE (snapshot_id, chunking_version, embedding_model, embedding_dimension, index_version);

ALTER TABLE ONLY public.content_reports
    ADD CONSTRAINT content_reports_pkey PRIMARY KEY (report_id);

ALTER TABLE ONLY public.discussion_comments
    ADD CONSTRAINT discussion_comments_pkey PRIMARY KEY (comment_id);

ALTER TABLE ONLY public.discussion_likes
    ADD CONSTRAINT discussion_likes_pkey PRIMARY KEY (like_id);

ALTER TABLE ONLY public.post_comments
    ADD CONSTRAINT post_comments_pkey PRIMARY KEY (comment_id);

ALTER TABLE ONLY public.post_likes
    ADD CONSTRAINT post_likes_pkey PRIMARY KEY (like_id);

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT posts_pkey PRIMARY KEY (post_id);

ALTER TABLE ONLY public.repositories
    ADD CONSTRAINT repositories_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_analyses
    ADD CONSTRAINT repository_analyses_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_bookmarks
    ADD CONSTRAINT repository_bookmarks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_change_logs
    ADD CONSTRAINT repository_change_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_discussions
    ADD CONSTRAINT repository_discussions_pkey PRIMARY KEY (discussion_id);

ALTER TABLE ONLY public.repository_file_trees
    ADD CONSTRAINT repository_file_trees_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_metric_snapshots
    ADD CONSTRAINT repository_metric_snapshots_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_notifications
    ADD CONSTRAINT repository_notifications_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_readmes
    ADD CONSTRAINT repository_readmes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.repository_snapshots
    ADD CONSTRAINT repository_snapshots_pkey PRIMARY KEY (snapshot_id);

ALTER TABLE ONLY public.source_chunks
    ADD CONSTRAINT source_chunks_pkey PRIMARY KEY (chunk_id);

ALTER TABLE ONLY public.trend_reports
    ADD CONSTRAINT trend_reports_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.discussion_likes
    ADD CONSTRAINT uk_discussion_likes_discussion_user UNIQUE (discussion_id, user_id);

ALTER TABLE ONLY public.post_likes
    ADD CONSTRAINT uk_post_likes_post_user UNIQUE (post_id, user_id);

ALTER TABLE ONLY public.repository_bookmarks
    ADD CONSTRAINT uk_repository_bookmarks_user_repository UNIQUE (user_id, repository_id);

ALTER TABLE ONLY public.repository_metric_snapshots
    ADD CONSTRAINT uk_repository_metric_snapshot_day UNIQUE (repository_id, captured_on);

ALTER TABLE ONLY public.repository_notifications
    ADD CONSTRAINT uk_repository_notifications_unique_change UNIQUE (user_id, repository_id, type, change_key);

ALTER TABLE ONLY public.user_social_accounts
    ADD CONSTRAINT uk_social_provider_provider_id UNIQUE (provider, provider_id);

ALTER TABLE ONLY public.user_social_accounts
    ADD CONSTRAINT uk_social_user_provider UNIQUE (user_id, provider);

ALTER TABLE ONLY public.trend_reports
    ADD CONSTRAINT uk_trend_report_period UNIQUE (period_start, period_end);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT uk_users_email UNIQUE (email);

ALTER TABLE ONLY public.repositories
    ADD CONSTRAINT ukbihm8ymvukpgtkfmebp39j07g UNIQUE (github_id);

ALTER TABLE ONLY public.repository_readmes
    ADD CONSTRAINT ukls0200nn04iyod35n3flt1asn UNIQUE (repository_id);

ALTER TABLE ONLY public.repository_file_trees
    ADD CONSTRAINT ukpsostf7445ue363dcg9fxfny0 UNIQUE (repository_id);

ALTER TABLE ONLY public.repositories
    ADD CONSTRAINT ukt6wa26ea41vusyfc7qcp41hf0 UNIQUE (full_name);

ALTER TABLE ONLY public.user_social_accounts
    ADD CONSTRAINT user_social_accounts_pkey PRIMARY KEY (social_account_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (user_id);

CREATE INDEX idx_content_reports_reporter ON public.content_reports USING btree (reporter_id);

CREATE INDEX idx_content_reports_status_created ON public.content_reports USING btree (status, created_at);

CREATE INDEX idx_content_reports_target ON public.content_reports USING btree (target_type, target_id);

CREATE INDEX idx_discussion_comments_discussion_created ON public.discussion_comments USING btree (discussion_id, created_at);

CREATE INDEX idx_discussion_comments_user_id ON public.discussion_comments USING btree (user_id);

CREATE INDEX idx_discussion_likes_discussion_id ON public.discussion_likes USING btree (discussion_id);

CREATE INDEX idx_metric_snapshots_day ON public.repository_metric_snapshots USING btree (captured_on);

CREATE INDEX idx_post_comments_post_created ON public.post_comments USING btree (post_id, created_at);

CREATE INDEX idx_post_comments_user_id ON public.post_comments USING btree (user_id);

CREATE INDEX idx_post_likes_post_id ON public.post_likes USING btree (post_id);

CREATE INDEX idx_posts_created_at ON public.posts USING btree (created_at);

CREATE INDEX idx_posts_user_id ON public.posts USING btree (user_id);

CREATE INDEX idx_repositories_agent_category ON public.repositories USING btree (agent_category);

CREATE INDEX idx_repositories_is_agent_related ON public.repositories USING btree (is_agent_related);

CREATE INDEX idx_repositories_pushed_at ON public.repositories USING btree (pushed_at);

CREATE INDEX idx_repositories_stars ON public.repositories USING btree (stars);

CREATE INDEX idx_repository_bookmarks_repository_id ON public.repository_bookmarks USING btree (repository_id);

CREATE INDEX idx_repository_bookmarks_user_id ON public.repository_bookmarks USING btree (user_id);

CREATE INDEX idx_repository_change_logs_detected_at ON public.repository_change_logs USING btree (detected_at);

CREATE INDEX idx_repository_change_logs_repository_id ON public.repository_change_logs USING btree (repository_id);

CREATE INDEX idx_repository_discussions_repository_created ON public.repository_discussions USING btree (repository_id, created_at);

CREATE INDEX idx_repository_discussions_user_id ON public.repository_discussions USING btree (user_id);

CREATE INDEX idx_repository_file_trees_fetched_at ON public.repository_file_trees USING btree (fetched_at);

CREATE INDEX idx_repository_notifications_repository_id ON public.repository_notifications USING btree (repository_id);

CREATE INDEX idx_repository_notifications_user_read ON public.repository_notifications USING btree (user_id, is_read);

CREATE INDEX idx_repository_readmes_sha ON public.repository_readmes USING btree (sha);

ALTER TABLE ONLY public.agenttrace_repository_analyses
    ADD CONSTRAINT agenttrace_repository_analyses_repository_id_fkey FOREIGN KEY (repository_id) REFERENCES public.repositories(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agenttrace_repository_analyses
    ADD CONSTRAINT agenttrace_repository_analyses_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES public.repository_snapshots(snapshot_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.analysis_reports
    ADD CONSTRAINT analysis_reports_analysis_id_fkey FOREIGN KEY (analysis_id) REFERENCES public.agenttrace_repository_analyses(analysis_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.content_indices
    ADD CONSTRAINT content_indices_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES public.repository_snapshots(snapshot_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.discussion_comments
    ADD CONSTRAINT fk29yls18pdciw7t0rxdijfv6gr FOREIGN KEY (discussion_id) REFERENCES public.repository_discussions(discussion_id);

ALTER TABLE ONLY public.content_reports
    ADD CONSTRAINT fk40bn3nq9t2qk66fkm6c3qwvjq FOREIGN KEY (reporter_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT fk5lidm6cqbc7u4xhqpxm898qme FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_discussions
    ADD CONSTRAINT fk8ytfcklrihacru4ae6qcmrk5y FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.post_likes
    ADD CONSTRAINT fka5wxsgl4doibhbed9gm7ikie2 FOREIGN KEY (post_id) REFERENCES public.posts(post_id);

ALTER TABLE ONLY public.post_comments
    ADD CONSTRAINT fkaawaqxjs3br8dw5v90w7uu514 FOREIGN KEY (post_id) REFERENCES public.posts(post_id);

ALTER TABLE ONLY public.user_social_accounts
    ADD CONSTRAINT fkbgx256ax3u7afnmixgorqa7im FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_metric_snapshots
    ADD CONSTRAINT fkdrjamcxd3358nmtswu9kyjxib FOREIGN KEY (repository_id) REFERENCES public.repositories(id);

ALTER TABLE ONLY public.repository_bookmarks
    ADD CONSTRAINT fkf5xxbtvrldcl8hj79atwhhdan FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_file_trees
    ADD CONSTRAINT fkf6afvf404775fiisr5wsnq26o FOREIGN KEY (repository_id) REFERENCES public.repositories(id);

ALTER TABLE ONLY public.post_likes
    ADD CONSTRAINT fkkgau5n0nlewg6o9lr4yibqgxj FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_bookmarks
    ADD CONSTRAINT fkkl7fosxjch1ata19pn1b3xcom FOREIGN KEY (repository_id) REFERENCES public.repositories(id);

ALTER TABLE ONLY public.repository_notifications
    ADD CONSTRAINT fkkoqn55rjev39fqqfnmtatasvl FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_change_logs
    ADD CONSTRAINT fklbc5gt3n69d57gdwsrto6k1qu FOREIGN KEY (repository_id) REFERENCES public.repositories(id);

ALTER TABLE ONLY public.discussion_comments
    ADD CONSTRAINT fkminsnmxrons7rxyiuskcftc5g FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_readmes
    ADD CONSTRAINT fknrt7cwii5skgv5uifgnhw7l37 FOREIGN KEY (repository_id) REFERENCES public.repositories(id);

ALTER TABLE ONLY public.repository_notifications
    ADD CONSTRAINT fkpcsgsq3l8n2xqp149nnms4gqe FOREIGN KEY (repository_id) REFERENCES public.repositories(id);

ALTER TABLE ONLY public.discussion_likes
    ADD CONSTRAINT fkprid5972sqht8wgpx6xfdqydy FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.discussion_likes
    ADD CONSTRAINT fkqlmy2f5iocanehf56wxt52k7c FOREIGN KEY (discussion_id) REFERENCES public.repository_discussions(discussion_id);

ALTER TABLE ONLY public.post_comments
    ADD CONSTRAINT fksnxoecngu89u3fh4wdrgf0f2g FOREIGN KEY (user_id) REFERENCES public.users(user_id);

ALTER TABLE ONLY public.repository_snapshots
    ADD CONSTRAINT repository_snapshots_repository_id_fkey FOREIGN KEY (repository_id) REFERENCES public.repositories(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.source_chunks
    ADD CONSTRAINT source_chunks_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES public.repository_snapshots(snapshot_id) ON DELETE CASCADE;

