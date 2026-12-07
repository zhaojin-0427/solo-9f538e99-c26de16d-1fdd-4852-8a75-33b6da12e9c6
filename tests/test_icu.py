import unittest

from app.icu import (
    Hash,
    ICUError,
    Placeholder,
    Plural,
    Select,
    Text,
    parse_message,
)


class ParserTests(unittest.TestCase):
    def test_plain_placeholder(self):
        ast = parse_message("Привет, {name}!")
        kinds = [type(n).__name__ for n in ast]
        self.assertIn("Placeholder", kinds)
        ph = [n for n in ast if isinstance(n, Placeholder)][0]
        self.assertEqual(ph.name, "name")

    def test_whitespace_tolerant_placeholder(self):
        ast = parse_message("{ name }")
        self.assertIsInstance(ast[0], Placeholder)
        self.assertEqual(ast[0].name, "name")

    def test_nested_select_and_plural(self):
        msg = """{scene, select,
  live {
    {count, plural, =0 {nobody} other {# people}}
  }
  replay {
    {count, plural, one {# replay} other {# replays}}
  }
}"""
        ast = parse_message(msg)
        sel = ast[0]
        self.assertIsInstance(sel, Select)
        self.assertEqual(sel.name, "scene")
        self.assertEqual([k for k, _ in sel.options], ["live", "replay"])
        live_body = sel.options[0][1]
        plural = [n for n in live_body if isinstance(n, Plural)][0]
        self.assertEqual(plural.name, "count")
        keys = [(k, e) for k, _, e in plural.branches]
        self.assertIn(("=0", 0), keys)
        self.assertIn(("other", None), keys)
        # '#' inside the plural branch becomes a Hash bound to the plural arg
        other_body = dict((k, b) for k, b, _ in plural.branches)["other"]
        self.assertTrue(any(isinstance(n, Hash) and n.name == "count" for n in other_body))

    def test_branches_without_commas_canonical_style(self):
        msg = "{c, plural, =0 {zero} one {one} other {many}}"
        ast = parse_message(msg)
        p = ast[0]
        self.assertIsInstance(p, Plural)
        self.assertEqual([k for k, _, _ in p.branches], ["=0", "one", "other"])

    def test_branches_with_commas_also_accepted(self):
        msg = "{c, plural, =0 {zero}, one {one}, other {many}}"
        ast = parse_message(msg)
        p = ast[0]
        self.assertEqual([k for k, _, _ in p.branches], ["=0", "one", "other"])

    def test_explicit_equals_negative_rejected(self):
        with self.assertRaises(ICUError):
            parse_message("{c, plural, =-1 {x} other {y}}")

    def test_quoted_braces_are_literal(self):
        ast = parse_message("Use '{' to print a brace and '' for apostrophe")
        text = "".join(n.value for n in ast if isinstance(n, Text))
        self.assertIn("{ to print a brace", text)
        self.assertIn("' for apostrophe", text)
        self.assertFalse(any(isinstance(n, Placeholder) for n in ast))

    def test_escaped_apostrophe_pair(self):
        ast = parse_message("it''s {x}")
        text = "".join(n.value for n in ast if isinstance(n, Text))
        self.assertIn("it's ", text)
        self.assertTrue(any(isinstance(n, Placeholder) and n.name == "x" for n in ast))

    def test_unclosed_placeholder_raises(self):
        with self.assertRaises(ICUError):
            parse_message("hello {name")

    def test_unclosed_branch_body_raises(self):
        with self.assertRaises(ICUError):
            parse_message("{c, plural, one {# thing}")

    def test_stray_closing_brace_raises(self):
        with self.assertRaises(ICUError):
            parse_message("hello } world")

    def test_simple_number_style_keeps_placeholder_name(self):
        ast = parse_message("{price, number, integer}")
        self.assertEqual(len(ast), 1)
        self.assertIsInstance(ast[0], Placeholder)
        self.assertEqual(ast[0].name, "price")


if __name__ == "__main__":
    unittest.main()
