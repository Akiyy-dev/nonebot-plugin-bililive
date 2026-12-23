from dataclasses import dataclass

import httpx

WEB_DYNAMIC_URL = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space"
DEFAULT_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


class WebDynamicError(RuntimeError):
    def __init__(self, code, msg, data=None):
        super().__init__(f"{code} {msg}")
        self.code = code
        self.msg = msg
        self.data = data


@dataclass(slots=True)
class WebDynamicItem:
    dynamic_id: int
    dynamic_type: str
    author_name: str
    pub_ts: int = 0


def parse_web_dynamic_items(payload: dict) -> list[WebDynamicItem]:
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return []
    parsed_items = []
    for item in data["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("modules"), dict):
            continue
        dynamic_id = item.get("id_str")
        author = item["modules"].get("module_author")
        dynamic_type = item.get("type", "")
        if not isinstance(author, dict) or not isinstance(dynamic_type, str):
            continue
        author_name = author.get("name")
        if not dynamic_id or not isinstance(author_name, str) or not author_name:
            continue
        try:
            parsed_items.append(
                WebDynamicItem(
                    dynamic_id=int(dynamic_id),
                    dynamic_type=dynamic_type,
                    author_name=author_name,
                    pub_ts=int(author.get("pub_ts") or 0),
                )
            )
        except (TypeError, ValueError, OverflowError):
            continue
    return parsed_items


def parse_web_dynamic_payload(payload: dict) -> list[WebDynamicItem]:
    if not isinstance(payload, dict):
        raise WebDynamicError(-1, "invalid dynamic response")
    if payload.get("code") != 0:
        raise WebDynamicError(
            payload.get("code"),
            payload.get("message") or "unknown error",
            payload.get("data"),
        )
    return parse_web_dynamic_items(payload)


async def get_user_dynamics_web(
    uid: int,
    cookies: dict[str, str],
    *,
    proxy: str | None = None,
    user_agent: str | None = None,
    timeout: int = 10,
) -> list[WebDynamicItem]:
    headers = {
        "User-Agent": user_agent or DEFAULT_BROWSER_USER_AGENT,
        "Referer": f"https://space.bilibili.com/{uid}/dynamic",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://space.bilibili.com",
    }
    async with httpx.AsyncClient(
        proxy=proxy,
        headers=headers,
        cookies=cookies,
        timeout=timeout,
        follow_redirects=True,
    ) as client:
        response = await client.get(WEB_DYNAMIC_URL, params={"host_mid": uid})
    return parse_web_dynamic_payload(response.json())
