"""Automated test suite for the bnbu-ispace skill (stdlib unittest only)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ispace  # noqa: E402
from ispace_lib import client as client_mod  # noqa: E402
from ispace_lib.client import (  # noqa: E402
    READ_ONLY_FUNCTIONS,
    _SchoolRedirectsOnly,
    load_credentials,
)
from ispace_lib.materials import (  # noqa: E402
    MANIFEST_FILENAME,
    MAX_WIN_SAFE_PATH,
    build_safe_relative_path,
)
from ispace_lib.util import CONFIG_ENV_VAR, TIMEZONE_LABEL, school_url  # noqa: E402


class _FakeHTTPResponse:
    def __init__(self, body: bytes, content_type: str = "application/octet-stream"):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Type": content_type}

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return None


class _FakeClient(ispace.Client):
    """In-memory mock client that exercises real Client logic without network."""

    def __init__(self, handlers: dict, files: dict[str, bytes] | None = None):
        self.timeout = 5
        self.token = "test-token"
        self._handlers = handlers
        self._files = files or {}

    def call(self, name: str, **params):
        if name not in READ_ONLY_FUNCTIONS:
            raise ispace.IspaceError(f"Operation '{name}' is not on the read-only allowlist.")
        handler = self._handlers[name]
        return handler(params) if callable(handler) else handler

    def download_file(self, url: str, destination: Path, *, max_bytes: int = 50 * 1024 * 1024) -> int:
        clean = school_url(url)
        if not clean or clean not in self._files:
            raise ispace.IspaceError("File download failed: HTTP 404 (Not Found)")
        payload = self._files[clean]
        if len(payload) > max_bytes:
            raise ispace.IspaceError(f"File exceeded size limit ({max_bytes} bytes).")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
        return len(payload)


class SecurityAndAuthTests(unittest.TestCase):
    def test_allowlist_blocks_mutating_functions(self):
        client = ispace.Client(token="dummy")
        self.assertIn("mod_quiz_get_attempt_review", READ_ONLY_FUNCTIONS)
        with self.assertRaises(ispace.IspaceError):
            client.call("mod_quiz_start_attempt", quizid=1)

    def test_school_url_sanitization(self):
        cleaned = school_url(
            "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/1/a.pdf?token=SECRET&forcedownload=1#page=2"
        )
        self.assertEqual(
            cleaned,
            "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/1/a.pdf?forcedownload=1",
        )
        self.assertIsNone(school_url("https://evil.example.com/a.pdf"))
        self.assertIsNone(school_url("http://ispace.bnbu.edu.cn/a.pdf"))

    def test_cross_origin_redirect_raises_auth_error(self):
        handler = _SchoolRedirectsOnly()
        with self.assertRaises(ispace.AuthError):
            handler.redirect_request(None, None, 302, "Found", {}, "https://sso.other.edu/login")

    def test_html_response_detected_as_sso_auth_error(self):
        opener = mock.Mock()
        opener.open.return_value = _FakeHTTPResponse(b"<html><body>SSO Login</body></html>", "text/html")
        client = ispace.Client(token="dummy", opener=opener)
        with self.assertRaises(ispace.AuthError) as ctx:
            client.call("core_webservice_get_site_info")
        self.assertIn("SSO", str(ctx.exception))

    def test_download_detects_moodle_json_error_vs_real_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Moodle JSON error payload
            opener_err = mock.Mock()
            opener_err.open.return_value = _FakeHTTPResponse(
                json.dumps({"error": "No access", "errorcode": "nopermissions"}).encode("utf-8"),
                "application/json",
            )
            client_err = ispace.Client(token="dummy", opener=opener_err)
            with self.assertRaises(ispace.IspaceError) as ctx:
                client_err.download_file(
                    "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/1/file.pdf",
                    Path(tmp) / "out.pdf",
                )
            self.assertIn("nopermissions", str(ctx.exception))

            # 2. Genuine JSON course resource
            opener_ok = mock.Mock()
            opener_ok.open.return_value = _FakeHTTPResponse(b'{"hello": 1}', "application/json")
            client_ok = ispace.Client(token="dummy", opener=opener_ok)
            out_json = Path(tmp) / "data.json"
            size = client_ok.download_file(
                "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/1/data.json",
                out_json,
            )
            self.assertEqual(size, 12)
            self.assertEqual(out_json.read_text(encoding="utf-8"), '{"hello": 1}')

    def test_load_credentials_from_config_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            # UTF-8 with BOM (common with Windows Notepad) and password with spaces
            cfg.write_text(
                json.dumps({"username": "  s123456  ", "password": " p@ss word "}),
                encoding="utf-8-sig",
            )
            self.assertEqual(load_credentials(cfg), ("s123456", " p@ss word "))

            with mock.patch.dict(os.environ, {CONFIG_ENV_VAR: str(cfg)}, clear=False):
                self.assertEqual(load_credentials(), ("s123456", " p@ss word "))

    def test_load_credentials_default_fallback_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_cfg = Path(tmp) / "skill" / "config.json"
            user_cfg = Path(tmp) / "user" / "config.json"

            with mock.patch.dict(os.environ, {CONFIG_ENV_VAR: ""}, clear=False), mock.patch.object(
                client_mod, "DEFAULT_SKILL_CONFIG", skill_cfg
            ), mock.patch.object(client_mod, "DEFAULT_USER_CONFIG", user_cfg):
                with self.assertRaises(ispace.CredentialError) as ctx:
                    load_credentials()
                self.assertEqual(ctx.exception.code, "config_not_found")

                user_cfg.parent.mkdir(parents=True, exist_ok=True)
                user_cfg.write_text(json.dumps({"username": "u1", "password": "p1"}), encoding="utf-8")
                self.assertEqual(load_credentials(), ("u1", "p1"))

                skill_cfg.parent.mkdir(parents=True, exist_ok=True)
                skill_cfg.write_text(json.dumps({"username": "u2", "password": "p2"}), encoding="utf-8")
                # Skill-local config takes priority over user config
                self.assertEqual(load_credentials(), ("u2", "p2"))

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ispace.CredentialError) as ctx:
                load_credentials(bad_json)
            self.assertEqual(ctx.exception.code, "config_invalid_json")

            no_user = Path(tmp) / "no_user.json"
            no_user.write_text(json.dumps({"username": "   ", "password": "p"}), encoding="utf-8")
            with self.assertRaises(ispace.CredentialError) as ctx:
                load_credentials(no_user)
            self.assertEqual(ctx.exception.code, "credential_missing_username")

            no_pass = Path(tmp) / "no_pass.json"
            no_pass.write_text(json.dumps({"username": "u", "password": ""}), encoding="utf-8")
            with self.assertRaises(ispace.CredentialError) as ctx:
                load_credentials(no_pass)
            self.assertEqual(ctx.exception.code, "credential_missing_password")

    def test_cli_missing_config_returns_exit_code_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = ispace.main(["courses", "--config", str(missing)])
            self.assertEqual(rc, 2)
            payload = json.loads(err_buf.getvalue())
            self.assertEqual(payload["errorType"], "config_not_found")


class CheckCoursesTests(unittest.TestCase):
    def test_check_returns_complete_unfiltered_data(self):
        now = int(time.time())
        handlers = {
            "core_webservice_get_site_info": {"userid": 42},
            "core_enrol_get_users_courses": [
                {"id": 101, "fullname": "Linear Algebra", "shortname": "MATH2003"},
                {"id": 102, "fullname": "Data Structures", "shortname": "COMP2003"},
            ],
            "core_course_get_contents": lambda p: [
                {
                    "name": "Week 5",
                    "summary": "<p>Bring a ruler to class</p>",
                    "modules": [
                        {
                            "id": 500 + p["courseid"],
                            "name": "Lecture 5 Notes",
                            "modname": "resource",
                            "url": f"https://ispace.bnbu.edu.cn/mod/resource/view.php?id={500 + p['courseid']}",
                            "description": "<p>Updated slides</p>",
                            "uservisible": True,
                        }
                    ],
                }
            ],
            "mod_quiz_get_quizzes_by_courses": lambda p: {
                "quizzes": [
                    {
                        "id": 900 + p["courseids[0]"],
                        "coursemodule": 700 + p["courseids[0]"],
                        "name": "Chapter 2 Check",
                        "timeopen": now + 3600,
                        "timeclose": now + 7200,
                        "timelimit": 1800,
                        "attempts": 1,
                        "intro": "",
                    }
                ],
                "warnings": [],
            },
            "mod_quiz_get_user_attempts": {"attempts": [], "warnings": []},
            "mod_quiz_get_quiz_access_information": {
                "canattempt": True,
                "canreviewmyattempts": False,
                "isfinished": False,
                "preventaccessreasons": [],
                "activerulenames": [],
                "warnings": [],
            },
            "mod_assign_get_assignments": lambda p: {
                "courses": [
                    {
                        "id": p["courseids[0]"],
                        "assignments": [
                            {
                                "id": 300 + p["courseids[0]"],
                                "cmid": 800 + p["courseids[0]"],
                                "name": "Homework 3",
                                "duedate": now + 86400,
                                "intro": "<p>Solve problems 1-5</p>",
                                "introattachments": [],
                            }
                        ],
                    }
                ],
                "warnings": [],
            },
            "mod_forum_get_forums_by_courses": lambda p: [
                {"id": 600 + p["courseids[0]"], "type": "news", "name": "Announcements"}
            ],
            "mod_forum_get_forum_discussions": lambda p: {
                "discussions": [
                    {
                        "discussion": 1000 + p["forumid"],
                        "name": "Room change",
                        "message": '<p>Class moved to T29-301. See <a href="/mod/quiz/view.php?id=9999">link</a></p>',
                        "timemodified": now - 600,
                    }
                ],
                "warnings": [],
            },
            "core_course_get_course_module": {"cm": {"course": 101}},
            "core_calendar_get_calendar_events": {
                "events": [
                    {
                        "id": 1,
                        "name": "Office Hours",
                        "courseid": 101,
                        "modulename": "course",
                        "timestart": now + 7200,
                        "description": "<p>T5-402</p>",
                    }
                ],
                "warnings": [],
            },
        }
        client = _FakeClient(handlers)
        report = ispace.check_courses(client, days=14, workers=2)

        self.assertEqual(report["timezone"], TIMEZONE_LABEL)
        self.assertEqual([c["id"] for c in report["courses"]], [101, 102])
        # Announcement without quiz/exam keywords is preserved!
        self.assertEqual(report["courses"][0]["announcements"][0]["title"], "Room change")
        # Assignment with due date is included!
        self.assertEqual(report["courses"][0]["assignments"][0]["name"], "Homework 3")
        # Full course sections included without keyword filter!
        self.assertEqual(report["courses"][0]["sections"][0]["modules"][0]["name"], "Lecture 5 Notes")
        # Calendar event without keywords is preserved!
        self.assertEqual(report["calendar"][0]["name"], "Office Hours")


class MaterialsDownloadZipTests(unittest.TestCase):
    def test_long_windows_path_stays_within_limit(self):
        dest = Path("D:/ispace/downloads/Some Very Long Course Name 2026 Fall")
        entry = {
            "fileId": "f_" + "a" * 24,
            "section": "Week 12 " + "Very Long Section Title " * 8,
            "moduleId": 123456,
            "module": "Lecture Slides and Supplementary Notes " * 6,
            "filepath": "/nested_sub_folder_alpha/nested_sub_folder_beta/deep_folder/",
            "filename": "chapter_12_eigenvalues_and_diagonalization_extended_notes.pdf",
        }
        rel = build_safe_relative_path(dest, entry)
        self.assertLessEqual(len(str(dest / rel)), MAX_WIN_SAFE_PATH)
        self.assertTrue(str(rel).endswith(".pdf"))

    def test_download_disambiguation_annotation_protection_and_zip(self):
        url1 = "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/10/mod_assign/introattachment/0/hw1.pdf"
        url2 = "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/10/mod_assign/intro/hw1.pdf"
        url_bad = "https://ispace.bnbu.edu.cn/webservice/pluginfile.php/10/mod_resource/content/1/broken.pdf"

        pdf_v1 = b"   %PDF-1.7\nversion1"  # Leading whitespace before %PDF- is valid per spec
        pdf_v2 = b"%PDF-1.7\nversion2-updated"
        pdf_other = b"%PDF-1.7\nother-source"
        bad_pdf = b"<html>not a pdf</html>"

        files_map = {url1: pdf_v1, url2: pdf_other, url_bad: bad_pdf}
        mod_time = {"t": 1700000000}

        handlers = {
            "core_course_get_contents": lambda p: [
                {
                    "name": "Week 1",
                    "modules": [
                        {
                            "id": 200,
                            "name": "Broken Resource",
                            "modname": "resource",
                            "contents": [
                                {
                                    "type": "file",
                                    "filename": "broken.pdf",
                                    "filesize": len(bad_pdf),
                                    "timemodified": 1700000000,
                                    "filepath": "/",
                                    "fileurl": url_bad,
                                }
                            ],
                        }
                    ],
                }
            ],
            "mod_assign_get_assignments": lambda p: {
                "courses": [
                    {
                        "id": 101,
                        "assignments": [
                            {
                                "cmid": 300,
                                "name": "HW 1",
                                "duedate": 1700500000,
                                "intro": "<p>See attached</p>",
                                "introattachments": [
                                    {
                                        "filename": "hw1.pdf",
                                        "filesize": len(files_map[url1]),
                                        "timemodified": mod_time["t"],
                                        "filepath": "/",
                                        "fileurl": url1,
                                    }
                                ],
                                "introfiles": [
                                    {
                                        "filename": "hw1.pdf",
                                        "filesize": len(pdf_other),
                                        "timemodified": 1700000000,
                                        "filepath": "/",
                                        "fileurl": url2,
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "warnings": [],
            },
        }

        client = _FakeClient(handlers, files_map)
        inv = ispace.inventory(client, 101)
        self.assertEqual(len(inv["files"]), 3)
        # Ensure no heuristic 'category' key exists
        self.assertNotIn("category", inv["files"][0])

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "course_101"

            # 1. Download all (2 valid same-named PDFs + 1 invalid PDF)
            m1 = ispace.download(client, inv, out_dir, download_all=True, workers=2)
            self.assertEqual(m1["summary"]["saved"], 2)
            self.assertEqual(m1["summary"]["failed"], 1)
            # Failure includes concrete error message, not just 'IspaceError'
            self.assertIn("%PDF-", m1["failures"][0]["message"])

            # Both same-named files from module 300 were saved to distinct paths!
            saved_paths = [out_dir / f["relativePath"] for f in m1["files"]]
            self.assertEqual(len(set(saved_paths)), 2)
            self.assertTrue(all(p.is_file() for p in saved_paths))

            # 2. Simulate user annotating hw1.pdf locally while remote has NOT changed
            hw1_entry = next(f for f in m1["files"] if f["bytes"] == len(pdf_v1))
            hw1_local = out_dir / hw1_entry["relativePath"]
            hw1_local.write_bytes(pdf_v1 + b"\n% user annotation")

            m2 = ispace.download(client, inv, out_dir, module_ids=[300], workers=1)
            self.assertEqual(m2["summary"]["skippedLocalModified"], 1)
            self.assertEqual(m2["summary"]["unchanged"], 1)
            self.assertEqual(m2["summary"]["saved"], 0)
            # Annotated file untouched and no .remote- spam created!
            self.assertTrue(hw1_local.read_bytes().endswith(b"% user annotation"))
            self.assertEqual(list(out_dir.rglob("*.remote-*")), [])

            # 3. Now remote DOES update -> saves .remote-* copy and preserves annotated original
            files_map[url1] = pdf_v2
            mod_time["t"] = 1700009999
            inv2 = ispace.inventory(client, 101)
            m3 = ispace.download(client, inv2, out_dir, module_ids=[300], workers=1)
            self.assertEqual(m3["summary"]["saved"], 1)
            self.assertEqual(m3["summary"]["unchanged"], 1)
            self.assertTrue(hw1_local.read_bytes().endswith(b"% user annotation"))
            remote_copies = list(out_dir.rglob("*.remote-*"))
            self.assertEqual(len(remote_copies), 1)
            self.assertEqual(remote_copies[0].read_bytes(), pdf_v2)

            # 4. ZIP export excludes download-manifest.json by default
            zip_out = Path(tmp) / "course_101.zip"
            zinfo = ispace.create_zip(out_dir, zip_out)
            self.assertEqual(zinfo["filesArchived"], 3)
            with zipfile.ZipFile(zip_out) as zf:
                names = zf.namelist()
            self.assertFalse(any(n.endswith(MANIFEST_FILENAME) for n in names))

            # Overwrite guard and atomic overwrite
            with self.assertRaises(ispace.IspaceError):
                ispace.create_zip(out_dir, zip_out, overwrite=False)
            zinfo2 = ispace.create_zip(out_dir, zip_out, overwrite=True, include_manifest=True)
            self.assertEqual(zinfo2["filesArchived"], 4)


if __name__ == "__main__":
    unittest.main()
