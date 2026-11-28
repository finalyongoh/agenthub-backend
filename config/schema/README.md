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

Reconciliation is never invoked by application startup. Stop schema-changing services first. The command validates every owned table, column, default, constraint and index against V1. It permits only the known fourteen nullable repository columns and their exact historical zero, false and now() defaults. Other drift is rejected before changes. It takes an exclusive repositories lock, rejects existing NULL values in required columns with column names, sets the required NOT NULL constraints and removes only those known defaults. It never inserts, updates, deletes or guesses row values. PostgreSQL's implicit timestamp precision and explicit precision six both store microseconds; validation treats these two forms as equivalent and does not rewrite timestamp values. Lower precision remains incompatible. See the [PostgreSQL 16 date/time documentation](https://www.postgresql.org/docs/16/datatype-datetime.html).

All reconciliation DDL is transactional and committed only after the full schema validates and the temporary expected schema is removed. Failures during reconciliation roll back with no baseline history. Flyway records baseline version 1 after that commit; if history recording separately fails, rerun adoption against the reconciled schema. Successful adoption is idempotent and preserves existing rows. Unrelated tables are allowed; additional columns in owned tables are rejected.

Use a schema-only clone or disposable database to validate an existing environment before adopting it. No command here authorizes deployment or adoption of another environment.
