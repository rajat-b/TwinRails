"""Tests for Google Antigravity quota parsing and credentials discovery."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

from src.providers.antigravity import AntigravityProvider

# Patch objects, not "src.…" strings. Other test files put a stand-in `src`
# package in sys.modules, and Python 3.10's patch() then cannot follow the
# dotted name (3.11+ can, so it only fails on the 3.10 CI job).


class AntigravityDataTests(unittest.TestCase):
    def setUp(self):
        self.provider = AntigravityProvider()

    def test_parse_response_maps_quota_buckets_correctly(self):
        sample_data = {
            "response": {
                "groups": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "bucketId": "gemini-weekly",
                                "displayName": "Weekly Limit Remaining",
                                "window": "weekly",
                                "remainingFraction": 0.85,
                                "resetTime": "2026-09-30T12:00:00Z"
                            },
                            {
                                "bucketId": "gemini-5h",
                                "displayName": "Five Hour Limit Remaining",
                                "window": "5h",
                                "remainingFraction": 0.90,
                                "resetTime": "2026-09-25T04:00:00Z"
                            }
                        ]
                    },
                    {
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {
                                "bucketId": "3p-weekly",
                                "displayName": "Weekly Limit Remaining",
                                "window": "weekly",
                                "remainingFraction": 1.0,
                                "resetTime": "2026-10-01T00:00:00Z"
                            },
                            {
                                "bucketId": "3p-5h",
                                "displayName": "Five Hour Limit Remaining",
                                "window": "5h",
                                "remainingFraction": 0.50,
                                "resetTime": "2026-09-25T05:00:00Z"
                            }
                        ]
                    },
                    {
                        "displayName": "Gemini 4 Argon",
                        "buckets": [
                            {
                                "bucketId": "gemini-4-argon-weekly",
                                "displayName": "Gemini 4 Argon Weekly Limit",
                                "window": "weekly",
                                "remainingFraction": 0.97,
                                "resetTime": "2026-11-19T18:00:00Z"
                            }
                        ]
                    }
                ]
            }
        }

        windows = self.provider._parse_response(sample_data)
        self.assertEqual(len(windows), 5)

        # Expected sorted order: gemini_5h, gemini_weekly, 3p_5h, 3p_weekly, gemini_4_argon_weekly
        self.assertEqual(
            [w.key for w in windows],
            ["gemini_5h", "gemini_weekly", "3p_5h", "3p_weekly", "gemini_4_argon_weekly"],
        )

        w_gemini_5h = windows[0]
        self.assertEqual(w_gemini_5h.label, "Gemini · 5-Hour")
        self.assertEqual(w_gemini_5h.utilization, 10.0)
        self.assertEqual(w_gemini_5h.window_hours, 5)
        self.assertEqual(w_gemini_5h.short_tag, "5H")

        w_gemini_weekly = windows[1]
        self.assertEqual(w_gemini_weekly.label, "Gemini · Weekly")
        self.assertEqual(w_gemini_weekly.utilization, 15.0)
        self.assertEqual(w_gemini_weekly.window_hours, 168)
        self.assertEqual(w_gemini_weekly.short_tag, "7D")

        w_3p_5h = windows[2]
        self.assertEqual(w_3p_5h.label, "Claude & GPT · 5-Hour")
        self.assertEqual(w_3p_5h.utilization, 50.0)

        w_3p_weekly = windows[3]
        self.assertEqual(w_3p_weekly.label, "Claude & GPT · Weekly")
        self.assertEqual(w_3p_weekly.utilization, 0.0)

        w_argon_weekly = windows[4]
        self.assertEqual(w_argon_weekly.label, "Gemini 4 Argon · Weekly")
        self.assertEqual(w_argon_weekly.utilization, 3.0)
        self.assertEqual(w_argon_weekly.window_hours, 168)
        self.assertEqual(w_argon_weekly.short_tag, "ARG")

    def test_parse_response_extracts_model_from_bucket_display_name_fallback(self):
        sample_data = {
            "response": {
                "groups": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "bucketId": "argon-weekly",
                                "displayName": "Gemini 4 Argon Weekly Limit",
                                "remainingFraction": 0.97,
                                "resetTime": "2026-11-19T18:00:00Z"
                            }
                        ]
                    }
                ]
            }
        }
        windows = self.provider._parse_response(sample_data)
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].key, "gemini_4_argon_weekly")
        self.assertEqual(windows[0].label, "Gemini 4 Argon · Weekly")
        self.assertEqual(windows[0].short_tag, "ARG")
        self.assertEqual(windows[0].utilization, 3.0)

    def test_demo_state_generation(self):
        demo_state = self.provider._generate_demo_state()
        self.assertTrue(demo_state.is_connected)
        self.assertTrue(demo_state.is_demo)
        self.assertEqual(len(demo_state.windows), 3)
        self.assertEqual(
            [w.key for w in demo_state.windows],
            ["gemini_5h", "gemini_weekly", "gemini_4_argon_weekly"],
        )

    @staticmethod
    def _sample_quota_payload():
        return {
            "response": {
                "groups": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "bucketId": "gemini-5h",
                                "displayName": "Five Hour Limit Remaining",
                                "window": "5h",
                                "remainingFraction": 0.75,
                                "resetTime": "2026-11-23T21:16:22Z",
                            }
                        ],
                    }
                ]
            }
        }

    def test_get_daemon_dirs_standard_and_custom_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            custom_abs = Path(tmp) / "custom_abs"
            with patch.object(Path, "home", return_value=fake_home):
                dirs = self.provider._get_daemon_dirs(
                    extra_app_data_dirs=[
                        "antigravity",
                        "custom_rel",
                        str(custom_abs),
                        str(fake_home / ".gemini" / "antigravity-ide"),
                        "",
                    ]
                )

            expected = [
                fake_home / ".gemini" / "antigravity" / "daemon",
                fake_home / ".gemini" / "antigravity-ide" / "daemon",
                fake_home / ".gemini" / "antigravity-cli" / "daemon",
                fake_home / ".gemini" / "custom_rel" / "daemon",
                custom_abs / "daemon",
            ]
            self.assertEqual(dirs, expected)

    def test_daemon_discovery_skips_stale_pids_and_orders_live_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon_dir = Path(tmp) / "daemon"
            daemon_dir.mkdir(parents=True)

            dead_file = daemon_dir / "hub_dead.json"
            older_live = daemon_dir / "hub_older.json"
            newer_live = daemon_dir / "hub_newer.json"
            unknown_pid = daemon_dir / "hub_unknown.json"
            malformed = daemon_dir / "bad.json"
            no_csrf = daemon_dir / "no_csrf.json"

            dead_file.write_text(
                json.dumps({"pid": 1111, "httpsPort": 61001, "csrfToken": "dead-tok"}),
                encoding="utf-8",
            )
            older_live.write_text(
                json.dumps({"pid": 2222, "httpsPort": 61002, "csrfToken": "older-tok"}),
                encoding="utf-8",
            )
            newer_live.write_text(
                json.dumps({"pid": 3333, "httpsPort": 61003, "csrfToken": "newer-tok"}),
                encoding="utf-8",
            )
            unknown_pid.write_text(
                json.dumps({"httpsPort": 61004, "csrfToken": "unknown-tok"}),
                encoding="utf-8",
            )
            malformed.write_text("{not valid json", encoding="utf-8")
            no_csrf.write_text(json.dumps({"pid": 3333, "httpsPort": 61005}), encoding="utf-8")

            os.utime(older_live, (1000, 1000))
            os.utime(newer_live, (2000, 2000))
            os.utime(unknown_pid, (3000, 3000))

            def fake_pid_alive(pid, live_ls_pids=None):
                return pid in (2222, 3333)

            with patch.object(self.provider, "_is_daemon_pid_alive", side_effect=fake_pid_alive):
                endpoints = self.provider._discover_daemon_endpoints(
                    [daemon_dir],
                    log_port=None,
                    live_ls_pids={2222, 3333},
                )

            self.assertEqual(
                endpoints,
                [
                    (61003, "newer-tok", "https"),
                    (61002, "older-tok", "https"),
                    (61004, "unknown-tok", "https"),
                ],
            )

    def test_is_daemon_pid_alive_checks_psutil_process(self):
        import psutil

        with patch("psutil.Process") as mock_proc_cls:
            mock_proc_cls.return_value.name.return_value = "language_server.exe"
            self.assertTrue(self.provider._is_daemon_pid_alive(42, live_ls_pids={99}))

            mock_proc_cls.return_value.name.return_value = "python.exe"
            self.assertFalse(self.provider._is_daemon_pid_alive(42, live_ls_pids={99}))

            mock_proc_cls.side_effect = psutil.NoSuchProcess(42)
            self.assertFalse(self.provider._is_daemon_pid_alive(42, live_ls_pids={99}))

            mock_proc_cls.side_effect = psutil.AccessDenied(42)
            self.assertIsNone(self.provider._is_daemon_pid_alive(42, live_ls_pids={99}))

            self.assertTrue(self.provider._is_daemon_pid_alive(99, live_ls_pids={99}))

    def test_daemon_discovery_matches_log_port_across_multiple_live_daemons(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            hub_dir = fake_home / ".gemini" / "antigravity" / "daemon"
            ide_dir = fake_home / ".gemini" / "antigravity-ide" / "daemon"
            hub_dir.mkdir(parents=True)
            ide_dir.mkdir(parents=True)

            hub_file = hub_dir / "hub_64271.json"
            ide_file = ide_dir / "ls_abc.json"
            hub_file.write_text(
                json.dumps({"pid": 2001, "httpsPort": 64270, "httpPort": 64271, "csrfToken": "hub-tok"}),
                encoding="utf-8",
            )
            ide_file.write_text(
                json.dumps({"pid": 2002, "httpsPort": 59927, "httpPort": 59928, "csrfToken": "ide-tok"}),
                encoding="utf-8",
            )
            os.utime(hub_file, (1000, 1000))
            os.utime(ide_file, (2000, 2000))

            log_file = Path(tmp) / "main.log"
            log_file.write_text(
                "[info] Reloading all windows with URL: https://127.0.0.1:64270/\n",
                encoding="utf-8",
            )

            with (
                patch.object(Path, "home", return_value=fake_home),
                patch.object(self.provider, "_get_appdata_log_path", return_value=log_file),
                patch.object(
                    self.provider,
                    "_inspect_processes",
                    return_value=({2001, 2002}, [], [], [64270, 59927], None, True),
                ),
            ):
                endpoints = self.provider.discover_endpoints()
                ports, csrf = self.provider.discover_all_credentials()
                first_port, first_csrf = self.provider.discover_credentials()

            self.assertEqual(
                endpoints,
                [
                    (64270, "hub-tok", "https"),
                    (59927, "ide-tok", "https"),
                ],
            )
            self.assertEqual(ports, [64270])
            self.assertEqual(csrf, "hub-tok")
            self.assertEqual((first_port, first_csrf), (64270, "hub-tok"))

    def test_daemon_discovery_falls_back_to_http_when_https_absent_or_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon_dir = Path(tmp) / "daemon"
            daemon_dir.mkdir(parents=True)

            zero_https = daemon_dir / "hub_zero.json"
            no_https = daemon_dir / "hub_http.json"
            zero_https.write_text(
                json.dumps({"pid": 101, "httpsPort": 0, "httpPort": 64271, "csrfToken": "tok-zero"}),
                encoding="utf-8",
            )
            no_https.write_text(
                json.dumps({"pid": 102, "httpPort": 64272, "csrfToken": "tok-http"}),
                encoding="utf-8",
            )
            os.utime(zero_https, (2000, 2000))
            os.utime(no_https, (1000, 1000))

            endpoints = self.provider._discover_daemon_endpoints(
                [daemon_dir],
                live_ls_pids={101, 102},
            )
            self.assertEqual(
                endpoints,
                [
                    (64271, "tok-zero", "http"),
                    (64272, "tok-http", "http"),
                ],
            )

    def test_legacy_process_and_log_discovery_without_daemon_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_home.mkdir(parents=True)
            log_file = Path(tmp) / "main.log"
            log_file.write_text(
                "Local: https://127.0.0.1:51234/\n--csrf_token aaaa1111-bbbb-2222-cccc-333344445555\n",
                encoding="utf-8",
            )

            with (
                patch.object(Path, "home", return_value=fake_home),
                patch.object(self.provider, "_get_appdata_log_path", return_value=log_file),
                patch.object(
                    self.provider,
                    "_inspect_processes",
                    return_value=(
                        {501},
                        ["antigravity"],
                        [(51235, "11111111-2222-3333-4444-555555555555", "https")],
                        [51235, 51234],
                        "11111111-2222-3333-4444-555555555555",
                        True,
                    ),
                ),
                patch.object(self.provider, "_extract_csrf_via_cim") as mock_cim,
            ):
                endpoints = self.provider.discover_endpoints()
                mock_cim.assert_not_called()

            self.assertEqual(
                endpoints,
                [
                    (51234, "11111111-2222-3333-4444-555555555555", "https"),
                    (51235, "11111111-2222-3333-4444-555555555555", "https"),
                ],
            )

            # Log-only legacy fallback when process cmdline has no token and saw_cmdline=False
            with (
                patch.object(Path, "home", return_value=fake_home),
                patch.object(self.provider, "_get_appdata_log_path", return_value=log_file),
                patch.object(
                    self.provider,
                    "_inspect_processes",
                    return_value=(set(), [], [], [], None, False),
                ),
                patch.object(self.provider, "_extract_csrf_via_cim", return_value=None),
            ):
                endpoints_log = self.provider.discover_endpoints()

            self.assertEqual(
                endpoints_log,
                [(51234, "aaaa1111-bbbb-2222-cccc-333344445555", "https")],
            )

    def test_inspect_processes_parses_psutil_cmdline_and_ports(self):
        import psutil

        fake_proc = MagicMock()
        fake_proc.info = {"pid": 777, "name": "language_server.exe"}
        fake_proc.cmdline.return_value = [
            "language_server.exe",
            "--app_data_dir=custom_ag",
            "--csrf_token=legacy-123",
        ]
        fake_conn = SimpleNamespace(status=psutil.CONN_LISTEN, laddr=SimpleNamespace(port=55555))
        fake_proc.net_connections.return_value = [fake_conn]

        unrelated_proc = MagicMock()
        unrelated_proc.info = {"pid": 888, "name": "python.exe"}

        with patch("psutil.process_iter", return_value=[unrelated_proc, fake_proc]):
            live_pids, app_dirs, proc_eps, cand_ports, csrf, saw_cmdline = self.provider._inspect_processes()

        self.assertEqual(live_pids, {777})
        self.assertEqual(app_dirs, ["custom_ag"])
        self.assertEqual(proc_eps, [(55555, "legacy-123", "https")])
        self.assertEqual(cand_ports, [55555])
        self.assertEqual(csrf, "legacy-123")
        self.assertTrue(saw_cmdline)

    def test_fetch_usage_tries_multiple_endpoints_and_caches_winner(self):
        resp_401 = MagicMock(status_code=401)
        resp_200 = MagicMock(status_code=200)
        resp_200.json.return_value = self._sample_quota_payload()

        def fake_query(port, csrf, timeout=2.0, scheme="https"):
            if port == 60001:
                return resp_401
            if port == 60002:
                raise requests.exceptions.ConnectionError("refused")
            if port == 60003 and csrf == "good-tok" and scheme == "http":
                return resp_200
            raise AssertionError(f"Unexpected call {(port, csrf, scheme)}")

        with (
            patch.object(
                self.provider,
                "discover_endpoints",
                return_value=[
                    (60001, "bad-tok", "https"),
                    (60002, "refused-tok", "https"),
                    (60003, "good-tok", "http"),
                ],
            ) as mock_discover,
            patch.object(self.provider, "_query_quota", side_effect=fake_query) as mock_query,
        ):
            state1 = self.provider.fetch_usage()
            self.assertTrue(state1.is_connected)
            self.assertEqual(state1.status_message, "Connected (Port 60003)")
            self.assertEqual(len(state1.windows), 1)
            self.assertEqual(self.provider.cached_port, 60003)
            self.assertEqual(self.provider.cached_csrf, "good-tok")
            self.assertEqual(self.provider.cached_scheme, "http")
            self.assertEqual(mock_discover.call_count, 1)

            # Second poll uses cached endpoint without rediscovery
            state2 = self.provider.fetch_usage()
            self.assertTrue(state2.is_connected)
            self.assertEqual(mock_discover.call_count, 1)
            self.assertEqual(mock_query.call_count, 4)

    def test_fetch_usage_invalidates_stale_cache_on_error_and_non_200_and_recovers(self):
        resp_200 = MagicMock(status_code=200)
        resp_200.json.return_value = self._sample_quota_payload()
        resp_401 = MagicMock(status_code=401)
        resp_bad_json = MagicMock(status_code=200)
        resp_bad_json.json.side_effect = ValueError("bad json")

        # Case A: cached endpoint fails with RequestException
        self.provider.cached_port = 60001
        self.provider.cached_csrf = "old-tok"
        self.provider.cached_scheme = "https"

        def query_case_a(port, csrf, timeout=2.0, scheme="https"):
            if port == 60001:
                raise requests.exceptions.ReadTimeout("timed out")
            if port == 60002 and csrf == "new-tok":
                return resp_200
            raise AssertionError(f"Unexpected call {(port, csrf, scheme)}")

        with (
            patch.object(self.provider, "_query_quota", side_effect=query_case_a),
            patch.object(
                self.provider,
                "discover_endpoints",
                return_value=[(60002, "new-tok", "https")],
            ),
        ):
            state = self.provider.fetch_usage()
        self.assertTrue(state.is_connected)
        self.assertEqual(self.provider.cached_port, 60002)
        self.assertEqual(self.provider.cached_csrf, "new-tok")

        # Case B: cached endpoint returns 401 -> invalidates and recovers
        def query_case_b(port, csrf, timeout=2.0, scheme="https"):
            if port == 60002:
                return resp_401
            if port == 60003 and csrf == "new-tok-2":
                return resp_200
            raise AssertionError(f"Unexpected call {(port, csrf, scheme)}")

        with (
            patch.object(self.provider, "_query_quota", side_effect=query_case_b),
            patch.object(
                self.provider,
                "discover_endpoints",
                return_value=[(60003, "new-tok-2", "https")],
            ),
        ):
            state = self.provider.fetch_usage()
        self.assertTrue(state.is_connected)
        self.assertEqual(self.provider.cached_port, 60003)
        self.assertEqual(self.provider.cached_csrf, "new-tok-2")

        # Case C: cached endpoint returns 200 with invalid JSON -> invalidates and recovers
        def query_case_c(port, csrf, timeout=2.0, scheme="https"):
            if port == 60003 and csrf == "new-tok-2":
                return resp_bad_json
            if port == 60004 and csrf == "new-tok-3":
                return resp_200
            raise AssertionError(f"Unexpected call {(port, csrf, scheme)}")

        with (
            patch.object(self.provider, "_query_quota", side_effect=query_case_c),
            patch.object(
                self.provider,
                "discover_endpoints",
                return_value=[(60004, "new-tok-3", "https")],
            ),
        ):
            state = self.provider.fetch_usage()
        self.assertTrue(state.is_connected)
        self.assertEqual(self.provider.cached_port, 60004)
        self.assertEqual(self.provider.cached_csrf, "new-tok-3")


if __name__ == "__main__":
    unittest.main()
