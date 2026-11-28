package com.yongoh.agenthub_backend.global.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import com.sun.net.httpserver.HttpServer;
import com.yongoh.agenthub_backend.batch.GithubReadmeSyncScheduler;
import com.yongoh.agenthub_backend.batch.GithubSyncJobLauncher;
import com.yongoh.agenthub_backend.repository.service.DescriptionTranslationClient;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.io.FileSystemResource;
import org.springframework.mock.env.MockEnvironment;

class ExternalServicesOptInTest {
  enum SettingsSource {
    PROPERTY_DEFAULTS,
    APPLICATION_YAML
  }

  private MockEnvironment applicationEnvironment() throws Exception {
    MockEnvironment environment = new MockEnvironment();
    for (var source :
        new YamlPropertySourceLoader()
            .load("defaults", new FileSystemResource("src/main/resources/application.yaml"))) {
      environment.getPropertySources().addLast(source);
    }
    return environment;
  }

  @ParameterizedTest
  @EnumSource(SettingsSource.class)
  void scheduledGithubSyncRequiresExplicitOptIn(SettingsSource source) throws Exception {
    GithubProperties properties =
        source == SettingsSource.PROPERTY_DEFAULTS
            ? new GithubProperties()
            : Binder.get(applicationEnvironment())
                .bind("github", GithubProperties.class)
                .orElseThrow(IllegalStateException::new);
    // The batch launch boundary is external work; exercise the real scheduler without starting it.
    GithubSyncJobLauncher launcher = mock(GithubSyncJobLauncher.class);
    GithubReadmeSyncScheduler scheduler = new GithubReadmeSyncScheduler(launcher, properties);
    scheduler.run();
    verifyNoInteractions(launcher);
    properties.getSync().setEnabled(true);
    properties.getSync().setMaxRepositoriesPerRun(7);
    scheduler.run();
    verify(launcher).launch(7, false);
  }

  @ParameterizedTest
  @EnumSource(SettingsSource.class)
  void descriptionTranslationRequiresExplicitOptInEvenWithProviderCredentials(SettingsSource source)
      throws Exception {
    TranslationProperties properties =
        source == SettingsSource.PROPERTY_DEFAULTS
            ? new TranslationProperties()
            : Binder.get(applicationEnvironment())
                .bind("agenthub.translation", TranslationProperties.class)
                .orElseThrow(IllegalStateException::new);
    AtomicInteger calls = new AtomicInteger();
    HttpServer provider = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    provider.createContext(
        "/chat/completions",
        exchange -> {
          calls.incrementAndGet();
          exchange.getRequestBody().readAllBytes();
          byte[] body =
              "{\"choices\":[{\"message\":{\"content\":\"한국어 설명\"}}]}"
                  .getBytes(StandardCharsets.UTF_8);
          exchange.getResponseHeaders().set("Content-Type", "application/json");
          exchange.sendResponseHeaders(200, body.length);
          exchange.getResponseBody().write(body);
          exchange.close();
        });
    provider.start();
    try {
      properties.setBaseUrl("http://127.0.0.1:" + provider.getAddress().getPort());
      properties.setApiKey("synthetic-provider-credential");
      DescriptionTranslationClient client = new DescriptionTranslationClient(properties);
      assertThat(client.translateAboutToKorean("An English repository description"))
          .isEqualTo("An English repository description");
      assertThat(calls.get()).isZero();
      properties.setEnabled(true);
      assertThat(client.translateAboutToKorean("An English repository description"))
          .isEqualTo("한국어 설명");
      assertThat(calls.get()).isEqualTo(1);
    } finally {
      provider.stop(0);
    }
  }
}
