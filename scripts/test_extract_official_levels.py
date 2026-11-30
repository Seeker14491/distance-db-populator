"""Tests for reading the level list in `extract_official_levels.py`.

Run from the repository root with `python -B -m unittest discover scripts`. UnityPy isn't needed.
"""

import os
import tempfile
import unittest

from extract_official_levels import read_filenames


class ReadFilenamesTest(unittest.TestCase):
    def read(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False, encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.remove, f.name)
        return read_filenames(f.name)

    def test_filename_is_the_name_unless_given(self):
        text = """
            macro_rules! level {
                ($name:literal) => { level!($name, filename: concat!($name, ".bytes")) };
            }
            const SPRINT: &[OfficialLevel] = &[
                level!("Broken Symmetry"),
                level!("Storm 2: Neon Thunder", filename: "Storm 2 Neon Thunder.bytes"),
            ];
            const STUNT: &[OfficialLevel] = &[level!("Neon Park"), level!("Broken Symmetry")];
        """
        self.assertEqual(
            self.read(text),
            ["Broken Symmetry.bytes", "Neon Park.bytes", "Storm 2 Neon Thunder.bytes"],
        )

    def test_whitespace_and_line_breaks_are_allowed(self):
        text = """
            level!( "Good" ),
            level!(
                "Storm 2: Neon Thunder",
                filename: "Storm 2 Neon Thunder.bytes"
            ),
        """
        self.assertEqual(self.read(text), ["Good.bytes", "Storm 2 Neon Thunder.bytes"])

    def test_a_level_that_cant_be_read_is_an_error(self):
        for text in [
            'level!("Good"),\nlevel!("The \\"Sovereign\\"", filename: "The Sovereign.bytes"),',
            'level!("Good"),\nlevel!(\n    "The \\"Sovereign\\"",\n    filename: "The Sovereign.bytes"\n),',
            'level!("Good"),\nlevel!(r#"The "Sovereign""#, filename: "The Sovereign.bytes"),',
        ]:
            with self.subTest(text=text), self.assertRaises(SystemExit) as cm:
                self.read(text)
            self.assertIn(":2: couldn't read this level", str(cm.exception.code))

    def test_no_levels_is_an_error(self):
        with self.assertRaises(SystemExit):
            self.read("const SPRINT: &[OfficialLevel] = &[];")


if __name__ == "__main__":
    unittest.main()
