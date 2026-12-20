"""Audit ledger compaction keeps entries with Unicode line separators intact
(final review round 11).

Ledger lines are canonical JSON with ``ensure_ascii=False``, which leaves
U+2028, U+2029 and U+0085 unescaped inside audited text (a deployment name,
a comment, a detail). Compaction read the ledger with ``str.splitlines()``,
which also splits on those characters, so it rewrote such an entry as two
broken lines and the ledger no longer verified: an audited value could make
the tamper-evident ledger report tampering.
"""
from unittest.mock import patch

from administrator.app import audit_ledger, main
from administrator.tests.test_production_runtime import ProductionTestCase


class LedgerLineSeparators(ProductionTestCase):
    def test_compaction_keeps_entries_with_unicode_line_separators(self):
        main.audit("test.event", "old-1")
        main.audit("test.event", "old-2")
        main.audit("test.event", "kept\u2028line\u2029para\u0085next", detail="comment\u2028forged")
        main.audit("test.event", "kept-2")
        self.assertTrue(audit_ledger.verify()["valid"])
        with patch.dict(audit_ledger.DEFAULT_POLICY, {"maxEntries": 2}):
            result = audit_ledger.compact()
        self.assertGreaterEqual(result["removed"], 1)
        audit_ledger._TAIL.clear()
        verified = audit_ledger.verify()
        self.assertTrue(verified["valid"], verified)
        targets = [entry["event"].get("target") for entry in audit_ledger.entries()]
        self.assertIn("kept\u2028line\u2029para\u0085next", targets)
        # The next append still chains onto the compacted ledger.
        main.audit("test.event", "after")
        self.assertTrue(audit_ledger.verify()["valid"])


if __name__ == "__main__":
    import unittest
    unittest.main()
