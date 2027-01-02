package com.example.finance.service.impl;

import com.example.finance.Application;
import com.example.finance.common.BusinessException;
import com.example.finance.entity.dto.TransferDTO;
import com.example.finance.entity.dto.TransferRequest;
import com.example.finance.service.TransactionService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

/**
 * Real MySQL contention test. Each worker calls the Spring-proxied service on
 * its own thread, so every transfer uses an independent database transaction.
 *
 * This test intentionally has no @Transactional annotation: the fixture must
 * be committed before worker transactions can see it, and assertions must
 * inspect committed rows after all workers finish.
 */
@SpringBootTest(
    classes = Application.class,
    webEnvironment = SpringBootTest.WebEnvironment.MOCK)
class TransferConcurrencyMySqlTest {

  private static final int CONCURRENT_REQUESTS = 8;
  private static final int EXPECTED_SUCCESSFUL_TRANSFERS = 5;
  private static final BigDecimal TRANSFER_AMOUNT = new BigDecimal("100.00");

  @Autowired
  private TransactionService transactionService;

  @Autowired
  private JdbcTemplate jdbc;

  @Test
  void concurrentTransfersCannotOverdrawTheSameAccount() throws Exception {
    String username = "race" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
    jdbc.update("INSERT INTO `user` (username, password, role) VALUES (?, ?, 0)",
        username, "integration-test-password");
    Long userId = jdbc.queryForObject(
        "SELECT id FROM `user` WHERE username = ?", Long.class, username);

    ExecutorService workers = Executors.newFixedThreadPool(CONCURRENT_REQUESTS);
    try {
      jdbc.update("""
          INSERT INTO account (user_id, name, type, initial_balance, currency, status)
          VALUES (?, 'race-source', 1, 500.00, 'CNY', 1)
          """, userId);
      jdbc.update("""
          INSERT INTO account (user_id, name, type, initial_balance, currency, status)
          VALUES (?, 'race-target', 2, 0.00, 'CNY', 1)
          """, userId);

      Long sourceAccountId = jdbc.queryForObject(
          "SELECT id FROM account WHERE user_id = ? AND name = 'race-source'",
          Long.class, userId);
      Long targetAccountId = jdbc.queryForObject(
          "SELECT id FROM account WHERE user_id = ? AND name = 'race-target'",
          Long.class, userId);
      Long expenseCategoryId = jdbc.queryForObject(
          "SELECT id FROM category WHERE name = '其他' AND type = 1 LIMIT 1",
          Long.class);

      CountDownLatch ready = new CountDownLatch(CONCURRENT_REQUESTS);
      CountDownLatch start = new CountDownLatch(1);
      List<Future<Outcome>> futures = new ArrayList<>();

      for (int i = 0; i < CONCURRENT_REQUESTS; i++) {
        final int requestNumber = i;
        futures.add(workers.submit(() -> {
          ready.countDown();
          if (!start.await(15, TimeUnit.SECONDS)) {
            throw new IllegalStateException("Timed out waiting for the concurrency barrier");
          }

          TransferRequest request = new TransferRequest();
          request.setFromAccountId(sourceAccountId);
          request.setToAccountId(targetAccountId);
          request.setAmount(TRANSFER_AMOUNT);
          request.setNote("mysql-contention-" + requestNumber);
          request.setIdempotencyKey("race-" + UUID.randomUUID());

          try {
            TransferDTO result = transactionService.transfer(userId, request);
            assertNotNull(result.getTransferId());
            return Outcome.SUCCESS;
          } catch (BusinessException exception) {
            if (exception.getCode() == 3009) {
              return Outcome.INSUFFICIENT_BALANCE;
            }
            throw exception;
          }
        }));
      }

      if (!ready.await(15, TimeUnit.SECONDS)) {
        throw new IllegalStateException("Workers did not reach the concurrency barrier");
      }
      start.countDown();

      int successes = 0;
      int insufficientBalance = 0;
      for (Future<Outcome> future : futures) {
        Outcome outcome = future.get(45, TimeUnit.SECONDS);
        if (outcome == Outcome.SUCCESS) {
          successes++;
        } else if (outcome == Outcome.INSUFFICIENT_BALANCE) {
          insufficientBalance++;
        }
      }

      assertEquals(EXPECTED_SUCCESSFUL_TRANSFERS, successes,
          "Only five 100.00 transfers may spend the source account's 500.00 balance");
      assertEquals(CONCURRENT_REQUESTS - EXPECTED_SUCCESSFUL_TRANSFERS, insufficientBalance,
          "Every excess concurrent request must fail with insufficient balance");

      Integer ledgerRows = jdbc.queryForObject("""
          SELECT COUNT(*) FROM `transaction`
          WHERE user_id = ? AND transfer_id IS NOT NULL
          """, Integer.class, userId);
      Integer transferIds = jdbc.queryForObject("""
          SELECT COUNT(DISTINCT transfer_id) FROM `transaction`
          WHERE user_id = ? AND transfer_id IS NOT NULL
          """, Integer.class, userId);
      Integer idempotencyRows = jdbc.queryForObject(
          "SELECT COUNT(*) FROM transfer_idempotency WHERE user_id = ?",
          Integer.class, userId);
      Integer brokenPairs = jdbc.queryForObject("""
          SELECT COUNT(*) FROM (
            SELECT transfer_id
            FROM `transaction`
            WHERE user_id = ? AND transfer_id IS NOT NULL
            GROUP BY transfer_id
            HAVING COUNT(*) <> 2 OR COUNT(DISTINCT type) <> 2
          ) AS invalid_transfer_pairs
          """, Integer.class, userId);
      BigDecimal sourceSpent = jdbc.queryForObject("""
          SELECT COALESCE(SUM(amount), 0) FROM `transaction`
          WHERE user_id = ? AND account_id = ? AND type = 2
          """, BigDecimal.class, userId, sourceAccountId);
      BigDecimal targetReceived = jdbc.queryForObject("""
          SELECT COALESCE(SUM(amount), 0) FROM `transaction`
          WHERE user_id = ? AND account_id = ? AND type = 1
          """, BigDecimal.class, userId, targetAccountId);

      assertEquals(10, ledgerRows);
      assertEquals(5, transferIds);
      assertEquals(5, idempotencyRows,
          "Failed transfers must roll back their idempotency claims too");
      assertEquals(0, brokenPairs,
          "Every committed transfer must retain exactly one income and one expense leg");
      assertEquals(new BigDecimal("500.00"), sourceSpent);
      assertEquals(new BigDecimal("500.00"), targetReceived);

      // Ensure the fixture uses the expected seeded expense category.
      assertNotNull(expenseCategoryId);
    } finally {
      workers.shutdownNow();
      workers.awaitTermination(10, TimeUnit.SECONDS);
      jdbc.update("DELETE FROM transfer_idempotency WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM `transaction` WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM csv_import_batch WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM account WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM `user` WHERE id = ?", userId);
    }
  }


