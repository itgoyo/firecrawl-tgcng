#!/usr/bin/env python3
"""使用 Firecrawl 爬取 tgcng.com 并写入 MySQL，支持断点续爬。"""

import argparse
import sys
import time

import config
from database import (
    count_site_links,
    db_cursor,
    get_all_group_detail_urls,
    get_pending_urls,
    get_progress,
    get_stats,
    init_database,
    mark_url_done,
    mark_url_failed,
    save_crawl_job,
    save_page,
    save_site_link,
    save_tg_group,
    update_crawl_state,
)
from firecrawl_client import FirecrawlClient
from parser import (
    is_group_detail_url,
    parse_group_urls_from_listing,
    parse_tg_group_from_markdown,
)


def print_progress(prefix: str = ""):
    p = get_progress()
    print(
        f"{prefix}进度: 已完成 {p['done']}/{p['total']} | "
        f"待处理 {p['pending']} | 失败 {p['failed']}"
    )
    if p.get("last_url"):
        print(f"  上次处理: {p['last_url']}")


def process_page(page_data: dict, job_id: str = None):
    save_page(page_data, job_id=job_id)

    metadata = page_data.get("metadata") or {}
    url = metadata.get("url") or metadata.get("sourceURL") or ""
    markdown = page_data.get("markdown") or ""
    links = page_data.get("links") or []

    if not url:
        return

    if is_group_detail_url(url):
        group = parse_tg_group_from_markdown(url, markdown, metadata, links)
        save_tg_group(group)
        return

    if markdown:
        for detail_url in parse_group_urls_from_listing(markdown):
            save_site_link(detail_url, job_id=job_id)


def enrich_groups(client: FirecrawlClient, urls: list[str], delay: float = 0.5):
    ok, fail = 0, 0
    for i, url in enumerate(urls, 1):
        try:
            page = client.scrape(url)
            process_page(page)
            group = parse_tg_group_from_markdown(
                url, page.get("markdown"), page.get("metadata"), page.get("links")
            )
            save_tg_group(group)
            if group.get("join_link"):
                mark_url_done(url)
                update_crawl_state("enriching", url)
                status = "OK"
                ok += 1
            else:
                mark_url_failed(url, "未解析到 join_link")
                status = "无链接"
                fail += 1
            print(f"  [{i}/{len(urls)}] {status} {group.get('group_name') or url}")
            print(f"         -> {group.get('join_link')} (@{group.get('telegram_username')})")
        except Exception as e:
            mark_url_failed(url, str(e))
            update_crawl_state("enriching", url)
            print(f"  [{i}/{len(urls)}] FAIL {url}: {e}")
            fail += 1
        if delay > 0 and i < len(urls):
            time.sleep(delay)
    return ok, fail


def cmd_init_db(_args):
    init_database()
    print(f"数据库 `{config.MYSQL_DATABASE}` 初始化完成")


def cmd_map(args):
    client = FirecrawlClient()
    init_database()

    existing = count_site_links()
    if existing > 0 and not args.force:
        print(f"已有 {existing} 条 URL 记录，跳过 map（强制重新 map 请加 --force）")
        print_progress()
        return

    limit = args.limit or config.MAP_LIMIT
    print(f"正在 map 站点 URL (limit={limit})...")
    update_crawl_state("mapping")
    job_id, links = client.start_map(config.TARGET_URL, limit=limit)

    save_crawl_job(job_id, "map", "completed", total=len(links), completed=len(links))

    group_count = 0
    for link in links:
        url = link.get("url") if isinstance(link, dict) else link
        title = link.get("title") if isinstance(link, dict) else None
        desc = link.get("description") if isinstance(link, dict) else None
        save_site_link(url, title, desc, job_id=job_id)
        if is_group_detail_url(url):
            group_count += 1

    update_crawl_state("idle")
    print(f"已保存 {len(links)} 个 URL，其中群组详情页 {group_count} 个")
    print_progress()


