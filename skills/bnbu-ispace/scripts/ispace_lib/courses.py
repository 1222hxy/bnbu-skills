"""Course listing, course resolution, and full read-only course overview checks.

Returns complete structured data (quizzes, assignments, announcements, course outline,
and calendar events) directly to the agent without brittle keyword pre-filtering.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import time
from typing import Any
import unicodedata
from urllib.parse import parse_qs, urlsplit

from .client import Client
from .util import (
    IspaceError,
    ROOT,
    TIMEZONE_LABEL,
    clean_html_text,
    expect_dict_list,
    extract_source_assets,
    format_timestamp,
    positive_id,
    safe_warnings,
    school_url,
)

ANNOUNCEMENT_PAGE_SIZE = 30
ANNOUNCEMENT_PAGE_LIMIT = 10


def get_enrolled_courses(client: Client, user_id: int | None = None) -> tuple[int, list[dict[str, Any]]]:
    if user_id is None:
        site = client.call("core_webservice_get_site_info")
        if not isinstance(site, dict) or not positive_id(site.get("userid")):
            raise IspaceError("Unexpected site info response; missing userid.")
        user_id = int(site["userid"])
    enrolled = expect_dict_list(
        client.call("core_enrol_get_users_courses", userid=user_id),
        "enrolment",
    )
    return user_id, enrolled


def format_course_summary(course: dict[str, Any]) -> dict[str, Any]:
    cid = course["id"]
    return {
        "id": cid,
        "name": clean_html_text(course.get("fullname")),
        "shortName": clean_html_text(course.get("shortname")),
        "url": f"{ROOT}/course/view.php?id={cid}",
    }


def resolve_course(
    enrolled: list[dict[str, Any]],
    *,
    course_id: int | None = None,
    course_name: str | None = None,
) -> dict[str, Any]:
    if course_id is not None:
        for course in enrolled:
            if course.get("id") == course_id:
                return course
        raise IspaceError(f"Course ID {course_id} is not in the current enrolment list.")

    def _norm(value: Any) -> str:
        return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())

    needle = _norm(course_name)
    if not needle:
        raise IspaceError("Provide a non-empty --course-name or --course ID.")

    indexed = [
        (course, {_norm(course.get("fullname")), _norm(course.get("shortname"))})
        for course in enrolled
    ]
    matches = [course for course, names in indexed if needle in names]
    if not matches:
        matches = [course for course, names in indexed if any(needle in name for name in names)]

    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise IspaceError(
            f"No enrolled course matches '{course_name}'. Run the 'courses' command to list available courses."
        )
    choices = "; ".join(f"{clean_html_text(c.get('fullname'))} (ID {c['id']})" for c in matches)
    raise IspaceError(f"Ambiguous course name '{course_name}'; use --course ID. Matches: {choices}")


def _quiz_schedule(quiz: dict[str, Any], now: int, horizon: int, recent_start: int) -> dict[str, Any]:
    opens = int(quiz.get("timeopen") or 0)
    closes = int(quiz.get("timeclose") or 0)
    if closes and closes < now:
        status = "recently_closed" if closes >= recent_start else "past"
    elif opens and opens > now:
        status = "upcoming" if opens <= horizon else "later"
    elif not opens and not closes:
        status = "no_dates"
    else:
        status = "open_now"
    time_limit_sec = int(quiz.get("timelimit") or 0)
    return {
        "opens": format_timestamp(opens),
        "closes": format_timestamp(closes),
        "status": status,
        "timeLimitMinutes": round(time_limit_sec / 60, 2) if time_limit_sec else 0,
        "allowedAttempts": quiz.get("attempts"),
    }


def _read_quiz_list(client: Client, course_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    result = client.call("mod_quiz_get_quizzes_by_courses", **{"courseids[0]": course_id})
    return expect_dict_list(result, "quiz list", "quizzes"), safe_warnings(result)


def _fetch_announcements(client: Client, course_id: int, item: dict[str, Any]) -> str:
    item["announcementBoards"] = []
    item["announcements"] = []
    try:
        result = client.call("mod_forum_get_forums_by_courses", **{"courseids[0]": course_id})
        forums = expect_dict_list(result, "forums", "forums" if isinstance(result, dict) else None)
        list_warnings = safe_warnings(result) if isinstance(result, dict) else []
        item["warnings"].extend(list_warnings)
    except IspaceError as error:
        item["errors"].append(f"announcements: {error}")
        return "unavailable"

    for forum in forums:
        if forum.get("type") != "news":
            continue
        forum_id = positive_id(forum.get("id"))
        board: dict[str, Any] = {
            "id": forum_id,
            "name": clean_html_text(forum.get("name")),
            "returned": 0,
            "pageSize": ANNOUNCEMENT_PAGE_SIZE,
            "pagesRead": 0,
            "status": "partial",
            "reason": "page_limit",
        }
        item["announcementBoards"].append(board)
        if forum_id is None:
            board.update(status="unavailable", reason="missing_board_id")
            item["errors"].append("announcements: missing announcement board ID")
            continue

        seen_ids: set[int] = set()
        seen_pages: set[frozenset[int]] = set()
        had_warnings = False

        for page in range(ANNOUNCEMENT_PAGE_LIMIT):
            try:
                page_res = client.call(
                    "mod_forum_get_forum_discussions",
                    forumid=forum_id,
                    page=page,
                    perpage=ANNOUNCEMENT_PAGE_SIZE,
                )
                discussions = expect_dict_list(page_res, "discussions", "discussions")
                ids = [
                    positive_id(d.get("discussion")) or positive_id(d.get("id"))
                    for d in discussions
                ]
                if None in ids:
                    raise IspaceError("Missing discussion ID in announcement response.")
            except IspaceError as error:
                board.update(
                    status="partial" if board["pagesRead"] else "unavailable",
                    reason="request_failed",
                    failedPage=page,
                    error=str(error),
                )
                item["errors"].append(f"announcements (board {forum_id}, page {page}): {error}")
                break

            board["pagesRead"] += 1
            page_warnings = safe_warnings(page_res)
            had_warnings = had_warnings or bool(page_warnings)
            item["warnings"].extend(page_warnings)

            valid_ids = [did for did in ids if did is not None]
            page_id_set = frozenset(valid_ids)
            if valid_ids and (page_id_set in seen_pages or page_id_set <= seen_ids):
                board["reason"] = "repeated_page"
                break
            seen_pages.add(page_id_set)

            for did, discussion in zip(valid_ids, discussions):
                if did in seen_ids:
                    continue
                seen_ids.add(did)
                board["returned"] += 1
                title = clean_html_text(discussion.get("name") or discussion.get("subject"))
                markup = discussion.get("message")
                body = clean_html_text(markup)
                url = f"{ROOT}/mod/forum/discuss.php?d={did}"
                files = [
                    entry
                    for meta in (discussion.get("attachments"), discussion.get("messageinlinefiles"))
                    if isinstance(meta, list)
                    for entry in meta
                    if isinstance(entry, dict)
                ]
                linked_assets = extract_source_assets(markup, title, "announcement", url, files)
                item["linkedAssets"].extend(linked_assets)
                item["announcements"].append(
                    {
                        "id": did,
                        "board": board["name"],
                        "title": title,
                        "text": body,
                        "modifiedAt": format_timestamp(discussion.get("timemodified")),
                        "url": url,
                        "assets": linked_assets,
                    }
                )

            if len(discussions) < ANNOUNCEMENT_PAGE_SIZE:
                board.update(
                    status="partial" if had_warnings else "complete",
                    reason="api_warnings" if had_warnings else "end_of_board",
                )
                break

    if list_warnings or any(b["status"] != "complete" for b in item["announcementBoards"]):
        return "partial"
    return "complete"


def _fetch_single_course(
    client: Client,
    course: dict[str, Any],
    user_id: int,
    now: int,
    horizon: int,
    recent_start: int,
) -> tuple[dict[str, Any], dict[int, int], tuple[list[dict[str, Any]], list[dict[str, Any]]] | None]:
    cid = int(course["id"])
    item: dict[str, Any] = {
        "id": cid,
        "name": clean_html_text(course.get("fullname")),
        "shortName": clean_html_text(course.get("shortname")),
        "url": f"{ROOT}/course/view.php?id={cid}",
        "quizzes": [],
        "assignments": [],
        "announcements": [],
        "announcementBoards": [],
        "sections": [],
        "linkedAssets": [],
        "warnings": [],
        "errors": [],
        "coverage": {
            "status": "complete",
            "courseContents": "complete",
            "quizMetadata": "complete",
            "quizDetails": "complete",
            "assignments": "complete",
            "announcements": "complete",
            "linkedQuizzes": "complete",
        },
    }
    coverage = item["coverage"]
    modules_by_id: dict[int, dict[str, Any]] = {}
    local_module_courses: dict[int, int] = {}

    # 1. Course sections & modules (full outline, no keyword filtering)
    try:
        sections = expect_dict_list(
            client.call("core_course_get_contents", courseid=cid),
            "course contents",
        )
        for section in sections:
            sec_name = clean_html_text(section.get("name"))
            sec_summary = clean_html_text(section.get("summary"))
            item["linkedAssets"].extend(
                extract_source_assets(section.get("summary"), sec_name, "course_section", item["url"])
            )
            sec_modules: list[dict[str, Any]] = []
            for module in section.get("modules") or []:
                mid = module.get("id")
                if mid is not None:
                    modules_by_id[mid] = module
                    local_module_courses[mid] = cid
                mod_name = clean_html_text(module.get("name"))
                mod_url = school_url(module.get("url")) or item["url"]
                mod_desc = clean_html_text(module.get("description"))
                item["linkedAssets"].extend(
                    extract_source_assets(module.get("description"), mod_name, "course_module", mod_url)
                )
                sec_modules.append(
                    {
                        "id": mid,
                        "name": mod_name,
                        "type": module.get("modname"),
                        "url": school_url(module.get("url")),
                        "description": mod_desc,
                        "visible": module.get("uservisible"),
                        "availability": clean_html_text(module.get("availabilityinfo")),
                        "dates": module.get("dates") or [],
                    }
                )
            item["sections"].append(
                {
                    "name": sec_name,
                    "summary": sec_summary,
                    "modules": sec_modules,
                }
            )
    except IspaceError as error:
        item["errors"].append(f"course_contents: {error}")
        coverage["courseContents"] = "unavailable"

    # 2. Quizzes (metadata + user attempts + access info for non-past quizzes)
    quiz_list_cache: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None
    try:
        quizzes, warnings = _read_quiz_list(client, cid)
        quiz_list_cache = (quizzes, warnings)
        item["warnings"].extend(warnings)
        if warnings:
            coverage["quizMetadata"] = "partial"
        for quiz in quizzes:
            mid = quiz["coursemodule"]
            module = modules_by_id.get(mid, {})
            entry: dict[str, Any] = {
                "id": quiz["id"],
                "moduleId": mid,
                "name": clean_html_text(quiz.get("name")),
                "url": f"{ROOT}/mod/quiz/view.php?id={mid}",
                **_quiz_schedule(quiz, now, horizon, recent_start),
                "intro": clean_html_text(quiz.get("intro")),
                "visible": module.get("uservisible"),
                "availability": clean_html_text(module.get("availabilityinfo")),
            }
            item["linkedAssets"].extend(
                extract_source_assets(quiz.get("intro"), entry["name"], "quiz_intro", entry["url"])
            )
            if entry["status"] != "past":
                try:
                    attempts_res = client.call(
                        "mod_quiz_get_user_attempts",
                        quizid=quiz["id"],
                        userid=user_id,
                        status="all",
                        includepreviews=0,
                    )
                    entry["attempts"] = [
                        {
                            "state": a.get("state"),
                            "startedAt": format_timestamp(a.get("timestart")),
                            "finishedAt": format_timestamp(a.get("timefinish")),
                        }
                        for a in expect_dict_list(attempts_res, "attempts", "attempts")
                    ]
                    att_warnings = safe_warnings(attempts_res)
                    item["warnings"].extend(att_warnings)
                    if att_warnings:
                        coverage["quizDetails"] = "partial"
                except IspaceError as error:
                    entry["attemptsError"] = str(error)
                    coverage["quizDetails"] = "partial"

                try:
                    access_res = client.call("mod_quiz_get_quiz_access_information", quizid=quiz["id"])
                    if not isinstance(access_res, dict):
                        raise IspaceError("Unexpected quiz access response.")
                    entry["access"] = {
                        k: access_res[k]
                        for k in (
                            "canattempt",
                            "canreviewmyattempts",
                            "isfinished",
                            "preventaccessreasons",
                            "activerulenames",
                        )
                        if k in access_res
                    }
                    acc_warnings = safe_warnings(access_res)
                    item["warnings"].extend(acc_warnings)
                    if acc_warnings:
                        coverage["quizDetails"] = "partial"
                except IspaceError as error:
                    entry["accessError"] = str(error)
                    coverage["quizDetails"] = "partial"

            item["quizzes"].append(entry)
    except IspaceError as error:
        item["errors"].append(f"quiz_list: {error}")
        coverage["quizMetadata"] = "unavailable"

    known_quiz_mids = {q["moduleId"] for q in item["quizzes"]}
    for mid, module in modules_by_id.items():
        if module.get("modname") == "quiz" and mid not in known_quiz_mids:
            item["quizzes"].append(
                {
                    "moduleId": mid,
                    "name": clean_html_text(module.get("name")),
                    "url": school_url(module.get("url")),
                    "status": "details_unavailable",
                    "visible": module.get("uservisible"),
                    "availability": clean_html_text(module.get("availabilityinfo")),
                    "dates": module.get("dates") or [],
                }
            )
            if coverage["quizMetadata"] == "complete":
                coverage["quizMetadata"] = "partial"

    # 3. Assignments (metadata & deadlines — no student submissions)
    try:
        assign_res = client.call("mod_assign_get_assignments", **{"courseids[0]": cid})
        assign_courses = expect_dict_list(assign_res, "assignment courses", "courses")
        assign_warnings = safe_warnings(assign_res)
        item["warnings"].extend(assign_warnings)
        if assign_warnings:
            coverage["assignments"] = "partial"
        for course_entry in assign_courses:
            if course_entry.get("id", cid) != cid:
                continue
            for assignment in course_entry.get("assignments") or []:
                cmid = assignment.get("cmid")
                url = f"{ROOT}/mod/assign/view.php?id={cmid}" if cmid else item["url"]
                item["assignments"].append(
                    {
                        "id": assignment.get("id"),
                        "moduleId": cmid,
                        "name": clean_html_text(assignment.get("name")),
                        "allowSubmissionsFrom": format_timestamp(assignment.get("allowsubmissionsfromdate")),
                        "dueDate": format_timestamp(assignment.get("duedate")),
                        "cutoffDate": format_timestamp(assignment.get("cutoffdate")),
                        "description": clean_html_text(assignment.get("intro")),
                        "url": url,
                        "attachmentCount": len(assignment.get("introattachments") or []),
                    }
                )
                item["linkedAssets"].extend(
                    extract_source_assets(
                        assignment.get("intro"),
                        clean_html_text(assignment.get("name")),
                        "assignment_description",
                        url,
                        assignment.get("introattachments") or (),
                    )
                )
    except IspaceError as error:
        item["errors"].append(f"assignments: {error}")
        coverage["assignments"] = "unavailable"

    # 4. Announcements (all posts, no keyword filtering)
    coverage["announcements"] = _fetch_announcements(client, cid, item)

    return item, local_module_courses, quiz_list_cache


def check_courses(
    client: Client,
    *,
    days: int = 14,
    recent_days: int = 14,
    course_id: int | None = None,
    course_name: str | None = None,
    workers: int = 4,
) -> dict[str, Any]:
    """Fetch complete course state (quizzes, assignments, announcements, outline, calendar)."""
    now = int(time.time())
    horizon = now + days * 86400
    recent_start = now - recent_days * 86400

    user_id, enrolled = get_enrolled_courses(client)
    scoped = course_id is not None or course_name is not None
    selected_courses = (
        [resolve_course(enrolled, course_id=course_id, course_name=course_name)]
        if scoped
        else enrolled
    )

    report: dict[str, Any] = {
        "checkedAt": format_timestamp(now),
        "windowStart": format_timestamp(recent_start),
        "windowEnd": format_timestamp(horizon),
        "timezone": TIMEZONE_LABEL,
        "courses": [],
        "calendar": [],
        "errors": [],
        "coverage": {"status": "complete", "calendar": "complete"},
    }

    quiz_lists: dict[int, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
    module_courses: dict[int, int] = {}

    effective_workers = max(1, min(workers, len(selected_courses) or 1))
    if effective_workers == 1:
        fetched = [
            _fetch_single_course(client, c, user_id, now, horizon, recent_start)
            for c in selected_courses
        ]
    else:
        with ThreadPoolExecutor(max_workers=effective_workers) as pool:
            futures = [
                pool.submit(_fetch_single_course, client, c, user_id, now, horizon, recent_start)
                for c in selected_courses
            ]
            fetched = [future.result() for future in futures]

    for item, local_mod_courses, quiz_cache in fetched:
        report["courses"].append(item)
        module_courses.update(local_mod_courses)
        if quiz_cache is not None:
            quiz_lists[item["id"]] = quiz_cache

    # Resolve any quiz URLs referenced in announcements or descriptions that weren't in the course list
    linked_checks: dict[int, dict[str, Any]] = {}
    for item in report["courses"]:
        known = {q["moduleId"] for q in item["quizzes"] if q.get("status") != "details_unavailable"}
        for asset in item["linkedAssets"]:
            parsed = urlsplit(asset["url"])
            if parsed.path != "/mod/quiz/view.php":
                continue
            values = parse_qs(parsed.query).get("id", [])
            mid = positive_id(values[0]) if values else None
            if mid is None:
                continue
            asset["quizModuleId"] = mid
            if mid in known:
                continue
            known.add(mid)
            if mid not in linked_checks:
                linked: dict[str, Any] = {"moduleId": mid, "url": f"{ROOT}/mod/quiz/view.php?id={mid}"}
                try:
                    target_course = module_courses.get(mid)
                    if target_course is None:
                        cm = client.call("core_course_get_course_module", cmid=mid)
                        target_course = (cm.get("cm") or {}).get("course") if isinstance(cm, dict) else None
                        if target_course is None:
                            raise IspaceError("Linked course module details not returned for this account.")
                    if target_course not in quiz_lists:
                        quiz_lists[target_course] = _read_quiz_list(client, target_course)
                    quizzes, warnings = quiz_lists[target_course]
                    if warnings:
                        linked["warnings"] = warnings
                    found = next((q for q in quizzes if q["coursemodule"] == mid), None)
                    if found is None:
                        raise IspaceError("Linked quiz details not returned for this account.")
                    linked.update(
                        name=clean_html_text(found.get("name")),
                        **_quiz_schedule(found, now, horizon, recent_start),
                    )
                except IspaceError as error:
                    linked["error"] = str(error)
                linked_checks[mid] = linked

            linked = linked_checks[mid]
            item.setdefault("linkedQuizChecks", []).append(linked)
            if "error" in linked or linked.get("warnings"):
                item["coverage"]["linkedQuizzes"] = "partial"

        if any(state != "complete" for state in item["coverage"].values()):
            item["coverage"]["status"] = "partial"

    # Calendar events (all events in window, no keyword filtering)
    try:
        params: dict[str, Any] = {
            f"events[courseids][{i}]": c["id"] for i, c in enumerate(selected_courses)
        }
        params.update(
            {
                "options[timestart]": recent_start,
                "options[timeend]": horizon,
                "options[userevents]": int(not scoped),
                "options[siteevents]": 0,
            }
        )
        calendar_res = client.call("core_calendar_get_calendar_events", **params)
        events = expect_dict_list(calendar_res, "calendar", "events")
        report["calendarWarnings"] = safe_warnings(calendar_res)
        if report["calendarWarnings"]:
            report["coverage"]["calendar"] = "partial"
        for event in events:
            if scoped and event.get("courseid") != selected_courses[0]["id"]:
                continue
            report["calendar"].append(
                {
                    "id": event.get("id"),
                    "name": clean_html_text(event.get("name")),
                    "courseId": event.get("courseid"),
                    "moduleType": event.get("modulename"),
                    "instance": event.get("instance"),
                    "eventType": event.get("eventtype"),
                    "visible": event.get("visible"),
                    "starts": format_timestamp(event.get("timestart")),
                    "description": clean_html_text(event.get("description")),
                }
            )
    except IspaceError as error:
        report["errors"].append(f"calendar: {error}")
        report["coverage"]["calendar"] = "unavailable"

    if report["coverage"]["calendar"] != "complete" or any(
        item["coverage"]["status"] != "complete" for item in report["courses"]
    ):
        report["coverage"]["status"] = "partial"

    return report
