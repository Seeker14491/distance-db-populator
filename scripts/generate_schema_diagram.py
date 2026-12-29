"""Generates the schema diagram of the guide, `guide/schema.svg`, from `create_db.sql`.

Run it after changing the schema:

    python scripts/generate_schema_diagram.py

It needs Docker. The schema is loaded into a temporary Postgres container, and the diagram is made
from what Postgres says is in it, so new tables, columns and views are included without changing
this script.

The diagram is for people querying the database, so what only the populator and processors use is
left out. That's listed in `HIDDEN_RELATIONS` and `HIDDEN_COLUMNS`. Links that Postgres doesn't know
of are in `OTHER_REFERENCES`.
"""

import html
import itertools
import json
import os
import subprocess
import sys
import time

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_FILE = os.path.join(REPO_DIR, "create_db.sql")
DIAGRAM_FILE = os.path.join(REPO_DIR, "guide", "schema.svg")

POSTGRES_IMAGE = "postgres:18.7"

# Tables and views to leave out
HIDDEN_RELATIONS = [
    # `top_replays` has what's useful in it
    "replay_files",
]

# Columns to leave out. Relations with any get a "…" row.
HIDDEN_COLUMNS = {
    "levels": [
        "sprint_leaderboard_hash",
        "challenge_leaderboard_hash",
        "stunt_leaderboard_hash",
    ],
    "level_file_data": [
        "hcontent_file",
        "file_sha1",
        "file_size",
        "extractor_version",
        "extracted_at",
        "error",
        "retry_at",
        "failed_hcontent_file",
    ],
    "metadata": ["onerow_id"],
}

# Links to draw that aren't foreign keys, from the first table and column to the second. Many rows
# can have the same value on both sides.
OTHER_REFERENCES = [
    # Levels with the same leaderboard have the same replays. These lines can't avoid crossing
    # others, since `levels` and `users` are also linked to each of these tables.
    ("sprint_leaderboard_entries", "replay_ugc_id", "top_replays", "ugc_id"),
    ("challenge_leaderboard_entries", "replay_ugc_id", "top_replays", "ugc_id"),
    ("stunt_leaderboard_entries", "replay_ugc_id", "top_replays", "ugc_id"),
]

TYPE_NAMES = {
    "character varying": "varchar",
    "character varying[]": "varchar[]",
    "timestamp with time zone": "timestamptz",
}

TABLE_COLOR = "#ffb781"
VIEW_COLOR = "#99d2f2"

# Sizes in pixels
FONT_SIZE = 13
ROW_HEIGHT = 23
PADDING = 8  # between a cell's text and its sides
TYPE_GAP = 18  # between a column's name and its type, at least
TABLE_GAP = 26  # between a table and the one below
COLUMN_GAP = 70  # between tables side by side, plus TRUNK_GAP for each trunk
TRUNK_GAP = 14
MARGIN = 12
CORNER_RADIUS = 9
END_SIZE = 10  # of the marks at the ends of lines