def cmd_enrich(args):
    client = FirecrawlClient()
    init_database()

    with db_cursor() as cursor:
        cursor.execute("DELETE FROM tg_groups WHERE page_url NOT LIKE 'http%'")

    batch_size = args.limit or config.BATCH_SIZE

    if args.all:
        urls = get_all_group_detail_urls(limit=batch_size)
    else:
        urls = get_pending_urls(limit=batch_size)

    if not urls:
        print("没有待处理的 URL，全部已完成")
        print_progress()
        return

    print_progress("续爬 ")
    print(f"本批处理 {len(urls)} 个群组详情页...")
    update_crawl_state("enriching")
    ok, fail = enrich_groups(client, urls, delay=args.delay)
    update_crawl_state("idle")
    print(f"本批完成: {ok} 个有链接, {fail} 个缺失/失败")
    print_progress()


def cmd_run(args):
    """断点续爬主入口：自动 map + 循环 enrich 直到完成或达到总量。"""
    client = FirecrawlClient()
    init_database()

    print("=== 断点续爬模式 ===")
    print_progress("当前 ")

    # 1. map（仅首次或 --remap）
    if args.remap or count_site_links() == 0:
        cmd_map(argparse.Namespace(limit=args.map_limit, force=args.remap))
    else:
        print(f"从数据库恢复，已有 {count_site_links()} 条 URL")

    batch_size = args.batch_size or config.BATCH_SIZE
    total_limit = args.total_limit  # None = 无限制

    processed = 0
    round_num = 0
    while True:
        round_num += 1
        urls = get_pending_urls(limit=batch_size)
        if not urls:
            print("\n全部抓取完成!")
            print_progress()
            update_crawl_state("completed")
            break

        if total_limit and processed >= total_limit:
            print(f"\n已达本次上限 {total_limit}，下次运行将从断点继续")
            print_progress()
            update_crawl_state("paused")
            break

        remaining = (total_limit - processed) if total_limit else len(urls)
        batch = urls[:remaining]
        print(f"\n--- 第 {round_num} 批，处理 {len(batch)} 个 ---")
        print_progress()

        update_crawl_state("enriching")
        ok, fail = enrich_groups(client, batch, delay=args.delay)
        processed += len(batch)

        print(f"本批: {ok} 成功, {fail} 失败 | 累计已处理 {processed}")
        print_progress()

        if args.pause_between > 0 and urls:
            time.sleep(args.pause_between)

    update_crawl_state("idle")


def cmd_crawl(args):
    client = FirecrawlClient()
    init_database()

    limit = args.limit or config.CRAWL_LIMIT
    print(f"启动 Firecrawl 全站爬取: {config.TARGET_URL} (limit={limit})")

    job_id = client.start_crawl(config.TARGET_URL, limit=limit)
    print(f"任务 ID: {job_id}")

    save_crawl_job(job_id, "crawl", "scraping", total=limit)
    update_crawl_state("crawling")

    result = client.poll_crawl(job_id, interval=args.interval)
    pages = result.get("data") or []

    if result.get("next"):
        pages = client.fetch_all_crawl_pages(job_id)

    save_crawl_job(
        job_id,
        "crawl",
        "completed",
        total=result.get("total", len(pages)),
        completed=result.get("completed", len(pages)),
        credits_used=result.get("creditsUsed", 0),
    )

    for i, page in enumerate(pages, 1):
        process_page(page, job_id=job_id)
        if i % 50 == 0:
            print(f"  已处理 {i}/{len(pages)} 页")

    print(f"爬取完成，共处理 {len(pages)} 页")
    update_crawl_state("idle")

    if args.enrich:
        print("开始断点续爬补全群组详情...")
        cmd_run(
            argparse.Namespace(
                remap=False,
                map_limit=config.MAP_LIMIT,
                batch_size=args.enrich_limit,
                total_limit=None,
                delay=args.delay,
                pause_between=0,
            )
        )


