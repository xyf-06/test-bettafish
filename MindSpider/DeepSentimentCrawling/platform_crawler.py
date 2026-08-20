#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DeepSentimentCrawling模块 - 平台爬虫管理器
负责配置和调用MediaCrawler进行多平台爬取
"""

import os
import sys
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional
import json
from loguru import logger
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

# 添加项目根目录到路径
project_root = Path(__file__).parent.parent
sys.path.append(str(project_root))

try:
    import config
except ImportError:
    raise ImportError("无法导入config.py配置文件")


PLATFORM_EVIDENCE_TABLES = {
    "wb": ("weibo_note", "weibo_note_comment", "note_id"),
    "zhihu": ("zhihu_content", "zhihu_comment", "content_id"),
    "bili": ("bilibili_video", "bilibili_video_comment", "video_id"),
    "xhs": ("xhs_note", "xhs_note_comment", "note_id"),
    "dy": ("douyin_aweme", "douyin_aweme_comment", "aweme_id"),
    "ks": ("kuaishou_video", "kuaishou_video_comment", "video_id"),
    "tieba": ("tieba_note", "tieba_comment", "note_id"),
}


def _hidden_subprocess_kwargs() -> Dict:
    """Return subprocess options that prevent transient console windows on Windows."""
    if os.name != "nt":
        return {}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0
    return {
        "creationflags": subprocess.CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }


def _terminate_process_tree(process: subprocess.Popen) -> None:
    """Terminate a crawler process and every browser child it created."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_hidden_subprocess_kwargs(),
            )
            return
        except OSError:
            pass

    try:
        process.kill()
    except OSError:
        pass


def _run_platform_process(cmd: List[str], *, cwd: Path, timeout: int,
                          stdout, stderr, text: bool, **kwargs) -> subprocess.CompletedProcess:
    """Run one MediaCrawler command and clean up all descendants on timeout."""
    process = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=stdout,
        stderr=stderr,
        text=text,
        **kwargs,
    )
    try:
        returncode = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _terminate_process_tree(process)
        raise
    return subprocess.CompletedProcess(cmd, returncode)


def _redact_command(cmd: List[str]) -> List[str]:
    """Return a command copy safe for logs by hiding sensitive argument values."""
    redacted = []
    hide_next = False
    for item in cmd:
        if hide_next:
            redacted.append("<redacted>")
            hide_next = False
            continue
        redacted.append(str(item))
        if item == "--cookies":
            hide_next = True
    return redacted


