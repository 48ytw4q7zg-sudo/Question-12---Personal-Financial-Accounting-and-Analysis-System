import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("backup_restore_drill.py")
SPEC = importlib.util.spec_from_file_location("backup_restore_drill", MODULE_PATH)
drill = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(drill)


class BackupRestoreDrillTests(unittest.TestCase):
    def test_database_identifiers_are_allowlisted(self):
        self.assertEqual(drill.validate_identifier("finance_db"), "finance_db")
        for value in ("finance-db", "x;DROP DATABASE finance_db", "9db", "a" * 65, "db name"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    drill.validate_identifier(value)

    def test_sql_identifier_quoting_escapes_backticks(self):
        self.assertEqual(drill.quote_identifier("plain"), "`plain`")
        self.assertEqual(drill.quote_identifier("a`b"), "`a``b`")

    def test_mysql_option_values_escape_quotes_and_backslashes(self):
        self.assertEqual(drill.escape_option_value('a"b\\c'), '"a\\"b\\\\c"')
        with self.assertRaises(ValueError):
            drill.escape_option_value("bad\nvalue")

    def test_compare_table_counts_rejects_schema_or_row_count_drift(self):
        drill.compare_table_counts({"account": 2, "transaction": 5}, {"account": 2, "transaction": 5})
        with self.assertRaises(drill.DrillError):
            drill.compare_table_counts({"account": 2}, {"account": 3})
        with self.assertRaises(drill.DrillError):
            drill.compare_table_counts({"account": 2}, {"account": 2, "user": 1})

    def test_single_transaction_backup_rejects_non_innodb_tables(self):
        drill.require_innodb_snapshot_engines({"account": "InnoDB", "transaction": "INNODB"})
        with self.assertRaisesRegex(drill.DrillError, "requires every base table to use InnoDB"):
            drill.require_innodb_snapshot_engines({"account": "InnoDB", "audit": "MyISAM"})
        with self.assertRaisesRegex(drill.DrillError, "no base tables"):
            drill.require_innodb_snapshot_engines({})

    def test_restored_table_engines_must_match_source(self):
        drill.compare_table_engines({"account": "InnoDB"}, {"account": "InnoDB"})
        with self.assertRaisesRegex(drill.DrillError, "storage engines differ"):
            drill.compare_table_engines({"account": "InnoDB"}, {"account": "MyISAM"})

    def test_backup_digest_is_rechecked_after_restore_and_detects_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            backup = Path(temp) / "backup.sql"
            backup.write_bytes(b"CREATE TABLE fixture (id INT);\\n")
            expected = drill.sha256_file(backup)
            self.assertEqual(drill.verify_backup_digest(backup, expected), expected)

            backup.write_bytes(b"CREATE TABLE fixture (id BIGINT);\\n")
            with self.assertRaisesRegex(drill.DrillError, "SHA-256 changed"):
                drill.verify_backup_digest(backup, expected)

    def test_client_option_file_is_private_and_never_prints_secret_to_path(self):
        with tempfile.TemporaryDirectory() as temp:
            path = drill.write_client_option_file(Path(temp), "127.0.0.1", 3306, "finance", "top-secret")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIn('password="top-secret"', path.read_text(encoding="utf-8"))


    def test_source_row_count_comparison_is_skipped_when_live_writes_change_counts_during_dump(self):
        before = {"account": 2, "transaction": 5}
        unchanged = {"account": 2, "transaction": 5}
        after_live_write = {"account": 2, "transaction": 6}
        self.assertTrue(drill.source_counts_match_at_dump_endpoints(before, unchanged))
        self.assertFalse(drill.source_counts_match_at_dump_endpoints(before, after_live_write))

    def test_pre_migration_audit_checks_budget_and_recurring_bill_invariants_and_exempts_transfers(self):
        statements = []

        def capture(_option_file, _database, statement):
            statements.append(statement)
            return ["0"]

        from unittest.mock import patch
        with patch.object(drill, "query_lines", side_effect=capture):
            results = drill.accounting_invariant_counts(Path("unused.cnf"), "finance_db")

        self.assertTrue(all(value == 0 for value in results.values()))
        sql = "\n".join(statements).lower()
        self.assertIn("from budget where amount <= 0", sql)
        self.assertIn("from recurring_bill where amount <= 0 or type not in (1,2)", sql)
        self.assertIn("where t.transfer_id is null", sql,
                      "category direction checks must not reject paired transfer rows")

    def test_run_drill_does_not_compare_counts_from_independent_sessions_to_dump_snapshot(self):
        from argparse import Namespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            output_dir = Path(temp) / "backups"
            args = Namespace(
                database="finance_db",
                host="127.0.0.1",
                port=3306,
                user="fixture",
                password="synthetic-secret",
                output_dir=str(output_dir),
                drop_restore_db_on_success=False,
            )
            before = {"account": 2, "transaction": 5}
            after = {"account": 2, "transaction": 5}
            # This is the valid mysqldump snapshot: an insert+delete pair can
            # leave sampled source counts unchanged while the dump snapshot
            # contains a different committed set of rows.
            restored_snapshot = {"account": 2, "transaction": 6}
            row_count_results = [before, after, restored_snapshot]
            engines = {"account": "InnoDB", "transaction": "InnoDB"}
            zero_invariants = {
                "invalid_transaction_amount_or_type": 0,
                "transaction_account_owner_mismatch": 0,
                "transaction_category_direction_mismatch": 0,
                "broken_transfer_pairs": 0,
                "invalid_budget_amount": 0,
                "invalid_recurring_bill_amount_or_type": 0,
                "orphan_accounts": 0,
            }

            def create_dump(_option_file, _database, backup_path):
                backup_path.write_bytes(b"-- consistent snapshot fixture\\n")

            from contextlib import ExitStack

            with ExitStack() as stack:
                stack.enter_context(patch.object(drill, "table_storage_engines", return_value=engines))
                stack.enter_context(patch.object(drill, "table_row_counts", side_effect=row_count_results))
                stack.enter_context(patch.object(
                    drill, "accounting_invariant_counts",
                    side_effect=[zero_invariants, zero_invariants],
                ))
                stack.enter_context(patch.object(drill, "dump_database", side_effect=create_dump))
                stack.enter_context(patch.object(drill, "create_restore_database"))
                stack.enter_context(patch.object(drill, "restore_database"))
                compare_counts = stack.enter_context(patch.object(drill, "compare_table_counts"))
                report = drill.run_drill(args)

            compare_counts.assert_not_called()
            self.assertEqual(report["source_counts_before_dump"], before)
            self.assertEqual(report["source_counts_after_dump"], after)
            self.assertTrue(report["source_row_counts_match_at_dump_endpoints"])
            self.assertFalse(report["source_row_counts_compared_to_snapshot"])
            self.assertEqual(report["tables"], restored_snapshot)
            self.assertTrue(report["restore_database_retained"])
            self.assertEqual(report["backup_sha256"], drill.sha256_file(Path(report["backup_file"])))
            self.assertTrue(Path(report["backup_file"]).is_file())
            self.assertTrue(Path(report["backup_file"]).with_suffix(".manifest.json").is_file())

    def test_password_is_not_accepted_as_a_command_line_argument(self):
        with self.assertRaises(SystemExit) as error:
            drill.build_parser().parse_args(["--database", "finance_db", "--password", "secret"])
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
