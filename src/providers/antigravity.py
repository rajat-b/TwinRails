"""
Google Antigravity (Gemini & 3P) Provider.
Auto-discovers the local language server port and CSRF token without any user configuration.
"""

import os
import re
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, Tuple, List
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from .base import BaseProvider
from ..core.models import ProviderUsageState, UsageWindow
from ..ui.theme import GEMINI_BLUE


class AntigravityProvider(BaseProvider):
    provider_id = "antigravity"
    name = "Antigravity (Gemini)"
    icon_symbol = "✦"
    brand_color = GEMINI_BLUE

    def __init__(self):
        self.cached_port: Optional[int] = None
        self.cached_csrf: Optional[str] = None
        self.cached_scheme: str = "https"
        self.last_port: Optional[int] = None

    def _get_appdata_log_path(self) -> Path:
        appdata = os.environ.get("APPDATA", "")
        return Path(appdata) / "Antigravity" / "logs" / "main.log"

    def _get_daemon_dirs(self, extra_app_data_dirs: Optional[List[str]] = None) -> List[Path]:
        """Return candidate Antigravity daemon discovery directories in priority order."""
        gemini_dir = Path.home() / ".gemini"
        candidates: List[Path] = [
            gemini_dir / "antigravity" / "daemon",
            gemini_dir / "antigravity-ide" / "daemon",
            gemini_dir / "antigravity-cli" / "daemon",
        ]
        for entry in (extra_app_data_dirs or []):
            cleaned = (entry or "").strip()
            if not cleaned:
                continue
            p = Path(cleaned)
            candidates.append((p / "daemon") if p.is_absolute() else (gemini_dir / p / "daemon"))

        deduped: List[Path] = []
        seen = set()
        for path in candidates:
            norm = os.path.normcase(os.path.normpath(str(path)))
            if norm not in seen:
                seen.add(norm)
                deduped.append(path)
        return deduped

    def _read_main_log(self) -> Tuple[Optional[int], Optional[str]]:
        """Read the tail of main.log for the active local URL port and any legacy CSRF token."""
        log_port = None
        log_csrf = None
        log_path = self._get_appdata_log_path()
        if log_path.exists():
            try:
                with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                    f.seek(0, os.SEEK_END)
                    size = f.tell()
                    f.seek(max(0, size - 65536))
                    content = f.read()

                ports = re.findall(r"Reloading all windows with URL:\s*https://127\.0\.0\.1:(\d+)/", content)
                if not ports:
                    ports = re.findall(r"Local:\s*https://127\.0\.0\.1:(\d+)/", content)
                if ports:
                    log_port = int(ports[-1])

                tokens = re.findall(r"--csrf_token(?:\s+|=)([a-f0-9\-]+)", content)
                if tokens:
                    log_csrf = tokens[-1]
            except Exception as e:
                print(f"[AntigravityProvider] Log inspection error: {e}")
        return log_port, log_csrf

    def _extract_csrf_via_cim(self) -> Optional[str]:
        """Windows fallback to read legacy --csrf_token from language_server command lines via CIM."""
        if os.name != "nt":
            return None
        try:
            import subprocess
            out = subprocess.check_output(
                [
                    "powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name LIKE '%language_server%'\" | Select-Object -ExpandProperty CommandLine"
                ],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                text=True,
                timeout=2.0
            )
            match = re.search(r"--csrf_token(?:\s+|=)([a-f0-9\-]+)", out)
            if match:
                return match.group(1)
        except Exception:
            pass
        return None

    def _inspect_processes(
        self,
    ) -> Tuple[Optional[set], List[str], List[Tuple[int, str, str]], List[int], Optional[str], bool]:
        """Inspect running language_server processes via psutil.

        Returns (live_ls_pids, app_data_dirs, proc_endpoints, candidate_ports, legacy_csrf, saw_cmdline).
        """
        try:
            import psutil
        except ImportError:
            return None, [], [], [], None, False

        live_ls_pids = set()
        app_data_dirs: List[str] = []
        proc_endpoints: List[Tuple[int, str, str]] = []
        candidate_ports: List[int] = []
        legacy_csrf: Optional[str] = None
        saw_cmdline = False

        for proc in psutil.process_iter(['pid', 'name']):
            try:
                name = (proc.info.get('name') or '').lower()
                if 'language_server' not in name:
                    continue
                pid = proc.info.get('pid')
                if isinstance(pid, int) and not isinstance(pid, bool):
                    live_ls_pids.add(pid)

                try:
                    cmdline = proc.cmdline() or []
                    if cmdline:
                        saw_cmdline = True

                    proc_csrf = None
                    for i, arg in enumerate(cmdline):
                        if arg == '--csrf_token' and i + 1 < len(cmdline):
                            proc_csrf = cmdline[i + 1]
                        elif arg.startswith('--csrf_token='):
                            proc_csrf = arg.split('=', 1)[1]
                        elif arg == '--app_data_dir' and i + 1 < len(cmdline):
                            app_dir = cmdline[i + 1].strip()
                            if app_dir and app_dir not in app_data_dirs:
                                app_data_dirs.append(app_dir)
                        elif arg.startswith('--app_data_dir='):
                            app_dir = arg.split('=', 1)[1].strip()
                            if app_dir and app_dir not in app_data_dirs:
                                app_data_dirs.append(app_dir)

                    proc_ports: List[int] = []
                    try:
                        for conn in proc.net_connections(kind='tcp'):
                            if conn.status == psutil.CONN_LISTEN and conn.laddr:
                                port = conn.laddr.port
                                if port not in proc_ports:
                                    proc_ports.append(port)
                                if port not in candidate_ports:
                                    candidate_ports.append(port)
                    except Exception:
                        pass

                    if proc_csrf:
                        if legacy_csrf is None:
                            legacy_csrf = proc_csrf
                        for port in proc_ports:
                            proc_endpoints.append((port, proc_csrf, "https"))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        return live_ls_pids, app_data_dirs, proc_endpoints, candidate_ports, legacy_csrf, saw_cmdline

    def _is_daemon_pid_alive(self, pid: int, live_ls_pids: Optional[set] = None) -> Optional[bool]:
        """Return True if pid is a live language_server, False if dead/unrelated, None if unknown."""
        if live_ls_pids is not None:
            if pid in live_ls_pids:
                return True
            try:
                import psutil
                proc = psutil.Process(pid)
                return 'language_server' in (proc.name() or '').lower()
            except Exception as e:
                name = type(e).__name__
                if name in ('NoSuchProcess', 'ZombieProcess'):
                    return False
                return None

        if os.name == 'nt':
            try:
                import ctypes
                from ctypes import wintypes
                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                STILL_ACTIVE = 259
                ERROR_INVALID_PARAMETER = 87
                kernel32 = ctypes.windll.kernel32
                handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not handle:
                    if kernel32.GetLastError() == ERROR_INVALID_PARAMETER:
                        return False
                    return None
                try:
                    exit_code = wintypes.DWORD()
                    if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                        if exit_code.value != STILL_ACTIVE:
                            return False
                finally:
                    kernel32.CloseHandle(handle)
                return None
            except Exception:
                return None

        try:
            os.kill(pid, 0)
            return None
        except ProcessLookupError:
            return False
        except OSError:
            return None

    def _discover_daemon_endpoints(
        self,
        daemon_dirs: List[Path],
        log_port: Optional[int] = None,
        live_ls_pids: Optional[set] = None,
    ) -> List[Tuple[int, str, str]]:
        """Read Antigravity daemon JSON files and return live (port, csrf, scheme) endpoints."""
        def _valid_port(val) -> Optional[int]:
            if isinstance(val, int) and not isinstance(val, bool) and 1 <= val <= 65535:
                return val
            return None

        candidates = []
        for daemon_dir in daemon_dirs:
            try:
                if not daemon_dir.exists() or not daemon_dir.is_dir():
                    continue
                json_files = list(daemon_dir.glob("*.json"))
            except OSError:
                continue

            for json_path in json_files:
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except (OSError, ValueError, TypeError):
                    continue

                if not isinstance(data, dict):
                    continue

                csrf_raw = data.get("csrfToken") or data.get("csrf_token")
                if not isinstance(csrf_raw, str) or not csrf_raw.strip():
                    continue
                csrf = csrf_raw.strip()

                https_port = _valid_port(data.get("httpsPort")) or _valid_port(data.get("https_port"))
                http_port = _valid_port(data.get("httpPort")) or _valid_port(data.get("http_port"))
                if https_port is not None:
                    port, scheme = https_port, "https"
                elif http_port is not None:
                    port, scheme = http_port, "http"
                else:
                    continue

                pid = data.get("pid")
                if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                    alive = self._is_daemon_pid_alive(pid, live_ls_pids)
                    if alive is False:
                        continue
                else:
                    alive = None

                try:
                    mtime = json_path.stat().st_mtime
                except OSError:
                    mtime = 0.0

                priority = (
                    1 if (log_port and port == log_port) else 0,
                    1 if alive is True else 0,
                    mtime,
                )
                candidates.append((priority, (port, csrf, scheme)))

        candidates.sort(key=lambda item: item[0], reverse=True)
        endpoints: List[Tuple[int, str, str]] = []
        seen = set()
        for _, endpoint in candidates:
            if endpoint not in seen:
                seen.add(endpoint)
                endpoints.append(endpoint)
        return endpoints

    def _extract_csrf_from_process(self) -> Tuple[Optional[str], List[int]]:
        """Inspect running language_server process to extract legacy --csrf_token
        and any listening TCP ports.
        """
        _, _, _, candidate_ports, csrf, saw_cmdline = self._inspect_processes()

        # Windows fallback: query via CIM if psutil didn't inspect any language_server cmdline
        if not csrf and os.name == 'nt' and not saw_cmdline:
            csrf = self._extract_csrf_via_cim()

        return csrf, candidate_ports

    def discover_endpoints(self) -> List[Tuple[int, str, str]]:
        """Discover candidate (port, csrf_token, scheme) endpoints from daemon files, process cmdlines, and logs."""
        log_port, log_csrf = self._read_main_log()
        live_ls_pids, app_data_dirs, proc_endpoints, proc_ports, proc_csrf, saw_cmdline = self._inspect_processes()
        daemon_endpoints = self._discover_daemon_endpoints(
            self._get_daemon_dirs(app_data_dirs),
            log_port=log_port,
            live_ls_pids=live_ls_pids,
        )

        if not daemon_endpoints and not proc_csrf and os.name == 'nt' and not saw_cmdline:
            proc_csrf = self._extract_csrf_via_cim()

        combined: List[Tuple[int, str, str]] = []
        seen = set()

        def _add(ep: Tuple[int, str, str]):
            if ep not in seen:
                seen.add(ep)
                combined.append(ep)

        for ep in daemon_endpoints:
            _add(ep)

        legacy_csrf = proc_csrf or log_csrf
        if legacy_csrf:
            ordered_legacy_ports: List[int] = []
            if log_port:
                ordered_legacy_ports.append(log_port)
            for cp in proc_ports:
                if cp not in ordered_legacy_ports:
                    ordered_legacy_ports.append(cp)

            if log_port:
                _add((log_port, legacy_csrf, "https"))
            for ep in proc_endpoints:
                _add(ep)
            for port in ordered_legacy_ports:
                _add((port, legacy_csrf, "https"))
        else:
            for ep in proc_endpoints:
                _add(ep)

        return combined

    def discover_all_credentials(self) -> Tuple[List[int], Optional[str]]:
        """Discover candidate ports and active CSRF token across daemon files, process cmdline, and logs."""
        endpoints = self.discover_endpoints()
        if not endpoints:
            return [], None
        primary_csrf = endpoints[0][1]
        ports = [port for port, csrf, _ in endpoints if csrf == primary_csrf]
        return ports, primary_csrf

    def discover_credentials(self) -> Tuple[Optional[int], Optional[str]]:
        ports, csrf = self.discover_all_credentials()
        return (ports[0] if ports else None), csrf

    def _query_quota(self, port: int, csrf: str, timeout: float = 2.0, scheme: str = "https") -> requests.Response:
        url = f"{scheme}://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
        headers = {
            "Content-Type": "application/json",
            "x-codeium-csrf-token": csrf,
            "Connect-Protocol-Version": "1",
        }
        return requests.post(url, headers=headers, json={}, verify=False, timeout=timeout)

    def fetch_usage(self, demo_mode: bool = False) -> ProviderUsageState:
        now = datetime.now(timezone.utc)
        if demo_mode:
            return self._generate_demo_state()

        # 1. Fast path: try cached credentials
        if self.cached_port and self.cached_csrf:
            try:
                resp = self._query_quota(
                    self.cached_port,
                    self.cached_csrf,
                    timeout=2.0,
                    scheme=self.cached_scheme,
                )
                if resp.status_code == 200:
                    windows = self._parse_response(resp.json())
                    self.last_port = self.cached_port
                    return ProviderUsageState(
                        provider_id=self.provider_id,
                        provider_name=self.name,
                        icon_symbol=self.icon_symbol,
                        brand_color=self.brand_color,
                        windows=windows,
                        is_connected=True,
                        status_message=f"Connected (Port {self.cached_port})",
                        last_updated=now
                    )
            except (requests.exceptions.RequestException, ValueError):
                pass
            # Stale token or wrong port -> invalidate cache and rediscover
            self.cached_port = None
            self.cached_csrf = None
            self.cached_scheme = "https"

        # 2. Rediscover credentials
        endpoints = self.discover_endpoints()
        if not endpoints:
            return ProviderUsageState(
                provider_id=self.provider_id,
                provider_name=self.name,
                icon_symbol=self.icon_symbol,
                brand_color=self.brand_color,
                windows=[],
                is_connected=False,
                error_message="Antigravity language server not running. (Open Antigravity)",
                status_message="Waiting for Antigravity...",
                last_updated=now
            )

        last_error = None
        for port, csrf, scheme in endpoints:
            try:
                resp = self._query_quota(port, csrf, timeout=2.0, scheme=scheme)
                if resp.status_code == 200:
                    windows = self._parse_response(resp.json())
                    self.cached_port = port
                    self.cached_csrf = csrf
                    self.cached_scheme = scheme
                    self.last_port = port
                    return ProviderUsageState(
                        provider_id=self.provider_id,
                        provider_name=self.name,
                        icon_symbol=self.icon_symbol,
                        brand_color=self.brand_color,
                        windows=windows,
                        is_connected=True,
                        status_message=f"Connected (Port {port})",
                        last_updated=now
                    )
                elif resp.status_code == 401:
                    last_error = "HTTP 401 (Authentication failed)"
                else:
                    last_error = f"HTTP {resp.status_code}"
            except requests.exceptions.SSLError:
                # Ignore non-HTTPS ports (e.g. internal HTTP UI ports)
                continue
            except requests.exceptions.ConnectionError:
                last_error = "Could not connect to Antigravity (Connection refused)."
            except Exception as e:
                last_error = str(e)

        error_msg = last_error or "Could not connect to Antigravity."
        status_msg = (
            "Antigravity is offline"
            if "Connection refused" in error_msg
            else "Authentication error"
            if "401" in error_msg
            else f"Error: {error_msg}"
        )
        return ProviderUsageState(
            provider_id=self.provider_id,
            provider_name=self.name,
            icon_symbol=self.icon_symbol,
            brand_color=self.brand_color,
            windows=[],
            is_connected=False,
            error_message=error_msg,
            status_message=status_msg,
            last_updated=now
        )

    @staticmethod
    def _classify_bucket(group_name: str, raw_id: str, display_name: str, is_5h: bool) -> Tuple[str, str]:
        """Map an Antigravity quota bucket to a stable (key, label) pair.

        Standard groups ("Gemini Models" and "Claude and GPT models") keep their
        established keys; model-specific groups such as "Gemini 4 Argon" derive
        their key and label dynamically from the group/bucket displayName so
        they do not collide with the general Gemini buckets.
        """
        g_clean = (group_name or "").strip()
        g_lower = g_clean.lower()
        d_clean = (display_name or "").strip()

        if "claude" in g_lower or "gpt" in g_lower or "3p" in g_lower or raw_id.startswith("3p"):
            key = "3p_5h" if is_5h else "3p_weekly"
            label = "Claude & GPT · 5-Hour" if is_5h else "Claude & GPT · Weekly"
            return key, label

        model_title = ""
        if g_clean and g_lower not in ("gemini", "gemini models", "models"):
            model_title = g_clean
        else:
            stripped_display = re.sub(
                r"(?i)\b(?:five[\s-]*hour|5[\s-]*hour|5h|weekly|limit|remaining)\b",
                "",
                d_clean,
            )
            stripped_display = re.sub(r"\s+", " ", stripped_display).strip(" -·")
            if stripped_display and stripped_display.lower() not in ("gemini", "gemini models", "models"):
                model_title = stripped_display
            elif raw_id and raw_id not in ("gemini-5h", "gemini-weekly", "gemini_5h", "gemini_weekly", "5h", "weekly"):
                stripped_id = re.sub(r"(?i)[-_]*(?:5h|weekly|limit|remaining)\b", "", raw_id).strip("-_")
                if stripped_id and stripped_id.lower() not in ("gemini", "gemini_models", "gemini-models"):
                    model_title = stripped_id.replace("-", " ").replace("_", " ").title()

        if model_title:
            slug = re.sub(r"[^a-z0-9]+", "_", model_title.lower()).strip("_")
            if not slug.startswith("gemini"):
                slug = f"gemini_{slug}"
            period_key = "5h" if is_5h else "weekly"
            period_label = "5-Hour" if is_5h else "Weekly"
            return f"{slug}_{period_key}", f"{model_title} · {period_label}"

        key = "gemini_5h" if is_5h else "gemini_weekly"
        label = "Gemini · 5-Hour" if is_5h else "Gemini · Weekly"
        return key, label

    def _parse_response(self, data: dict) -> List[UsageWindow]:
        windows: List[UsageWindow] = []
        groups = data.get("response", {}).get("groups", [])

        for group in groups:
            group_name = group.get("displayName", "")
            buckets = group.get("buckets", [])

            for bucket in buckets:
                raw_id = bucket.get("bucketId", "").lower()
                display_name = bucket.get("displayName", "")
                window_type = bucket.get("window", "").lower()
                rem_frac = float(bucket.get("remainingFraction", 1.0))
                rem_frac = max(0.0, min(1.0, rem_frac))

                is_5h = (
                    "5h" in window_type
                    or "5h" in raw_id
                    or "five" in display_name.lower()
                    or "5-hour" in display_name.lower()
                    or "5 hour" in display_name.lower()
                )
                key, label = self._classify_bucket(group_name, raw_id, display_name, is_5h)

                window_hours = 5 if is_5h else 168
                utilization = round((1.0 - rem_frac) * 100.0, 1)

                reset_time_str = bucket.get("resetTime", "")
                resets_at = None
                if reset_time_str:
                    try:
                        resets_at = datetime.fromisoformat(reset_time_str.replace("Z", "+00:00"))
                    except Exception:
                        pass

                w = UsageWindow(
                    key=key,
                    label=label,
                    provider_id=self.provider_id,
                    icon_symbol=self.icon_symbol,
                    brand_color=self.brand_color,
                    utilization=utilization,
                    resets_at=resets_at,
                    window_hours=window_hours
                )
                windows.append(w)

        order = {"gemini_5h": 0, "gemini_weekly": 1, "3p_5h": 2, "3p_weekly": 3}
        windows.sort(key=lambda w: (order.get(w.key, 99), 0 if w.window_hours == 5 else 1, w.key))
        return windows

    def _generate_demo_state(self) -> ProviderUsageState:
        now = datetime.now(timezone.utc)
        w1 = UsageWindow(
            key="gemini_5h",
            label="Gemini · 5-Hour Limit",
            provider_id=self.provider_id,
            icon_symbol=self.icon_symbol,
            brand_color=self.brand_color,
            utilization=14.3,
            resets_at=now + timedelta(hours=4, minutes=18),
            window_hours=5
        )
        w2 = UsageWindow(
            key="gemini_weekly",
            label="Gemini · Weekly Limit",
            provider_id=self.provider_id,
            icon_symbol=self.icon_symbol,
            brand_color=self.brand_color,
            utilization=2.4,
            resets_at=now + timedelta(days=6, hours=23),
            window_hours=168
        )
        w3 = UsageWindow(
            key="gemini_4_argon_weekly",
            label="Gemini 4 Argon · Weekly",
            provider_id=self.provider_id,
            icon_symbol=self.icon_symbol,
            brand_color=self.brand_color,
            utilization=3.0,
            resets_at=now + timedelta(days=6, hours=23),
            window_hours=168
        )
        return ProviderUsageState(
            provider_id=self.provider_id,
            provider_name=self.name,
            icon_symbol=self.icon_symbol,
            brand_color=self.brand_color,
            windows=[w1, w2, w3],
            is_connected=True,
            is_demo=True,
            status_message="Demo Mode",
            last_updated=now
        )
