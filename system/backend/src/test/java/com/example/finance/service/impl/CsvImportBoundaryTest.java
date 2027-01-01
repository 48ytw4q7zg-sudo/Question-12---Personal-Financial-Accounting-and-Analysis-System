package com.example.finance.service.impl;

import com.example.finance.common.BusinessException;
import com.example.finance.common.EntityValidator;
import com.example.finance.entity.Account;
import com.example.finance.entity.Category;
import com.example.finance.entity.Transaction;
import com.example.finance.entity.dto.ImportResultDTO;
import com.example.finance.mapper.AccountMapper;
import com.example.finance.mapper.CategoryMapper;
import com.example.finance.mapper.TransactionMapper;
import com.example.finance.service.TransactionService;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.*;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.web.multipart.MultipartFile;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * CSV导入边界值测试（PRD P2-3 导入银行CSV）
 *
 * <p>测试覆盖场景：</p>
 * <ul>
 *   <li>文件大小校验 - 超过5MB限制时拒绝（错误码 3010）</li>
 *   <li>文件格式校验 - 非.csv扩展名时拒绝（错误码 3002）</li>
 *   <li>文件名校验 - 空文件名时拒绝（错误码 3002）</li>
 *   <li>正常导入 - 有效CSV成功导入，返回 ImportResultDTO</li>
 *   <li>部分成功 - 混有无效行时部分成功，记录失败行</li>
 *   <li>记录数限制 - 超过1000条时超过部分记为失败行</li>
 *   <li>账户校验 - 目标账户不存在时拒绝（错误码 3004）</li>
 * </ul>
 *
 * <p>错误码对齐：</p>
 * <ul>
 *   <li>3002 - CSV格式错误</li>
 *   <li>3004 - 账户不存在或已禁用</li>
 *   <li>3010 - 文件超过5MB</li>
 * </ul>
 *
 * @see TransactionServiceImpl#importCsv
 * @see ImportResultDTO
 */
@ExtendWith(MockitoExtension.class)
@DisplayName("CSV导入边界值测试")
class CsvImportBoundaryTest {

  @Mock TransactionMapper transactionMapper;
  @Mock AccountMapper accountMapper;
  @Mock CategoryMapper categoryMapper;
  @Mock EntityValidator entityValidator;
  @InjectMocks TransactionServiceImpl transactionService;

  Account acct;

  @BeforeEach void setUp() {
    lenient().when(transactionMapper.insertCsvImportIfAbsent(anyLong(), anyLong(), anyString())).thenReturn(1);
    lenient().when(transactionMapper.selectCsvImportForUpdate(anyLong(), anyLong(), anyString())).thenAnswer(inv -> {
      com.example.finance.entity.CsvImportBatchRecord record = new com.example.finance.entity.CsvImportBatchRecord();
      record.setId(1L);
      record.setUserId(inv.getArgument(0));
      record.setAccountId(inv.getArgument(1));
      record.setFileSha256(inv.getArgument(2));
      return record;
    });
    lenient().when(transactionMapper.completeCsvImport(anyLong(), anyString())).thenReturn(1);
    acct = new Account(); acct.setId(1L); acct.setUserId(1L);
    acct.setName("测试账户"); acct.setInitialBalance(new BigDecimal("1000.00")); acct.setStatus(1);
  }

  @Test @DisplayName("CSV: 文件超过5MB → 拒绝[3010]")
  void importCsv_fileTooLarge_rejected() {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    byte[] bigContent = new byte[6 * 1024 * 1024]; // 6MB > 5MB limit
    MultipartFile file = new MockMultipartFile("test.csv", "test.csv", "text/csv", bigContent);
    BusinessException ex = assertThrows(BusinessException.class,
        () -> transactionService.importCsv(1L, file, 1L));
    assertEquals(3010, ex.getCode());
    assertTrue(ex.getMessage().contains("5MB"));
  }

  @Test @DisplayName("CSV: 非.csv扩展名 → 拒绝[3002]")
  void importCsv_nonCsvExtension_rejected() {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    MultipartFile file = new MockMultipartFile("data.txt", "data.txt", "text/plain", "a,b,c".getBytes());
    BusinessException ex = assertThrows(BusinessException.class,
        () -> transactionService.importCsv(1L, file, 1L));
    assertEquals(3002, ex.getCode());
    assertTrue(ex.getMessage().contains(".csv"));
  }