# `keys` are the primary keys and unique constraints. `view_sources` are the columns each view uses.
SCHEMA_QUERY = """
SELECT json_build_object(
    'relations', (
        SELECT json_agg(json_build_object(
            'name', c.relname,
            'is_view', c.relkind = 'v',
            'columns', (
                SELECT json_agg(json_build_object(
                    'name', a.attname,
                    'type', format_type(a.atttypid, a.atttypmod)
                ) ORDER BY a.attnum)
                FROM pg_attribute a
                WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            )
        ) ORDER BY c.oid)
        FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm')
    ),
    'keys', (
        SELECT coalesce(json_agg(json_build_object(
            'table', c.conrelid::regclass::text,
            'is_primary', c.contype = 'p',
            'columns', (
                SELECT json_agg(a.attname ORDER BY k.n)
                FROM unnest(c.conkey) WITH ORDINALITY k (attnum, n)
                JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
            )
        ) ORDER BY c.oid), '[]')
        FROM pg_constraint c
        WHERE c.connamespace = 'public'::regnamespace AND c.contype IN ('p', 'u')
    ),
    'foreign_keys', (
        SELECT coalesce(json_agg(json_build_object(
            'table', c.conrelid::regclass::text,
            'other_table', c.confrelid::regclass::text,
            'columns', (
                SELECT json_agg(json_build_array(a.attname, b.attname) ORDER BY k.n)
                FROM unnest(c.conkey, c.confkey) WITH ORDINALITY k (attnum, other_attnum, n)
                JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
                JOIN pg_attribute b ON b.attrelid = c.confrelid AND b.attnum = k.other_attnum
            )
        ) ORDER BY c.oid), '[]')
        FROM pg_constraint c
        WHERE c.connamespace = 'public'::regnamespace AND c.contype = 'f'
    ),
    'view_sources', (
        SELECT coalesce(json_agg(DISTINCT jsonb_build_object(
            'view', r.ev_class::regclass::text,
            'table', d.refobjid::regclass::text,
            'column', a.attname
        )), '[]')
        FROM pg_depend d
        JOIN pg_rewrite r ON r.oid = d.objid
        JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
        WHERE d.classid = 'pg_rewrite'::regclass
          AND d.refclassid = 'pg_class'::regclass
          AND d.refobjsubid > 0
          AND d.refobjid <> r.ev_class
    )
)
"""


def view_of(schema, view):
    """The table that a view has the same columns as, for views that only filter a table."""
    columns = [c["name"] for c in view["columns"]]
    sources = {s["table"] for s in schema["view_sources"] if s["view"] == view["name"]}
    for table in schema["relations"]:
        if table["name"] in sources and [c["name"] for c in table["columns"]] == columns:
            return table["name"]
    return None


def find_references(schema):
    """Finds which columns refer to which, as dicts with the relation and column on each side,
    whether `many` rows can have the same value on the first side and on the other, and whether
    either is a view."""
    keys = [(k["table"], set(k["columns"])) for k in schema["keys"]]
    references = []

    def is_hidden(table, column):
        return table in HIDDEN_RELATIONS or column in HIDDEN_COLUMNS.get(table, ())

    def add(table, column, other_table, other_column, many, is_view, other_many=False):
        if not is_hidden(table, column) and not is_hidden(other_table, other_column):
            references.append(
                {
                    "table": table,
                    "column": column,
                    "other_table": other_table,
                    "other_column": other_column,
                    "many": many,
                    "other_many": other_many,
                    "is_view": is_view,
                }
            )

    targets = {}
    for fk in schema["foreign_keys"]:
        many = (fk["table"], {column for column, _ in fk["columns"]}) not in keys
        for column, other_column in fk["columns"]:
            add(fk["table"], column, fk["other_table"], other_column, many, False)
            targets[fk["table"], column] = (fk["other_table"], other_column)

    # Views don't have foreign keys. A view's column refers to what the table column of the same
    # name that it's made from does.
    for view in schema["relations"]:
        if not view["is_view"] or view_of(schema, view):
            continue
        for column in view["columns"]:
            sources = [
                (s["table"], s["column"])
                for s in schema["view_sources"]
                if s["view"] == view["name"] and s["column"] == column["name"]
            ]
            for other_table, other_column in sorted({targets[s] for s in sources if s in targets}):
                add(view["name"], column["name"], other_table, other_column, True, True)

    views = {r["name"] for r in schema["relations"] if r["is_view"]}
    for table, column, other_table, other_column in OTHER_REFERENCES:
        is_view = table in views or other_table in views
        add(table, column, other_table, other_column, True, is_view, other_many=True)

    return references


