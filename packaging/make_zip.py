from __future__ import annotations

import os
import sys
import zipfile


EXCLUDED_DIRS = {"__pycache__", ".git", ".pytest_cache", "browser-profiles"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo")


def iter_package_files(stage_root: str):
    for current_root, dirs, files in os.walk(stage_root):
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in EXCLUDED_DIRS
        )
        for name in sorted(files):
            if name.lower().endswith(EXCLUDED_SUFFIXES):
                continue
            path = os.path.join(current_root, name)
            relative = os.path.relpath(path, os.path.dirname(stage_root))
            yield path, relative.replace(os.sep, "/")


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: make_zip.py <stage_root> <zip_path>", file=sys.stderr)
        return 2

    stage_root = os.path.abspath(sys.argv[1])
    zip_path = os.path.abspath(sys.argv[2])
    if not os.path.isdir(stage_root):
        print(f"stage root is not a directory: {stage_root}", file=sys.stderr)
        return 2

    with zipfile.ZipFile(
        zip_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=5,
        allowZip64=True,
        strict_timestamps=False,
    ) as archive:
        for index, (path, arcname) in enumerate(
            iter_package_files(stage_root),
            start=1,
        ):
            archive.write(path, arcname)
            if index % 1000 == 0:
                print(f"packed {index} files", file=sys.stderr)

    with zipfile.ZipFile(zip_path, "r") as archive:
        bad = archive.testzip()
        if bad:
            print(f"zip integrity failed: {bad}", file=sys.stderr)
            return 1
        names = archive.namelist()
        if any("/__pycache__/" in name or name.lower().endswith(EXCLUDED_SUFFIXES) for name in names):
            print("zip contains Python cache files", file=sys.stderr)
            return 1
        print(f"zip integrity PASS: {len(names)} entries", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
