package com.example.finance.entity;
import lombok.Data;
@Data
public class CsvImportBatchRecord {
  private Long id;
  private Long userId;
  private Long accountId;
  private String fileSha256;
  private String resultJson;
}
