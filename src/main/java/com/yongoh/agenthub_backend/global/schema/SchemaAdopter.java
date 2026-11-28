package com.yongoh.agenthub_backend.global.schema;

import static java.util.Map.entry;

import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;
import java.util.regex.Pattern;
import javax.sql.DataSource;
import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.MigrationVersion;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.Resource;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.init.ScriptUtils;

/** Explicit adoption of the pre-Flyway shared schema; never invoked during application startup. */
public final class SchemaAdopter {
  private static final Map<String, String> LEGACY_DEFAULTS =
      Map.ofEntries(
          entry("github_id", ""),
          entry("full_name", ""),
          entry("owner", ""),
          entry("name", ""),
          entry("stars", "0"),
          entry("forks", "0"),
          entry("watchers", "0"),
          entry("open_issues", "0"),
          entry("archived", "false"),
          entry("fork", "false"),
          entry("agent_score", "0"),
          entry("is_agent_related", "false"),
          entry("created_at", "now()"),
          entry("updated_at", "now()"));

  private SchemaAdopter() {}

  public static void main(String[] args) throws Exception {
    var datasource =
        new DriverManagerDataSource(
            requiredEnvironment("SCHEMA_ADOPT_JDBC_URL"),
            requiredEnvironment("SCHEMA_ADOPT_USERNAME"),
            requiredEnvironment("SCHEMA_ADOPT_PASSWORD"));
    boolean reconcileLegacy = Arrays.asList(args).contains("--reconcile-legacy");
    if (args.length != (reconcileLegacy ? 1 : 0)) {
      throw new IllegalArgumentException("Only supported argument: --reconcile-legacy");
    }
    adopt(datasource, reconcileLegacy);
    System.out.println(
        "Shared schema validated; existing migration history preserved or baseline 1 recorded.");
  }

  private static String requiredEnvironment(String name) {
    String value = System.getenv(name);
    if (value == null || value.isBlank()) {
      throw new IllegalArgumentException("Required environment variable: " + name);
    }
    return value;
  }

  public static void adopt(DataSource datasource) throws Exception {
    adopt(datasource, false);
  }

  public static void adopt(DataSource datasource, boolean reconcileLegacy) throws Exception {
    var flyway =
        Flyway.configure()
            .dataSource(datasource)
            .defaultSchema("public")
            .schemas("public")
            .baselineOnMigrate(false)
            // Adoption validates applied history; newer pending migrations run during startup.
            .ignoreMigrationPatterns("*:pending")
            .baselineVersion("1")
            .baselineDescription("Validated existing shared schema")
            .load();
    var current = flyway.info().current();
    validateExistingSchema(
        datasource,
        reconcileLegacy,
        current == null ? MigrationVersion.fromVersion("1") : current.getVersion());
    if (current == null) {
      flyway.baseline();
    } else {
      flyway.validate();
    }
  }

  private static String expectedMigrations(MigrationVersion throughVersion) throws Exception {
    var filename = Pattern.compile("V([0-9]+(?:[._][0-9]+)*)__.+\\.sql");
    Map<MigrationVersion, Resource> migrations = new TreeMap<>();
    for (Resource resource :
        new PathMatchingResourcePatternResolver()
            .getResources("classpath*:db/migration/V*__*.sql")) {
      var match = filename.matcher(resource.getFilename());
      if (!match.matches())
        throw new IllegalStateException("Unsupported versioned migration filename");
      var version = MigrationVersion.fromVersion(match.group(1));
      if (version.compareTo(throughVersion) <= 0 && migrations.put(version, resource) != null) {
        throw new IllegalStateException("Duplicate versioned migration: " + version);
      }
    }
    if (!migrations.containsKey(MigrationVersion.fromVersion("1"))) {
      throw new IllegalStateException("Required V1 baseline migration is missing");
    }
    StringBuilder sql = new StringBuilder();
    for (Resource resource : migrations.values()) {
      sql.append(resource.getContentAsString(StandardCharsets.UTF_8)).append('\n');
    }
    return sql.toString();
  }

  private static void validateExistingSchema(
      DataSource datasource, boolean reconcileLegacy, MigrationVersion throughVersion)
      throws Exception {
    String shadow = "agenthub_expected_" + UUID.randomUUID().toString().replace("-", "");
    String baseline = expectedMigrations(throughVersion);
    // The extension lives in public; all owned tables are built in a transaction-local shadow.
    String expectedDdl =
        baseline
            .replace("public.", shadow + ".")
            .replace(shadow + ".vector", "public.vector")
            .replaceAll("(?m)^CREATE EXTENSION[^;]+;", "")
            .replaceAll("(?m)^COMMENT ON EXTENSION[^;]+;", "");
    try (Connection connection = datasource.getConnection()) {
      connection.setAutoCommit(false);
      try {
        try (var statement = connection.createStatement()) {
          statement.execute("SET LOCAL lock_timeout = '5s'");
          statement.execute("SET LOCAL statement_timeout = '30s'");
          statement.execute("CREATE SCHEMA " + shadow);
        }
        ScriptUtils.executeSqlScript(
            connection, new ByteArrayResource(expectedDdl.getBytes(StandardCharsets.UTF_8)));
        Map<String, List<String>> expected = describe(connection, shadow);
        Map<String, List<String>> actual = describe(connection, "public");
        List<String> mismatches = mismatches(expected, actual);
        if (!mismatches.isEmpty()) {
          if (!reconcileLegacy || !isKnownLegacy(expected, actual, mismatches)) {
            throw mismatch(mismatches);
          }
          reconcileRepositories(connection, expected);
          List<String> remaining = mismatches(expected, describe(connection, "public"));
          if (!remaining.isEmpty()) {
            throw mismatch(remaining);
          }
          try (var statement = connection.createStatement()) {
            statement.execute("DROP SCHEMA " + shadow + " CASCADE");
          }
          connection.commit();
        }
      } finally {
        // Validation is rollback-only; reconciliation commits only after full validation and shadow
        // cleanup.
        connection.rollback();
      }
    }
  }

