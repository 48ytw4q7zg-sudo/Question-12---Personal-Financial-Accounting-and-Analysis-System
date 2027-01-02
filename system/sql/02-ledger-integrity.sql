-- Ledger integrity constraints (MySQL 8.4)
-- Run once on an existing database after the audit queries return zero invalid rows.
ALTER TABLE `transaction`
  ADD CONSTRAINT `chk_transaction_amount_positive` CHECK (`amount` > 0),
  ADD CONSTRAINT `chk_transaction_type_valid` CHECK (`type` IN (1, 2));

ALTER TABLE `budget`
  ADD CONSTRAINT `chk_budget_amount_positive` CHECK (`amount` > 0);

ALTER TABLE `recurring_bill`
  ADD CONSTRAINT `chk_recurring_bill_amount_positive` CHECK (`amount` > 0),
  ADD CONSTRAINT `chk_recurring_bill_type_valid` CHECK (`type` IN (1, 2));
