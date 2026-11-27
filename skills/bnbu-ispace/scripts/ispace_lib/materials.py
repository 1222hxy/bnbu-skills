"""Course material inventory, Windows-safe incremental download, and clean ZIP export.

No heuristic category guessing: inventory exposes full section, module, source, and
assignment metadata so the agent selects exact fileIds or moduleIds.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit
import uuid
import zipfile

from .client import Client
from .util import (
    IspaceError,
    ROOT,
    WINDOWS_RESERVED_NAMES,
    clean_html_text,
    expect_dict_list,
    extract_source_assets,
    format_timestamp,
    safe_warnings,
    school_url,
    write_json_atomic,
)

DEFAULT_MAX_BYTES = 50 * 1024 * 1024
MANIFEST_FILENAME = "download-manifest.json"
MAX_WIN_SAFE_PATH = 215  # Leaves headroom for .<uuid>.part and .remote-<ts> suffixes under 260-char MAX_PATH


def safe_segment(value: Any, *, max_len: int = 60, keep_ext: bool = False) -> str:
    raw = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or "")).strip().rstrip(". ")
    if not raw:
        raw = "untitled"
    stem_check = raw.split(".")[0].upper()
    if stem_check in WINDOWS_RESERVED_NAMES:
        raw = "_" + raw
    if len(raw) <= max_len:
        return raw
    if keep_ext:
        path = Path(raw)
        suffix = path.suffix[:16]
        stem_budget = max(8, max_len - len(suffix) - 9)
        digest8 = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        return f"{path.stem[:stem_budget].rstrip('. ')}_{digest8}{suffix}"
    digest8 = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    return f"{raw[:max(8, max_len - 9)].rstrip('. ')}_{digest8}"


def build_safe_relative_path(
    destination: Path,
    file_entry: dict[str, Any],
    *,
    disambiguate: bool = False,
) -> Path:
    section_dir = safe_segment(file_entry.get("section") or "General", max_len=45)
    module_dir = safe_segment(
        f"{file_entry['moduleId']}-{file_entry.get('module') or 'module'}",
        max_len=55,
    )
    subparts = [
        safe_segment(part, max_len=35)
        for part in (file_entry.get("filepath") or "").replace("\\", "/").split("/")
        if part and part not in (".", "..")
    ]
    filename = safe_segment(file_entry["filename"], max_len=90, keep_ext=True)
    if disambiguate:
        p = Path(filename)
        short_id = str(file_entry["fileId"])[-6:]
        filename = safe_segment(f"{p.stem}_{short_id}{p.suffix}", max_len=90, keep_ext=True)

    relative = Path(section_dir) / module_dir
    for part in subparts:
        relative /= part
    relative /= filename

    full_len = len(str(destination / relative))
    if full_len > MAX_WIN_SAFE_PATH:
        # Collapse intermediate hierarchy deterministically so Windows MAX_PATH is never breached
        short_hash = hashlib.sha256(str(relative).encode("utf-8")).hexdigest()[:8]
        compact_dir = f"m{file_entry['moduleId']}_{short_hash}"
        budget = max(24, MAX_WIN_SAFE_PATH - len(str(destination / compact_dir)) - 2)
        compact_name = safe_segment(filename, max_len=budget, keep_ext=True)
        relative = Path(compact_dir) / compact_name

    return relative


def sha256_file(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(client: Client, course_id: int) -> dict[str, Any]:
    """Build a complete inventory of downloadable files, assignments, and linked assets."""
    result: dict[str, Any] = {
        "courseId": course_id,
        "files": [],
        "assignments": [],
        "linkedAssets": [],
        "warnings": [],
        "errors": [],
        "coverage": {
            "status": "complete",
            "courseContents": "complete",
            "assignments": "complete",
        },
    }
    by_path: dict[str, dict[str, Any]] = {}
    course_url = f"{ROOT}/course/view.php?id={course_id}"

    def add_file(
        file_obj: dict[str, Any],
        *,
        section: str,
        module_id: int,
        module_name: str,
        module_type: str,
        source_type: str,
        source_url: str,
        coverage_key: str,
    ) -> None:
        url = school_url(file_obj.get("fileurl"))
        path = urlsplit(url).path if url else ""
        filename = file_obj.get("filename")
        if not path.startswith("/webservice/pluginfile.php/") or not filename:
            result["warnings"].append(
                {
                    "warningcode": "unsupported_file",
                    "sourceType": source_type,
                    "moduleId": module_id,
                    "filename": filename,
                }
            )
            result["coverage"][coverage_key] = "partial"
            return

        source = {
            "type": source_type,
            "section": section,
            "module": module_name,
            "moduleId": module_id,
            "moduleType": module_type,
            "url": source_url,
        }
        if path in by_path:
            existing = by_path[path]
            if source not in existing["sources"]:
                existing["sources"].append(source)
            return

        file_id = "f_" + hashlib.sha256(f"{course_id}\0{path}".encode("utf-8")).hexdigest()[:24]
        entry = {
            "fileId": file_id,
            "filename": filename,
            "bytes": file_obj.get("filesize"),
            "modified": file_obj.get("timemodified"),
            "modifiedAt": format_timestamp(file_obj.get("timemodified")),
            "fileurl": url,
            "filepath": file_obj.get("filepath"),
            "section": section,
            "module": module_name,
            "moduleId": module_id,
            "moduleType": module_type,
            "sources": [source],
        }
        by_path[path] = entry
        result["files"].append(entry)

    try:
        sections = expect_dict_list(
            client.call("core_course_get_contents", courseid=course_id),
            "course contents",
        )
        for section in sections:
            sec_name = clean_html_text(section.get("name")) or "General"
            result["linkedAssets"].extend(
                extract_source_assets(section.get("summary"), sec_name, "course_section", course_url)
            )
            for module in section.get("modules") or []:
                mid = module["id"]
                mod_name = clean_html_text(module.get("name")) or f"Module {mid}"
                mod_type = str(module.get("modname") or "unknown")
                mod_url = school_url(module.get("url")) or course_url
                result["linkedAssets"].extend(
                    extract_source_assets(module.get("description"), mod_name, "course_module", mod_url)
                )
                for file_obj in module.get("contents") or []:
                    if file_obj.get("type") == "file":
                        add_file(
                            file_obj,
                            section=sec_name,
                            module_id=mid,
                            module_name=mod_name,
                            module_type=mod_type,
                            source_type="course_resource",
                            source_url=mod_url,
                            coverage_key="courseContents",
                        )
    except IspaceError as error:
        result["errors"].append(f"course_contents: {error}")
        result["coverage"]["courseContents"] = "unavailable"

    try:
        assign_res = client.call("mod_assign_get_assignments", **{"courseids[0]": course_id})
        assign_courses = expect_dict_list(assign_res, "assignment courses", "courses")
        warnings = safe_warnings(assign_res)
        result["warnings"].extend(warnings)
        if warnings:
            result["coverage"]["assignments"] = "partial"
        for course_entry in assign_courses:
            if course_entry.get("id", course_id) != course_id:
                continue
            for assignment in course_entry.get("assignments") or []:
                cmid = assignment["cmid"]
                name = clean_html_text(assignment.get("name")) or f"Assignment {cmid}"
                url = f"{ROOT}/mod/assign/view.php?id={cmid}"
                result["assignments"].append(
                    {
                        "moduleId": cmid,
                        "name": name,
                        "dueDate": format_timestamp(assignment.get("duedate")),
                        "description": clean_html_text(assignment.get("intro")),
                        "url": url,
                    }
                )
                result["linkedAssets"].extend(
                    extract_source_assets(assignment.get("intro"), name, "assignment_description", url)
                )
                for field, source_type in (
                    ("introattachments", "assignment_attachment"),
                    ("introfiles", "assignment_description_file"),
                ):
                    for file_obj in assignment.get(field) or []:
                        add_file(
                            file_obj,
                            section="Assignments",
                            module_id=cmid,
                            module_name=name,
                            module_type="assign",
                            source_type=source_type,
                            source_url=url,
                            coverage_key="assignments",
                        )
    except IspaceError as error:
        result["errors"].append(f"assignments: {error}")
        result["coverage"]["assignments"] = "unavailable"

    if any(state != "complete" for state in result["coverage"].values()):
        result["coverage"]["status"] = "partial"

    return result


def select_files(
    data: dict[str, Any],
    *,
    file_ids: list[str] | None = None,
    module_ids: list[int] | None = None,
    download_all: bool = False,
) -> list[dict[str, Any]]:
    modes = sum(bool(x) for x in (file_ids, module_ids, download_all))
    if modes != 1:
        raise IspaceError("Specify exactly one selection mode: --file-id, --module-id, or --all.")

    files = data.get("files", [])
    if download_all:
        return list(files)

    if module_ids:
        wanted_mods = set(module_ids)
        chosen = [
            f for f in files
            if f.get("moduleId") in wanted_mods
            or any(src.get("moduleId") in wanted_mods for src in f.get("sources", []))
        ]
        found_mods = {f.get("moduleId") for f in chosen} | {
            src.get("moduleId") for f in chosen for src in f.get("sources", [])
        }
        missing_mods = wanted_mods - found_mods
        if missing_mods:
            raise IspaceError(
                "Module IDs with no downloadable files in current inventory: "
                + ", ".join(str(m) for m in sorted(missing_mods))
            )
        return chosen

    requested = set(file_ids or [])
    if not requested or any(not re.fullmatch(r"f_[0-9a-f]{24}", fid) for fid in requested):
        raise IspaceError("Malformed file ID. Use fileId values returned by the 'materials' command.")
    chosen = [f for f in files if f.get("fileId") in requested]
    missing = requested - {f["fileId"] for f in chosen}
    if missing:
        raise IspaceError(
            "File IDs not found in current course inventory: "
            + ", ".join(sorted(missing))
            + ". Run 'materials' again; nothing was downloaded."
        )
    return chosen


def _validate_downloaded_file(path: Path, extension: str) -> None:
    ext = extension.lower()
    if ext == ".pdf":
        with path.open("rb") as stream:
            header = stream.read(1024)
        if b"%PDF-" not in header:
            raise IspaceError("Downloaded PDF is missing a valid %PDF- header.")
    elif ext in (".pptx", ".docx", ".xlsx"):
        try:
            with zipfile.ZipFile(path) as archive:
                if "[Content_Types].xml" not in archive.namelist() or archive.testzip():
                    raise IspaceError(f"Downloaded {ext} file failed Office ZIP integrity check.")
        except zipfile.BadZipFile:
            raise IspaceError(f"Downloaded {ext} file is not a valid Office ZIP archive.") from None


def _load_previous_manifest(manifest_path: Path, course_id: int) -> dict[str, dict[str, Any]]:
    if not manifest_path.exists():
        return {}
    try:
        old = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise IspaceError(f"Existing {MANIFEST_FILENAME} is unreadable or corrupted: {error}") from None
    if old.get("courseId") != course_id:
        raise IspaceError(
            f"Destination folder already contains downloads for course ID {old.get('courseId')}, "
            f"not {course_id}. Choose a different --output folder."
        )
    previous: dict[str, dict[str, Any]] = {}
    for entry in old.get("files", []):
        if not isinstance(entry, dict):
            continue
        key = entry.get("fileId") or entry.get("key")
        if key:
            previous[str(key)] = entry
    return previous


def _download_one(
    client: Client,
    file_entry: dict[str, Any],
    destination: Path,
    relative: Path,
    prior: dict[str, Any] | None,
    default_max_bytes: int,
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    """Download or verify one file. Returns (status, manifest_entry, failure_entry)."""
    file_id = file_entry["fileId"]
    remote_mod = file_entry.get("modified")
    remote_bytes = file_entry.get("bytes")

    # Fast-path check when remote metadata matches our last recorded sync
    if prior and prior.get("remoteModified") == remote_mod and prior.get("bytes") == remote_bytes:
        prior_rel = prior.get("relativePath")
        if prior_rel:
            local = (destination / prior_rel).resolve()
            if local.is_relative_to(destination) and local.is_file():
                if sha256_file(local) == prior.get("sha256"):
                    updated = {**prior, "fileId": file_id, "key": file_id}
                    return "unchanged", updated, None
                # Remote has NOT changed, but user modified/annotated the local file: preserve it!
                updated = {**prior, "fileId": file_id, "key": file_id, "localModified": True}
                return "skipped_local_modified", updated, None

    target = destination / relative
    if not target.resolve().is_relative_to(destination):
        raise IspaceError("Resolved download path escapes destination directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target.with_name(f"{target.name}.{uuid.uuid4().hex[:12]}.part")

    try:
        expected = remote_bytes if (isinstance(remote_bytes, int) and remote_bytes > 0) else None
        limit = expected if expected is not None else default_max_bytes
        actual = client.download_file(file_entry["fileurl"], temp_path, max_bytes=limit)
        if expected is not None and actual != expected:
            raise IspaceError(f"Downloaded size ({actual} B) differs from metadata ({expected} B).")

        incoming_hash = sha256_file(temp_path)
        _validate_downloaded_file(temp_path, target.suffix)

        final_target = target
        if target.exists():
            if sha256_file(target) == incoming_hash:
                temp_path.unlink(missing_ok=True)
            else:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                final_target = target.with_name(
                    f"{target.stem}.remote-{stamp}-{uuid.uuid4().hex[:6]}{target.suffix}"
                )

        if temp_path.exists():
            with temp_path.open("rb") as src, final_target.open("xb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
            temp_path.unlink(missing_ok=True)

        entry = {
            "key": file_id,
            "fileId": file_id,
            "filename": file_entry["filename"],
            "relativePath": str(final_target.relative_to(destination)),
            "bytes": actual,
            "sha256": incoming_hash,
            "remoteModified": remote_mod,
        }
        return "saved", entry, None
    except (IspaceError, OSError, zipfile.BadZipFile) as error:
        failure = {
            "fileId": file_id,
            "filename": file_entry["filename"],
            "errorType": type(error).__name__,
            "message": str(error),
        }
        return "failed", None, failure
    finally:
        temp_path.unlink(missing_ok=True)


def download(
    client: Client,
    data: dict[str, Any],
    destination: Path,
    *,
    file_ids: list[str] | None = None,
    module_ids: list[int] | None = None,
    download_all: bool = False,
    workers: int = 4,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    """Incrementally download selected files without overwriting local annotations."""
    selected = select_files(
        data,
        file_ids=file_ids,
        module_ids=module_ids,
        download_all=download_all,
    )
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / MANIFEST_FILENAME
    previous = _load_previous_manifest(manifest_path, data["courseId"])

    # Detect relative path collisions among selected files (e.g. same filename from two sources)
    planned_paths: dict[str, Path] = {}
    used_lower: set[str] = set()
    for file_entry in selected:
        rel = build_safe_relative_path(destination, file_entry, disambiguate=False)
        norm_rel = str(rel).casefold()
        if norm_rel in used_lower:
            rel = build_safe_relative_path(destination, file_entry, disambiguate=True)
            norm_rel = str(rel).casefold()
        used_lower.add(norm_rel)
        planned_paths[file_entry["fileId"]] = rel

    def _lookup_prior(file_entry: dict[str, Any]) -> dict[str, Any] | None:
        fid = file_entry["fileId"]
        if fid in previous:
            return previous[fid]
        legacy_key = f"{file_entry['moduleId']}:{file_entry.get('filepath')}:{file_entry['filename']}"
        return previous.get(legacy_key)

    entries = dict(previous)
    failures: list[dict[str, Any]] = []
    counts = {"selected": len(selected), "saved": 0, "unchanged": 0, "skippedLocalModified": 0, "failed": 0}

    effective_workers = max(1, min(workers, len(selected) or 1))
    if effective_workers == 1:
        outcomes = [
            _download_one(
                client, f, destination, planned_paths[f["fileId"]], _lookup_prior(f), max_bytes
            )
            for f in selected
        ]
    else:
        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
            futures = [
                pool.submit(
                    _download_one,
                    client,
                    f,
                    destination,
                    planned_paths[f["fileId"]],
                    _lookup_prior(f),
                    max_bytes,
                )
                for f in selected
            ]
            outcomes = [future.result() for future in futures]

    for file_entry, (status, entry, failure) in zip(selected, outcomes):
        legacy_key = f"{file_entry['moduleId']}:{file_entry.get('filepath')}:{file_entry['filename']}"
        if status == "saved" and entry is not None:
            entries.pop(legacy_key, None)
            entries[entry["fileId"]] = entry
            counts["saved"] += 1
        elif status == "unchanged" and entry is not None:
            entries.pop(legacy_key, None)
            entries[entry["fileId"]] = entry
            counts["unchanged"] += 1
        elif status == "skipped_local_modified" and entry is not None:
            entries.pop(legacy_key, None)
            entries[entry["fileId"]] = entry
            counts["skippedLocalModified"] += 1
        elif failure is not None:
            failures.append(failure)
            counts["failed"] += 1

    manifest = {
        "courseId": data["courseId"],
        "checkedAt": datetime.now(timezone.utc).isoformat(),
        "summary": counts,
        "files": list(entries.values()),
        "failures": failures,
        "warnings": data.get("warnings", []),
        "errors": data.get("errors", []),
        "coverage": data.get("coverage"),
    }
    write_json_atomic(manifest_path, manifest)
    return manifest


def create_zip(
    source: Path,
    destination: Path,
    *,
    overwrite: bool = False,
    include_manifest: bool = False,
) -> dict[str, Any]:
    """Create a verified ZIP archive from a downloaded course directory."""
    source = Path(source).resolve()
    destination = Path(destination).resolve()

    if not source.is_dir():
        raise IspaceError(f"Source directory does not exist: {source}")
    if source.parent == source:
        raise IspaceError("Refusing to zip a filesystem root directory.")
    if destination.is_relative_to(source):
        raise IspaceError("ZIP output path must be outside the source directory.")
    if destination.exists() and not overwrite:
        raise IspaceError(f"ZIP already exists: {destination} (pass --overwrite to replace).")

    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = destination.with_name(f".{destination.name}.{uuid.uuid4().hex[:12]}.tmp")
    archived_count = 0
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for item in sorted(source.rglob("*")):
                if not item.is_file():
                    continue
                if item.suffix in (".part", ".tmp"):
                    continue
                if not include_manifest and item.name == MANIFEST_FILENAME and item.parent == source:
                    continue
                archive.write(item, item.relative_to(source.parent))
                archived_count += 1

        with zipfile.ZipFile(tmp_zip, "r") as check_archive:
            bad_member = check_archive.testzip()
            if bad_member is not None:
                raise IspaceError(f"ZIP integrity check failed on member: {bad_member}")

        if overwrite:
            tmp_zip.replace(destination)
        else:
            # Exclusive finalize when overwrite=False
            with tmp_zip.open("rb") as src, destination.open("xb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
            tmp_zip.unlink(missing_ok=True)
    finally:
        tmp_zip.unlink(missing_ok=True)

    return {
        "zipPath": str(destination),
        "source": str(source),
        "filesArchived": archived_count,
        "bytes": destination.stat().st_size,
    }
