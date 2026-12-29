# Security Policy

## Reporting a vulnerability

Do not publish bank statements, account records, authentication data, database dumps, or exploit details in a public issue.

Use GitHub private vulnerability reporting / Security Advisories for this repository when available. Otherwise, contact the repository owner privately through the GitHub profile for `48ytw4q7zg-sudo`. Include the affected commit, a minimal reproduction, impact, and sanitized logs.

Reports are reviewed on a best-effort basis; no fixed response or remediation SLA is promised.

## Financial-data handling

This project handles personal ledger entries, transaction notes, account balances, budgets, and authentication data. Use synthetic accounts and transactions in tests and screenshots. Never commit real bank statements, receipts, account/card numbers, identity numbers, JWTs, passwords, database dumps, or populated local environment files.

Do not weaken authorization, CSRF protection, database query parameterization, backup validation, or auditability to make tests pass. Financial calculations and data migrations require dedicated correctness tests before behavior changes.
