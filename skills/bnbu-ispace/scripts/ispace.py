"""Unified read-only CLI for BNBU iSpace (Python standard library only).

Subcommands:
  courses   List enrolled courses
  check     Fetch full course overview (quizzes, assignments, announcements, outline, calendar)
  materials List all downloadable files, assignments, and linked assets for a course
  download  Incrementally download selected files by --file-id, --module-id, or --all
  zip       Package a downloaded directory into a verified ZIP archive
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any
import zipfile

# Ensure sibling package is importable regardless of current working directory
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from ispace_lib.client import Client, load_credentials
from ispace_lib.courses import (
    check_courses,
    format_course_summary,
    get_enrolled_courses,
    resolve_course,
)
from ispace_lib.materials import (
    DEFAULT_MAX_BYTES,
    MANIFEST_FILENAME,
    create_zip,
    download,
    inventory,
    select_files,
)
from ispace_lib.util import (
    AuthError,
    CredentialError,
    IspaceError,
    ROOT,
    write_json_atomic,
)

__all__ = [
    "AuthError",
    "Client",
    "CredentialError",
    "IspaceError",
    "ROOT",
    "check_courses",
    "create_zip",
    "download",
    "format_course_summary",
    "get_enrolled_courses",
    "inventory",
    "load_credentials",
    "resolve_course",
    "select_files",
]


def _add_course_args(parser: argparse.ArgumentParser, *, required: bool = False) -> None:
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument("--course", type=int, metavar="ID", help="Enrolled course ID")
    group.add_argument("--course-name", metavar="NAME", help="Exact, short, or unique partial course name")


def _add_config_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        help="Path to config.json containing username and password",
    )


def _emit_json(payload: Any, output: Path | None = None, summary: dict[str, Any] | None = None) -> None:
    if output is not None:
        write_json_atomic(output, payload)
        print(json.dumps(summary or {"output": str(output.resolve())}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _read_file_ids_file(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as error:
        raise IspaceError(f"Unable to read --file-ids-file '{path}': {error.strerror or error}") from None
    ids = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
    if not ids:
        raise IspaceError(f"No file IDs found in '{path}'.")
    return ids


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ispace.py",
        description="Read-only BNBU iSpace CLI for courses, checks, materials, downloads, and ZIP export.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_courses = sub.add_parser("courses", help="List enrolled courses")
    _add_config_arg(p_courses)
    p_courses.add_argument("--output", type=Path, help="Optional JSON output path")

    p_check = sub.add_parser(
        "check",
        help="Fetch complete course state (quizzes, assignments, announcements, sections, calendar)",
    )
    _add_course_args(p_check, required=False)
    _add_config_arg(p_check)
    p_check.add_argument("--days", type=int, default=14, help="Lookahead window in days (1-366, default 14)")
    p_check.add_argument("--recent-days", type=int, default=14, help="Lookback window in days (1-366, default 14)")
    p_check.add_argument("--workers", type=int, default=4, help="Concurrent course workers (1-8, default 4)")
    p_check.add_argument("--output", type=Path, help="Write full JSON report to file instead of stdout")

    p_materials = sub.add_parser("materials", help="List all downloadable files and assignments for a course")
    _add_course_args(p_materials, required=True)
    _add_config_arg(p_materials)
    p_materials.add_argument("--output", type=Path, help="Write full inventory JSON to file instead of stdout")

    p_download = sub.add_parser("download", help="Incrementally download selected course files")
    _add_course_args(p_download, required=True)
    _add_config_arg(p_download)
    sel = p_download.add_mutually_exclusive_group(required=True)
    sel.add_argument("--file-id", action="append", metavar="ID", help="fileId from materials (repeatable)")
    sel.add_argument("--file-ids-file", type=Path, metavar="PATH", help="Text file with one fileId per line")
    sel.add_argument("--module-id", action="append", type=int, metavar="ID", help="Download all files in moduleId")
    sel.add_argument("--all", dest="download_all", action="store_true", help="Download all files in the course")
    p_download.add_argument("--output", type=Path, required=True, help="Destination directory")
    p_download.add_argument("--workers", type=int, default=4, help="Concurrent download workers (1-8, default 4)")
    p_download.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help=f"Fallback size limit when metadata lacks filesize (default {DEFAULT_MAX_BYTES})",
    )

    p_zip = sub.add_parser("zip", help="Package a downloaded directory into a verified ZIP archive")
    p_zip.add_argument("--source", type=Path, required=True, help="Source directory to archive")
    p_zip.add_argument("--output", type=Path, required=True, help="Destination .zip file (outside source)")
    p_zip.add_argument("--overwrite", action="store_true", help="Replace existing ZIP atomically")
    p_zip.add_argument(
        "--include-manifest",
        action="store_true",
        help=f"Include {MANIFEST_FILENAME} in the archive (excluded by default)",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "zip":
            result = create_zip(
                args.source,
                args.output,
                overwrite=args.overwrite,
                include_manifest=args.include_manifest,
            )
            _emit_json(result)
            return 0

        if args.command == "check":
            if not 1 <= args.days <= 366:
                parser.error("--days must be between 1 and 366")
            if not 1 <= args.recent_days <= 366:
                parser.error("--recent-days must be between 1 and 366")
            if not 1 <= args.workers <= 8:
                parser.error("--workers must be between 1 and 8")

        if args.command == "download":
            if not 1 <= args.workers <= 8:
                parser.error("--workers must be between 1 and 8")
            if args.max_bytes <= 0:
                parser.error("--max-bytes must be positive")

        with Client(config_path=args.config) as client:
            if args.command == "courses":
                _, enrolled = get_enrolled_courses(client)
                payload = [format_course_summary(c) for c in enrolled]
                _emit_json(
                    payload,
                    args.output,
                    {"output": str(args.output.resolve()), "count": len(payload)} if args.output else None,
                )
                return 0

            if args.command == "check":
                report = check_courses(
                    client,
                    days=args.days,
                    recent_days=args.recent_days,
                    course_id=args.course,
                    course_name=args.course_name,
                    workers=args.workers,
                )
                summary = {
                    "output": str(args.output.resolve()) if args.output else None,
                    "checkedAt": report["checkedAt"],
                    "coverage": report["coverage"],
                    "calendarEvents": len(report["calendar"]),
                    "courses": [
                        {
                            "id": c["id"],
                            "name": c["name"],
                            "quizzes": len(c["quizzes"]),
                            "assignments": len(c["assignments"]),
                            "announcements": len(c["announcements"]),
                            "coverage": c["coverage"]["status"],
                            "errors": c["errors"],
                        }
                        for c in report["courses"]
                    ],
                }
                _emit_json(report, args.output, summary)
                if report["coverage"]["status"] != "complete":
                    print(
                        "Report coverage is partial; inspect coverage, warnings, and errors.",
                        file=sys.stderr,
                    )
                return 0

            _, enrolled = get_enrolled_courses(client)
            course = resolve_course(enrolled, course_id=args.course, course_name=args.course_name)
            data = inventory(client, course["id"])
            partial = data["coverage"]["status"] != "complete"
            if partial:
                print(
                    "Inventory coverage is partial; inspect coverage, warnings, and errors.",
                    file=sys.stderr,
                )

            if args.command == "materials":
                summary = {
                    "output": str(args.output.resolve()) if args.output else None,
                    "courseId": data["courseId"],
                    "courseName": format_course_summary(course)["name"],
                    "files": len(data["files"]),
                    "assignments": len(data["assignments"]),
                    "linkedAssets": len(data["linkedAssets"]),
                    "coverage": data["coverage"],
                }
                _emit_json(data, args.output, summary)
                return 0

            if args.command == "download":
                file_ids = args.file_id
                if args.file_ids_file is not None:
                    file_ids = _read_file_ids_file(args.file_ids_file)
                manifest = download(
                    client,
                    data,
                    args.output,
                    file_ids=file_ids,
                    module_ids=args.module_id,
                    download_all=args.download_all,
                    workers=args.workers,
                    max_bytes=args.max_bytes,
                )
                output_summary = {
                    "courseId": manifest["courseId"],
                    "manifestPath": str((args.output.resolve() / MANIFEST_FILENAME)),
                    "summary": manifest["summary"],
                    "failures": manifest["failures"],
                    "coverage": manifest["coverage"],
                }
                _emit_json(output_summary)
                if manifest["failures"] or (partial and args.download_all):
                    return 1
                return 0

    except CredentialError as error:
        print(
            json.dumps(
                {"errorType": error.code, "message": str(error)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    except (AuthError, IspaceError) as error:
        print(
            json.dumps(
                {"errorType": type(error).__name__, "message": str(error)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        print(
            json.dumps(
                {"errorType": type(error).__name__, "message": str(error)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
