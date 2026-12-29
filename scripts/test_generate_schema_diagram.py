"""Tests for how `generate_schema_diagram.py` works out what to draw, and where.

Run from the repository root with `python -B -m unittest discover scripts`. Docker isn't needed.
"""

import copy
import unittest
from unittest import mock
from xml.etree import ElementTree

import generate_schema_diagram as gen


def relation(name, columns, is_view=False):
    return {
        "name": name,
        "is_view": is_view,
        "columns": [{"name": c, "type": "bigint"} for c in columns],
    }


def key(table, *columns):
    return {"table": table, "is_primary": True, "columns": list(columns)}


SCHEMA = {
    "relations": [
        relation("levels", ["id", "name", "hash"]),
        relation("users", ["steam_id"]),
        relation("details", ["level_id", "author"]),
        relation("entries", ["level_id", "steam_id", "file"]),
        relation("other_entries", ["level_id", "steam_id"]),
        relation("medals", ["level_id", "time"]),
        relation("files", ["file_id"]),
        relation("some_levels", ["id", "name", "hash"], is_view=True),
        relation("top", ["level_id", "steam_id", "file_id"], is_view=True),
    ],
    "keys": [
        key("levels", "id"),
        key("users", "steam_id"),
        key("details", "level_id"),
        key("entries", "level_id", "steam_id"),
        key("other_entries", "level_id", "steam_id"),
        key("medals", "level_id"),
        key("files", "file_id"),
    ],
    "foreign_keys": [
        {"table": "details", "other_table": "levels", "columns": [["level_id", "id"]]},
        {"table": "details", "other_table": "users", "columns": [["author", "steam_id"]]},
        {"table": "entries", "other_table": "levels", "columns": [["level_id", "id"]]},
        {"table": "entries", "other_table": "users", "columns": [["steam_id", "steam_id"]]},
        {"table": "entries", "other_table": "files", "columns": [["file", "file_id"]]},
        {"table": "other_entries", "other_table": "levels", "columns": [["level_id", "id"]]},
        {"table": "other_entries", "other_table": "users", "columns": [["steam_id", "steam_id"]]},
        {"table": "medals", "other_table": "levels", "columns": [["level_id", "id"]]},
    ],
    "view_sources": [
        {"view": "some_levels", "table": "levels", "column": "id"},
        {"view": "some_levels", "table": "details", "column": "level_id"},
        {"view": "top", "table": "entries", "column": "level_id"},
        {"view": "top", "table": "entries", "column": "steam_id"},
        {"view": "top", "table": "entries", "column": "file"},
        {"view": "top", "table": "files", "column": "file_id"},
    ],
}


