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
        self.assertTrue(drill.source_counts_stable_during_dump(before, unchanged))
        self.assertFalse(drill.source_counts_stable_during_dump(before, after_live_write))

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

    def test_password_is_not_accepted_as_a_command_line_argument(self):
        with self.assertRaises(SystemExit) as error:
            drill.build_parser().parse_args(["--database", "finance_db", "--password", "secret"])
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
