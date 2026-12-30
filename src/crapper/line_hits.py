"""LCOV from the lines of debug information that a run reached."""

from pathlib import Path

from crapper.discover import SKIP_DIRS

# (source path, line) -> how many of its addresses the run reached
LineHits = dict[tuple[str, int], int]


def _source_lines(path: Path) -> int:
    try:
        return len(path.read_bytes().splitlines())
    except OSError:
        return 0


def _in_project(path: Path, root: Path) -> bool:
    return path.is_relative_to(root) and not SKIP_DIRS.intersection(path.relative_to(root).parts)


def write_lcov(report: Path, root: Path, hits: LineHits) -> None:
    """Write the lines of the sources in `root`; those of dependencies and of build output stay out."""

    root = root.resolve()
    files: dict[Path, dict[int, int]] = {}
    for (name, line), count in hits.items():
        path = Path(name).resolve()
        if _in_project(path, root):
            files.setdefault(path, {})[line] = count
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("w", encoding="utf-8", newline="\n") as out:
        for path in sorted(files):
            # Debug information can name a line that the file does not have.
            last = _source_lines(path)
            lines = sorted((line, count) for line, count in files[path].items() if 0 < line <= last)
            if lines:
                out.write(f"SF:{path.as_posix()}\n")
                out.writelines(f"DA:{line},{count}\n" for line, count in lines)
                out.write("end_of_record\n")