  @Test @DisplayName("CSV: 空文件名 → 拒绝[3002]")
  void importCsv_nullFilename_rejected() {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    MultipartFile file = new MockMultipartFile("file", null, "text/csv", "a".getBytes());
    BusinessException ex = assertThrows(BusinessException.class,
        () -> transactionService.importCsv(1L, file, 1L));
    assertEquals(3002, ex.getCode());
  }

  @Test @DisplayName("CSV: 有效CSV成功导入 → 返回 ImportResultDTO")
  void importCsv_validCsv_success() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category cat1 = new Category(); cat1.setId(1L); cat1.setName("餐饮"); cat1.setType(1);
    Category cat3 = new Category(); cat3.setId(3L); cat3.setName("购物"); cat3.setType(1);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(cat1, cat3));
    String csv = "time,categoryId,type,amount,note\n2026-05-18 12:00:00,1,2,50.00,lunch\n2026-05-18 18:00:00,3,2,120.00,shopping\n";
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));
    when(transactionMapper.insert(any(Transaction.class))).thenReturn(1);

    // importCsv 返回 ImportResultDTO（含 successCount/failCount/failRows）
    ImportResultDTO result = transactionService.importCsv(1L, file, 1L);
    assertEquals(2, result.getSuccessCount());
    assertEquals(0, result.getFailCount());
    verify(transactionMapper, times(2)).insert(any(Transaction.class));
  }

  @Test @DisplayName("CSV: 相同文件重复导入时重放原结果")
  void importCsv_sameFileIsIdempotent() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    when(transactionMapper.insertCsvImportIfAbsent(anyLong(), anyLong(), anyString())).thenReturn(0);
    when(transactionMapper.selectCsvImportForUpdate(anyLong(), anyLong(), anyString())).thenAnswer(inv -> {
      com.example.finance.entity.CsvImportBatchRecord record = new com.example.finance.entity.CsvImportBatchRecord();
      record.setId(9L);
      record.setResultJson("{\"successCount\":1,\"failCount\":0,\"failRows\":[]}");
      return record;
    });
    String csv = "time,categoryId,type,amount,note\\n2026-05-18 12:00:00,1,2,50.00,lunch\\n";
    MockMultipartFile upload = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));

    ImportResultDTO replay = transactionService.importCsv(1L, upload, 1L);

    assertEquals(1, replay.getSuccessCount());
    assertEquals(0, replay.getFailCount());
    verify(transactionMapper, never()).insert(any(Transaction.class));
    verify(transactionMapper, never()).completeCsvImport(anyLong(), anyString());
  }

  @Test @DisplayName("CSV: 同一文件内完全重复账单行只导入一次")
  void importCsv_duplicateRowsInSameFileAreRejectedAfterFirstOccurrence() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category expense = new Category(); expense.setId(1L); expense.setName("餐饮"); expense.setType(1);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(expense));
    String csv = "time,categoryId,type,amount,note\n"
        + "2026-05-18 12:00:00,1,2,50.00,lunch\n"
        + "2026-05-18 12:00:00,1,2,50.00,lunch\n"
        + "2026-05-18 12:00:00,1,2,50.00,different-note\n";
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));
    when(transactionMapper.insert(any(Transaction.class))).thenReturn(1);

    ImportResultDTO result = transactionService.importCsv(1L, file, 1L);

    assertEquals(2, result.getSuccessCount());
    assertEquals(1, result.getFailCount());
    assertEquals(4, result.getFailRows().get(0).getRow());
    assertTrue(result.getFailRows().get(0).getReason().contains("重复账单行"));
    verify(transactionMapper, times(2)).insert(any(Transaction.class));
  }

  @Test @DisplayName("CSV: mapper 未确认写入时不报告成功或完成幂等批次")
  void importCsv_zeroRowInsertAbortsWithoutCachingSuccess() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category expense = new Category(); expense.setId(1L); expense.setName("餐饮"); expense.setType(1);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(expense));
    String csv = "time,categoryId,type,amount,note\\n"
        + "2026-05-18 12:00:00,1,2,50.00,mapper-zero\\n";
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));
    when(transactionMapper.insert(any(Transaction.class))).thenReturn(0);

    assertThrows(BusinessException.class, () -> transactionService.importCsv(1L, file, 1L));
    verify(transactionMapper, times(1)).insert(any(Transaction.class));
    verify(transactionMapper, never()).completeCsvImport(anyLong(), anyString());
  }

  @Test @DisplayName("CSV: 小数分精度不合法时按失败行处理，不自动四舍五入")
  void importCsv_fractionalCentRejectedPerRow() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category expense = new Category(); expense.setId(1L); expense.setName("餐饮"); expense.setType(1);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(expense));
    String csv = "time,categoryId,type,amount,note\n2026-05-18 12:00:00,1,2,10.005,no-rounding\n";
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));

    ImportResultDTO result = transactionService.importCsv(1L, file, 1L);
    assertEquals(0, result.getSuccessCount());
    assertEquals(1, result.getFailCount());
    assertTrue(result.getFailRows().get(0).getReason().contains("两位小数"));
    verify(transactionMapper, never()).insert(any(Transaction.class));
  }

  @Test @DisplayName("CSV: 分类方向与交易类型不匹配时拒绝该行")
  void importCsv_categoryDirectionMismatchRejected() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category income = new Category(); income.setId(13L); income.setName("工资"); income.setType(2);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(income));
    String csv = "time,categoryId,type,amount,note\n2026-05-18 12:00:00,13,2,10.00,mismatch\n";
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));

    ImportResultDTO result = transactionService.importCsv(1L, file, 1L);
    assertEquals(0, result.getSuccessCount());
    assertEquals(1, result.getFailCount());
    assertTrue(result.getFailRows().get(0).getReason().contains("方向"));
    verify(transactionMapper, never()).insert(any(Transaction.class));
  }

  @Test @DisplayName("CSV: 混有无效行→部分成功")
  void importCsv_mixedRows_partialSuccess() throws Exception {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category cat1 = new Category(); cat1.setId(1L); cat1.setName("餐饮"); cat1.setType(1);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(cat1));
    String csv = "time,categoryId,type,amount,note\n2026-05-18 12:00:00,1,2,50.00,ok\ninvalid,row,data\n";
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.getBytes(StandardCharsets.UTF_8));
    when(transactionMapper.insert(any(Transaction.class))).thenReturn(1);

    ImportResultDTO result = transactionService.importCsv(1L, file, 1L);
    assertEquals(1, result.getSuccessCount());
    assertTrue(result.getFailCount() > 0);
  }

  @Test @DisplayName("CSV: 超过1000条记录→超过部分记录为失败行")
  void importCsv_exceedsMaxRecords() {
    when(entityValidator.validateAccount(1L, 1L)).thenReturn(acct);
    Category cat1 = new Category(); cat1.setId(1L); cat1.setName("餐饮"); cat1.setType(1);
    when(categoryMapper.selectList(any())).thenReturn(java.util.List.of(cat1));
    StringBuilder csv = new StringBuilder("time,categoryId,type,amount,note\n");
    for (int i = 0; i < 1001; i++) csv.append("2026-05-18 12:00:00,1,2,10.00,t").append(i).append("\n");
    MockMultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv",
        csv.toString().getBytes(StandardCharsets.UTF_8));
    when(transactionMapper.insert(any(Transaction.class))).thenReturn(1);

    // 超过上限不再抛异常，改为将超限行记入 failRows，成功插入1000条
    ImportResultDTO result = transactionService.importCsv(1L, file, 1L);
    assertEquals(1000, result.getSuccessCount());
    assertTrue(result.getFailCount() > 0);
    assertTrue(result.getFailRows().stream().anyMatch(f -> f.getReason().contains("1000")));
  }

  @Test @DisplayName("CSV: 账户不存在→拒绝[3004]")
  void importCsv_accountNotFound_rejected() {
    when(entityValidator.validateAccount(1L, 999L)).thenThrow(new BusinessException(3004, "账户不存在或已禁用"));
    MultipartFile file = new MockMultipartFile("data.csv", "data.csv", "text/csv", "a".getBytes());
    BusinessException ex = assertThrows(BusinessException.class,
        () -> transactionService.importCsv(1L, file, 999L));
    assertEquals(3004, ex.getCode());
  }
}