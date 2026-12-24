"""Redaction smoke test: credential shapes are stripped, prose is untouched."""
import unittest

from library_parts.redaction import redact, redact_text


class RedactTextTest(unittest.TestCase):
    def test_strips_common_credential_shapes(self):
        text = (
            "deploy with sk-ant-abc123456789xyz and token ghp_0123456789abcdefAAAA\n"
            "header: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U\n"
            "password = " + "hunter2secret" + "\n"
        )
        out = redact_text(text)
        self.assertNotIn("sk-ant-abc123456789xyz", out)
        self.assertNotIn("ghp_0123456789abcdefAAAA", out)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", out)
        self.assertNotIn("hunter2secret", out)
        self.assertIn("Bearer [REDACTED]", out)

    def test_keeps_ordinary_prose(self):
        prose = "The Librarian filed a folio about the reading room at 3pm."
        self.assertEqual(redact_text(prose), prose)

    def test_redact_handles_containers(self):
        data = {"note": "key sk-proj-AAAAAAAAAAAAAAAA1234 left", "n": 2, "list": ["ok", 4]}
        out = redact(data)
        self.assertNotIn("sk-proj-AAAAAAAAAAAAAAAA1234", out["note"])
        self.assertEqual(out["n"], 2)
        self.assertEqual(out["list"], ["ok", 4])


if __name__ == "__main__":
    unittest.main()
