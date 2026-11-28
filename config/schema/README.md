# Shared PostgreSQL schema adoption

Backend Flyway owns the shared Java and AgentTrace schema. Fresh databases migrate on application startup. Existing nonempty databases must be explicitly validated and adopted first; startup never silently baselines.

Provide SCHEMA_ADOPT_JDBC_URL, SCHEMA_ADOPT_USERNAME and SCHEMA_ADOPT_PASSWORD in the environment, then run:

```sh
./gradlew schemaAdopt
```

If validation identifies the exact known Python-first legacy repositories schema, opt in to its controlled reconciliation:

```sh
./gradlew schemaAdopt -PreconcileLegacy=true
```

The packaged CLI is `com.yongoh.agenthub_backend.global.schema.SchemaAdopter`; its equivalent argument is `--reconcile-legacy`.

Reconciliation is never invoked by application startup. Stop schema-changing services first. The command validates every owned table, column, default, constraint and index against the recorded Flyway version (V1 before first adoption). Expected DDL loads versioned classpath migrations in numeric version order through that version; newer pending migrations are applied by normal startup afterward. Index readiness and validity are checked as well as their definitions. Historical CHECK definitions are reparsed only onto empty shadow tables before comparison, allowing PostgreSQL to canonicalize equivalent varchar/text array casts while preserving every literal and operator. Existing constraints are never rewritten by this comparison. CHECK expressions are reparsed only on empty expected-schema tables before comparing PostgreSQL catalog definitions. This treats equivalent array-wide and element-wise varchar/text casts consistently without rewriting actual constraints, changing allowed literals or ignoring operators. Narrower/wider enum sets, NOT IN and unconditional alternatives remain incompatible. A dump-and-restore clone can canonicalize these casts itself, so regression checks also reproduce the original stored catalog form. It permits only the known fourteen nullable repository columns and their exact historical zero, false and now() defaults. Other drift is rejected before changes. It takes an exclusive repositories lock, rejects existing NULL values in required columns with column names, sets the required NOT NULL constraints and removes only those known defaults. It never inserts, updates, deletes or guesses row values. PostgreSQL's implicit timestamp precision and explicit precision six both store microseconds; validation treats these two forms as equivalent and does not rewrite timestamp values. Lower precision remains incompatible. See the [PostgreSQL 16 date/time documentation](https://www.postgresql.org/docs/16/datatype-datetime.html).

All reconciliation DDL is transactional and committed only after the full schema validates and the temporary expected schema is removed. Failures during reconciliation roll back with no baseline history. Flyway records baseline version 1 after that commit; if history recording separately fails, rerun adoption against the reconciled schema. Successful adoption is idempotent and preserves existing rows. Unrelated tables are allowed; additional columns in owned tables are rejected.

V2 adds the nullable internal `analysis_jobs.request_payload` JSONB object column so durable queue jobs retain accepted request inputs. Existing jobs keep NULL and retain the legacy fallback; no existing payload or public fields are rewritten. V1 remains immutable. Repeated adoption after V2 validates the V2 schema and preserves the existing history.

Use a schema-only clone or disposable database to validate an existing environment before adopting it. No command here authorizes deployment or adoption of another environment.