class PlatformCrawler:
    """平台爬虫管理器"""
    
    def __init__(self):
        """初始化平台爬虫管理器"""
        self.mediacrawler_path = Path(__file__).parent / "MediaCrawler"
        self.supported_platforms = ['xhs', 'dy', 'ks', 'bili', 'wb', 'tieba', 'zhihu']
        self.crawl_stats = {}
        
        # 确保MediaCrawler目录存在
        if not self.mediacrawler_path.exists():
            raise FileNotFoundError(f"MediaCrawler目录不存在: {self.mediacrawler_path}")
        
        logger.info(f"初始化平台爬虫管理器，MediaCrawler路径: {self.mediacrawler_path}")
    
    def configure_mediacrawler_db(self):
        """配置MediaCrawler使用我们的数据库（MySQL或PostgreSQL）"""
        try:
            # 判断数据库类型
            db_dialect = (config.settings.DB_DIALECT or "mysql").lower()
            is_postgresql = db_dialect in ("postgresql", "postgres")
            
            # 修改MediaCrawler的数据库配置
            db_config_path = self.mediacrawler_path / "config" / "db_config.py"
            
            # 读取原始配置
            with open(db_config_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # PostgreSQL配置值：如果使用PostgreSQL则使用MindSpider配置，否则使用默认值或环境变量
            pg_password = config.settings.DB_PASSWORD if is_postgresql else "bettafish"
            pg_user = config.settings.DB_USER if is_postgresql else "bettafish"
            pg_host = config.settings.DB_HOST if is_postgresql else "127.0.0.1"
            pg_port = config.settings.DB_PORT if is_postgresql else 5432
            pg_db_name = config.settings.DB_NAME if is_postgresql else "bettafish"
            
            # 替换数据库配置 - 使用MindSpider的数据库配置
            new_config = f'''# 声明：本代码仅供学习和研究目的使用。使用者应遵守以下原则：  
# 1. 不得用于任何商业用途。  
# 2. 使用时应遵守目标平台的使用条款和robots.txt规则。  
# 3. 不得进行大规模爬取或对平台造成运营干扰。  
# 4. 应合理控制请求频率，避免给目标平台带来不必要的负担。   
# 5. 不得用于任何非法或不当的用途。
#   
# 详细许可条款请参阅项目根目录下的LICENSE文件。  
# 使用本代码即表示您同意遵守上述原则和LICENSE中的所有条款。  


import os

# mysql config - 使用MindSpider的数据库配置
MYSQL_DB_PWD = "{config.settings.DB_PASSWORD}"
MYSQL_DB_USER = "{config.settings.DB_USER}"
MYSQL_DB_HOST = "{config.settings.DB_HOST}"
MYSQL_DB_PORT = {config.settings.DB_PORT}
MYSQL_DB_NAME = "{config.settings.DB_NAME}"

mysql_db_config = {{
    "user": MYSQL_DB_USER,
    "password": MYSQL_DB_PWD,
    "host": MYSQL_DB_HOST,
    "port": MYSQL_DB_PORT,
    "db_name": MYSQL_DB_NAME,
}}


# redis config
REDIS_DB_HOST = "127.0.0.1"  # your redis host
REDIS_DB_PWD = os.getenv("REDIS_DB_PWD", "123456")  # your redis password
REDIS_DB_PORT = os.getenv("REDIS_DB_PORT", 6379)  # your redis port
REDIS_DB_NUM = os.getenv("REDIS_DB_NUM", 0)  # your redis db num

# cache type
CACHE_TYPE_REDIS = "redis"
CACHE_TYPE_MEMORY = "memory"

# sqlite config
SQLITE_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "database", "sqlite_tables.db")

sqlite_db_config = {{
    "db_path": SQLITE_DB_PATH
}}

# postgresql config - 使用MindSpider的数据库配置（如果DB_DIALECT是postgresql）或环境变量
POSTGRESQL_DB_PWD = os.getenv("POSTGRESQL_DB_PWD", "{pg_password}")
POSTGRESQL_DB_USER = os.getenv("POSTGRESQL_DB_USER", "{pg_user}")
POSTGRESQL_DB_HOST = os.getenv("POSTGRESQL_DB_HOST", "{pg_host}")
POSTGRESQL_DB_PORT = os.getenv("POSTGRESQL_DB_PORT", "{pg_port}")
POSTGRESQL_DB_NAME = os.getenv("POSTGRESQL_DB_NAME", "{pg_db_name}")

postgresql_db_config = {{
    "user": POSTGRESQL_DB_USER,
    "password": POSTGRESQL_DB_PWD,
    "host": POSTGRESQL_DB_HOST,
    "port": POSTGRESQL_DB_PORT,
    "db_name": POSTGRESQL_DB_NAME,
}}

'''
            
            # 写入新配置
            with open(db_config_path, 'w', encoding='utf-8') as f:
                f.write(new_config)
            
            db_type = "PostgreSQL" if is_postgresql else "MySQL"
            logger.info(f"已配置MediaCrawler使用MindSpider {db_type}数据库")
            return True
            
        except Exception as e:
            logger.exception(f"配置MediaCrawler数据库失败: {e}")
            return False
    
    def create_base_config(self, platform: str, keywords: List[str], 
                          crawler_type: str = "search", max_notes: int = 50,
                          headless: bool = True) -> bool:
        """
        创建MediaCrawler的基础配置
        
        Args:
            platform: 平台名称
            keywords: 关键词列表
            crawler_type: 爬取类型
            max_notes: 最大爬取数量
        
        Returns:
            是否配置成功
        """
        try:
            # 判断数据库类型，确定 SAVE_DATA_OPTION
            db_dialect = (config.settings.DB_DIALECT or "mysql").lower()
            is_postgresql = db_dialect in ("postgresql", "postgres")
            save_data_option = "postgresql" if is_postgresql else "db"
            
            base_config_path = self.mediacrawler_path / "config" / "base_config.py"
            
            # 将关键词列表转换为逗号分隔的字符串
            keywords_str = ",".join(keywords)
            
            # 读取原始配置文件
            with open(base_config_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # 修改关键配置项
            lines = content.split('\n')
            new_lines = []
            
            for line in lines:
                if line.startswith('PLATFORM = '):
                    new_lines.append(f'PLATFORM = "{platform}"  # 平台，xhs | dy | ks | bili | wb | tieba | zhihu')
                elif line.startswith('KEYWORDS = '):
                    new_lines.append(f'KEYWORDS = "{keywords_str}"  # 关键词搜索配置，以英文逗号分隔')
                elif line.startswith('CRAWLER_TYPE = '):
                    new_lines.append(f'CRAWLER_TYPE = "{crawler_type}"  # 爬取类型，search(关键词搜索) | detail(帖子详情)| creator(创作者主页数据)')
                elif line.startswith('SAVE_DATA_OPTION = '):
                    new_lines.append(f'SAVE_DATA_OPTION = "{save_data_option}"  # csv or db or json or sqlite or postgresql')
                elif line.startswith('CRAWLER_MAX_NOTES_COUNT = '):
                    new_lines.append(f'CRAWLER_MAX_NOTES_COUNT = {max_notes}')
                elif line.startswith('ENABLE_GET_COMMENTS = '):
                    new_lines.append(f'ENABLE_GET_COMMENTS = {self._get_enable_comments()}')
                elif line.startswith('CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES = '):
                    new_lines.append(f'CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES = {self._get_max_comments_count()}')
                elif line.startswith('HEADLESS = '):
                    new_lines.append(f'HEADLESS = {bool(headless)}')
                else:
                    new_lines.append(line)
            
            # 写入新配置
            with open(base_config_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(new_lines))
            
            logger.info(f"已配置 {platform} 平台，爬取类型: {crawler_type}，关键词数量: {len(keywords)}，最大爬取数量: {max_notes}，保存数据方式: {save_data_option}")
            return True
            
        except Exception as e:
            logger.exception(f"创建基础配置失败: {e}")
            return False

    def _get_cookie_for_platform(self, platform: str) -> str:
        """Return a cookie string for non-interactive cookie login."""
        platform_key = str(platform or "").strip().upper()
        env_names = [
            f"MINDSPIDER_{platform_key}_COOKIES",
            f"MINDSPIDER_{platform_key}_COOKIE",
            f"MINDSPIDER_COOKIES_{platform_key}",
            f"MINDSPIDER_COOKIE_{platform_key}",
            "MINDSPIDER_COOKIES",
        ]
        for env_name in env_names:
            value = os.getenv(env_name)
            if value and value.strip():
                return value.strip()

        mediacrawler_path = getattr(self, "mediacrawler_path", None)
        if not mediacrawler_path:
            return ""

        try:
            config_path = Path(mediacrawler_path) / "config" / "base_config.py"
            content = config_path.read_text(encoding="utf-8")
            for line in content.splitlines():
                stripped = line.strip()
                if not stripped.startswith("COOKIES = "):
                    continue
                raw_value = stripped.split("=", 1)[1].split("#", 1)[0].strip()
                if len(raw_value) >= 2 and raw_value[0] in {'"', "'"} and raw_value[-1] == raw_value[0]:
                    raw_value = raw_value[1:-1]
                if raw_value.strip():
                    return raw_value.strip()
        except Exception:
            return ""

        return ""

    def _cookie_login_required_result(self, platform: str) -> Dict:
        return {
            "success": False,
            "error": (
                f"Cookie login requested for {platform}, but no cookie was found. "
                f"Run `python main.py --login {platform} --login-type qrcode` first, "
                f"or set MINDSPIDER_{str(platform).upper()}_COOKIES."
            ),
            "platform": platform,
            "login_required": True,
        }

    def _get_platform_log_path(self, platform: str) -> Path:
        """Return a per-platform child-process log path."""
        log_dir = os.getenv("MINDSPIDER_PLATFORM_LOG_DIR")
        if log_dir:
            platform_log_dir = Path(log_dir)
        else:
            platform_log_dir = Path(__file__).parent / "logs"
        try:
            platform_log_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            platform_log_dir = Path(tempfile.gettempdir()) / "mindspider_platform_logs"
            platform_log_dir.mkdir(parents=True, exist_ok=True)

        safe_platform = "".join(
            ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(platform or "unknown")
        )
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        return platform_log_dir / f"mindspider_{safe_platform}_{timestamp}.log"

    def _get_temp_platform_log_path(self, platform: str) -> Path:
        """Return a guaranteed temp-dir platform log path."""
        platform_log_dir = Path(tempfile.gettempdir()) / "mindspider_platform_logs"
        platform_log_dir.mkdir(parents=True, exist_ok=True)
        safe_platform = "".join(
            ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(platform or "unknown")
        )
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        return platform_log_dir / f"mindspider_{safe_platform}_{timestamp}.log"
    
    def run_crawler(self, platform: str, keywords: List[str], 
                   login_type: str = "qrcode", max_notes: int = 50,
                   interactive_login: bool = False,
                   allow_interactive_login: bool = False) -> Dict:
        """
        运行爬虫
        
        Args:
            platform: 平台名称
            keywords: 关键词列表
            login_type: 登录方式
            max_notes: 最大爬取数量
        
        Returns:
            爬取结果统计
        """
        if platform not in self.supported_platforms:
            raise ValueError(f"不支持的平台: {platform}")
        
        if not keywords:
            raise ValueError("关键词列表不能为空")
        
        start_message = f"\n开始爬取平台: {platform}"
        start_message += f"\n关键词: {keywords[:5]}{'...' if len(keywords) > 5 else ''} (共{len(keywords)}个)"
        logger.info(start_message)
        
        start_time = datetime.now()
        platform_log_path = self._get_platform_log_path(platform)
        
        try:
            cookie_value = ""
            normalized_login_type = str(login_type).strip().lower()
            if normalized_login_type in {"qrcode", "phone"} and allow_interactive_login:
                interactive_login = True

            if normalized_login_type == "cookie":
                cookie_value = self._get_cookie_for_platform(platform)
                if not cookie_value:
                    if allow_interactive_login:
                        logger.info(
                            f"{platform} explicit cookie string is not configured; "
                            "launching qrcode/profile login so cached browser profile can be reused."
                        )
                        login_type = "qrcode"
                        interactive_login = True
                    else:
                        result = self._cookie_login_required_result(platform)
                        self.crawl_stats[platform] = result
                        logger.error(result["error"])
                        return result

            # 配置数据库
            if not self.configure_mediacrawler_db():
                return {"success": False, "error": "数据库配置失败"}
            
            # 创建基础配置
            if not self.create_base_config(
                platform, keywords, "search", max_notes, headless=not interactive_login
            ):
                return {"success": False, "error": "基础配置创建失败"}
            
            # 判断数据库类型，确定 save_data_option
            db_dialect = (config.settings.DB_DIALECT or "mysql").lower()
            is_postgresql = db_dialect in ("postgresql", "postgres")
            save_data_option = "postgresql" if is_postgresql else "db"
            
            # 构建命令
            cmd = [
                sys.executable, "main.py",
                "--platform", platform,
                "--lt", login_type,
                "--type", "search",
                "--save_data_option", save_data_option
            ]
            if cookie_value:
                cmd.extend(["--cookies", cookie_value])
            
            redacted_command = " ".join(_redact_command(cmd))
            logger.info(f"执行命令: {redacted_command}")
            
            # 切换到MediaCrawler目录并执行
            try:
                platform_log = open(platform_log_path, "w", encoding="utf-8")
            except OSError:
                platform_log_path = self._get_temp_platform_log_path(platform)
                platform_log = open(platform_log_path, "w", encoding="utf-8")

            with platform_log:
                platform_log.write(f"command: {redacted_command}\n")
                platform_log.flush()
                child_env = os.environ.copy()
                child_env["MINDSPIDER_ALLOW_INTERACTIVE_LOGIN"] = (
                    "true" if allow_interactive_login else "false"
                )
                result = _run_platform_process(
                    cmd,
                    cwd=self.mediacrawler_path,
                    timeout=self._get_platform_timeout_sec(),
                    stdout=platform_log,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=child_env,
                    **_hidden_subprocess_kwargs(),
                )
            
            end_time = datetime.now()
            duration = (end_time - start_time).total_seconds()
            evidence_counts = {"notes_count": 0, "comments_count": 0}
            historical_counts = {"notes_count": 0, "comments_count": 0}
            evidence_count_error = None
            historical_count_error = None
            if result.returncode == 0:
                try:
                    evidence_counts = self._count_crawl_evidence(
                        platform,
                        keywords,
                        start_time,
                        end_time,
                    )
                except Exception as exc:
                    evidence_count_error = str(exc)
                    logger.exception(f"{platform} 数据库证据计数失败: {exc}")
            
            # 创建统计信息
            try:
                historical_counts = self._count_historical_evidence(platform, keywords)
            except Exception as exc:
                historical_count_error = str(exc)
                logger.exception(f"{platform} historical evidence count failed: {exc}")

            historical_hits = {
                "notes_count": historical_counts["notes_count"],
                "comments_count": historical_counts["comments_count"],
                "total": historical_counts["notes_count"] + historical_counts["comments_count"],
            }
            if historical_count_error:
                historical_hits["error"] = historical_count_error

            crawl_stats = {
                "platform": platform,
                "keywords_count": len(keywords),
                "duration_seconds": duration,
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
                "return_code": result.returncode,
                "success": result.returncode == 0 and evidence_count_error is None,
                "notes_count": evidence_counts["notes_count"],
                "comments_count": evidence_counts["comments_count"],
                "evidence_available": (
                    evidence_counts["notes_count"] + evidence_counts["comments_count"]
                ) > 0,
                "historical_hits": historical_hits,
                "errors_count": 1 if evidence_count_error else 0,
                "log_path": str(platform_log_path)
            }
            if evidence_count_error:
                crawl_stats["error"] = f"数据库证据计数失败: {evidence_count_error}"
            
            # 保存统计信息
            if historical_count_error:
                crawl_stats["historical_count_error"] = historical_count_error

            self.crawl_stats[platform] = crawl_stats
            
            if crawl_stats["success"]:
                logger.info(
                    f"✅ {platform} 爬取完成，耗时: {duration:.1f}秒，"
                    f"数据库核验内容 {crawl_stats['notes_count']} 条、"
                    f"评论 {crawl_stats['comments_count']} 条"
                )
            else:
                logger.error(
                    f"❌ {platform} 爬取失败，返回码: {result.returncode}，"
                    f"错误: {crawl_stats.get('error', '子进程失败')}"
                )
            
            return crawl_stats
            
        except subprocess.TimeoutExpired:
            logger.exception(f"❌ {platform} 爬取超时")
            return {"success": False, "error": "爬取超时", "platform": platform, "log_path": str(platform_log_path)}
        except Exception as e:
            logger.exception(f"❌ {platform} 爬取异常: {e}")
            return {"success": False, "error": str(e), "platform": platform, "log_path": str(platform_log_path)}

    def run_interactive_login(self, platform: str, login_type: str = "qrcode") -> Dict:
        """Run a visible login flow and persist MediaCrawler browser state."""
        login_type = str(login_type or "").strip().lower()
        if login_type == "cookie":
            return {
                "success": False,
                "error": "Interactive login must use qrcode or phone; cookie mode is for non-interactive crawls.",
                "platform": platform,
                "login_required": True,
            }
        if login_type not in {"qrcode", "phone"}:
            return {
                "success": False,
                "error": "Unsupported interactive login type. Use qrcode or phone.",
                "platform": platform,
                "login_required": True,
            }

        return self.run_crawler(
            platform,
            [f"{platform} login check"],
            login_type=login_type,
            max_notes=1,
            interactive_login=True,
            allow_interactive_login=True,
        )

    def _get_platform_timeout_sec(self) -> int:
        try:
            value = int(os.getenv("MINDSPIDER_PLATFORM_TIMEOUT_SEC", "3600"))
        except (TypeError, ValueError):
            return 3600
        return max(30, value)

    def _get_enable_comments(self) -> bool:
        value = os.getenv("MINDSPIDER_ENABLE_GET_COMMENTS")
        if value is None:
            return True
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        return True

    def _get_max_comments_count(self) -> int:
        try:
            value = int(os.getenv("MINDSPIDER_MAX_COMMENTS_COUNT_SINGLENOTES", "20"))
        except (TypeError, ValueError):
            return 20
        return max(0, value)

    def _create_evidence_engine(self):
        dialect = (config.settings.DB_DIALECT or "mysql").lower()
        if dialect in {"postgresql", "postgres"}:
            drivername = "postgresql+psycopg"
            query = {}
        else:
            drivername = "mysql+pymysql"
            query = {"charset": config.settings.DB_CHARSET}
        url = URL.create(
            drivername,
            username=config.settings.DB_USER,
            password=config.settings.DB_PASSWORD,
            host=config.settings.DB_HOST,
            port=int(config.settings.DB_PORT),
            database=config.settings.DB_NAME,
            query=query,
        )
        return create_engine(url, future=True, pool_pre_ping=True)

    def _count_crawl_evidence(
        self,
        platform: str,
        keywords: List[str],
        started_at: datetime,
        finished_at: datetime,
    ) -> Dict[str, int]:
        """Count database evidence written or refreshed by one platform run."""
        table_config = PLATFORM_EVIDENCE_TABLES.get(platform)
        normalized_keywords = list(dict.fromkeys(
            str(keyword).strip() for keyword in keywords if str(keyword).strip()
        ))
        if table_config is None or not normalized_keywords:
            return {"notes_count": 0, "comments_count": 0}

        parent_table, comment_table, parent_id = table_config
        quote = '"' if (config.settings.DB_DIALECT or "").lower() in {
            "postgresql", "postgres"
        } else "`"

        def identifier(value: str) -> str:
            return f"{quote}{value}{quote}"

        keyword_names = [f"keyword_{index}" for index in range(len(normalized_keywords))]
        keyword_params = {
            name: keyword for name, keyword in zip(keyword_names, normalized_keywords)
        }
        keyword_clause = ", ".join(f":{name}" for name in keyword_names)
        params = {
            **keyword_params,
            "window_start": int(started_at.timestamp() * 1000),
            "window_end": int(finished_at.timestamp() * 1000),
        }
        parent_query = text(
            f"SELECT COUNT(*) FROM {identifier(parent_table)} AS p "
            f"WHERE p.{identifier('last_modify_ts')} >= :window_start "
            f"AND p.{identifier('last_modify_ts')} <= :window_end "
            f"AND p.{identifier('source_keyword')} IN ({keyword_clause})"
        )
        comment_query = text(
            f"SELECT COUNT(*) FROM {identifier(comment_table)} AS c "
            f"INNER JOIN {identifier(parent_table)} AS p "
            f"ON c.{identifier(parent_id)} = p.{identifier(parent_id)} "
            f"WHERE p.{identifier('last_modify_ts')} >= :window_start "
            f"AND p.{identifier('last_modify_ts')} <= :window_end "
            f"AND p.{identifier('source_keyword')} IN ({keyword_clause}) "
            f"AND c.{identifier('last_modify_ts')} >= :window_start "
            f"AND c.{identifier('last_modify_ts')} <= :window_end"
        )

        engine = self._create_evidence_engine()
        try:
            with engine.connect() as connection:
                notes_count = int(connection.execute(parent_query, params).scalar_one())
                comments_count = int(connection.execute(comment_query, params).scalar_one())
        finally:
            engine.dispose()
        return {
            "notes_count": notes_count,
            "comments_count": comments_count,
        }

    def _count_historical_evidence(
        self,
        platform: str,
        keywords: List[str],
    ) -> Dict[str, int]:
        """Count all historical database evidence for keywords as diagnostics only."""
        table_config = PLATFORM_EVIDENCE_TABLES.get(platform)
        normalized_keywords = list(dict.fromkeys(
            str(keyword).strip() for keyword in keywords if str(keyword).strip()
        ))
        if table_config is None or not normalized_keywords:
            return {"notes_count": 0, "comments_count": 0}

        parent_table, comment_table, parent_id = table_config
        quote = '"' if (config.settings.DB_DIALECT or "").lower() in {
            "postgresql", "postgres"
        } else "`"

        def identifier(value: str) -> str:
            return f"{quote}{value}{quote}"

        keyword_names = [f"keyword_{index}" for index in range(len(normalized_keywords))]
        keyword_params = {
            name: keyword for name, keyword in zip(keyword_names, normalized_keywords)
        }
        keyword_clause = ", ".join(f":{name}" for name in keyword_names)
        parent_query = text(
            f"SELECT COUNT(*) FROM {identifier(parent_table)} AS p "
            f"WHERE p.{identifier('source_keyword')} IN ({keyword_clause})"
        )
        comment_query = text(
            f"SELECT COUNT(*) FROM {identifier(comment_table)} AS c "
            f"INNER JOIN {identifier(parent_table)} AS p "
            f"ON c.{identifier(parent_id)} = p.{identifier(parent_id)} "
            f"WHERE p.{identifier('source_keyword')} IN ({keyword_clause})"
        )

        engine = self._create_evidence_engine()
        try:
            with engine.connect() as connection:
                notes_count = int(connection.execute(parent_query, keyword_params).scalar_one())
                comments_count = int(connection.execute(comment_query, keyword_params).scalar_one())
        finally:
            engine.dispose()
        return {
            "notes_count": notes_count,
            "comments_count": comments_count,
        }
    
    def _parse_crawl_output(self, output_lines: List[str], error_lines: List[str]) -> Dict:
        """解析爬取输出，提取统计信息"""
        stats = {
            "notes_count": 0,
            "comments_count": 0,
            "errors_count": 0,
            "login_required": False
        }
        
        # 解析输出行
        for line in output_lines:
            if "条笔记" in line or "条内容" in line:
                try:
                    # 提取数字
                    import re
                    numbers = re.findall(r'\d+', line)
                    if numbers:
                        stats["notes_count"] = int(numbers[0])
                except:
                    pass
            elif "条评论" in line:
                try:
                    import re
                    numbers = re.findall(r'\d+', line)
                    if numbers:
                        stats["comments_count"] = int(numbers[0])
                except:
                    pass
            elif "登录" in line or "扫码" in line:
                stats["login_required"] = True
        
        # 解析错误行
        for line in error_lines:
            if "error" in line.lower() or "异常" in line:
                stats["errors_count"] += 1
        
        return stats
    
    def run_multi_platform_crawl_by_keywords(self, keywords: List[str], platforms: List[str],
                                            login_type: str = "qrcode", max_notes_per_keyword: int = 50,
                                            allow_interactive_login: bool = False) -> Dict:
        """
        基于关键词的多平台爬取 - 每个关键词在所有平台上都进行爬取
        
        Args:
            keywords: 关键词列表
            platforms: 平台列表
            login_type: 登录方式
            max_notes_per_keyword: 每个关键词在每个平台的最大爬取数量
        
        Returns:
            总体爬取统计
        """
        
        start_message = f"\n🚀 开始全平台关键词爬取"
        start_message += f"\n   关键词数量: {len(keywords)}"
        start_message += f"\n   平台数量: {len(platforms)}"
        start_message += f"\n   登录方式: {login_type}"
        start_message += f"\n   每个关键词在每个平台的最大爬取数量: {max_notes_per_keyword}"
        start_message += f"\n   总爬取任务: {len(keywords)} × {len(platforms)} = {len(keywords) * len(platforms)}"
        logger.info(start_message)
        
        total_stats = {
            "total_keywords": len(keywords),
            "total_platforms": len(platforms),
            "total_tasks": len(keywords) * len(platforms),
            "successful_tasks": 0,
            "failed_tasks": 0,
            "total_notes": 0,
            "total_comments": 0,
            "historical_hits": {
                "total_notes": 0,
                "total_comments": 0,
                "platform_summary": {}
            },
            "keyword_results": {},
            "platform_summary": {}
        }
        
        # 初始化平台统计
        for platform in platforms:
            total_stats["platform_summary"][platform] = {
                "successful_keywords": 0,
                "failed_keywords": 0,
                "total_notes": 0,
                "total_comments": 0
            }
        
        # 对每个平台一次性爬取所有关键词
        for platform in platforms:
            logger.info(f"\n📝 在 {platform} 平台爬取所有关键词")
            logger.info(f"   关键词: {', '.join(keywords[:5])}{'...' if len(keywords) > 5 else ''}")
            
            try:
                # 一次性传递所有关键词给平台
                result = self.run_crawler(
                    platform,
                    keywords,
                    login_type,
                    max_notes_per_keyword,
                    allow_interactive_login=allow_interactive_login,
                )
                platform_summary = total_stats["platform_summary"][platform]
                for field in ("start_time", "end_time", "evidence_available"):
                    if field in result:
                        platform_summary[field] = result[field]
                historical_hits = result.get("historical_hits") or {}
                historical_notes = int(historical_hits.get("notes_count", 0) or 0)
                historical_comments = int(historical_hits.get("comments_count", 0) or 0)
                platform_historical_hits = {
                    "notes_count": historical_notes,
                    "comments_count": historical_comments,
                    "total": int(
                        historical_hits.get(
                            "total",
                            historical_notes + historical_comments,
                        ) or 0
                    ),
                }
                if historical_hits.get("error"):
                    platform_historical_hits["error"] = historical_hits["error"]
                platform_summary["historical_hits"] = platform_historical_hits
                total_stats["historical_hits"]["total_notes"] += historical_notes
                total_stats["historical_hits"]["total_comments"] += historical_comments
                total_stats["historical_hits"]["platform_summary"][platform] = (
                    platform_historical_hits
                )
                
                if result.get("success"):
                    total_stats["successful_tasks"] += len(keywords)
                    total_stats["platform_summary"][platform]["successful_keywords"] = len(keywords)
                    
                    notes_count = result.get("notes_count", 0)
                    comments_count = result.get("comments_count", 0)
                    
                    total_stats["total_notes"] += notes_count
                    total_stats["total_comments"] += comments_count
                    total_stats["platform_summary"][platform]["total_notes"] = notes_count
                    total_stats["platform_summary"][platform]["total_comments"] = comments_count
                    
                    # 为每个关键词记录结果
                    for keyword in keywords:
                        if keyword not in total_stats["keyword_results"]:
                            total_stats["keyword_results"][keyword] = {}
                        total_stats["keyword_results"][keyword][platform] = result
                    
                    logger.info(f"   ✅ 成功: {notes_count} 条内容, {comments_count} 条评论")
                else:
                    total_stats["failed_tasks"] += len(keywords)
                    total_stats["platform_summary"][platform]["failed_keywords"] = len(keywords)
                    
                    # 为每个关键词记录失败结果
                    for keyword in keywords:
                        if keyword not in total_stats["keyword_results"]:
                            total_stats["keyword_results"][keyword] = {}
                        total_stats["keyword_results"][keyword][platform] = result
                    
                    logger.error(f"   ❌ 失败: {result.get('error', '未知错误')}")
            
            except Exception as e:
                total_stats["failed_tasks"] += len(keywords)
                total_stats["platform_summary"][platform]["failed_keywords"] = len(keywords)
                error_result = {"success": False, "error": str(e)}
                
                # 为每个关键词记录异常结果
                for keyword in keywords:
                    if keyword not in total_stats["keyword_results"]:
                        total_stats["keyword_results"][keyword] = {}
                    total_stats["keyword_results"][keyword][platform] = error_result
                
                logger.error(f"   ❌ 异常: {e}")
        
        # 打印详细统计
        finish_message = f"\n📊 全平台关键词爬取完成!"
        finish_message += f"\n   总任务: {total_stats['total_tasks']}"
        finish_message += f"\n   成功: {total_stats['successful_tasks']}"
        finish_message += f"\n   失败: {total_stats['failed_tasks']}"
        finish_message += f"\n   成功率: {total_stats['successful_tasks']/total_stats['total_tasks']*100:.1f}%"
        finish_message += f"\n   总内容: {total_stats['total_notes']} 条"
        finish_message += f"\n   总评论: {total_stats['total_comments']} 条"
        logger.info(finish_message)
        
        platform_summary_message = f"\n� 各平台统计:"
        for platform, stats in total_stats["platform_summary"].items():
            success_rate = stats["successful_keywords"] / len(keywords) * 100 if keywords else 0
            platform_summary_message += f"\n   {platform}: {stats['successful_keywords']}/{len(keywords)} 关键词成功 ({success_rate:.1f}%), "
            platform_summary_message += f"{stats['total_notes']} 条内容"
        logger.info(platform_summary_message)
        
        return total_stats
    
    def get_crawl_statistics(self) -> Dict:
        """获取爬取统计信息"""
        return {
            "platforms_crawled": list(self.crawl_stats.keys()),
            "total_platforms": len(self.crawl_stats),
            "detailed_stats": self.crawl_stats
        }
    
    def save_crawl_log(self, log_path: str = None):
        """保存爬取日志"""
        if not log_path:
            log_path = f"crawl_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        
        try:
            with open(log_path, 'w', encoding='utf-8') as f:
                json.dump(self.crawl_stats, f, ensure_ascii=False, indent=2)
            logger.info(f"爬取日志已保存到: {log_path}")
        except Exception as e:
            logger.exception(f"保存爬取日志失败: {e}")

if __name__ == "__main__":
    # 测试平台爬虫管理器
    crawler = PlatformCrawler()
    
    # 测试配置
    test_keywords = ["科技", "AI", "编程"]
    result = crawler.run_crawler("xhs", test_keywords, max_notes=5)
    
    logger.info(f"测试结果: {result}")
    logger.info("平台爬虫管理器测试完成！")
