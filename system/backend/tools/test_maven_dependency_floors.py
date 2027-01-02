import unittest

from tools.check_maven_dependency_floors import check_dependency_floors, version_tuple


class MavenDependencyFloorTests(unittest.TestCase):
    def test_numeric_version_ordering(self):
        self.assertLess(version_tuple("2.21.7"), version_tuple("2.21.8"))
        self.assertGreater(version_tuple("10.1.62"), version_tuple("10.1.9"))

    def test_accepts_patched_dependency_tree(self):
        tree = "\n".join(
            f"+- {coordinate}:jar:{version}:compile"
            for coordinate, version in {
                "com.fasterxml.jackson.core:jackson-core": "2.21.7",
                "com.fasterxml.jackson.core:jackson-databind": "2.21.8",
                "org.apache.tomcat.embed:tomcat-embed-core": "10.1.62",
                "org.apache.logging.log4j:log4j-api": "2.25.5",
                "org.apache.commons:commons-lang3": "3.18.0",
                "org.springframework.boot:spring-boot-autoconfigure": "3.5.16",
            }.items()
        )
        self.assertEqual(check_dependency_floors(tree), [])

    def test_rejects_old_and_conflicting_versions(self):
        tree = "\n".join([
            "+- com.fasterxml.jackson.core:jackson-core:jar:2.21.4:compile",
            "+- com.fasterxml.jackson.core:jackson-core:jar:2.21.7:test",
            "+- com.fasterxml.jackson.core:jackson-databind:jar:2.21.7:compile",
            "+- org.apache.tomcat.embed:tomcat-embed-core:jar:10.1.62:compile",
            "+- org.apache.logging.log4j:log4j-api:jar:2.25.5:compile",
            "+- org.apache.commons:commons-lang3:jar:3.18.0:compile",
            "+- org.springframework.boot:spring-boot-autoconfigure:jar:3.5.16:compile",
        ])
        errors = check_dependency_floors(tree)
        self.assertTrue(any("Multiple resolved versions" in item for item in errors))

    def test_rejects_missing_artifact(self):
        tree = "+- com.fasterxml.jackson.core:jackson-core:jar:2.21.7:compile"
        errors = check_dependency_floors(tree)
        self.assertEqual(len(errors), len(check_dependency_floors(tree)))
        self.assertTrue(any("Missing dependency" in item for item in errors))


if __name__ == "__main__":
    unittest.main()
