package com.yongoh.agenthub_backend;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.yongoh.agenthub_backend.global.schema.SchemaAdopter;
import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.FlywayException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.init.ScriptUtils;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

@Testcontainers
class SchemaMigrationIntegrationTest {
  @Container
  static final PostgreSQLContainer POSTGRES =
      new PostgreSQLContainer(
          DockerImageName.parse("pgvector/pgvector:0.8.7-pg16")
              .asCompatibleSubstituteFor("postgres"));

  DriverManagerDataSource datasource;
  JdbcTemplate jdbc;
  Flyway flyway;

  @BeforeEach
  void resetDisposableDatabase() {
    datasource =
        new DriverManagerDataSource(
            POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
    jdbc = new JdbcTemplate(datasource);
    jdbc.execute("drop schema public cascade; create schema public");
    flyway = Flyway.configure().dataSource(datasource).baselineOnMigrate(false).load();
  }

  @Test
  void migratesFreshSharedSchemaAndRetainsRowsOnRestart() {
    assertThat(flyway.migrate().migrationsExecuted).isEqualTo(2);
    assertThat(
            jdbc.queryForObject(
                "select count(*) from information_schema.tables where table_schema='public' and table_type='BASE TABLE'",
                Integer.class))
        .isEqualTo(26);
    jdbc.execute(
        "insert into users(user_id,email,password,nickname,role,status,created_at,updated_at) values ('00000000-0000-0000-0000-000000000001','retained@example.test','encoded','retained','USER','ACTIVE',now(),now())");
    assertThat(flyway.migrate().migrationsExecuted).isZero();
    assertThat(jdbc.queryForObject("select nickname from users", String.class))
        .isEqualTo("retained");
    assertThat(
            jdbc.queryForObject(
                "select format_type(atttypid,atttypmod) from pg_attribute where attrelid='source_chunks'::regclass and attname='embedding'",
                String.class))
        .isEqualTo("vector(1536)");
  }

  private void initializeExistingSchema() throws Exception {
    try (var connection = datasource.getConnection()) {
      ScriptUtils.executeSqlScript(
          connection, new ClassPathResource("db/migration/V1__baseline_shared_schema.sql"));
    }
    jdbc.execute(
        "insert into users(user_id,email,password,nickname,role,status,created_at,updated_at) values ('00000000-0000-0000-0000-000000000001','retained@example.test','encoded','retained','USER','ACTIVE',now(),now())");
  }

  @Test
  void explicitlyAdoptsMatchingSchemaWithoutChangingRows() throws Exception {
    initializeExistingSchema();
    jdbc.execute("create table unrelated_notes(note text)");
    SchemaAdopter.adopt(datasource);
    SchemaAdopter.adopt(datasource);
    assertThat(
            jdbc.queryForObject(
                "select count(*) from flyway_schema_history where type='BASELINE'", Integer.class))
        .isEqualTo(1);
    assertThat(flyway.migrate().migrationsExecuted).isEqualTo(1);
    SchemaAdopter.adopt(datasource);
    assertThat(jdbc.queryForObject("select nickname from users", String.class))
        .isEqualTo("retained");
    assertThat(
            jdbc.queryForObject(
                "select count(*) from pg_namespace where nspname like 'agenthub_expected_%'",
                Integer.class))
        .isZero();
  }

  @ParameterizedTest
  @ValueSource(
      strings = {
        "alter table users alter column nickname drop not null",
        "alter table users alter column nickname set default 'unexpected'",
        "alter table users alter column nickname type varchar(99)",
        "drop index idx_repositories_stars",
        "alter table repository_snapshots drop constraint repository_snapshots_repository_id_fkey",
        "alter table users drop constraint users_status_check",
        "alter table users add column unexpected text"
      })
  void refusesSchemaDriftBeforeWritingHistory(String drift) throws Exception {
    initializeExistingSchema();
    jdbc.execute(drift);
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("Schema mismatch");
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
    assertThat(jdbc.queryForObject("select nickname from users", String.class))
        .isEqualTo("retained");
    assertThat(
            jdbc.queryForObject(
                "select count(*) from pg_namespace where nspname like 'agenthub_expected_%'",
                Integer.class))
        .isZero();
  }

  private void initializeLegacyRepositories() throws Exception {
    initializeExistingSchema();
    for (String name :
        new String[] {
          "github_id",
          "full_name",
          "owner",
          "name",
          "stars",
          "forks",
          "watchers",
          "open_issues",
          "archived",
          "fork",
          "agent_score",
          "is_agent_related",
          "created_at",
          "updated_at"
        }) {
      jdbc.execute("alter table repositories alter column " + name + " drop not null");
    }
    for (String name : new String[] {"stars", "forks", "watchers", "open_issues", "agent_score"}) {
      jdbc.execute("alter table repositories alter column " + name + " set default 0");
    }
    for (String name : new String[] {"archived", "fork", "is_agent_related"}) {
      jdbc.execute("alter table repositories alter column " + name + " set default false");
    }
    for (String name : new String[] {"created_at", "updated_at"}) {
      jdbc.execute(
          "alter table repositories alter column "
              + name
              + " type timestamptz, alter column "
              + name
              + " set default now()");
    }
    jdbc.execute(
        "insert into repositories(id,github_id,full_name,owner,name,stars,forks,watchers,open_issues,archived,fork,agent_score,is_agent_related,created_at,updated_at) values ('00000000-0000-0000-0000-000000000002',123,'한글/project','한글','project',17,3,4,2,false,true,42,true,'2026-11-28T01:02:03.123456Z','2026-11-28T02:03:04.654321Z')");
  }

  private String repositoryRow() {
    return jdbc.queryForObject("select row_to_json(r)::text from repositories r", String.class);
  }

  private String columnMetadata() {
    return jdbc.queryForObject(
        "select json_agg(c order by table_name,ordinal_position)::text from (select table_name,ordinal_position,column_name,column_default,is_nullable,data_type,character_maximum_length,datetime_precision from information_schema.columns where table_schema='public') c",
        String.class);
  }

  @Test
  void reconcilesOnlyKnownLegacyContractAndRetainsEveryRepositoryValue() throws Exception {
    initializeLegacyRepositories();
    // Cover the real combination: Python-first repository columns and the original CHECK AST.
    jdbc.execute(
        "alter table users drop constraint users_status_check; alter table users add constraint users_status_check CHECK (status IN ('ACTIVE','RESTRICTED','DELETED'))");
    String before = repositoryRow();
    assertThat(
            jdbc.queryForObject(
                "select datetime_precision from information_schema.columns where table_schema='public' and table_name='repositories' and column_name='created_at'",
                Integer.class))
        .isEqualTo(6);
    SchemaAdopter.adopt(datasource, true);
    SchemaAdopter.adopt(datasource, true);
    assertThat(repositoryRow()).isEqualTo(before);
    assertThat(
            jdbc.queryForObject(
                "select count(*) from information_schema.columns where table_schema='public' and table_name='repositories' and is_nullable='NO'",
                Integer.class))
        .isEqualTo(15);
    assertThat(
            jdbc.queryForObject(
                "select count(*) from information_schema.columns where table_schema='public' and table_name='repositories' and column_default is not null",
                Integer.class))
        .isZero();
    assertThat(
            jdbc.queryForObject(
                "select count(*) from flyway_schema_history where type='BASELINE'", Integer.class))
        .isEqualTo(1);
    assertThat(flyway.migrate().migrationsExecuted).isEqualTo(1);
    SchemaAdopter.adopt(datasource);
    assertThat(repositoryRow()).isEqualTo(before);
  }

  @Test
  void standardAdoptionRequiresOptInForLegacyReconciliation() throws Exception {
    initializeLegacyRepositories();
    String before = columnMetadata();
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("Schema mismatch");
    assertThat(columnMetadata()).isEqualTo(before);
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
  }

  @Test
  void rejectsNullLegacyValuesWithoutBackfillOrSchemaChanges() throws Exception {
    initializeLegacyRepositories();
    jdbc.execute("update repositories set stars=null");
    String columns = columnMetadata();
    String row = repositoryRow();
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource, true))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("NULL")
        .hasMessageContaining("stars");
    assertThat(columnMetadata()).isEqualTo(columns);
    assertThat(repositoryRow()).isEqualTo(row);
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
  }

  @ParameterizedTest
  @ValueSource(
      strings = {
        "alter table users alter column nickname drop not null",
        "alter table repositories alter column stars set default 99",
        "alter table repositories alter column created_at type timestamptz(5)"
      })
  void legacyOptInRejectsUnknownDriftWithoutChangingSchema(String drift) throws Exception {
    initializeLegacyRepositories();
    jdbc.execute(drift);
    String columns = columnMetadata();
    String row = repositoryRow();
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource, true))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("Schema mismatch");
    assertThat(columnMetadata()).isEqualTo(columns);
    assertThat(repositoryRow()).isEqualTo(row);
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
  }

  @Test
  void upgradesAdoptedV1QueueRowsWithNullableRequestPayloadAndValidatesCurrentVersion()
      throws Exception {
    initializeExistingSchema();
    jdbc.execute(
        "insert into analysis_jobs(job_id,repository_id,snapshot_id,analysis_version,status) values ('00000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-000000000004','v1','PENDING')");
    String before =
        jdbc.queryForObject("select to_jsonb(j)::text from analysis_jobs j", String.class);
    SchemaAdopter.adopt(datasource);
    assertThat(flyway.migrate().migrationsExecuted).isEqualTo(1);
    assertThat(
            jdbc.queryForObject(
                "select (to_jsonb(j)-'request_payload')::text from analysis_jobs j", String.class))
        .isEqualTo(before);
    assertThat(jdbc.queryForObject("select request_payload from analysis_jobs", String.class))
        .isNull();
    jdbc.execute(
        "update analysis_jobs set request_payload='{\"url\":\"https://github.com/example/repo\",\"commit_sha\":\"abc123\"}'::jsonb");
    SchemaAdopter.adopt(datasource);
    SchemaAdopter.adopt(datasource);
    assertThat(flyway.migrate().migrationsExecuted).isZero();
    assertThat(
            jdbc.queryForObject(
                "select request_payload->>'commit_sha' from analysis_jobs", String.class))
        .isEqualTo("abc123");
    assertThatThrownBy(() -> jdbc.execute("update analysis_jobs set request_payload='[]'::jsonb"))
        .isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
  }

  @ParameterizedTest
  @ValueSource(
      strings = {
        "alter table analysis_jobs drop column request_payload",
        "alter table analysis_jobs drop constraint chk_analysis_jobs_request_payload_object"
      })
  void rejectsDriftFromRecordedV2Schema(String drift) {
    flyway.migrate();
    jdbc.execute(drift);
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("analysis_jobs");
    assertThat(jdbc.queryForObject("select max(version) from flyway_schema_history", String.class))
        .isEqualTo("2");
  }

  @Test
  void rejectsFailedConcurrentUniqueIndexWithoutAdoptingOrChangingRows() throws Exception {
    initializeExistingSchema();
    jdbc.execute(
        "insert into users(user_id,email,password,nickname,role,status,created_at,updated_at) values ('00000000-0000-0000-0000-000000000005','second@example.test','encoded','retained','USER','ACTIVE',now(),now())");
    assertThatThrownBy(() ->
            jdbc.execute(
                "create unique index concurrently invalid_nickname_unique on users(nickname)"))
        .isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
    assertThat(
            jdbc.queryForObject(
                "select indisvalid from pg_index where indexrelid='invalid_nickname_unique'::regclass",
                Boolean.class))
        .isFalse();
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("users");
    assertThat(jdbc.queryForObject("select count(*) from users", Integer.class)).isEqualTo(2);
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
  }

  @Test
  void adoptsOriginalEnumCheckCatalogFormWithoutChangingItsAllowedValues() throws Exception {
    initializeExistingSchema();
    jdbc.execute(
        "alter table users drop constraint users_status_check; alter table users add constraint users_status_check CHECK (status IN ('ACTIVE','RESTRICTED','DELETED'))");
    String original =
        jdbc.queryForObject(
            "select pg_get_constraintdef(oid,true) from pg_constraint where conname='users_status_check'",
            String.class);
    assertThat(original).contains("]::text[]");
    SchemaAdopter.adopt(datasource);
    assertThat(
            jdbc.queryForObject(
                "select pg_get_constraintdef(oid,true) from pg_constraint where conname='users_status_check'",
                String.class))
        .isEqualTo(original);
    assertThat(jdbc.queryForObject("select status from users", String.class)).isEqualTo("ACTIVE");
    assertThatThrownBy(() -> jdbc.execute("update users set status='UNEXPECTED'"))
        .isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
    assertThat(
            jdbc.queryForObject(
                "select count(*) from flyway_schema_history where type='BASELINE'", Integer.class))
        .isEqualTo(1);
  }

  @ParameterizedTest
  @ValueSource(
      strings = {
        "CHECK (status IN ('ACTIVE','DELETED'))",
        "CHECK (status IN ('ACTIVE','RESTRICTED','DELETED','UNEXPECTED'))",
        "CHECK (status NOT IN ('ACTIVE','RESTRICTED','DELETED'))",
        "CHECK (status IN ('ACTIVE','RESTRICTED','DELETED') OR true)"
      })
  void refusesChangedEnumCheckSemantics(String check) throws Exception {
    initializeExistingSchema();
    jdbc.execute("delete from users");
    jdbc.execute(
        "alter table users drop constraint users_status_check; alter table users add constraint users_status_check "
            + check);
    assertThatThrownBy(() -> SchemaAdopter.adopt(datasource))
        .isInstanceOf(IllegalStateException.class)
        .hasMessageContaining("users");
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
    assertThat(
            jdbc.queryForObject(
                "select count(*) from pg_namespace where nspname like 'agenthub_expected_%'",
                Integer.class))
        .isZero();
  }

  @Test
  void refusesNonemptySchemaWithoutExplicitAdoption() {
    jdbc.execute("create table users(user_id uuid primary key)");
    assertThatThrownBy(() -> flyway.migrate())
        .isInstanceOf(FlywayException.class)
        .hasMessageContaining("non-empty schema");
    assertThat(
            jdbc.queryForObject("select to_regclass('public.flyway_schema_history')", String.class))
        .isNull();
  }
}