def check_config(schema):
    """Exits if the lists above have something that doesn't exist, such as after renaming it."""
    relations = {r["name"]: {c["name"] for c in r["columns"]} for r in schema["relations"]}
    missing = [name for name in HIDDEN_RELATIONS if name not in relations]
    for table, columns in HIDDEN_COLUMNS.items():
        missing += [f"{table}.{c}" for c in columns if c not in relations.get(table, ())]
    for reference in OTHER_REFERENCES:
        for table, column in [reference[:2], reference[2:]]:
            if column not in relations.get(table, ()):
                missing.append(f"{table}.{column}")
    if missing:
        sys.exit(
            "The lists at the top of this script have names that aren't in the schema: "
            + ", ".join(dict.fromkeys(missing))
        )


def text_width(text, bold=False):
    """The approximate width of text in Helvetica or Arial, with some room for wider fonts."""
    width = 0
    for char in text:
        if char in "ijl":
            width += 0.23
        elif char in "ftr[]() .I":
            width += 0.31
        elif char in "mwMW":
            width += 0.83
        else:
            width += 0.56
    return width * FONT_SIZE * (1.13 if bold else 1.06)


class Box:
    """A table or view in the diagram."""

    def __init__(self, schema, relation):
        self.name = relation["name"]
        self.is_view = relation["is_view"]
        self.x = self.y = 0
        primary_key = [
            column
            for key in schema["keys"]
            if key["table"] == self.name and key["is_primary"]
            for column in key["columns"]
        ]
        hidden = HIDDEN_COLUMNS.get(self.name, [])

        # Each row's text, type, and style
        self.rows = []
        same_as = view_of(schema, relation) if self.is_view else None
        if same_as:
            self.rows.append((f"same columns as {same_as}", "", 'font-style="italic"'))
        else:
            for column in relation["columns"]:
                if column["name"] not in hidden:
                    style = 'text-decoration="underline"' if column["name"] in primary_key else ""
                    column_type = TYPE_NAMES.get(column["type"], column["type"])
                    self.rows.append((column["name"], column_type, style))
            if hidden:
                self.rows.append(("…", "", 'fill="#707070"'))

        widths = [text_width(self.name, bold=True)]
        for text, column_type, _ in self.rows:
            type_width = TYPE_GAP + text_width(column_type) if column_type else 0
            widths.append(text_width(text) + type_width)
        self.width = round(max(widths) + 2 * PADDING)
        self.height = ROW_HEIGHT * (len(self.rows) + 1)

    def row_y(self, column):
        """The middle of a column's row."""
        index = [text for text, _, _ in self.rows].index(column)
        return self.y + ROW_HEIGHT * (index + 1.5)

    def svg(self):
        def text(content, x, row, style):
            y = self.y + ROW_HEIGHT * (row + 0.5) + FONT_SIZE * 0.35
            return f'<text x="{x}" y="{y:g}" {style}>{html.escape(content)}</text>'

        def rect(row, height, color):
            y = self.y + ROW_HEIGHT * row
            size = f'width="{self.width}" height="{height}"'
            return f'<rect x="{self.x}" y="{y}" {size} fill="{color}"/>'

        left = self.x + PADDING
        right = self.x + self.width - PADDING
        parts = [
            rect(0, ROW_HEIGHT, VIEW_COLOR if self.is_view else TABLE_COLOR),
            text(self.name, left, 0, 'font-weight="bold"'),
        ]
        for i, (content, column_type, style) in enumerate(self.rows, 1):
            parts.append(rect(i, ROW_HEIGHT, "#ffffff" if i % 2 else "#ececec"))
            parts.append(text(content, left, i, style))
            if column_type:
                parts.append(text(column_type, right, i, 'text-anchor="end" fill="#707070"'))
        parts.append(
            f'<rect x="{self.x}" y="{self.y}" width="{self.width}" height="{self.height}" '
            'fill="none" stroke="#666666"/>'
        )
        return parts