@mock.patch.object(gen, "HIDDEN_RELATIONS", ["files"])
@mock.patch.object(gen, "HIDDEN_COLUMNS", {"levels": ["hash"]})
@mock.patch.object(gen, "OTHER_REFERENCES", [])
class SchemaDiagramTest(unittest.TestCase):
    # For `OTHER_REFERENCES`
    FILE_LINK = [("entries", "file", "top", "file_id")]

    def rows(self, name):
        relations = {r["name"]: r for r in SCHEMA["relations"]}
        return [text for text, _, _ in gen.Box(SCHEMA, relations[name]).rows]

    def references(self, table):
        return [
            (r["column"], r["other_table"], r["other_column"], r["many"], r["is_view"])
            for r in gen.find_references(SCHEMA)
            if r["table"] == table
        ]

    def test_reference_is_from_many_rows_unless_the_column_is_unique(self):
        self.assertEqual(
            self.references("details"),
            [
                ("level_id", "levels", "id", False, False),
                ("author", "users", "steam_id", True, False),
            ],
        )

    def test_part_of_a_primary_key_is_not_unique(self):
        self.assertEqual(
            self.references("entries"),
            [
                ("level_id", "levels", "id", True, False),
                ("steam_id", "users", "steam_id", True, False),
            ],
        )

    def test_view_columns_refer_to_what_their_table_columns_do(self):
        self.assertEqual(
            self.references("top"),
            [
                ("level_id", "levels", "id", True, True),
                ("steam_id", "users", "steam_id", True, True),
            ],
        )

    def test_other_references(self):
        with mock.patch.object(gen, "OTHER_REFERENCES", self.FILE_LINK):
            self.assertIn(("file", "top", "file_id", True, True), self.references("entries"))
            both_many = [r["column"] for r in gen.find_references(SCHEMA) if r["other_many"]]
            self.assertEqual(both_many, ["file"])

    def test_view_that_only_filters_a_table(self):
        views = {r["name"]: gen.view_of(SCHEMA, r) for r in SCHEMA["relations"] if r["is_view"]}
        self.assertEqual(views, {"some_levels": "levels", "top": None})
        self.assertEqual(self.references("some_levels"), [])
        self.assertEqual(self.rows("some_levels"), ["same columns as levels"])

    def test_hidden_columns_are_left_out(self):
        self.assertEqual(self.rows("levels"), ["id", "name", "…"])
        self.assertEqual(self.rows("users"), ["steam_id"])

    def test_hidden_tables_and_their_links_are_left_out(self):
        self.assertNotIn("files", [box.name for box in gen.lay_out(SCHEMA)[0]])
        with mock.patch.object(gen, "HIDDEN_RELATIONS", []):
            self.assertIn("files", [box.name for box in gen.lay_out(SCHEMA)[0]])
            self.assertIn(("file", "files", "file_id", True, False), self.references("entries"))

    def test_hiding_a_column_with_a_link(self):
        with mock.patch.object(gen, "HIDDEN_COLUMNS", {"details": ["author"]}):
            columns = [column for column, *_ in self.references("details")]
            self.assertEqual(columns, ["level_id"])
            gen.lay_out(SCHEMA)

    def test_listed_names_must_exist(self):
        gen.check_config(SCHEMA)
        columns = {"levels": ["hash", "old"], "gone": ["a"]}
        with mock.patch.object(gen, "HIDDEN_RELATIONS", ["files", "lost"]):
            with mock.patch.object(gen, "HIDDEN_COLUMNS", columns):
                with self.assertRaisesRegex(SystemExit, r": lost, levels\.old, gone\.a$"):
                    gen.check_config(SCHEMA)
        links = [("entries", "file", "top", "old_id"), ("entries", "old", "top", "file_id")]
        with mock.patch.object(gen, "OTHER_REFERENCES", links):
            with self.assertRaisesRegex(SystemExit, r": top\.old_id, entries\.old$"):
                gen.check_config(SCHEMA)

    def test_arrangement(self):
        self.assertEqual(
            gen.arrange(SCHEMA, gen.find_references(SCHEMA)),
            [
                ["medals", "some_levels"],
                ["levels"],
                ["details", "entries", "other_entries", "top"],
                ["users"],
            ],
        )

    def check_lines(self, schema, count):
        boxes, lines = gen.lay_out(schema)
        self.assertEqual(len(lines), count)
        self.assertEqual(gen.count_crossings(lines), 0)
        for line in lines:
            for left, top, right, bottom in line.segments():
                for box in boxes:
                    self.assertFalse(
                        left < box.x + box.width
                        and box.x < right
                        and top < box.y + box.height
                        and box.y < bottom,
                        f"a line to {line.target} goes through {box.name}",
                    )

    def test_lines_cross_neither_each_other_nor_boxes(self):
        self.check_lines(SCHEMA, 9)

    def test_lines_to_more_tables_do_not_cross_either(self):
        # One from `users`, and one from a table next to the ones that refer to `users`
        schema = copy.deepcopy(SCHEMA)
        relations = {r["name"]: r for r in schema["relations"]}
        relations["users"]["columns"].append({"name": "country", "type": "text"})
        schema["relations"].insert(0, relation("countries", ["code"]))
        schema["relations"] += [relation("tags", ["id"]), relation("tagged", ["level_id", "tag"])]
        schema["foreign_keys"][:0] = [
            {"table": "users", "other_table": "countries", "columns": [["country", "code"]]},
            {"table": "tagged", "other_table": "tags", "columns": [["tag", "id"]]},
            {"table": "tagged", "other_table": "levels", "columns": [["level_id", "id"]]},
        ]
        self.check_lines(schema, 12)

    def test_crossings_are_counted_and_kept_low(self):
        # The line crosses the ones to `users` where they share a trunk, which is one place. With
        # the trunks the other way around, it would cross two of them before they join.
        with mock.patch.object(gen, "OTHER_REFERENCES", self.FILE_LINK):
            lines = gen.lay_out(SCHEMA)[1]
        self.assertEqual(len(lines), 10)
        self.assertEqual(gen.count_crossings(lines), 1)

    def test_lines_are_drawn_from_the_end_they_share(self):
        # Otherwise the dashes of overlapping lines fill each other's gaps
        lines = [line for line in gen.lay_out(SCHEMA)[1] if line.target == ("users", "steam_id")]
        starts = {line.svg()[0].split("V")[0].split("H")[0] for line in lines}
        self.assertEqual(len(lines), 4)
        self.assertEqual(starts, {f'<path d="M{lines[0].end[0]:g} {lines[0].end[1]:g}'})

    def test_output_is_valid_xml(self):
        root = ElementTree.fromstring(gen.make_svg(*gen.lay_out(SCHEMA)))
        texts = [e.text for e in root.iter("{http://www.w3.org/2000/svg}text")]
        self.assertIn("other_entries", texts)


if __name__ == "__main__":
    unittest.main()