def cmd_reparse(_args):
    init_database()
    with db_cursor() as cursor:
        cursor.execute(
            """
            SELECT url, markdown, links, metadata
            FROM pages
            WHERE url REGEXP '/(info|page)/[^/]+\\.html$'
            """
        )
        rows = cursor.fetchall()

    ok = 0
    for row in rows:
        import json

        meta = json.loads(row["metadata"]) if row["metadata"] else {}
        links = json.loads(row["links"]) if row["links"] else []
        group = parse_tg_group_from_markdown(row["url"], row["markdown"], meta, links)
        save_tg_group(group)
        if group.get("join_link"):
            mark_url_done(row["url"])
            ok += 1

    print(f"重新解析 {len(rows)} 页，{ok} 个有 join_link")
    print_progress()


def cmd_scrape(args):
    client = FirecrawlClient()
    init_database()

    url = args.url or config.TARGET_URL
    print(f"单页 scrape: {url}")
    page = client.scrape(url)
    process_page(page)
    if is_group_detail_url(url):
        group = parse_tg_group_from_markdown(
            url, page.get("markdown"), page.get("metadata"), page.get("links")
        )
        if group.get("join_link"):
            mark_url_done(url)
        print(f"  群名: {group.get('group_name')}")
        print(f"  链接: {group.get('join_link')}")
        print(f"  用户名: {group.get('telegram_username')}")
    print("完成")


def cmd_stats(_args):
    init_database()
    stats = get_stats()
    for table, count in stats.items():
        print(f"  {table}: {count}")
    print_progress()


def main():
    parser = argparse.ArgumentParser(description="Firecrawl + MySQL 爬虫（支持断点续爬）")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("init-db", help="初始化 MySQL 数据库表")

    p_run = sub.add_parser("run", help="断点续爬（推荐）：自动从上次中断处继续")
    p_run.add_argument("--remap", action="store_true", help="强制重新 map URL")
    p_run.add_argument("--map-limit", type=int, default=None, help="map URL 上限")
    p_run.add_argument("--batch-size", type=int, default=None, help="每批抓取数量")
    p_run.add_argument("--total-limit", type=int, default=None, help="本次最多处理数量")
    p_run.add_argument("--delay", type=float, default=0.5, help="请求间隔(秒)")
    p_run.add_argument("--pause-between", type=float, default=1.0, help="批次间隔(秒)")

    p_map = sub.add_parser("map", help="发现站点所有 URL")
    p_map.add_argument("--limit", type=int, help="最大 URL 数量")
    p_map.add_argument("--force", action="store_true", help="强制重新 map")

    p_crawl = sub.add_parser("crawl", help="Firecrawl 全站爬取")
    p_crawl.add_argument("--limit", type=int, help="最大页面数")
    p_crawl.add_argument("--interval", type=int, default=5, help="轮询间隔(秒)")
    p_crawl.add_argument("--enrich", action="store_true", help="爬取后继续断点补全")
    p_crawl.add_argument("--enrich-limit", type=int, default=200, help="补全每批数量")
    p_crawl.add_argument("--delay", type=float, default=0.5, help="请求间隔(秒)")

    p_enrich = sub.add_parser("enrich", help="抓取一批待处理群组（自动跳过已完成）")
    p_enrich.add_argument("--limit", type=int, default=None, help="本批数量")
    p_enrich.add_argument("--all", action="store_true", help="忽略状态按顺序取")
    p_enrich.add_argument("--delay", type=float, default=0.5, help="请求间隔(秒)")

    sub.add_parser("reparse", help="重新解析已入库页面（不消耗 API）")

    p_scrape = sub.add_parser("scrape", help="爬取单个 URL")
    p_scrape.add_argument("--url", type=str, help="目标 URL")

    sub.add_parser("stats", help="查看进度统计")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    if not config.FIRECRAWL_API_KEY and args.command not in ("init-db", "reparse", "stats"):
        print("错误: 请设置 FIRECRAWL_API_KEY 环境变量或 .env 文件")
        sys.exit(1)

    commands = {
        "init-db": cmd_init_db,
        "run": cmd_run,
        "map": cmd_map,
        "crawl": cmd_crawl,
        "enrich": cmd_enrich,
        "reparse": cmd_reparse,
        "scrape": cmd_scrape,
        "stats": cmd_stats,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
