package com.example.finance.entity;
import lombok.Data;
@Data
public class TransferIdempotencyRecord {
  private Long id;
  private Long userId;
  private String idempotencyKey;
  private String requestHash;
  private String transferId;
}
