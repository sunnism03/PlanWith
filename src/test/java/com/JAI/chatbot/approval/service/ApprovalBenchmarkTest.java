package com.JAI.chatbot.approval.service;

import com.JAI.chatbot.RedisChatbotUtil;
import com.JAI.chatbot.approval.dto.*;
import com.JAI.chatbot.approval.redis.ApprovalRedisRepository;
import com.JAI.chatbot.approval.repository.*;
import com.JAI.chatbot.controller.dto.ChatbotRedisDataDTO;
import com.JAI.chatbot.controller.dto.request.ChatbotReqDTO;
import com.JAI.chatbot.controller.dto.response.ChatbotTodoRespDTO;
import com.JAI.chatbot.mapper.ChatbotMapper;
import com.JAI.category.domain.Category;
import com.JAI.category.repository.CategoryRepository;
import com.JAI.config.JacksonConfig;
import com.JAI.global.util.RedisUtil;
import com.JAI.todo.converter.PersonalTodoConverter;
import com.JAI.todo.repository.PersonalTodoRepository;
import com.JAI.todo.service.PersonalTodoService;
import com.JAI.todo.service.PersonalTodoServiceImpl;
import com.JAI.user.domain.*;
import com.JAI.user.repository.UserRepository;
import com.JAI.user.service.dto.CustomUserDetails;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.EntityManagerFactory;
import org.hibernate.SessionFactory;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.jdbc.AutoConfigureTestDatabase;
import org.springframework.boot.test.autoconfigure.orm.jpa.DataJpaTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.*;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.data.redis.serializer.StringRedisSerializer;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.transaction.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.MySQLContainer;
import org.testcontainers.junit.jupiter.*;

import java.nio.file.*;
import java.time.LocalDate;
import java.util.*;
import java.util.concurrent.*;
import java.util.stream.IntStream;
import static org.junit.jupiter.api.Assertions.*;

/**
 * Opt-in service-layer benchmark. No LLM, HTTP, production credentials or real user data.
 * A/B deliberately use the old TODO write path; never expose these variants as production APIs.
 */
@DataJpaTest(showSql = false)
@AutoConfigureTestDatabase(replace = AutoConfigureTestDatabase.Replace.NONE)
@Transactional(propagation = Propagation.NOT_SUPPORTED)
@Import({ApprovalPersistenceService.class, ApprovalOrchestrator.class, ApprovalRedisRepository.class,
        RedisChatbotUtil.class, RedisUtil.class, JacksonConfig.class, ChatbotMapper.class,
        PersonalTodoServiceImpl.class, PersonalTodoConverter.class, ApprovalBenchmarkTest.RedisConfig.class})
@Testcontainers
@org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable(named = "APPROVAL_BENCHMARK", matches = "1")
class ApprovalBenchmarkTest {
    @Container static final MySQLContainer<?> mysql = new MySQLContainer<>("mysql:8.0.40");
    @Container static final GenericContainer<?> redis = new GenericContainer<>("redis:7.2-alpine").withExposedPorts(6379);
    @DynamicPropertySource static void props(DynamicPropertyRegistry r) {
        r.add("spring.datasource.url", mysql::getJdbcUrl);
        r.add("spring.datasource.username", mysql::getUsername);
        r.add("spring.datasource.password", mysql::getPassword);
        r.add("spring.jpa.hibernate.ddl-auto", () -> "create");
        r.add("spring.datasource.hikari.maximum-pool-size", () -> "20");
        r.add("spring.jpa.properties.hibernate.generate_statistics", () -> "true");
        r.add("logging.level.org.hibernate.engine.internal.StatisticalLoggingSessionEventListener", () -> "OFF");
    }
    @TestConfiguration static class RedisConfig {
        @Bean LettuceConnectionFactory testRedisConnectionFactory() {
            return new LettuceConnectionFactory(redis.getHost(), redis.getMappedPort(6379));
        }
        @Bean RedisTemplate<String,String> redisTemplate(LettuceConnectionFactory f) {
            RedisTemplate<String,String> t = new RedisTemplate<>();
            t.setConnectionFactory(f); t.setDefaultSerializer(new StringRedisSerializer()); return t;
        }
    }

