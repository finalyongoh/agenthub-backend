-- Keep accepted request inputs with durable jobs; existing jobs retain the NULL fallback.
ALTER TABLE public.analysis_jobs ADD COLUMN request_payload jsonb;
ALTER TABLE public.analysis_jobs
    ADD CONSTRAINT chk_analysis_jobs_request_payload_object
    CHECK (request_payload IS NULL OR jsonb_typeof(request_payload) = 'object');
