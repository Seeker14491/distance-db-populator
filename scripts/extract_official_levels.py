"""Extracts the official level files from a Distance installation, for `OFFICIAL_LEVELS_DIR`.

The levels are TextAssets in the game's `resources.assets`, named after the level's filename
without the `.bytes` extension. This reads the official levels from `official_levels.rs` of
distance-util, and writes each level to `<out_dir>/<filename>`, the filename in `levels.filename`.

Usage (needs UnityPy: `pip install UnityPy`):

    python extract_official_levels.py <Distance_Data dir> <official_levels.rs> <out_dir>

For example, with the game in the default Steam library on Windows, from WSL:

    python extract_official_levels.py \
        "/mnt/c/Program Files (x86)/Steam/steamapps/common/Distance/Distance_Data" \
        ~/.cargo/git/checkouts/distance-util-*/*/src/official_levels.rs \
        official-levels
"""

import os
import re
import sys

EXTENSION = ".bytes"

# `level!("<name>")`, whose filename is the name plus `.bytes`, or
# `level!("<name>", filename: "<filename>")`.
LEVEL_RE = re.compile(r'level!\(\s*"([^"]+)"\s*(?:,\s*filename:\s*"([^"]+)"\s*)?\)')

# The start of each level in the list, whatever its arguments are, so that unsupported ones are
# errors. The macro's own definition, whose arguments are macro variables, doesn't match.
LEVEL_START_RE = re.compile(r"level!\((?!\s*\$)")


def read_filenames(levels_file):
    with open(levels_file, encoding="utf-8") as f:
        text = f.read()

    # Every level must be read in full, so that one LEVEL_RE can't read (such as one with escaped
    # quotes) stops extraction rather than being skipped.
    levels = []
    for start in LEVEL_START_RE.finditer(text):
        level = LEVEL_RE.match(text, start.start())
        if level is None:
            line = text.count("\n", 0, start.start()) + 1
            sys.exit(f"{levels_file}:{line}: couldn't read this level")
        levels.append(level.groups())
    if not levels:
        sys.exit(f"no levels found in {levels_file}")

    filenames = sorted({filename or name + EXTENSION for name, filename in levels})
    for filename in filenames:
        if not filename.endswith(EXTENSION):
            sys.exit(f"{filename}: expected a {EXTENSION} filename")
    return filenames


def main():
    game_data_dir, levels_file, out_dir = sys.argv[1:4]

    filenames = read_filenames(levels_file)
    filename_by_asset_name = {f[: -len(EXTENSION)]: f for f in filenames}

    import UnityPy

    found = {}
    env = UnityPy.load(os.path.join(game_data_dir, "resources.assets"))
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        asset = obj.read()
        filename = filename_by_asset_name.get(asset.m_Name)
        if filename is None:
            continue
        script = asset.m_Script
        data = script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script)
        found.setdefault(filename, []).append(data)

    os.makedirs(out_dir, exist_ok=True)
    problems = 0
    for filename in filenames:
        files = found.get(filename, [])
        if len(files) != 1:
            print(f"{filename}: found {len(files)} assets", file=sys.stderr)
            problems += 1
        if files:
            with open(os.path.join(out_dir, filename), "wb") as f:
                f.write(files[0])

    print(f"Extracted {sum(1 for f in filenames if f in found)} of {len(filenames)} official levels")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
