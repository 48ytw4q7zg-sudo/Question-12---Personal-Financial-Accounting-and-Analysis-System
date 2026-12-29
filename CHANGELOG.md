# Changelog

All notable changes to the Personal Financial Accounting and Analysis System are documented here.

## [Unreleased]

### Tests
- Align transfer test fixtures with the account schema's default CNY currency so same-currency transfer coverage mirrors persisted account data.
- Preserve the two pre-existing CSV import boundary failures as separately tracked baseline issues; these tests failed before the cross-currency transfer guard was added.

### Financial correctness
- Reject direct transfers between accounts with different currencies until the transaction model stores a transaction-time FX quote and separate native-currency debit/credit amounts. Same-currency transfers remain unchanged.

### Tests
- Add a regression proving a CNY-to-USD transfer is rejected before any transaction/category writes or balance calculations.

### Added
- Repository security disclosure, code ownership and changelog entry point.
- CI governance checks alongside the existing MySQL-backed backend tests and pnpm frontend build.

### Safety
- Test fixtures and screenshots must use synthetic financial records. Do not commit real account data or database exports.
