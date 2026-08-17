# 声明：本代码仅供学习和研究目的使用。使用者应遵守以下原则：
# 1. 不得用于任何商业用途。
# 2. 使用时应遵守目标平台的使用条款和robots.txt规则。
# 3. 不得进行大规模爬取或对平台造成运营干扰。
# 4. 应合理控制请求频率，避免给目标平台带来不必要的负担。
# 5. 不得用于任何非法或不当的用途。
#
# 详细许可条款请参阅项目根目录下的LICENSE文件。
# 使用本代码即表示您同意遵守上述原则和LICENSE中的所有条款。


import os
import platform
import subprocess
import time
import socket
import signal
import json
import tempfile
import urllib.request
import shlex
from typing import Optional, List, Tuple
import asyncio
from pathlib import Path
from types import SimpleNamespace

try:
    import psutil
except ImportError:  # pragma: no cover - requirements.txt provides psutil
    psutil = None

from tools import utils


class CDPProfileBusyError(RuntimeError):
    """Raised when the project-owned browser profile cannot be acquired safely."""


class BrowserLauncher:
    """
    浏览器启动器，用于检测和启动用户的Chrome/Edge浏览器
    支持Windows和macOS系统
    """
    
    def __init__(self):
        self.system = platform.system()
        self.browser_process = None
        self.debug_port = None
        self.browser_stderr_path = None
        self.user_data_dir = None
        self._profile_lock_file = None
        self._profile_lock_path = None
        
    def detect_browser_paths(self) -> List[str]:
        """
        检测系统中可用的浏览器路径
        返回按优先级排序的浏览器路径列表
        """
        paths = []
        
        if self.system == "Windows":
            # Windows下的常见Chrome/Edge安装路径
            possible_paths = [
                # Chrome路径
                os.path.expandvars(r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe"),
                os.path.expandvars(r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
                # Edge路径
                os.path.expandvars(r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe"),
                os.path.expandvars(r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe"),
                # Chrome Beta/Dev/Canary
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome Beta\Application\chrome.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome Dev\Application\chrome.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome SxS\Application\chrome.exe"),
            ]
        elif self.system == "Darwin":  # macOS
            # macOS下的常见Chrome/Edge安装路径
            possible_paths = [
                # Chrome路径
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Google Chrome Beta.app/Contents/MacOS/Google Chrome Beta",
                "/Applications/Google Chrome Dev.app/Contents/MacOS/Google Chrome Dev",
                "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
                # Edge路径
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Microsoft Edge Beta.app/Contents/MacOS/Microsoft Edge Beta",
                "/Applications/Microsoft Edge Dev.app/Contents/MacOS/Microsoft Edge Dev",
                "/Applications/Microsoft Edge Canary.app/Contents/MacOS/Microsoft Edge Canary",
            ]
        else:
            # Linux等其他系统
            possible_paths = [
                "/usr/bin/google-chrome",
                "/usr/bin/google-chrome-stable",
                "/usr/bin/google-chrome-beta",
                "/usr/bin/google-chrome-unstable",
                "/usr/bin/chromium-browser",
                "/usr/bin/chromium",
                "/snap/bin/chromium",
                "/usr/bin/microsoft-edge",
                "/usr/bin/microsoft-edge-stable",
                "/usr/bin/microsoft-edge-beta",
                "/usr/bin/microsoft-edge-dev",
            ]
        
        # 检查路径是否存在且可执行
        for path in possible_paths:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                paths.append(path)
                
        return paths
    
    def find_available_port(self, start_port: int = 9222) -> int:
        """
        查找可用的端口
        """
        port = start_port
        while port < start_port + 100:  # 最多尝试100个端口
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(('localhost', port))
                    return port
            except OSError:
                port += 1
        
        raise RuntimeError(f"无法找到可用的端口，已尝试 {start_port} 到 {port-1}")
    
    def launch_browser(self, browser_path: str, debug_port: int, headless: bool = False,
                      user_data_dir: Optional[str] = None) -> subprocess.Popen:
        """
        启动浏览器进程
        """
        # 基本启动参数
        args = [
            browser_path,
            f"--remote-debugging-port={debug_port}",
            "--remote-debugging-address=127.0.0.1",  # 仅允许本机访问，减少防火墙/安全策略干扰
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-features=TranslateUI",
            "--disable-ipc-flooding-protection",
            "--disable-hang-monitor",
            "--disable-prompt-on-repost",
            "--disable-sync",
            "--disable-dev-shm-usage",  # 避免共享内存问题
            "--no-sandbox",  # 在CDP模式下关闭沙箱
            # 🔥 关键反检测参数
            "--disable-blink-features=AutomationControlled",  # 禁用自动化控制标记
            "--exclude-switches=enable-automation",  # 排除自动化开关
            "--disable-infobars",  # 禁用信息栏
        ]

        # 无头模式
        if headless:
            args.extend([
                "--headless=new",  # 使用新的headless模式
                "--disable-gpu",
            ])
        else:
            # 非无头模式的额外参数
            args.extend([
                "--start-maximized",  # 最大化窗口,更像真实用户
            ])
        
        # 用户数据目录
        if user_data_dir:
            user_data_dir = os.path.abspath(os.fspath(user_data_dir))
            args.append(f"--user-data-dir={user_data_dir}")
        self.user_data_dir = user_data_dir
        self.debug_port = debug_port
        
        utils.logger.info(f"[BrowserLauncher] 启动浏览器: {browser_path}")
        utils.logger.info(f"[BrowserLauncher] 调试端口: {debug_port}")
        utils.logger.info(f"[BrowserLauncher] 无头模式: {headless}")
        stderr_file = None
        
        try:
            stderr_fd, stderr_path = tempfile.mkstemp(
                prefix=f"mediacrawler_chrome_{debug_port}_",
                suffix=".stderr.log",
            )
            os.close(stderr_fd)
            self.browser_stderr_path = stderr_path
            stderr_file = open(stderr_path, "ab")
            utils.logger.info(f"[BrowserLauncher] Chrome stderr日志: {stderr_path}")

            # 在Windows上，使用CREATE_NEW_PROCESS_GROUP避免Ctrl+C影响子进程
            if self.system == "Windows":
                process = subprocess.Popen(
                    args,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                process = subprocess.Popen(
                    args,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    preexec_fn=os.setsid  # 创建新的进程组
                )

            self.browser_process = process
            return process
            
        except Exception as e:
            utils.logger.error(f"[BrowserLauncher] 启动浏览器失败: {e}")
            raise
        finally:
            if stderr_file:
                stderr_file.close()

    @staticmethod
    def _normalize_path(path: str) -> str:
        value = os.fspath(path).strip().strip('"')
        return os.path.normcase(os.path.realpath(os.path.abspath(value)))

    @staticmethod
    def _command_line(process) -> List[str]:
        try:
            info = getattr(process, "info", None)
            raw_command_line = info.get("cmdline") if isinstance(info, dict) else None
            if raw_command_line is None:
                raw_command_line = process.cmdline()
            if isinstance(raw_command_line, str):
                return [str(item) for item in shlex.split(raw_command_line, posix=False) if item]
            return [str(item) for item in raw_command_line if item]
        except (AttributeError, OSError, psutil.Error if psutil else OSError):
            return []

    def _is_cdp_process(self, process) -> bool:
        return any(
            item.startswith("--remote-debugging-port=")
            for item in self._command_line(process)
        )

    def _find_profile_processes(self, user_data_dir: str) -> List:
        """Find processes using this exact profile, without touching normal Chrome."""
        target = self._normalize_path(user_data_dir)
        matches = []
        if psutil is not None:
            try:
                processes = psutil.process_iter(["pid", "ppid", "name", "cmdline"])
            except (OSError, psutil.Error):
                return []
        else:
            processes = self._windows_process_snapshot()

        for process in processes:
            command_line = self._command_line(process)
            profile_args = [
                item.split("=", 1)[1]
                for item in command_line
                if item.startswith("--user-data-dir=") and "=" in item
            ]
            if any(self._normalize_path(item) == target for item in profile_args):
                matches.append(process)
        return matches

    def _windows_process_snapshot(self) -> List:
        """Fallback process snapshot when psutil is unavailable in the runtime."""
        if self.system != "Windows":
            return []
        query = (
            "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
            "Select-Object ProcessId,ParentProcessId,CommandLine | "
            "ConvertTo-Json -Compress"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", query],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            if result.returncode != 0 or not result.stdout.strip():
                return []
            payload = json.loads(result.stdout)
            if isinstance(payload, dict):
                payload = [payload]
            processes = []
            for item in payload:
                pid = item.get("ProcessId")
                if pid is None:
                    continue
                processes.append(
                    SimpleNamespace(
                        pid=int(pid),
                        _ppid=int(item.get("ParentProcessId") or 0),
                        info={"cmdline": item.get("CommandLine") or ""},
                    )
                )
            return processes
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            return []

    def _profile_process_roots(self, processes: List) -> List:
        pids = set()
        for process in processes:
            try:
                pids.add(int(process.pid))
            except (AttributeError, TypeError, ValueError):
                continue

        roots = []
        for process in processes:
            try:
                parent_pid = int(process.ppid())
            except (AttributeError, OSError, TypeError, ValueError):
                parent_pid = getattr(process, "_ppid", None)
            if parent_pid not in pids:
                roots.append(process)
        return roots or list(processes)

    @staticmethod
    def _process_pid(process) -> Optional[int]:
        try:
            return int(process.pid)
        except (AttributeError, TypeError, ValueError):
            return None

    @staticmethod
    def _process_parent_pid(process) -> Optional[int]:
        try:
            return int(process.ppid())
        except (AttributeError, OSError, TypeError, ValueError):
            try:
                return int(process._ppid)
            except (AttributeError, TypeError, ValueError):
                return None

    def _is_descendant_of(self, process, ancestor_pids: set[int], process_by_pid: dict) -> bool:
        parent_pid = self._process_parent_pid(process)
        visited = set()
        while parent_pid and parent_pid not in visited:
            if parent_pid in ancestor_pids:
                return True
            visited.add(parent_pid)
            parent = process_by_pid.get(parent_pid)
            if parent is None:
                return False
            parent_pid = self._process_parent_pid(parent)
        return False

    def _terminate_profile_processes(self, user_data_dir: str, processes: Optional[List] = None) -> List[int]:
        """Terminate only CDP processes carrying this exact project profile."""
        processes = list(processes or self._find_profile_processes(user_data_dir))
        cdp_processes = [process for process in processes if self._is_cdp_process(process)]
        terminated = []
        for process in self._profile_process_roots(cdp_processes):
            try:
                pid = int(process.pid)
            except (AttributeError, TypeError, ValueError):
                continue
            terminated.append(pid)
            if self.system == "Windows":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    check=False,
                )
            else:
                try:
                    process.terminate()
                    process.wait(timeout=5)
                except (AttributeError, OSError, subprocess.TimeoutExpired):
                    try:
                        process.kill()
                    except (AttributeError, OSError):
                        pass
        return terminated

    def prepare_profile(self, user_data_dir: str) -> None:
        """Acquire a profile after reconciling stale project-owned CDP processes."""
        profile = os.path.abspath(os.fspath(user_data_dir))
        self.user_data_dir = profile
        processes = self._find_profile_processes(profile)
        cdp_processes = [process for process in processes if self._is_cdp_process(process)]
        cdp_pids = {
            pid for pid in (self._process_pid(process) for process in cdp_processes)
            if pid is not None
        }
        process_by_pid = {
            pid: process
            for process in processes
            if (pid := self._process_pid(process)) is not None
        }
        non_cdp_processes = [
            process
            for process in processes
            if not self._is_cdp_process(process)
            and not self._is_descendant_of(process, cdp_pids, process_by_pid)
        ]
        if non_cdp_processes:
            pids = [str(getattr(process, "pid", "unknown")) for process in non_cdp_processes]
            raise CDPProfileBusyError(
                f"CDP 配置目录被非 CDP 浏览器占用: {profile} (pid={','.join(pids)})"
            )

        if processes:
            terminated = self._terminate_profile_processes(profile, processes)
            if terminated:
                utils.logger.info(
                    f"[BrowserLauncher] 已清理旧 CDP 进程树: profile={profile}, pids={terminated}"
                )

        remaining = self._find_profile_processes(profile)
        if remaining:
            pids = [str(getattr(process, "pid", "unknown")) for process in remaining]
            raise CDPProfileBusyError(
                f"CDP 配置目录仍被占用，无法启动: {profile} (pid={','.join(pids)})"
            )

    def acquire_profile_lock(self, user_data_dir: str) -> None:
        """Hold an OS-level lock so two crawler processes cannot share one profile."""
        if self._profile_lock_file:
            return

        profile = Path(user_data_dir).resolve()
        profile.parent.mkdir(parents=True, exist_ok=True)
        lock_path = profile.parent / f".{profile.name}.mediacrawler.lock"
        handle = open(lock_path, "a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if self.system == "Windows":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, IOError) as exc:
            handle.close()
            raise CDPProfileBusyError(
                f"CDP 配置目录存在并发任务，无法获取锁: {profile}"
            ) from exc

        self._profile_lock_file = handle
        self._profile_lock_path = lock_path

    def release_profile_lock(self) -> None:
        handle = self._profile_lock_file
        self._profile_lock_file = None
        self._profile_lock_path = None
        if not handle:
            return
        try:
            handle.seek(0)
            if self.system == "Windows":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except (OSError, IOError):
            pass
        finally:
            handle.close()
    
    def _read_stderr_tail(self, max_chars: int = 4000) -> str:
        """读取Chrome stderr日志尾部，用于诊断启动失败原因。"""
        if not self.browser_stderr_path:
            return ""
        try:
            with open(self.browser_stderr_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - max_chars))
                return f.read().decode("utf-8", errors="replace").strip()
        except Exception as e:
            return f"<无法读取stderr日志: {e}>"

    def _is_cdp_json_version_ready(self, debug_port: int) -> bool:
        """通过/json/version确认CDP服务真正可用。"""
        url = f"http://127.0.0.1:{debug_port}/json/version"
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                status = getattr(response, "status", None)
                if status is None and hasattr(response, "getcode"):
                    status = response.getcode()
                if status != 200:
                    return False
                data = json.loads(response.read().decode("utf-8", errors="replace"))
                return bool(data.get("webSocketDebuggerUrl"))
        except Exception:
            return False

    def wait_for_browser_ready(self, debug_port: int, timeout: int = 30,
                               process: Optional[subprocess.Popen] = None) -> bool:
        """
        等待浏览器准备就绪
        """
        utils.logger.info(
            f"[BrowserLauncher] 等待浏览器CDP /json/version 在端口 {debug_port} 上准备就绪..."
        )
        
        start_time = time.time()
        while time.time() - start_time < timeout:
            # On Windows, the process returned by Popen can exit cleanly after
            # handing the profile off to the real Chrome process. CDP is the
            # authoritative readiness signal in that case.
            if self._is_cdp_json_version_ready(debug_port):
                utils.logger.info(
                    f"[BrowserLauncher] 浏览器CDP /json/version 已在端口 {debug_port} 上准备就绪"
                )
                return True

            checked_process = process or self.browser_process
            if checked_process and checked_process.poll() is not None:
                exit_code = checked_process.poll()
                stderr_tail = self._read_stderr_tail()
                utils.logger.error(
                    f"[BrowserLauncher] 浏览器进程提前退出: pid={getattr(checked_process, 'pid', None)}, "
                    f"exit_code={exit_code}, stderr_tail={stderr_tail}"
                )
                if exit_code == 21 and self.user_data_dir:
                    raise CDPProfileBusyError(
                        f"Chrome 拒绝打开被占用的 CDP 配置目录: {self.user_data_dir}"
                    )
                if exit_code != 0:
                    return False
            
            time.sleep(0.5)
        
        stderr_tail = self._read_stderr_tail()
        utils.logger.error(
            f"[BrowserLauncher] 浏览器在 {timeout} 秒内未能准备就绪，"
            f"stderr_tail={stderr_tail}"
        )
        return False
    
    def get_browser_info(self, browser_path: str) -> Tuple[str, str]:
        """
        获取浏览器信息（名称和版本）
        """
        try:
            if "chrome" in browser_path.lower():
                name = "Google Chrome"
            elif "edge" in browser_path.lower() or "msedge" in browser_path.lower():
                name = "Microsoft Edge"
            elif "chromium" in browser_path.lower():
                name = "Chromium"
            else:
                name = "Unknown Browser"
            
            # 尝试获取版本信息
            try:
                result = subprocess.run([browser_path, "--version"], 
                                      capture_output=True, text=True, timeout=5)
                version = result.stdout.strip() if result.stdout else "Unknown Version"
            except:
                version = "Unknown Version"
            
            return name, version
            
        except Exception:
            return "Unknown Browser", "Unknown Version"
    
    def cleanup(self):
        """
        清理资源，关闭浏览器进程
        """
        if not self.browser_process and not self.user_data_dir:
            self.release_profile_lock()
            return

        process = self.browser_process

        try:
            if self.user_data_dir:
                matching_processes = self._find_profile_processes(self.user_data_dir)
                if matching_processes:
                    terminated = self._terminate_profile_processes(
                        self.user_data_dir, matching_processes
                    )
                    if terminated:
                        utils.logger.info(
                            f"[BrowserLauncher] 已清理配置目录进程树: pids={terminated}"
                        )

            if not process:
                return

            if process.poll() is not None:
                utils.logger.info(
                    "[BrowserLauncher] 启动进程已退出，已检查并清理其 Chrome 子进程"
                )
                return

            utils.logger.info("[BrowserLauncher] 正在关闭浏览器进程...")

            if self.system == "Windows":
                # 先尝试正常终止
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    utils.logger.warning("[BrowserLauncher] 正常终止超时，使用taskkill强制结束")
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                        capture_output=True,
                        check=False,
                    )
                    process.wait(timeout=5)
            else:
                pgid = os.getpgid(process.pid)
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except ProcessLookupError:
                    utils.logger.info("[BrowserLauncher] 浏览器进程组不存在，可能已退出")
                else:
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        utils.logger.warning("[BrowserLauncher] 优雅关闭超时，发送SIGKILL")
                        os.killpg(pgid, signal.SIGKILL)
                        process.wait(timeout=5)

            utils.logger.info("[BrowserLauncher] 浏览器进程已关闭")
        except Exception as e:
            utils.logger.warning(f"[BrowserLauncher] 关闭浏览器进程时出错: {e}")
        finally:
            self.browser_process = None
            self.user_data_dir = None
            self.release_profile_lock()