class Line:
    """A line from a column to the one it refers to: out of one table's side to a vertical trunk,
    along it, and into the other table's side. Lines to the same column share a trunk."""

    def __init__(self, reference, start, trunk_x, end):
        self.target = (reference["other_table"], reference["other_column"])
        self.many = reference["many"]
        self.other_many = reference["other_many"]
        self.is_dashed = reference["is_view"]
        self.start = start
        self.trunk_x = trunk_x
        self.end = end

    def segments(self):
        """The straight parts, as (left, top, right, bottom)."""
        (x1, y1), (x2, y2), x = self.start, self.end, self.trunk_x
        return [
            (min(x1, x), y1, max(x1, x), y1),
            (x, min(y1, y2), x, max(y1, y2)),
            (min(x, x2), y2, max(x, x2), y2),
        ]

    def crossings(self, other):
        """The places where this crosses a line to a different column."""
        places = set()
        if self.target != other.target:
            for a in self.segments():
                for b in other.segments():
                    left, top = max(a[0], b[0]), max(a[1], b[1])
                    right, bottom = min(a[2], b[2]), min(a[3], b[3])
                    if left <= right and top <= bottom:
                        places.add((left, top, right, bottom))
        return places

    def svg(self):
        # From the end that lines share, so that the dashes of overlapping lines coincide
        (x1, y1), (x2, y2), x = self.end, self.start, self.trunk_x
        path = f"M{x1:g} {y1:g}"
        if y1 != y2:
            radius = min(CORNER_RADIUS, abs(y2 - y1) / 2)
            down = radius if y2 > y1 else -radius
            before = radius if x1 < x else -radius
            after = radius if x2 > x else -radius
            path += f"H{x - before:g}Q{x:g} {y1:g} {x:g} {y1 + down:g}"
            path += f"V{y2 - down:g}Q{x:g} {y2:g} {x + after:g} {y2:g}"
        path += f"H{x2:g}"
        dash = ' stroke-dasharray="5 3"' if self.is_dashed else ""
        parts = [f'<path d="{path}"{dash}/>']

        # The marks at the ends: a fork for many rows, or a bar for one
        for end_x, y, many in [(x1, y1, self.other_many), (x2, y2, self.many)]:
            out = end_x + (END_SIZE if x > end_x else -END_SIZE)
            if many:
                parts.append(f'<path d="M{end_x:g} {y - 5:g}L{out:g} {y:g}L{end_x:g} {y + 5:g}"/>')
            else:
                parts.append(f'<path d="M{out:g} {y - 5:g}V{y + 5:g}"/>')
        return parts


def arrange(schema, references):
    """Puts the names of relations in columns, from left to right, around the table that the most
    others refer to: the ones that only relate to that table, that table, the ones that also relate
    to others, and the rest. That way, lines are only between neighboring columns, or within one."""
    names = [r["name"] for r in schema["relations"] if r["name"] not in HIDDEN_RELATIONS]
    neighbors = {name: set() for name in names}
    referrers = {name: set() for name in names}
    for r in references:
        neighbors[r["table"]].add(r["other_table"])
        neighbors[r["other_table"]].add(r["table"])
        referrers[r["other_table"]].add(r["table"])
    center = max(names, key=lambda name: len(referrers[name]))

    columns = [[], [center], [], []]
    for relation in schema["relations"]:
        name = relation["name"]
        if name not in names or name == center:
            continue
        is_copy = relation["is_view"] and view_of(schema, relation) == center
        if is_copy or neighbors[name] == {center}:
            columns[0].append(name)
        elif center in neighbors[name]:
            columns[2].append(name)
        else:
            columns[3].append(name)
    return columns