  private static List<String> mismatches(
      Map<String, List<String>> expected, Map<String, List<String>> actual) {
    List<String> mismatches = new ArrayList<>();
    expected.forEach((table, contract) -> {
      if (!contract.equals(actual.get(table))) mismatches.add(table);
    });
    return mismatches;
  }

  private static IllegalStateException mismatch(List<String> tables) {
    return new IllegalStateException(
        "Schema mismatch in owned tables: "
            + String.join(", ", tables)
            + ". Only the exact known Python legacy repositories schema can be reconciled; no baseline was written.");
  }

  private static boolean isKnownLegacy(
      Map<String, List<String>> expected,
      Map<String, List<String>> actual,
      List<String> differences) {
    if (!differences.equals(List.of("repositories"))) return false;
    List<String> legacy =
        expected.get("repositories").stream()
            .map(contract -> {
              if (!contract.startsWith("column:")) return contract;
              String[] parts = contract.split(":", -1);
              String legacyDefault = LEGACY_DEFAULTS.get(parts[1]);
              if (legacyDefault == null) return contract;
              return "column:" + parts[1] + ":" + parts[2] + ":false:" + legacyDefault;
            })
            .sorted()
            .toList();
    return legacy.equals(actual.get("repositories"));
  }

  private static void reconcileRepositories(
      Connection connection, Map<String, List<String>> expected) throws SQLException {
    try (var statement = connection.createStatement()) {
      statement.execute("LOCK TABLE public.repositories IN ACCESS EXCLUSIVE MODE");
    }
    Map<String, List<String>> lockedActual = describe(connection, "public");
    List<String> differences = mismatches(expected, lockedActual);
    if (!isKnownLegacy(expected, lockedActual, differences)) throw mismatch(differences);
    List<String> nullableColumns = new ArrayList<>();
    for (String column : LEGACY_DEFAULTS.keySet().stream().sorted().toList()) {
      try (var statement = connection.createStatement();
          var result =
              statement.executeQuery(
                  "SELECT count(*) FROM public.repositories WHERE " + column + " IS NULL")) {
        result.next();
        if (result.getLong(1) != 0) nullableColumns.add(column);
      }
    }
    if (!nullableColumns.isEmpty()) {
      throw new IllegalStateException(
          "Legacy repositories contains NULL values in required columns: "
              + String.join(", ", nullableColumns)
              + ". Resolve existing data explicitly; no values or schema were changed.");
    }
    List<String> changes = new ArrayList<>();
    LEGACY_DEFAULTS.entrySet().stream()
        .sorted(Map.Entry.comparingByKey())
        .forEach(entry -> {
          changes.add("ALTER COLUMN " + entry.getKey() + " SET NOT NULL");
          if (!entry.getValue().isEmpty())
            changes.add("ALTER COLUMN " + entry.getKey() + " DROP DEFAULT");
        });
    try (var statement = connection.createStatement()) {
      statement.execute("ALTER TABLE public.repositories " + String.join(", ", changes));
    }
  }

  private static Map<String, List<String>> describe(Connection connection, String schema)
      throws SQLException {
    Map<String, List<String>> tables = new TreeMap<>();
    String sql =
        """
        SELECT c.relname, 'column:' || a.attname || ':' || format_type(a.atttypid, a.atttypmod)
            || ':' || a.attnotnull || ':' || coalesce(pg_get_expr(d.adbin, d.adrelid), '') AS contract
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        WHERE n.nspname=? AND c.relkind='r'
        UNION ALL
        SELECT c.relname, 'constraint:' || pg_get_constraintdef(k.oid, true)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_constraint k ON k.conrelid=c.oid
        WHERE n.nspname=? AND c.relkind='r'
        UNION ALL
        SELECT c.relname, 'index:' || i.indisvalid || ':' || i.indisready || ':' || pg_get_indexdef(i.indexrelid)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_index i ON i.indrelid=c.oid
        WHERE n.nspname=? AND c.relkind='r'
        """;
    try (var statement = connection.prepareStatement(sql)) {
      statement.setString(1, schema);
      statement.setString(2, schema);
      statement.setString(3, schema);
      try (var results = statement.executeQuery()) {
        while (results.next()) {
          String contract =
              results
                  .getString(2)
                  .replace(schema + ".", "")
                  .replace("public.", "")
                  // PostgreSQL stores both implicit timestamp precision and explicit (6) at
                  // microsecond resolution.
                  .replace(":timestamp with time zone:", ":timestamp(6) with time zone:")
                  .replaceAll("CREATE (UNIQUE )?INDEX \\S+ ON ", "CREATE $1INDEX ON ");
          tables.computeIfAbsent(results.getString(1), ignored -> new ArrayList<>()).add(contract);
        }
      }
    }
    tables.values().forEach(list -> list.sort(String::compareTo));
    return tables;
  }
}
