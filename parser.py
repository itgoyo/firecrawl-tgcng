import re
from urllib.parse import urlparse

# 站点官方账号，解析时排除
OFFICIAL_USERNAMES = frozenset(
    {"tgcng_com", "tgcng_bd", "tgcng_bot", "tgcng_official"}
)


def detect_page_type(url: str) -> str:
    path = urlparse(url).path
    if "/info/" in path:
        return "info"
    if "/page/" in path:
        return "page"
    if "tag_info.php" in path or "/tags" in path:
        return "tag"
    return "other"


def is_group_detail_url(url: str) -> bool:
    return "/info/" in url or "/page/" in url


def _unescape_md(text: str) -> str:
    return text.replace("\\_", "_").replace("\\", "")


def _clean_group_name(name: str) -> str | None:
    if not name:
        return None
    name = _unescape_md(name).strip()
    name = re.sub(r"\s+", " ", name)
    return name or None


def _title_from_metadata(metadata: dict) -> str | None:
    title = (metadata or {}).get("title") or ""
    title = re.sub(r"--TG.*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"- TGCNG\.COM$", "", title, flags=re.IGNORECASE)
    return _clean_group_name(title.strip())


def _username_from_tme(url: str) -> str | None:
    m = re.match(r"https://t\.me/\+?(.+)$", url)
    if not m:
        return None
    username = m.group(1)
    if username.startswith("+"):
        return username  # 邀请链接 hash
    if username.lower() in OFFICIAL_USERNAMES:
        return None
    return username


def _tg_to_https(tg_url: str) -> str | None:
    if tg_url.startswith("https://t.me/"):
        return tg_url
    m = re.search(r"domain=([^&\)]+)", tg_url)
    if m:
        domain = m.group(1)
        if domain.lower() in OFFICIAL_USERNAMES:
            return None
        return f"https://t.me/{domain}"
    m = re.search(r"invite=([^&\)]+)", tg_url)
    if m:
        return f"https://t.me/+{m.group(1)}"
    return None


def _extract_join_link(markdown: str, links: list = None) -> tuple[str | None, str | None]:
    """返回 (join_link, telegram_username)"""
    md = _unescape_md(markdown)

    # 1. 手机扫码入群 — 最可靠
    m = re.search(r"手机扫码入群[：:]\s*(https://t\.me/[^\s\)\]]+)", md)
    if m:
        link = m.group(1)
        return link, _username_from_tme(link)

    # 2. qr.php?key= 推导
    m = re.search(r"qr\.php\?key=([^&\)\s\"']+)", markdown)
    if m:
        key = m.group(1)
        if key.startswith("-") or key.startswith("+"):
            hash_part = key.lstrip("-+")
            link = f"https://t.me/+{hash_part}"
            return link, f"+{hash_part}"
        if key.lower() not in OFFICIAL_USERNAMES:
            return f"https://t.me/{key}", key

    # 3. 主「加入」按钮（详情区，在广告之前）
    header = md.split("群组信息基于爬虫")[0]
    m = re.search(r"加入\]\((tg://[^\)]+)\)", header)
    if m:
        link = _tg_to_https(m.group(1))
        if link:
            return link, _username_from_tme(link)

    # 4. 详情区 @username 行（logo 之后、用户数之前）
    m = re.search(
        r"logo/[^)]+\)[^\n]*\n+@([a-zA-Z0-9_+][a-zA-Z0-9_+\-]{2,63})",
        header,
    )
    if m:
        username = m.group(1)
        if username.lower() not in OFFICIAL_USERNAMES and not username.startswith("+"):
            return f"https://t.me/{username}", username
        if username.startswith("+"):
            return f"https://t.me/{username}", username

    # 5. tg://resolve 在 header 区
    for tg in re.findall(r"tg://(?:resolve|join)\?[^\s\)\]]+", header):
        link = _tg_to_https(tg)
        if link:
            user = _username_from_tme(link)
            if user:
                return link, user

    # 6. links 数组兜底（排除官方）
    if links:
        for link in links:
            if link.startswith("https://t.me/"):
                user = _username_from_tme(link)
                if user:
                    return link, user
            elif link.startswith("tg://"):
                https = _tg_to_https(link)
                if https:
                    user = _username_from_tme(https)
                    if user:
                        return https, user

    return None, None


def _extract_group_name(markdown: str, metadata: dict = None) -> str | None:
    md = markdown or ""

    # 标题区第一行 [群名 \\
    m = re.search(r"^\[([^\[\]\n]+?)\s*\\", md, re.MULTILINE)
    if m:
        name = _clean_group_name(m.group(1))
        if name:
            return name

    # logo alt 文本
    m = re.search(r"!\[([^\]]+)\]\(https://www\.tgcng\.com/logo/", md)
    if m:
        name = _clean_group_name(m.group(1))
        if name:
            return name

    return _title_from_metadata(metadata)


def parse_tg_group_from_markdown(
    url: str, markdown: str, metadata: dict = None, links: list = None
) -> dict:
    metadata = metadata or {}
    join_link, username = _extract_join_link(markdown or "", links)

    group = {
        "page_url": url,
        "group_name": _extract_group_name(markdown, metadata),
        "telegram_username": username,
        "user_count": None,
        "update_date": None,
        "summary": metadata.get("description"),
        "join_link": join_link,
        "logo_url": None,
        "page_type": detect_page_type(url),
    }

    if not markdown:
        return group

    md = _unescape_md(markdown)
    header = md.split("群组信息基于爬虫")[0]

    user_match = re.search(r"([\d.]+[kKmM]?)\s*用户", header)
    if user_match:
        group["user_count"] = user_match.group(1)

    date_match = re.search(r"更新时间[:：]\s*(\d{4}-\d{2}-\d{2})", header)
    if date_match:
        group["update_date"] = date_match.group(1)

    logo_match = re.search(
        r"!\[[^\]]*\]\((https://www\.tgcng\.com/logo/[^)]+)\)", header
    )
    if logo_match:
        group["logo_url"] = logo_match.group(1)

    # summary: 加入按钮前的描述段落
    desc_match = re.search(
        r"更新时间[^\n]+\n+([\s\S]*?)\n+加入\]", header
    )
    if desc_match:
        summary = _clean_group_name(desc_match.group(1))
        if summary:
            group["summary"] = summary[:1000]

    return group


def parse_group_urls_from_listing(markdown: str) -> list[str]:
    """从列表页只提取群组详情页 URL，不写入不完整数据。"""
    if not markdown:
        return []

    urls = set()
    for m in re.finditer(
        r"https://www\.tgcng\.com/(?:info|page)/[a-zA-Z0-9_\-]+\.html",
        markdown,
    ):
        urls.add(m.group(0))
    return sorted(urls)
