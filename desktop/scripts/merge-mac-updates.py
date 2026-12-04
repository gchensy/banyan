"""Merge the latest-mac.yml of the arm64 and x64 builds into one (docs/13 §4.4).

Each macOS job builds one architecture and writes a latest-mac.yml listing only its own files;
electron-updater reads a single file and picks the zip for the machine it runs on. The first file
keeps its top-level fields (version, path, sha512, releaseDate); the files lists are joined.

    python3 merge-mac-updates.py arm64/latest-mac.yml x64/latest-mac.yml > latest-mac.yml
"""

import sys


def split(text: str) -> tuple[list[str], list[str], list[str]]:
    """The lines before ``files:``, the list's entries, and the lines after it."""
    lines = text.splitlines()
    start = lines.index("files:")
    end = start + 1
    while end < len(lines) and (lines[end].startswith(" ") or lines[end].startswith("-")):
        end += 1
    return lines[: start + 1], lines[start + 1 : end], lines[end:]


def main(first: str, *others: str) -> None:
    head, files, tail = split(open(first, encoding="utf-8").read())
    version = next(line for line in head if line.startswith("version:"))
    for other in others:
        other_head, other_files, _ = split(open(other, encoding="utf-8").read())
        if version not in other_head:
            raise SystemExit(f"{other} is for another version than {first}")
        files += other_files
    sys.stdout.write("\n".join([*head, *files, *tail]) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
