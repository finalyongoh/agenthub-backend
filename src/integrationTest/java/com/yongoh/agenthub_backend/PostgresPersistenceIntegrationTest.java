package com.yongoh.agenthub_backend;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.yongoh.agenthub_backend.github.dto.GithubRepositoryDto;
import com.yongoh.agenthub_backend.repository.model.AgentRepository;
import com.yongoh.agenthub_backend.repository.repository.AgentRepositoryJpaRepository;
import com.yongoh.agenthub_backend.repository.repository.AgentTraceAnalysisResultRepository;
import com.yongoh.agenthub_backend.user.model.User;
import com.yongoh.agenthub_backend.user.repository.UserRepository;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.jdbc.Sql;
import org.springframework.transaction.annotation.Transactional;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

@SpringBootTest(
    properties = {"spring.jpa.hibernate.ddl-auto=create-drop", "github.sync.enabled=false"})
@Testcontainers
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@Transactional
class PostgresPersistenceIntegrationTest {
  @Container
  static final PostgreSQLContainer POSTGRES =
      new PostgreSQLContainer(
              DockerImageName.parse("pgvector/pgvector:0.8.7-pg16")
                  .asCompatibleSubstituteFor("postgres"))
          .withDatabaseName("agenthub_integration")
          .withUsername("integration")
          .withPassword("integration");

  @DynamicPropertySource
  static void database(DynamicPropertyRegistry registry) {
    registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
    registry.add("spring.datasource.username", POSTGRES::getUsername);
    registry.add("spring.datasource.password", POSTGRES::getPassword);
    registry.add("spring.datasource.driver-class-name", () -> "org.postgresql.Driver");
    registry.add(
        "spring.jpa.properties.hibernate.dialect", () -> "org.hibernate.dialect.PostgreSQLDialect");
  }

  @Autowired UserRepository users;
  @Autowired AgentRepositoryJpaRepository repositories;
  @Autowired AgentTraceAnalysisResultRepository analyses;
  @Autowired JdbcTemplate jdbc;

  @Test
  void persistsUuidAndTimestampAndEnforcesUniqueEmail() {
    User first = users.saveAndFlush(User.create("contract@example.test", "encoded", "통합 테스트"));
    assertThat(users.findById(first.getId()).orElseThrow().getCreatedAt())
        .isBeforeOrEqualTo(Instant.now());
    assertThat(
            jdbc.queryForObject(
                "select pg_typeof(user_id)::text from users where user_id = ?",
                String.class,
                first.getId()))
        .isEqualTo("uuid");
    assertThatThrownBy(
            () -> users.saveAndFlush(User.create("contract@example.test", "other", "Duplicate")))
        .isInstanceOf(DataIntegrityViolationException.class);
  }

  @Test
  @Sql("/shared-analysis-schema.sql")
  void readsPythonAnalysisJsonAndKoreanReportUsingPostgresCasts() {
    AgentRepository repository =
        repositories.saveAndFlush(
            AgentRepository.create(
                new GithubRepositoryDto(
                    17L,
                    "owner/contract",
                    "owner",
                    "contract",
                    "Description",
                    null,
                    null,
                    null,
                    "main",
                    "Java",
                    List.of(),
                    10,
                    2,
                    1,
                    0,
                    "MIT",
                    null,
                    null,
                    null,
                    false,
                    false)));
    UUID snapshotId = UUID.randomUUID();
    UUID olderId = UUID.randomUUID();
    UUID latestId = UUID.randomUUID();
    jdbc.update(
        "insert into repository_snapshots(snapshot_id, repository_id, commit_sha) values (?, ?, ?)",
        snapshotId,
        repository.getId(),
        "abc123");
    jdbc.update(
        "insert into agenttrace_repository_analyses(analysis_id, repository_id, snapshot_id, analysis_version, status, result_json, created_at) values (?, ?, ?, 'v1', 'completed', '{}'::jsonb, now() - interval '1 day')",
        olderId,
        repository.getId(),
        snapshotId);
    jdbc.update(
        "insert into agenttrace_repository_analyses(analysis_id, repository_id, snapshot_id, analysis_version, status, result_json) values (?, ?, ?, 'v2', 'completed_with_limitations', '{\"score\":42}'::jsonb)",
        latestId,
        repository.getId(),
        snapshotId);
    jdbc.update(
        "insert into analysis_reports(analysis_id, lang, title, body_markdown) values (?, 'ko', '분석 보고서', '# 결과'), (?, 'en', 'English title', '# Result')",
        latestId,
        latestId);
    var result = analyses.findByAnalysisId(latestId).orElseThrow();
    assertThat(result.getRepositoryId()).isEqualTo(repository.getId());
    assertThat(result.getSnapshotId()).isEqualTo(snapshotId);
    assertThat(result.getStatus()).isEqualTo("completed_with_limitations");
    assertThat(result.getResultJson()).isEqualTo("{\"score\": 42}");
    assertThat(result.getReportTitle()).isEqualTo("분석 보고서");
    assertThat(result.getReportBodyMarkdown()).isEqualTo("# 결과");
    assertThat(
            analyses
                .findFirstByRepositoryIdOrderByCreatedAtDesc(repository.getId())
                .orElseThrow()
                .getAnalysisId())
        .isEqualTo(latestId);
    assertThat(analyses.findByAnalysisId(UUID.randomUUID())).isEmpty();
    jdbc.update(
        "insert into source_chunks(chunk_id, snapshot_id, file_path, content, content_hash, embedding) values ('chunk-1', ?, 'README.md', 'content', 'hash', ?::vector)",
        snapshotId,
        "[" + "1,".repeat(1535) + "1]");
    assertThat(
            jdbc.queryForObject(
                "select vector_dims(embedding) from source_chunks where chunk_id='chunk-1'",
                Integer.class))
        .isEqualTo(1536);
  }
}
