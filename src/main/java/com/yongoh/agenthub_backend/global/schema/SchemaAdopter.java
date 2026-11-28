package com.yongoh.agenthub_backend.global.schema;

import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;
import javax.sql.DataSource;
import org.flywaydb.core.Flyway;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.init.ScriptUtils;

/** Explicit adoption of the pre-Flyway shared schema; never invoked during application startup. */
public final class SchemaAdopter {
  private SchemaAdopter() {}

  public static void main(String[] args) throws Exception {
    var datasource =
        new DriverManagerDataSource(
            requiredEnvironment("SCHEMA_ADOPT_JDBC_URL"),
            requiredEnvironment("SCHEMA_ADOPT_USERNAME"),
            requiredEnvironment("SCHEMA_ADOPT_PASSWORD"));
    adopt(datasource);
    System.out.println("Shared schema validated and adopted at version 1.");
  }

  private static String requiredEnvironment(String name) {
    String value = System.getenv(name);
    if (value == null || value.isBlank()) {
      throw new IllegalArgumentException("Required environment variable: " + name);
    }
    return value;
  }

  public static void adopt(DataSource datasource) throws Exception {
    validateExistingSchema(datasource);
    var flyway =
        Flyway.configure()
            .dataSource(datasource)
            .defaultSchema("public")
            .schemas("public")
            .baselineOnMigrate(false)
            .baselineVersion("1")
            .baselineDescription("Validated existing shared schema")
            .load();
    if (flyway.info().current() == null) {
      flyway.baseline();
    } else {
      flyway.validate();
    }
  }

  private static void validateExistingSchema(DataSource datasource) throws Exception {
    String shadow = "agenthub_expected_" + UUID.randomUUID().toString().replace("-", "");
    String baseline =
        new ClassPathResource("db/migration/V1__baseline_shared_schema.sql")
            .getContentAsString(StandardCharsets.UTF_8);
    // The extension lives in public; all owned tables are built in a transaction-local shadow.
    String expectedDdl =
        baseline.replace("public.", shadow + ".").replace(shadow + ".vector", "public.vector");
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
        List<String> mismatches = new ArrayList<>();
        expected.forEach((table, contract) -> {
          if (!contract.equals(actual.get(table))) {
            mismatches.add(table);
          }
        });
        if (!mismatches.isEmpty()) {
          throw new IllegalStateException(
              "Schema mismatch in owned tables: "
                  + String.join(", ", mismatches)
                  + ". Reconcile schema before adoption; no baseline was written.");
        }
      } finally {
        // This includes extension/comment operations, shadow tables and indexes, even on failure.
        connection.rollback();
      }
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
        SELECT c.relname, 'index:' || pg_get_indexdef(i.indexrelid)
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
                  .replaceAll("CREATE (UNIQUE )?INDEX \\S+ ON ", "CREATE $1INDEX ON ");
          tables.computeIfAbsent(results.getString(1), ignored -> new ArrayList<>()).add(contract);
        }
      }
    }
    tables.values().forEach(list -> list.sort(String::compareTo));
    return tables;
  }
}