def lay_out(schema):
    """Places everything, and returns the boxes and lines."""
    references = find_references(schema)
    columns = arrange(schema, references)
    column_of = {name: i for i, names in enumerate(columns) for name in names}
    boxes = {r["name"]: Box(schema, r) for r in schema["relations"] if r["name"] in column_of}

    # The references whose lines go through the gap after each column, by what they refer to. Lines
    # within a column loop through the gap after it.
    gaps = [{} for _ in columns]
    for r in references:
        gap = min(column_of[r["table"]], column_of[r["other_table"]])
        gaps[gap].setdefault((r["other_table"], r["other_column"]), []).append(r)

    x = MARGIN
    gap_x = []
    for names, gap in zip(columns, gaps):
        width = max((boxes[name].width for name in names), default=0)
        y = MARGIN
        for name in names:
            boxes[name].x = x
            boxes[name].y = y
            boxes[name].width = width
            y += boxes[name].height + TABLE_GAP
        x += width
        gap_x.append(x)
        x += COLUMN_GAP + TRUNK_GAP * max(len(gap) - 1, 0)

    def make_lines(gap, left, targets):
        """The lines through a gap, with the trunks in the order of `targets`."""
        lines = []
        for i, target in enumerate(targets):
            trunk_x = left + COLUMN_GAP / 2 + TRUNK_GAP * i
            for r in gap[target]:
                ends = []
                for table, column in [(r["table"], r["column"]), target]:
                    box = boxes[table]
                    side = box.x + box.width if box.x < trunk_x else box.x
                    ends.append((side, box.row_y(column)))
                lines.append(Line(r, ends[0], trunk_x, ends[1]))
        return lines

    lines = []
    for gap, left in zip(gaps, gap_x):
        options = (make_lines(gap, left, targets) for targets in itertools.permutations(gap))
        lines += min(options, key=count_crossings)

    return list(boxes.values()), lines


def count_crossings(lines):
    """In how many places lines cross. Where lines share a trunk, they count as one."""
    return len({place for i, a in enumerate(lines) for b in lines[:i] for place in a.crossings(b)})


def make_svg(boxes, lines):
    right_sides = [box.x + box.width for box in boxes] + [line.trunk_x for line in lines]
    width = max(right_sides) + MARGIN
    height = max(box.y + box.height for box in boxes) + MARGIN
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        "<!-- Generated by scripts/generate_schema_diagram.py -->",
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<g font-family="Helvetica, Arial, sans-serif" font-size="{FONT_SIZE}">',
    ]
    for box in boxes:
        parts += box.svg()
    parts += ["</g>", '<g fill="none" stroke="#333333" stroke-width="1.2">']
    # Solid lines go on top, where they share a trunk with dashed ones
    for line in sorted(lines, key=lambda line: not line.is_dashed):
        parts += line.svg()
    parts += ["</g>", "</svg>"]
    return "\n".join(parts) + "\n"


class Container:
    """A temporary Postgres container, removed when done."""

    def __enter__(self):
        self.id = docker(
            "run", "-d", "--rm", "-e", "POSTGRES_HOST_AUTH_METHOD=trust", POSTGRES_IMAGE
        ).strip()
        return self

    def __exit__(self, *_):
        subprocess.run(["docker", "rm", "-f", self.id], stdout=subprocess.DEVNULL, check=False)

    def psql(self, sql):
        # Through TCP, which the server doesn't listen on yet while the image is setting it up
        command = ["psql", "-qAtX", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", "postgres"]
        return docker("exec", "-i", self.id, *command, stdin=sql)

    def wait_until_ready(self):
        for _ in range(120):
            result = subprocess.run(
                ["docker", "exec", self.id, "pg_isready", "-q", "-h", "127.0.0.1"], check=False
            )
            if result.returncode == 0:
                return
            time.sleep(0.5)
        sys.exit("Postgres didn't start")


def docker(*args, stdin=None):
    result = subprocess.run(
        ["docker", *args], input=stdin, stdout=subprocess.PIPE, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        sys.exit(f"`docker {args[0]}` failed")
    return result.stdout


def main():
    with open(SCHEMA_FILE, encoding="utf-8") as f:
        create_db = f.read()

    with Container() as container:
        container.wait_until_ready()
        container.psql("CREATE ROLE reader;")
        container.psql(create_db)
        schema = json.loads(container.psql(SCHEMA_QUERY))

    check_config(schema)
    boxes, lines = lay_out(schema)
    with open(DIAGRAM_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write(make_svg(boxes, lines))
    print(f"Wrote {os.path.relpath(DIAGRAM_FILE)}. Line crossings: {count_crossings(lines)}")


if __name__ == "__main__":
    main()
