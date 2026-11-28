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
    assertThat(flyway.migrate().migrationsExecuted).isEqualTo(1);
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
    assertThat(flyway.migrate().migrationsExecuted).isZero();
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
