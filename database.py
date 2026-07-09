import json
from contextlib import contextmanager

import pymysql

import config


def get_connection(use_db: bool = True):
    params = dict(
        host=config.MYSQL_HOST,
        port=config.MYSQL_PORT,
        user=config.MYSQL_USER,
        password=config.MYSQL_PASSWORD,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )
    if use_db:
        params["database"] = config.MYSQL_DATABASE
    return pymysql.connect(**params)


@contextmanager
def db_cursor(use_db: bool = True):
    conn = get_connection(use_db=use_db)
    try:
        with conn.cursor() as cursor:
            yield cursor
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_database():
    with db_cursor(use_db=False) as cursor:
        cursor.execute(
            f"CREATE DATABASE IF NOT EXISTS `{config.MYSQL_DATABASE}` "
            "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )

    with db_cursor() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS crawl_jobs (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                job_id VARCHAR(64) NOT NULL UNIQUE,
                job_type ENUM('crawl', 'map') NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'pending',
                total INT DEFAULT 0,
                completed INT DEFAULT 0,
                credits_used INT DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pages (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                url VARCHAR(768) NOT NULL,
                source_url VARCHAR(768),
                title VARCHAR(512),
                description TEXT,
                keywords TEXT,
                status_code INT,
                content_type VARCHAR(128),
                markdown LONGTEXT,
                links JSON,
                metadata JSON,
                scrape_id VARCHAR(64),
                job_id VARCHAR(64),
                scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uk_url (url(768)),
                KEY idx_job_id (job_id),
                KEY idx_scraped_at (scraped_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS site_links (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                url VARCHAR(768) NOT NULL,
                title VARCHAR(512),
                description TEXT,
                job_id VARCHAR(64),
                scrape_status ENUM('pending','done','failed') NOT NULL DEFAULT 'pending',
                retry_count INT NOT NULL DEFAULT 0,
                error_message TEXT,
                discovered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                scraped_at TIMESTAMP NULL,
                UNIQUE KEY uk_url (url(768)),
                KEY idx_job_id (job_id),
                KEY idx_scrape_status (scrape_status)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)

        # 兼容旧表：补充断点续爬字段
        for ddl in (
            "ALTER TABLE site_links ADD COLUMN scrape_status ENUM('pending','done','failed') NOT NULL DEFAULT 'pending'",
            "ALTER TABLE site_links ADD COLUMN retry_count INT NOT NULL DEFAULT 0",
            "ALTER TABLE site_links ADD COLUMN error_message TEXT",
            "ALTER TABLE site_links ADD COLUMN scraped_at TIMESTAMP NULL",
            "ALTER TABLE site_links ADD INDEX idx_scrape_status (scrape_status)",
        ):
            try:
                cursor.execute(ddl)
            except pymysql.err.OperationalError:
                pass

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS crawl_state (
                id INT PRIMARY KEY DEFAULT 1,
                phase VARCHAR(32) NOT NULL DEFAULT 'idle',
                last_url VARCHAR(768),
                total_urls INT DEFAULT 0,
                done_urls INT DEFAULT 0,
                failed_urls INT DEFAULT 0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        cursor.execute(
            "INSERT IGNORE INTO crawl_state (id, phase) VALUES (1, 'idle')"
        )

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tg_groups (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                page_url VARCHAR(768) NOT NULL,
                group_name VARCHAR(512),
                telegram_username VARCHAR(128),
                user_count VARCHAR(64),
                update_date VARCHAR(32),
                summary TEXT,
                join_link VARCHAR(512),
                logo_url VARCHAR(512),
                page_type ENUM('info', 'page', 'tag', 'other') DEFAULT 'other',
                scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uk_page_url (page_url(768)),
                KEY idx_username (telegram_username),
                KEY idx_page_type (page_type)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)


def save_crawl_job(job_id: str, job_type: str, status: str, total=0, completed=0, credits_used=0):
    with db_cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO crawl_jobs (job_id, job_type, status, total, completed, credits_used, completed_at)
            VALUES (%s, %s, %s, %s, %s, %s, IF(%s IN ('completed', 'failed'), NOW(), NULL))
            ON DUPLICATE KEY UPDATE
                status=VALUES(status),
                total=VALUES(total),
                completed=VALUES(completed),
                credits_used=VALUES(credits_used),
                completed_at=IF(VALUES(status) IN ('completed', 'failed'), NOW(), completed_at)
            """,
            (job_id, job_type, status, total, completed, credits_used, status),
        )


def save_page(page_data: dict, job_id: str = None):
    metadata = page_data.get("metadata") or {}
    url = metadata.get("url") or metadata.get("sourceURL") or ""
    if not url:
        return

    links = page_data.get("links")
    with db_cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO pages (
                url, source_url, title, description, keywords, status_code,
                content_type, markdown, links, metadata, scrape_id, job_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                source_url=VALUES(source_url),
                title=VALUES(title),
                description=VALUES(description),
                keywords=VALUES(keywords),
                status_code=VALUES(status_code),
                content_type=VALUES(content_type),
                markdown=VALUES(markdown),
                links=VALUES(links),
                metadata=VALUES(metadata),
                scrape_id=VALUES(scrape_id),
                job_id=VALUES(job_id),
                updated_at=NOW()
            """,
            (
                url,
                metadata.get("sourceURL"),
                metadata.get("title"),
                metadata.get("description"),
                metadata.get("keywords"),
                metadata.get("statusCode"),
                metadata.get("contentType"),
                page_data.get("markdown"),
                json.dumps(links, ensure_ascii=False) if links else None,
                json.dumps(metadata, ensure_ascii=False),
                metadata.get("scrapeId"),
                job_id,
            ),
        )


def save_site_link(url: str, title: str = None, description: str = None, job_id: str = None):
    with db_cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO site_links (url, title, description, job_id)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                title=COALESCE(VALUES(title), title),
                description=COALESCE(VALUES(description), description),
                job_id=COALESCE(VALUES(job_id), job_id)
            """,
            (url, title, description, job_id),
        )


def mark_url_done(url: str):
    with db_cursor() as cursor:
        cursor.execute(
            """
            UPDATE site_links
            SET scrape_status='done', scraped_at=NOW(), error_message=NULL
            WHERE url=%s
            """,
            (url,),
        )


def mark_url_failed(url: str, error: str):
    with db_cursor() as cursor:
        cursor.execute(
            """
            UPDATE site_links
            SET scrape_status='failed',
                retry_count=retry_count+1,
                error_message=%s
            WHERE url=%s
            """,
            (str(error)[:500], url),
        )
        # 确保 URL 在队列中
        cursor.execute(
            """
            INSERT IGNORE INTO site_links (url, scrape_status, retry_count, error_message)
            VALUES (%s, 'failed', 1, %s)
            """,
            (url, str(error)[:500]),
        )


def update_crawl_state(phase: str, last_url: str = None):
    progress = get_progress()
    with db_cursor() as cursor:
        cursor.execute(
            """
            UPDATE crawl_state SET
                phase=%s,
                last_url=%s,
                total_urls=%s,
                done_urls=%s,
                failed_urls=%s
            WHERE id=1
            """,
            (
                phase,
                last_url,
                progress["total"],
                progress["done"],
                progress["failed"],
            ),
        )


def get_progress() -> dict:
    with db_cursor() as cursor:
        cursor.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(scrape_status='done') AS done,
                SUM(scrape_status='pending') AS pending,
                SUM(scrape_status='failed') AS failed
            FROM site_links
            WHERE url REGEXP '/(info|page)/[^/]+\\.html$'
            """
        )
        row = cursor.fetchone()
        cursor.execute("SELECT phase, last_url, updated_at FROM crawl_state WHERE id=1")
        state = cursor.fetchone() or {}
    return {
        "total": int(row["total"] or 0),
        "done": int(row["done"] or 0),
        "pending": int(row["pending"] or 0),
        "failed": int(row["failed"] or 0),
        "phase": state.get("phase", "idle"),
        "last_url": state.get("last_url"),
        "updated_at": state.get("updated_at"),
    }


def get_pending_urls(limit: int = 50, retry_failed: bool = True) -> list[str]:
    """获取待抓取 URL，自动跳过已完成的。"""
    with db_cursor() as cursor:
        # 已完成：有 join_link 的标记为 done
        cursor.execute(
            """
            UPDATE site_links sl
            INNER JOIN tg_groups g ON g.page_url = sl.url
            SET sl.scrape_status='done', sl.scraped_at=COALESCE(sl.scraped_at, NOW())
            WHERE sl.scrape_status != 'done'
              AND g.join_link IS NOT NULL AND g.join_link != ''
            """
        )

        status_filter = "scrape_status='pending'"
        if retry_failed:
            status_filter += (
                f" OR (scrape_status='failed' AND retry_count < {config.MAX_RETRIES})"
            )

        cursor.execute(
            f"""
            SELECT url FROM site_links
            WHERE url REGEXP '/(info|page)/[^/]+\\.html$'
              AND ({status_filter})
            ORDER BY
                CASE scrape_status WHEN 'pending' THEN 0 ELSE 1 END,
                id ASC
            LIMIT %s
            """,
            (limit,),
        )
        urls = [r["url"] for r in cursor.fetchall()]

        if len(urls) < limit:
            # 补充 tg_groups 里还没进 site_links 的
            cursor.execute(
                f"""
                SELECT g.page_url AS url
                FROM tg_groups g
                LEFT JOIN site_links sl ON sl.url = g.page_url
                WHERE g.page_url REGEXP '/(info|page)/[^/]+\\.html$'
                  AND (g.join_link IS NULL OR g.join_link = '')
                  AND (sl.id IS NULL OR sl.scrape_status='pending'
                       OR (sl.scrape_status='failed' AND sl.retry_count < {config.MAX_RETRIES}))
                ORDER BY g.id ASC
                LIMIT %s
                """,
                (limit - len(urls),),
            )
            seen = set(urls)
            for r in cursor.fetchall():
                if r["url"] not in seen:
                    urls.append(r["url"])
                    seen.add(r["url"])

    return urls[:limit]


def count_site_links() -> int:
    with db_cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS cnt FROM site_links")
        return cursor.fetchone()["cnt"]


def save_tg_group(group: dict):
    with db_cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO tg_groups (
                page_url, group_name, telegram_username, user_count,
                update_date, summary, join_link, logo_url, page_type
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                group_name=VALUES(group_name),
                telegram_username=VALUES(telegram_username),
                user_count=VALUES(user_count),
                update_date=VALUES(update_date),
                summary=VALUES(summary),
                join_link=VALUES(join_link),
                logo_url=VALUES(logo_url),
                page_type=VALUES(page_type),
                updated_at=NOW()
            """,
            (
                group.get("page_url"),
                group.get("group_name"),
                group.get("telegram_username"),
                group.get("user_count"),
                group.get("update_date"),
                group.get("summary"),
                group.get("join_link"),
                group.get("logo_url"),
                group.get("page_type", "other"),
            ),
        )


def get_stats():
    with db_cursor() as cursor:
        stats = {}
        for table in ("pages", "site_links", "tg_groups", "crawl_jobs"):
            cursor.execute(f"SELECT COUNT(*) AS cnt FROM {table}")
            stats[table] = cursor.fetchone()["cnt"]
        cursor.execute(
            """
            SELECT COUNT(*) AS cnt FROM tg_groups
            WHERE join_link IS NOT NULL AND join_link != ''
            """
        )
        stats["tg_groups_with_link"] = cursor.fetchone()["cnt"]
        return stats


def get_group_urls_to_enrich(limit: int = 100) -> list[str]:
    """兼容旧接口，实际走断点续爬队列。"""
    return get_pending_urls(limit=limit)


def get_all_group_detail_urls(limit: int = None) -> list[str]:
    with db_cursor() as cursor:
        sql = """
            SELECT url FROM site_links
            WHERE url REGEXP '/(info|page)/[^/]+\\.html$'
            ORDER BY id
        """
        if limit:
            sql += f" LIMIT {int(limit)}"
        cursor.execute(sql)
        return [r["url"] for r in cursor.fetchall()]
