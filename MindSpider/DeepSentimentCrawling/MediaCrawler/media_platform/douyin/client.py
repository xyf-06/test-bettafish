# 声明：本代码仅供学习和研究目的使用。使用者应遵守以下原则：
# 1. 不得用于任何商业用途。
# 2. 使用时应遵守目标平台的使用条款和robots.txt规则。
# 3. 不得进行大规模爬取或对平台造成运营干扰。
# 4. 应合理控制请求频率，避免给目标平台带来不必要的负担。
# 5. 不得用于任何非法或不当的用途。
#
# 详细许可条款请参阅项目根目录下的LICENSE文件。
# 使用本代码即表示您同意遵守上述原则和LICENSE中的所有条款。

import asyncio
import copy
import json
import urllib.parse
from typing import Any, Callable, Dict, Union, Optional, Mapping

import httpx
from playwright.async_api import BrowserContext

from base.base_crawler import AbstractApiClient
from tools import utils
from tools.response_diagnostics import summarize_response
from var import request_keyword_var

from .exception import *
from .field import *
from .help import *


def _as_request_value(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _extract_web_id_from_local_storage(local_storage: Mapping[str, Any]) -> Optional[str]:
    for key in sorted(local_storage):
        if not str(key).startswith("__tea_cache_tokens_"):
            continue
        try:
            value = json.loads(str(local_storage[key]))
        except (TypeError, ValueError):
            continue
        if not isinstance(value, dict):
            continue
        for field in ("user_unique_id", "web_id"):
            candidate = str(value.get(field) or "").strip()
            if candidate.isdigit():
                return candidate
    return None


class DouYinClient(AbstractApiClient):

    def __init__(
        self,
        timeout=60,  # 若开启爬取媒体选项，抖音的短视频需要更久的超时时间
        proxy=None,
        *,
        headers: Dict,
        playwright_page: Optional[Page],
        cookie_dict: Dict,
    ):
        self.proxy = proxy
        self.timeout = timeout
        self.headers = headers
        self._host = "https://www.douyin.com"
        self.playwright_page = playwright_page
        self.cookie_dict = cookie_dict

    async def __process_req_params(
        self,
        uri: str,
        params: Optional[Dict] = None,
        headers: Optional[Dict] = None,
        request_method="GET",
    ):

        if not params:
            return
        headers = headers or self.headers
        local_storage: Dict = await self.playwright_page.evaluate("() => window.localStorage")  # type: ignore
        browser_profile: Dict = await self.playwright_page.evaluate(
            """() => {
                const nav = window.navigator || {};
                const ua = nav.userAgent || "";
                const chrome = ua.match(/Chrome\\/([\\d.]+)/);
                const connection = nav.connection || {};
                const platform = nav.platform || "";
                const screenValue = window.screen || {};
                const isWindows = /Win/i.test(platform) || /Windows/i.test(ua);
                const isMac = /Mac/i.test(platform) || /Mac OS/i.test(ua);
                return {
                    browser_language: nav.language || "zh-CN",
                    browser_platform: platform || (isWindows ? "Win32" : "MacIntel"),
                    browser_name: "Chrome",
                    browser_version: chrome ? chrome[1] : "",
                    browser_online: nav.onLine,
                    engine_name: "Blink",
                    engine_version: chrome ? chrome[1] : "",
                    os_name: isWindows ? "Windows" : (isMac ? "Mac OS" : ""),
                    os_version: isWindows ? "10" : (isMac ? "10.15.7" : ""),
                    cpu_core_num: nav.hardwareConcurrency,
                    device_memory: nav.deviceMemory,
                    screen_width: screenValue.width || window.innerWidth,
                    screen_height: screenValue.height || window.innerHeight,
                    downlink: connection.downlink,
                    effective_type: connection.effectiveType || "4g",
                    round_trip_time: connection.rtt,
                };
            }"""
        )  # type: ignore
        webid = (
            _extract_web_id_from_local_storage(local_storage)
            or self.cookie_dict.get("webid")
            or get_web_id()
        )
        common_params = {
            "device_platform": "webapp",
            "aid": "6383",
            "channel": "channel_pc_web",
            "version_code": "190600",
            "version_name": "19.6.0",
            "update_version_code": "170400",
            "pc_client_type": "1",
            "pc_libra_divert": _as_request_value(
                browser_profile.get("os_name"), "Windows"
            ),
            "support_h265": "1",
            "support_dash": "1",
            "cookie_enabled": "true",
            "browser_language": _as_request_value(
                browser_profile.get("browser_language"), "zh-CN"
            ),
            "browser_platform": _as_request_value(
                browser_profile.get("browser_platform"), "Win32"
            ),
            "browser_name": _as_request_value(
                browser_profile.get("browser_name"), "Chrome"
            ),
            "browser_version": _as_request_value(
                browser_profile.get("browser_version"), "125.0.0.0"
            ),
            "browser_online": _as_request_value(
                browser_profile.get("browser_online"), "true"
            ),
            "engine_name": _as_request_value(
                browser_profile.get("engine_name"), "Blink"
            ),
            "os_name": _as_request_value(browser_profile.get("os_name"), "Windows"),
            "os_version": _as_request_value(browser_profile.get("os_version"), "10"),
            "cpu_core_num": _as_request_value(
                browser_profile.get("cpu_core_num")
                or self.cookie_dict.get("device_web_cpu_core"),
                "8",
            ),
            "device_memory": _as_request_value(
                browser_profile.get("device_memory")
                or self.cookie_dict.get("device_web_memory_size"),
                "8",
            ),
            "engine_version": _as_request_value(
                browser_profile.get("engine_version"), "125.0.0.0"
            ),
            "platform": "PC",
            "screen_width": _as_request_value(
                browser_profile.get("screen_width"), "1920"
            ),
            "screen_height": _as_request_value(
                browser_profile.get("screen_height"), "1080"
            ),
            "downlink": _as_request_value(browser_profile.get("downlink"), "10"),
            'effective_type': _as_request_value(
                browser_profile.get("effective_type"), "4g"
            ),
            "round_trip_time": _as_request_value(
                browser_profile.get("round_trip_time"), "50"
            ),
            "webid": webid,
        }
        ms_token = local_storage.get("xmst") or self.cookie_dict.get("msToken")
        if ms_token:
            common_params["msToken"] = str(ms_token)
        uifid = self.cookie_dict.get("UIFID") or self.cookie_dict.get("UIFID_TEMP")
        if uifid:
            common_params["uifid"] = str(uifid)
        verify_fp = self.cookie_dict.get("s_v_web_id")
        if verify_fp:
            common_params["verifyFp"] = str(verify_fp)
            common_params["fp"] = str(verify_fp)
        params.update(common_params)
        request_summary = {
            "offset": params.get("offset"),
            "count": params.get("count"),
            "search_source": params.get("search_source"),
            "from_group_id": params.get("from_group_id"),
            "need_filter_settings": params.get("need_filter_settings"),
            "list_type": params.get("list_type"),
            "search_id_present": bool(params.get("search_id")),
            "webid": params.get("webid"),
            "has_msToken": "msToken" in params,
            "has_uifid": "uifid" in params,
            "has_verifyFp": "verifyFp" in params,
            "browser_version": params.get("browser_version"),
            "browser_platform": params.get("browser_platform"),
            "os_name": params.get("os_name"),
            "pc_libra_divert": params.get("pc_libra_divert"),
        }
        utils.logger.info(
            "[DouYinClient.request] request_summary=%s",
            request_summary,
        )
        query_string = urllib.parse.urlencode(params)

        # 20240927 a-bogus更新（JS版本）
        post_data = {}
        if request_method == "POST":
            post_data = params
        a_bogus = await get_a_bogus(uri, query_string, post_data, headers["User-Agent"], self.playwright_page)
        params["a_bogus"] = a_bogus

    async def request(self, method, url, **kwargs):
        async with httpx.AsyncClient(proxy=self.proxy) as client:
            response = await client.request(method, url, timeout=self.timeout, **kwargs)
        try:
            if response.text == "" or response.text == "blocked":
                raise DataFetchError("empty or blocked response")
            payload = response.json()
            if isinstance(payload, dict):
                search_nil_info = payload.get("search_nil_info")
                business_summary = {
                    "status_code": payload.get("status_code"),
                    "has_more": payload.get("has_more"),
                    "data_count": len(payload.get("data") or []),
                    "search_nil_info_type": type(search_nil_info).__name__,
                    "search_nil_info_keys": sorted(search_nil_info.keys())
                    if isinstance(search_nil_info, dict)
                    else [],
                }
                utils.logger.info(
                    "[DouYinClient.request] business_summary=%s",
                    business_summary,
                )
            utils.logger.info(
                "[DouYinClient.request] response_shape=%s",
                summarize_response(response.status_code, payload),
            )
            return payload
        except Exception as e:
            if isinstance(e, DataFetchError):
                raise
            raise DataFetchError(f"{type(e).__name__}: response shape unavailable") from e

    @staticmethod
    def parse_douyin_search_response(payload):
        if not isinstance(payload, dict) or "data" not in payload:
            raise ResponseSchemaChanged("Douyin search response is missing data")
        items = payload.get("data")
        if items is None:
            return []
        if not isinstance(items, list):
            raise ResponseSchemaChanged("Douyin search data is not a list")
        parsed = []
        for item in items:
            if not isinstance(item, dict):
                raise ResponseSchemaChanged("Douyin search item is not an object")
            info = item.get("aweme_info")
            if info is None:
                mix = item.get("aweme_mix_info") or {}
                mix_items = mix.get("mix_items") if isinstance(mix, dict) else None
                info = mix_items[0] if isinstance(mix_items, list) and mix_items else None
            if not isinstance(info, dict) or not str(info.get("aweme_id") or "").strip():
                raise ResponseSchemaChanged("Douyin search item is missing aweme_id")
            parsed.append(info)
        return parsed

    async def get(self, uri: str, params: Optional[Dict] = None, headers: Optional[Dict] = None):
        """
        GET请求
        """
        await self.__process_req_params(uri, params, headers)
        headers = headers or self.headers
        return await self.request(method="GET", url=f"{self._host}{uri}", params=params, headers=headers)

    async def post(self, uri: str, data: dict, headers: Optional[Dict] = None):
        await self.__process_req_params(uri, data, headers)
        headers = headers or self.headers
        return await self.request(method="POST", url=f"{self._host}{uri}", data=data, headers=headers)

    async def pong(self, browser_context: BrowserContext) -> bool:
        local_storage = await self.playwright_page.evaluate("() => window.localStorage")
        if local_storage.get("HasUserLogin", "") == "1":
            return True

        _, cookie_dict = utils.convert_cookies(await browser_context.cookies())
        return cookie_dict.get("LOGIN_STATUS") == "1"

    async def update_cookies(self, browser_context: BrowserContext):
        cookie_str, cookie_dict = utils.convert_cookies(await browser_context.cookies())
        self.headers["Cookie"] = cookie_str
        self.cookie_dict = cookie_dict

    async def search_info_by_keyword(
        self,
        keyword: str,
        offset: int = 0,
        search_channel: SearchChannelType = SearchChannelType.GENERAL,
        sort_type: SearchSortType = SearchSortType.GENERAL,
        publish_time: PublishTimeType = PublishTimeType.UNLIMITED,
        search_id: str = "",
    ):
        """
        DouYin Web Search API
        :param keyword:
        :param offset:
        :param search_channel:
        :param sort_type:
        :param publish_time: ·
        :param search_id: ·
        :return:
        """
        query_params = {
            'search_channel': search_channel.value,
            'enable_history': '1',
            'keyword': keyword,
            'search_source': 'normal_search',
            'query_correct_type': '1',
            'is_filter_search': '0',
            # Douyin web search keeps this source-context slot empty for normal
            # keyword searches. Do not paste a captured group id here; a fixed
            # id makes the request fingerprint stale and platform-specific.
            'from_group_id': '',
            'disable_rs': '0',
            'offset': offset,
            'count': '10',
            'need_filter_settings': '0',
            'list_type': 'single',
            'pc_search_top_1_params': json.dumps(
                {"enable_ai_search_top_1": 1},
                separators=(",", ":"),
            ),
            'search_id': search_id,
        }
        if sort_type.value != SearchSortType.GENERAL.value or publish_time.value != PublishTimeType.UNLIMITED.value:
            query_params["filter_selected"] = json.dumps({"sort_type": str(sort_type.value), "publish_time": str(publish_time.value)})
            query_params["is_filter_search"] = "1"
        referer_url = f"https://www.douyin.com/search/{keyword}?aid=f594bbd9-a0e2-4651-9319-ebe3cb6298c1&type=general"
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(referer_url, safe=':/')
        return await self.get("/aweme/v1/web/general/search/single/", query_params, headers=headers)

    async def get_video_by_id(self, aweme_id: str) -> Any:
        """
        DouYin Video Detail API
        :param aweme_id:
        :return:
        """
        params = {"aweme_id": aweme_id}
        headers = copy.copy(self.headers)
        del headers["Origin"]
        res = await self.get("/aweme/v1/web/aweme/detail/", params, headers)
        return res.get("aweme_detail", {})

    async def get_aweme_comments(self, aweme_id: str, cursor: int = 0):
        """get note comments

        """
        uri = "/aweme/v1/web/comment/list/"
        params = {"aweme_id": aweme_id, "cursor": cursor, "count": 20, "item_type": 0}
        keywords = request_keyword_var.get()
        referer_url = "https://www.douyin.com/search/" + keywords + '?aid=3a3cec5a-9e27-4040-b6aa-ef548c2c1138&publish_time=0&sort_type=0&source=search_history&type=general'
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(referer_url, safe=':/')
        return await self.get(uri, params)

    async def get_sub_comments(self, aweme_id: str, comment_id: str, cursor: int = 0):
        """
            获取子评论
        """
        uri = "/aweme/v1/web/comment/list/reply/"
        params = {
            'comment_id': comment_id,
            "cursor": cursor,
            "count": 20,
            "item_type": 0,
            "item_id": aweme_id,
        }
        keywords = request_keyword_var.get()
        referer_url = "https://www.douyin.com/search/" + keywords + '?aid=3a3cec5a-9e27-4040-b6aa-ef548c2c1138&publish_time=0&sort_type=0&source=search_history&type=general'
        headers = copy.copy(self.headers)
        headers["Referer"] = urllib.parse.quote(referer_url, safe=':/')
        return await self.get(uri, params)

    async def get_aweme_all_comments(
        self,
        aweme_id: str,
        crawl_interval: float = 1.0,
        is_fetch_sub_comments=False,
        callback: Optional[Callable] = None,
        max_count: int = 10,
    ):
        """
        获取帖子的所有评论，包括子评论
        :param aweme_id: 帖子ID
        :param crawl_interval: 抓取间隔
        :param is_fetch_sub_comments: 是否抓取子评论
        :param callback: 回调函数，用于处理抓取到的评论
        :param max_count: 一次帖子爬取的最大评论数量
        :return: 评论列表
        """
        result = []
        comments_has_more = 1
        comments_cursor = 0
        while comments_has_more and len(result) < max_count:
            comments_res = await self.get_aweme_comments(aweme_id, comments_cursor)
            comments_has_more = comments_res.get("has_more", 0)
            comments_cursor = comments_res.get("cursor", 0)
            comments = comments_res.get("comments", [])
            if not comments:
                continue
            if len(result) + len(comments) > max_count:
                comments = comments[:max_count - len(result)]
            result.extend(comments)
            if callback:  # 如果有回调函数，就执行回调函数
                await callback(aweme_id, comments)

            await asyncio.sleep(crawl_interval)
            if not is_fetch_sub_comments:
                continue
            # 获取二级评论
            for comment in comments:
                reply_comment_total = comment.get("reply_comment_total")

                if reply_comment_total > 0:
                    comment_id = comment.get("cid")
                    sub_comments_has_more = 1
                    sub_comments_cursor = 0

                    while sub_comments_has_more:
                        sub_comments_res = await self.get_sub_comments(aweme_id, comment_id, sub_comments_cursor)
                        sub_comments_has_more = sub_comments_res.get("has_more", 0)
                        sub_comments_cursor = sub_comments_res.get("cursor", 0)
                        sub_comments = sub_comments_res.get("comments", [])

                        if not sub_comments:
                            continue
                        result.extend(sub_comments)
                        if callback:  # 如果有回调函数，就执行回调函数
                            await callback(aweme_id, sub_comments)
                        await asyncio.sleep(crawl_interval)
        return result

    async def get_user_info(self, sec_user_id: str):
        uri = "/aweme/v1/web/user/profile/other/"
        params = {
            "sec_user_id": sec_user_id,
            "publish_video_strategy_type": 2,
            "personal_center_strategy": 1,
        }
        return await self.get(uri, params)

    async def get_user_aweme_posts(self, sec_user_id: str, max_cursor: str = "") -> Dict:
        uri = "/aweme/v1/web/aweme/post/"
        params = {
            "sec_user_id": sec_user_id,
            "count": 18,
            "max_cursor": max_cursor,
            "locate_query": "false",
            "publish_video_strategy_type": 2,
            'verifyFp': 'verify_ma3hrt8n_q2q2HyYA_uLyO_4N6D_BLvX_E2LgoGmkA1BU',
            'fp': 'verify_ma3hrt8n_q2q2HyYA_uLyO_4N6D_BLvX_E2LgoGmkA1BU'
        }
        return await self.get(uri, params)

    async def get_all_user_aweme_posts(self, sec_user_id: str, callback: Optional[Callable] = None):
        posts_has_more = 1
        max_cursor = ""
        result = []
        while posts_has_more == 1:
            aweme_post_res = await self.get_user_aweme_posts(sec_user_id, max_cursor)
            posts_has_more = aweme_post_res.get("has_more", 0)
            max_cursor = aweme_post_res.get("max_cursor")
            aweme_list = aweme_post_res.get("aweme_list") if aweme_post_res.get("aweme_list") else []
            utils.logger.info(f"[DouYinClient.get_all_user_aweme_posts] get sec_user_id:{sec_user_id} video len : {len(aweme_list)}")
            if callback:
                await callback(aweme_list)
            result.extend(aweme_list)
        return result

    async def get_aweme_media(self, url: str) -> Union[bytes, None]:
        async with httpx.AsyncClient(proxy=self.proxy) as client:
            try:
                response = await client.request("GET", url, timeout=self.timeout, follow_redirects=True)
                response.raise_for_status()
                if not response.reason_phrase == "OK":
                    utils.logger.error(f"[DouYinClient.get_aweme_media] request {url} err, res:{response.text}")
                    return None
                else:
                    return response.content
            except httpx.HTTPError as exc:  # some wrong when call httpx.request method, such as connection error, client error, server error or response status code is not 2xx
                utils.logger.error(f"[DouYinClient.get_aweme_media] {exc.__class__.__name__} for {exc.request.url} - {exc}")  # 保留原始异常类型名称，以便开发者调试
                return None

    async def resolve_short_url(self, short_url: str) -> str:
        """
        解析抖音短链接,获取重定向后的真实URL
        Args:
            short_url: 短链接,如 https://v.douyin.com/iF12345ABC/
        Returns:
            重定向后的完整URL
        """
        async with httpx.AsyncClient(proxy=self.proxy, follow_redirects=False) as client:
            try:
                utils.logger.info(f"[DouYinClient.resolve_short_url] Resolving short URL: {short_url}")
                response = await client.get(short_url, timeout=10)

                # 短链接通常返回302重定向
                if response.status_code in [301, 302, 303, 307, 308]:
                    redirect_url = response.headers.get("Location", "")
                    utils.logger.info(f"[DouYinClient.resolve_short_url] Resolved to: {redirect_url}")
                    return redirect_url
                else:
                    utils.logger.warning(f"[DouYinClient.resolve_short_url] Unexpected status code: {response.status_code}")
                    return ""
            except Exception as e:
                utils.logger.error(f"[DouYinClient.resolve_short_url] Failed to resolve short URL: {e}")
                return ""


parse_douyin_search_response = DouYinClient.parse_douyin_search_response