    @Autowired ApprovalOrchestrator hybrid;
    @Autowired ApprovalPersistenceService persistence;
    @Autowired ApprovalRedisRepository claims;
    @Autowired ApprovalLedgerRepository ledgers;
    @Autowired ApprovalItemRepository items;
    @Autowired RedisTemplate<String,String> redisTemplate;
    @Autowired RedisChatbotUtil snapshots;
    @Autowired ObjectMapper mapper;
    @Autowired ChatbotMapper chatbotMapper;
    @Autowired PersonalTodoService oldTodoService;
    @Autowired PersonalTodoRepository todos;
    @Autowired UserRepository users;
    @Autowired CategoryRepository categories;
    @Autowired EntityManagerFactory emf;
    @Autowired javax.sql.DataSource dataSource;
    User user;
    UUID categoryId;
    ApprovalOrchestrator dbOnly;

    enum Variant { BASELINE_TODO, REDIS_ONLY_TODO, DB_ONLY, HYBRID }
    enum Scenario { SAME, DISTINCT, REPLAY }
    record Reply(String status, List<ApprovalResult.ItemResult> ids) {}
    record Sample(int worker, long initialNs, long totalNs, int attempts, String initial, String terminal, int ids) {}

    void initialize() {
        user = users.saveAndFlush(User.create("benchmark", "benchmark@example.invalid", "unused", Provider.ORIGIN));
        categoryId = categories.saveAndFlush(Category.create("benchmark", "blue", user, null)).getCategoryId();
        // Keep the actual orchestrator's DB/replay/hash code; replace only lease operations.
        ApprovalRedisRepository noLease = new ApprovalRedisRepository(redisTemplate, mapper) {
            @Override public Claim claim(String token, UUID userId, UUID ignored) {
                String json = redisTemplate.opsForValue().get(proposalKey(token));
                if (json == null) return new Claim(Status.MISSING, null);
                try {
                    ChatbotRedisDataDTO p = mapper.readValue(json, ChatbotRedisDataDTO.class);
                    if (!userId.equals(p.getUserId())) return new Claim(Status.FORBIDDEN, null);
                    if (!token.equals(p.getToken())) return new Claim(Status.MISSING, null);
                    if (!"READY".equals(p.getApprovalState())) return new Claim(Status.NOT_READY, null);
                    return new Claim(Status.ACQUIRED, p);
                } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
                    throw new IllegalStateException(e);
                }
            }
            @Override public boolean cleanupAfterCommit(String token, UUID ignored) {
                redisTemplate.delete(proposalKey(token)); return true;
            }
            @Override public void release(String token, UUID ignored) {}
        };
        dbOnly = new ApprovalOrchestrator(ledgers, persistence, noLease, snapshots, mapper);
    }

    String seed(int size, int index) {
        String token = UUID.randomUUID().toString();
        snapshots.saveChatbotData(UUID.randomUUID().toString(), token, user.getUserId(),
                ChatbotReqDTO.builder().categoryId(categoryId).intention("TODO").prompt("synthetic").build());
        snapshots.saveChatbotTodoResp(token, IntStream.range(0,size).mapToObj(i ->
                ChatbotTodoRespDTO.builder().title("fixture-" + index + "-" + i)
                        .date(LocalDate.of(2030,1,1)).build()).toList());
        return token;
    }

    // Mirrors c07efbd TODO approval: two token lookups, ownership check, item-wise real service calls.
    // This is a reconstructed baseline on the current schema, not a checkout of the old binary.
    Reply baseline(String token) {
        ChatbotRedisDataDTO first = snapshots.getChatbotData(token);
        if (!user.getUserId().equals(first.getUserId())) throw new IllegalStateException("owner");
        ChatbotRedisDataDTO data = snapshots.getChatbotData(token);
        for (ChatbotTodoRespDTO t : data.getChatbotTodoRespDTO()) {
            oldTodoService.createPersonalTodo(chatbotMapper.toPersonalTodoCreateReq(t, data.getChatbotReqDTO().getCategoryId()),
                    new CustomUserDetails(user));
        }
        return new Reply("CREATED", List.of());
    }

    Reply invoke(Variant variant, String token) {
        try {
            if (variant == Variant.BASELINE_TODO) return baseline(token);
            if (variant == Variant.REDIS_ONLY_TODO) {
                UUID owner = UUID.randomUUID();
                var claim = claims.claim(token, user.getUserId(), owner);
                if (claim.status() == ApprovalRedisRepository.Status.BUSY) return new Reply("PROCESSING", List.of());
                if (claim.status() != ApprovalRedisRepository.Status.ACQUIRED) return new Reply(claim.status().name(), List.of());
                try {
                    Reply reply = baseline(token);
                    if (claims.cleanupAfterCommit(token, owner)) snapshots.deleteChatbotData(token);
                    return reply;
                } finally { claims.release(token, owner); }
            }
            ApprovalResult r = (variant == Variant.HYBRID ? hybrid : dbOnly)
                    .process(user.getUserId(), token, true, false);
            return new Reply(r.replayed() ? "REPLAY" : "PROCESSING".equals(r.status()) ? "PROCESSING" : "CREATED", r.items());
        } catch (ResponseStatusException e) {
            return new Reply("HTTP_" + e.getStatusCode().value(), List.of());
        } catch (RuntimeException e) {
            return new Reply("ERROR_" + e.getClass().getSimpleName(), List.of());
        }
    }

    Sample request(Variant v, String token, int worker) throws InterruptedException {
        long start = System.nanoTime();
        Reply r = invoke(v, token);
        long first = System.nanoTime() - start;
        String initial = r.status();
        int attempts = 1;
        while ("PROCESSING".equals(r.status()) && attempts < 12) {
            Thread.sleep(Math.min(250, 5L << (attempts - 1)));
            r = invoke(v, token); attempts++;
        }
        return new Sample(worker, first, System.nanoTime() - start, attempts, initial, r.status(), r.ids().size());
    }

    long lockMs() {
        try {
            return Long.parseLong(new JdbcTemplate(dataSource)
                    .queryForList("SHOW GLOBAL STATUS LIKE 'Innodb_row_lock_time'").get(0).get("Value").toString());
        } catch (RuntimeException e) { return -1; }
    }
    static double percentile(List<Sample> samples, boolean endToEnd, double p) {
        long[] a = samples.stream().mapToLong(s -> endToEnd ? s.totalNs() : s.initialNs()).sorted().toArray();
        return a[Math.max(0,(int)Math.ceil(p*a.length)-1)] / 1_000_000.0;
    }
    static boolean success(Sample s) { return "CREATED".equals(s.terminal()) || "REPLAY".equals(s.terminal()); }

    void run(Variant v, Scenario scenario, int n, int size, int repeat, List<String> raw, List<String> summaries) throws Exception {
        items.deleteAllInBatch(); ledgers.deleteAllInBatch(); todos.deleteAllInBatch();
        List<String> tokens = IntStream.range(0, scenario == Scenario.DISTINCT ? n : 1)
                .mapToObj(i -> seed(size,i)).toList();
        if (scenario == Scenario.REPLAY) assertEquals("CREATED", invoke(v,tokens.get(0)).status());
        long priorRows = todos.count();
        var stats = emf.unwrap(SessionFactory.class).getStatistics();
        stats.clear();
        long lockBefore = lockMs();
        CountDownLatch ready = new CountDownLatch(n), start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(n);
        List<Sample> result = new ArrayList<>();
        long elapsed, statements, transactions, lockAfter;
        try {
            List<Future<Sample>> futures = new ArrayList<>();
            for (int i=0; i<n; i++) {
                int worker = i;
                futures.add(pool.submit(() -> { ready.countDown(); start.await();
                    return request(v,tokens.get(scenario == Scenario.DISTINCT ? worker : 0),worker); }));
            }
            assertTrue(ready.await(30,TimeUnit.SECONDS));
            long time = System.nanoTime(); start.countDown();
            for (var f : futures) result.add(f.get(90,TimeUnit.SECONDS));
            elapsed = System.nanoTime()-time;
            statements = stats.getPrepareStatementCount(); transactions = stats.getTransactionCount();
            lockAfter = lockMs();
        } finally { start.countDown(); pool.shutdownNow(); }
        long stored = todos.count() - priorRows;
        long expected = scenario == Scenario.REPLAY ? 0 : size * (scenario == Scenario.DISTINCT ? n : 1L);
        // Per-item correctness is independent of the implementation's returned status.
        Map<String,Long> counts = new HashMap<>();
        todos.findAll().forEach(t -> counts.merge(t.getTitle(),1L,Long::sum));
        long duplicates = counts.values().stream().mapToLong(c -> Math.max(0,c-1)).sum();
        long missing = size * (scenario == Scenario.DISTINCT ? n : 1L) - counts.size();
        long successes = result.stream().filter(ApprovalBenchmarkTest::success).count();
        long pending = result.stream().filter(s -> "PROCESSING".equals(s.initial())).count();
        long attempts = result.stream().mapToLong(Sample::attempts).sum();
        for (Sample s : result) raw.add(String.format(Locale.ROOT,"%s,%s,%d,%d,%d,%d,%.6f,%.6f,%d,%s,%s,%d",
                v,scenario,n,size,repeat,s.worker(),s.initialNs()/1e6,s.totalNs()/1e6,s.attempts(),s.initial(),s.terminal(),s.ids()));
        summaries.add(String.format(Locale.ROOT,"%s,%s,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%d,%d,%d",
                v,scenario,n,size,repeat,expected,stored,duplicates,missing,successes,pending,attempts,
                percentile(result,false,.5),percentile(result,false,.95),percentile(result,false,.99),
                percentile(result,true,.5),percentile(result,true,.95),percentile(result,true,.99),
                n/(elapsed/1e9),successes/(elapsed/1e9),statements,transactions,
                lockBefore < 0 || lockAfter < 0 ? -1 : lockAfter-lockBefore));
        if (v == Variant.HYBRID || v == Variant.DB_ONLY) {
            assertEquals(expected,stored); assertEquals(0,duplicates); assertEquals(0,missing);
            assertEquals(n,successes);
        }
    }

    @Test void benchmark() throws Exception {
        initialize();
        List<String> raw = new ArrayList<>(), summary = new ArrayList<>();
        raw.add("variant,scenario,concurrency,items,repeat,worker,initial_ms,terminal_ms,attempts,initial_status,terminal_status,result_id_count");
        summary.add("variant,scenario,concurrency,items,repeat,expected_new_rows,new_rows,duplicate_rows,missing_items,successful_requests,initial_pending,attempts,initial_p50_ms,initial_p95_ms,initial_p99_ms,terminal_p50_ms,terminal_p95_ms,terminal_p99_ms,logical_rps,successful_rps,hibernate_prepared_statements,hibernate_transactions,innodb_lock_wait_ms");
        Path dir = Path.of("build","approval-benchmark"); Files.createDirectories(dir);
        try {
            for (Variant v : Variant.values()) run(v,Scenario.SAME,10,2,0,new ArrayList<>(),new ArrayList<>());
            for (int repeat=1; repeat<=3; repeat++) {
                List<Variant> order = new ArrayList<>(List.of(Variant.values()));
                Collections.rotate(order,repeat);
                for (Variant v : order) {
                    for (int n : new int[]{1,10,50,100}) {
                        for (Scenario s : Scenario.values()) run(v,s,n,2,repeat,raw,summary);
                    }
                    for (int size : new int[]{1,10,50,100}) run(v,Scenario.DISTINCT,10,size,repeat,raw,summary);
                }
            }
        } finally {
            Files.write(dir.resolve("requests.csv"),raw); Files.write(dir.resolve("summary.csv"),summary);
            Files.writeString(dir.resolve("environment.txt"),"fixture=synthetic-todo-v1\nmysql=mysql:8.0.40\nredis=redis:7.2-alpine\npool=20\njava="+System.getProperty("java.version")+"\nos="+System.getProperty("os.name")+" "+System.getProperty("os.arch")+"\ncpu="+Runtime.getRuntime().availableProcessors()+"\n");
        }
    }
}