  @Test
  void concurrentIdenticalTransferRequestsCommitOnlyOnePairedTransfer() throws Exception {
    String tick = String.valueOf((char) 96);
    String username = "idem" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
    jdbc.update("INSERT INTO " + tick + "user" + tick + " (username, password, role) VALUES (?, ?, 0)", username, "integration-test-password");
    Long userId = jdbc.queryForObject("SELECT id FROM " + tick + "user" + tick + " WHERE username = ?", Long.class, username);
    ExecutorService workers = Executors.newFixedThreadPool(CONCURRENT_REQUESTS);
    try {
      jdbc.update("INSERT INTO account (user_id, name, type, initial_balance, currency, status) VALUES (?, 'idem-source', 1, 250.00, 'CNY', 1)", userId);
      jdbc.update("INSERT INTO account (user_id, name, type, initial_balance, currency, status) VALUES (?, 'idem-target', 2, 0.00, 'CNY', 1)", userId);
      Long sourceId = jdbc.queryForObject("SELECT id FROM account WHERE user_id = ? AND name = 'idem-source'", Long.class, userId);
      Long targetId = jdbc.queryForObject("SELECT id FROM account WHERE user_id = ? AND name = 'idem-target'", Long.class, userId);
      CountDownLatch ready = new CountDownLatch(CONCURRENT_REQUESTS);
      CountDownLatch start = new CountDownLatch(1);
      List<Future<String>> futures = new ArrayList<>();
      String sharedKey = "same-request-" + UUID.randomUUID();
      for (int i = 0; i < CONCURRENT_REQUESTS; i++) {
        futures.add(workers.submit(() -> {
          ready.countDown();
          if (!start.await(15, TimeUnit.SECONDS)) throw new IllegalStateException("Timed out waiting for the concurrency barrier");
          TransferRequest request = new TransferRequest();
          request.setFromAccountId(sourceId);
          request.setToAccountId(targetId);
          request.setAmount(new BigDecimal("75.00"));
          request.setNote("same logical request");
          request.setIdempotencyKey(sharedKey);
          return transactionService.transfer(userId, request).getTransferId();
        }));
      }
      if (!ready.await(15, TimeUnit.SECONDS)) throw new IllegalStateException("Workers did not reach the concurrency barrier");
      start.countDown();
      List<String> transferIds = new ArrayList<>();
      for (Future<String> future : futures) transferIds.add(future.get(45, TimeUnit.SECONDS));
      assertEquals(1, new java.util.HashSet<>(transferIds).size(), "all retries of the same key must return the original transfer");
      Integer ledgerRows = jdbc.queryForObject("SELECT COUNT(*) FROM " + tick + "transaction" + tick + " WHERE user_id = ? AND transfer_id IS NOT NULL", Integer.class, userId);
      Integer claims = jdbc.queryForObject("SELECT COUNT(*) FROM transfer_idempotency WHERE user_id = ?", Integer.class, userId);
      Integer brokenPairs = jdbc.queryForObject("SELECT COUNT(*) FROM (SELECT transfer_id FROM " + tick + "transaction" + tick + " WHERE user_id = ? AND transfer_id IS NOT NULL GROUP BY transfer_id HAVING COUNT(*) <> 2 OR COUNT(DISTINCT type) <> 2) AS invalid_pairs", Integer.class, userId);
      assertEquals(2, ledgerRows);
      assertEquals(1, claims);
      assertEquals(0, brokenPairs);
    } finally {
      workers.shutdownNow();
      workers.awaitTermination(10, TimeUnit.SECONDS);
      jdbc.update("DELETE FROM transfer_idempotency WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM " + tick + "transaction" + tick + " WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM account WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM " + tick + "user" + tick + " WHERE id = ?", userId);
    }
  }

