import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "security_audit", Path(__file__).parents[1] / "security_audit.py"
)
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)


class SecurityAuditTests(unittest.TestCase):
    def test_package_versions_are_queried_without_resolution_or_updates(self):
        requests = []

        def query(payload):
            requests.append(payload)
            return {"results": [{}, {}]}

        result = AUDIT.audit(
            [
                {"group": "org.example", "name": "second", "version": "2.0.1"},
                {"group": "org.example", "name": "first", "version": "1.2.3"},
            ],
            query,
        )
        self.assertEqual(result, {"packages_scanned": 2, "affected": []})
        self.assertEqual(
            requests,
            [
                {
                    "queries": [
                        {
                            "package": {
                                "ecosystem": "Maven",
                                "name": "org.example:first",
                            },
                            "version": "1.2.3",
                        },
                        {
                            "package": {
                                "ecosystem": "Maven",
                                "name": "org.example:second",
                            },
                            "version": "2.0.1",
                        },
                    ]
                }
            ],
        )

    def test_advisory_match_is_reported_for_the_exact_package(self):
        result = AUDIT.audit(
            [{"group": "org.example", "name": "lib", "version": "1.0"}],
            lambda body: {"results": [{"vulns": [{"id": "GHSA-test-test-test"}]}]},
        )
        self.assertEqual(
            result["affected"],
            [{"package": "org.example:lib:1.0", "advisories": ["GHSA-test-test-test"]}],
        )

    def test_partial_or_invalid_advisory_responses_fail_closed(self):
        for response in [{}, {"results": []}, {"results": [None]}]:
            with self.subTest(response=response), self.assertRaises(ValueError):
                AUDIT.audit(
                    [{"group": "org.example", "name": "lib", "version": "1.0"}],
                    lambda body: response,
                )

    def test_unresolved_versions_and_empty_inventory_are_rejected(self):
        for packages in [
            [],
            [{"group": "org.example", "name": "lib", "version": "1.+"}],
            [{"group": "org.example", "name": "lib", "version": "LATEST"}],
        ]:
            with self.subTest(packages=packages), self.assertRaises(ValueError):
                AUDIT.audit(
                    packages,
                    lambda body: self.fail("invalid inventory must not query OSV"),
                )


if __name__ == "__main__":
    unittest.main()
