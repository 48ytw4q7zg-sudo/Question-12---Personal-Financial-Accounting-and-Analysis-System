#!/usr/bin/env python3
"""Create a MySQL backup, restore it to an isolated drill database, and verify it.

Credentials are read from FINANCE_DB_* environment variables and passed to the
MySQL clients through a mode-0600 temporary option file (never command-line args).
The source database is read-only. A successful restore database is kept by default.
"""
from __future__ import annotations

import argparse
import hashlib
import getpass
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

IDENTIFIER_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


class DrillError(RuntimeError):
    pass


def validate_identifier(value: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
        raise ValueError("database/table identifier must match [A-Za-z][A-Za-z0-9_]{0,63}")
    return value


def quote_identifier(value: str) -> str:
    """Quote an identifier returned by information_schema."""
    if not isinstance(value, str) or not value:
        raise ValueError("empty SQL identifier")
    return "`" + value.replace("`", "``") + "`"


def escape_option_value(value: str) -> str:
    if any(char in value for char in ("\x00", "\r", "\n")):
        raise ValueError("MySQL option values cannot contain NUL or newlines")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_client_option_file(directory: Path, host: str, port: int, user: str, password: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "mysql-client.cnf"
    payload = (
        "[client]\n"
        f"host={escape_option_value(host)}\n"
        f"port={int(port)}\n"
        f"user={escape_option_value(user)}\n"
        f"password={escape_option_value(password)}\n"
        "protocol=tcp\n"
        "default-character-set=utf8mb4\n"
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def run_checked(args: list[str], *, stdin=None, stdout=None) -> subprocess.CompletedProcess:
    capture_stdout = stdout is None
    result = subprocess.run(
        args,
        stdin=stdin,
        stdout=subprocess.PIPE if capture_stdout else stdout,
        stderr=subprocess.PIPE,
        text=capture_stdout,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() if isinstance(result.stderr, str) else "command failed"
        raise DrillError(f"{Path(args[0]).name} failed ({result.returncode}): {detail[-2000:]}")
    return result


def mysql_args(option_file: Path, database: str | None = None, statement: str | None = None) -> list[str]:
    args = ["mysql", f"--defaults-extra-file={option_file}", "--batch", "--raw", "--skip-column-names"]
    if database:
        args.extend(["--database", validate_identifier(database)])
    if statement:
        args.extend(["--execute", statement])
    return args


def query_lines(option_file: Path, database: str | None, statement: str) -> list[str]:
    result = run_checked(mysql_args(option_file, database, statement))
    return [line for line in result.stdout.splitlines() if line.strip()]


def list_base_tables(option_file: Path, database: str) -> list[str]:
    db = validate_identifier(database)
    rows = query_lines(
        option_file,
        "information_schema",
        "SELECT TABLE_NAME FROM TABLES "
        f"WHERE TABLE_SCHEMA='{db}' AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME",
    )
    return rows


def table_storage_engines(option_file: Path, database: str) -> dict[str, str]:
    """Read base-table storage engines used by the backup consistency check."""
    db = validate_identifier(database)
    rows = query_lines(
        option_file,
        "information_schema",
        "SELECT TABLE_NAME, COALESCE(ENGINE, '') FROM TABLES "
        f"WHERE TABLE_SCHEMA='{db}' AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME",
    )
    engines: dict[str, str] = {}
    for row in rows:
        parts = row.split("\t", 1)
        if len(parts) != 2 or not parts[0]:
            raise DrillError("could not parse table storage engine inventory")
        engines[parts[0]] = parts[1]
    return engines


def require_innodb_snapshot_engines(engines: dict[str, str]) -> None:
    """Fail closed unless every base table supports InnoDB snapshot semantics."""
    if not engines:
        raise DrillError("source database contains no base tables")
    unsupported = {
        table: engine or "<unknown>"
        for table, engine in engines.items()
        if engine.upper() != "INNODB"
    }
    if unsupported:
        raise DrillError(
            "single-transaction backup requires every base table to use InnoDB; "
            + json.dumps(unsupported, ensure_ascii=False, sort_keys=True)
        )


def compare_table_engines(source: dict[str, str], restored: dict[str, str]) -> None:
    if source != restored:
        raise DrillError(
            "restored table storage engines differ: "
            + json.dumps({"source": source, "restored": restored}, ensure_ascii=False, sort_keys=True)
        )


def count_rows(option_file: Path, database: str, table: str) -> int:
    result = query_lines(option_file, database, f"SELECT COUNT(*) FROM {quote_identifier(table)}")
    if len(result) != 1 or not result[0].isdigit():
        raise DrillError(f"could not parse row count for {database}.{table}")
    return int(result[0])


def table_row_counts(option_file: Path, database: str) -> dict[str, int]:
    return {table: count_rows(option_file, database, table) for table in list_base_tables(option_file, database)}


def accounting_invariant_counts(option_file: Path, database: str) -> dict[str, int]:
    """Return counts of broken ledger invariants; all values must be zero."""
    db = validate_identifier(database)
    checks = {
        "invalid_transaction_amount_or_type": (
            "SELECT COUNT(*) FROM `transaction` "
            "WHERE amount <= 0 OR type NOT IN (1,2)"
        ),
        "transaction_account_owner_mismatch": (
            "SELECT COUNT(*) FROM `transaction` t "
            "LEFT JOIN account a ON a.id=t.account_id "
            "WHERE a.id IS NULL OR a.user_id<>t.user_id"
        ),
        "transaction_category_direction_mismatch": (
            "SELECT COUNT(*) FROM `transaction` t "
            "LEFT JOIN category c ON c.id=t.category_id "
            "WHERE t.transfer_id IS NULL AND (c.id IS NULL OR (t.type=1 AND c.type<>2) OR (t.type=2 AND c.type<>1))"
        ),
        "broken_transfer_pairs": (
            "SELECT COUNT(*) FROM ("
            "SELECT transfer_id FROM `transaction` "
            "WHERE transfer_id IS NOT NULL GROUP BY transfer_id "
            "HAVING COUNT(*)<>2 "
            "OR SUM(CASE WHEN type=1 THEN 1 ELSE 0 END)<>1 "
            "OR SUM(CASE WHEN type=2 THEN 1 ELSE 0 END)<>1 "
            "OR MIN(amount)<>MAX(amount) "
            "OR MIN(user_id)<>MAX(user_id)"
            ") broken"
        ),
        "invalid_budget_amount": (
            "SELECT COUNT(*) FROM budget WHERE amount <= 0"
        ),
        "invalid_recurring_bill_amount_or_type": (
            "SELECT COUNT(*) FROM recurring_bill WHERE amount <= 0 OR type NOT IN (1,2)"
        ),
        "orphan_accounts": (
            "SELECT COUNT(*) FROM account a "
            "LEFT JOIN user u ON u.id=a.user_id WHERE u.id IS NULL"
        ),
    }
    # Keep database argument explicit to guard accidental cross-schema invocation.
    _ = db
    return {
        name: int(query_lines(option_file, database, statement)[0])
        for name, statement in checks.items()
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_backup_digest(path: Path, expected_sha256: str) -> str:
    """Re-hash the exact dump after restore to detect mutation during the drill."""
    actual_sha256 = sha256_file(path)
    if actual_sha256 != expected_sha256:
        raise DrillError("backup SHA-256 changed during restore; refusing to publish a verified manifest")
    return actual_sha256


def dump_database(option_file: Path, database: str, destination: Path) -> None:
    db = validate_identifier(database)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".partial")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            args = [
                "mysqldump",
                f"--defaults-extra-file={option_file}",
                "--single-transaction",
                "--quick",
                "--routines",
                "--triggers",
                "--events",
                "--hex-blob",
                "--no-tablespaces",
                "--set-gtid-purged=OFF",
                db,
            ]
            run_checked(args, stdout=output)
            output.flush()
            os.fsync(output.fileno())
        if temporary.stat().st_size == 0:
            raise DrillError("mysqldump produced an empty backup")
        os.replace(temporary, destination)
        os.chmod(destination, 0o600)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def create_restore_database(option_file: Path, database: str) -> None:
    db = validate_identifier(database)
    existing = query_lines(
        option_file, "information_schema",
        f"SELECT SCHEMA_NAME FROM SCHEMATA WHERE SCHEMA_NAME='{db}'",
    )
    if existing:
        raise DrillError(f"restore database already exists; refusing to overwrite: {db}")
    run_checked(mysql_args(
        option_file,
        statement=f"CREATE DATABASE {quote_identifier(db)} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    ))


def restore_database(option_file: Path, backup: Path, database: str) -> None:
    db = validate_identifier(database)
    with backup.open("rb") as source:
        run_checked(mysql_args(option_file, database=db), stdin=source)


def source_counts_match_at_dump_endpoints(before: dict[str, int], after: dict[str, int]) -> bool:
    """Report whether two independent endpoint samples match; this does not prove no writes occurred."""
    return before.keys() == after.keys() and before == after


def compare_table_counts(source: dict[str, int], restored: dict[str, int]) -> None:
    if source.keys() != restored.keys():
        missing = sorted(source.keys() - restored.keys())
        extra = sorted(restored.keys() - source.keys())
        raise DrillError(f"restored table set differs; missing={missing}, extra={extra}")
    differences = {
        table: {"source": source[table], "restored": restored[table]}
        for table in source if source[table] != restored[table]
    }
    if differences:
        raise DrillError(f"restored row counts differ: {json.dumps(differences, ensure_ascii=False)}")


def run_drill(args: argparse.Namespace) -> dict:
    database = validate_identifier(args.database)
    if not args.host or not args.user or args.password is None:
        raise DrillError("set FINANCE_DB_HOST, FINANCE_DB_USER and FINANCE_DB_PASSWORD")
    if not 1 <= int(args.port) <= 65535:
        raise ValueError("port must be between 1 and 65535")

    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = secrets.token_hex(3)
    restore_db = validate_identifier(f"finance_restore_drill_{timestamp.replace('T','').replace('Z','')}_{suffix}")
    backup = output_dir / f"{database}-{timestamp}-{suffix}.sql"
    manifest = backup.with_suffix(".manifest.json")

    with tempfile.TemporaryDirectory(prefix="finance-mysql-client-") as temp_dir:
        option_file = write_client_option_file(
            Path(temp_dir), args.host, int(args.port), args.user, args.password
        )
        source_engines = table_storage_engines(option_file, database)
        require_innodb_snapshot_engines(source_engines)
        source_tables = table_row_counts(option_file, database)
        if not source_tables:
            raise DrillError(f"source database contains no base tables: {database}")
        source_invariants = accounting_invariant_counts(option_file, database)
        if any(source_invariants.values()):
            raise DrillError(
                "source ledger invariants failed; refusing to call this a valid backup: "
                + json.dumps(source_invariants, ensure_ascii=False)
            )

        dump_database(option_file, database, backup)
        # mysqldump --single-transaction has its own consistent snapshot. Counts
        # queried outside that transaction can drift while the dump is running;
        # detect that case and avoid falsely rejecting a valid restored snapshot.
        source_tables_after_dump = table_row_counts(option_file, database)
        source_counts_match = source_counts_match_at_dump_endpoints(source_tables, source_tables_after_dump)
        digest = sha256_file(backup)
        create_restore_database(option_file, restore_db)
        restore_database(option_file, backup, restore_db)
        verify_backup_digest(backup, digest)
        restored_engines = table_storage_engines(option_file, restore_db)
        compare_table_engines(source_engines, restored_engines)
        restored_tables = table_row_counts(option_file, restore_db)
        # Source counts are sampled by independent SQL sessions and can never be
        # guaranteed to match mysqldump's transaction snapshot—even equal counts
        # before/after can hide insert+delete pairs during the dump. Verify the
        # restored snapshot's table set, engines, digest and ledger invariants;
        # report its own row counts without comparing unlike snapshots.
        if source_tables.keys() != restored_tables.keys():
            raise DrillError("restored table set differs from the source schema")
        restored_invariants = accounting_invariant_counts(option_file, restore_db)
        if any(restored_invariants.values()):
            raise DrillError(
                "restored database failed ledger invariants: "
                + json.dumps(restored_invariants, ensure_ascii=False)
            )

        report = {
            "source_database": database,
            "restore_database": restore_db,
            "backup_file": str(backup),
            "backup_sha256": digest,
            "backup_bytes": backup.stat().st_size,
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            # These counts are taken from the restored single-transaction snapshot.
            "tables": restored_tables,
            "source_counts_before_dump": source_tables,
            "source_counts_after_dump": source_tables_after_dump,
            "source_row_counts_match_at_dump_endpoints": source_counts_match,
            "source_row_counts_compared_to_snapshot": False,
            "table_storage_engines": source_engines,
            "accounting_invariants": source_invariants,
            "restored_accounting_invariants": restored_invariants,
            "restore_database_retained": not args.drop_restore_db_on_success,
        }
        fd = os.open(manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        if args.drop_restore_db_on_success:
            run_checked(mysql_args(option_file, statement=f"DROP DATABASE {quote_identifier(restore_db)}"))
        return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="source database name; never modified")
    parser.add_argument("--output-dir", default="./backups", help="backup directory (default: ./backups)")
    parser.add_argument("--host", default=os.getenv("FINANCE_DB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("FINANCE_DB_PORT", "3306")))
    parser.add_argument("--user", default=os.getenv("FINANCE_DB_USER"))
    parser.add_argument(
        "--drop-restore-db-on-success", action="store_true",
        help="drop the isolated restore DB only after every verification succeeds",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Never accept credentials in argv: command lines can be retained in shell
    # history and exposed to process-list readers.
    args.password = os.getenv("FINANCE_DB_PASSWORD")
    if args.password is None:
        args.password = getpass.getpass("MySQL password: ")
    try:
        report = run_drill(args)
    except (DrillError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"backup/restore drill FAILED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