  @Test
  void failureOfSecondTransferLegRollsBackFirstLegAndIdempotencyClaim() throws Exception {
    String tick = String.valueOf((char) 96);
    String username = "pairfail" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    jdbc.update("INSERT INTO " + tick + "user" + tick + " (username, password, role) VALUES (?, ?, 0)", username, "integration-test-password");
    Long userId = jdbc.queryForObject("SELECT id FROM " + tick + "user" + tick + " WHERE username = ?", Long.class, username);
    String triggerName = "fail_transfer_in_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    boolean triggerCreated = false;
    try {
      jdbc.update("INSERT INTO account (user_id, name, type, initial_balance, currency, status) VALUES (?, 'pairfail-source', 1, 200.00, 'CNY', 1)", userId);
      jdbc.update("INSERT INTO account (user_id, name, type, initial_balance, currency, status) VALUES (?, 'pairfail-target', 2, 0.00, 'CNY', 1)", userId);
      Long sourceId = jdbc.queryForObject("SELECT id FROM account WHERE user_id = ? AND name = 'pairfail-source'", Long.class, userId);
      Long targetId = jdbc.queryForObject("SELECT id FROM account WHERE user_id = ? AND name = 'pairfail-target'", Long.class, userId);
      jdbc.execute("CREATE TRIGGER " + tick + triggerName + tick + " BEFORE INSERT ON " + tick + "transaction" + tick + " FOR EACH ROW BEGIN IF NEW.user_id = " + userId + " AND NEW.type = 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'injected second transfer leg failure'; END IF; END");
      triggerCreated = true;
      TransferRequest request = new TransferRequest();
      request.setFromAccountId(sourceId);
      request.setToAccountId(targetId);
      request.setAmount(new BigDecimal("50.00"));
      request.setNote("force second leg rollback");
      request.setIdempotencyKey("pair-failure-" + UUID.randomUUID());
      org.junit.jupiter.api.Assertions.assertThrows(RuntimeException.class, () -> transactionService.transfer(userId, request));
      Integer ledgerRows = jdbc.queryForObject("SELECT COUNT(*) FROM " + tick + "transaction" + tick + " WHERE user_id = ? AND transfer_id IS NOT NULL", Integer.class, userId);
      Integer claims = jdbc.queryForObject("SELECT COUNT(*) FROM transfer_idempotency WHERE user_id = ?", Integer.class, userId);
      assertEquals(0, ledgerRows, "the outgoing row must roll back when the incoming row fails");
      assertEquals(0, claims, "the idempotency claim shares the same database transaction");
    } finally {
      if (triggerCreated) jdbc.execute("DROP TRIGGER IF EXISTS " + tick + triggerName + tick);
      jdbc.update("DELETE FROM transfer_idempotency WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM " + tick + "transaction" + tick + " WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM account WHERE user_id = ?", userId);
      jdbc.update("DELETE FROM " + tick + "user" + tick + " WHERE id = ?", userId);
    }
  }

  private enum Outcome {
    SUCCESS,
    INSUFFICIENT_BALANCE
  }
}
