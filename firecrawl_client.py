import time
from typing import Optional

import requests

import config


class FirecrawlClient:
    def __init__(self, api_key: str = None):
        self.api_key = api_key or config.FIRECRAWL_API_KEY
        self.base_url = config.FIRECRAWL_BASE_URL
        self.session = requests.Session()
        self.session.trust_env = False  # 忽略系统代理，避免本地代理拦截
        self.session.headers.update(
            {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
        )

    def _post(self, path: str, payload: dict) -> dict:
        resp = self.session.post(f"{self.base_url}{path}", json=payload, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success"):
            raise RuntimeError(f"Firecrawl API error: {data}")
        return data

    def _get(self, path: str, params: dict = None) -> dict:
        resp = self.session.get(f"{self.base_url}{path}", params=params, timeout=120)
        resp.raise_for_status()
        return resp.json()

    def scrape(self, url: str) -> dict:
        data = self._post(
            "/scrape",
            {"url": url, "formats": ["markdown", "links"]},
        )
        return data.get("data", {})

    def start_crawl(self, url: str, limit: int = 100) -> str:
        data = self._post(
            "/crawl",
            {
                "url": url,
                "limit": limit,
                "scrapeOptions": {"formats": ["markdown", "links"]},
            },
        )
        return data["id"]

    def start_map(self, url: str, limit: int = 5000) -> str:
        data = self._post("/map", {"url": url, "limit": limit})
        return data.get("id"), data.get("links", [])

    def poll_crawl(self, job_id: str, interval: int = 5, timeout: int = 3600) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self._get(f"/crawl/{job_id}")
            status = result.get("status")
            completed = result.get("completed", 0)
            total = result.get("total", 0)
            print(f"  crawl [{status}] {completed}/{total}")

            if status == "completed":
                return result
            if status == "failed":
                raise RuntimeError(f"Crawl failed: {result}")

            time.sleep(interval)

        raise TimeoutError(f"Crawl job {job_id} timed out")

    def fetch_all_crawl_pages(self, job_id: str) -> list:
        """Fetch all pages from a completed crawl job, handling pagination."""
        all_pages = []
        next_url = f"/crawl/{job_id}"

        while next_url:
            if next_url.startswith("http"):
                resp = self.session.get(next_url, timeout=120)
            else:
                resp = self.session.get(f"{self.base_url}{next_url}", timeout=120)
            resp.raise_for_status()
            result = resp.json()

            pages = result.get("data") or []
            all_pages.extend(pages)

            next_url = result.get("next")
            if next_url and not next_url.startswith("http"):
                pass  # will prepend base_url on next iteration

        return all_pages
