"""Small Riot API client with rate limiting and retries.

Development keys allow 20 requests / 1 s and 100 requests / 2 min per region.
The limiter below keeps a sliding window per routing host so we stay under both,
and it honours Retry-After when Riot answers 429 anyway.
"""

from __future__ import annotations

import time
from collections import deque

import requests

# Platform (league data) -> regional host (match data)
PLATFORM_TO_REGION = {
    "na1": "americas", "br1": "americas", "la1": "americas", "la2": "americas",
    "euw1": "europe", "eun1": "europe", "tr1": "europe", "ru": "europe", "me1": "europe",
    "kr": "asia", "jp1": "asia",
    "oc1": "sea", "sg2": "sea", "tw2": "sea", "vn2": "sea",
}

DEV_KEY_LIMITS = [(20, 1.0), (100, 120.0)]  # (requests, seconds)


class RateLimiter:
    def __init__(self, limits=DEV_KEY_LIMITS):
        self.limits = limits
        self.history: deque[float] = deque()

    def wait(self) -> None:
        while True:
            now = time.monotonic()
            longest = max(w for _, w in self.limits)
            while self.history and now - self.history[0] > longest:
                self.history.popleft()
            sleep_for = 0.0
            for count, window in self.limits:
                recent = [t for t in self.history if now - t < window]
                if len(recent) >= count:
                    sleep_for = max(sleep_for, window - (now - recent[0]) + 0.05)
            if sleep_for <= 0:
                self.history.append(now)
                return
            time.sleep(sleep_for)


class RiotClient:
    def __init__(self, api_key: str, platform: str = "na1", limits=DEV_KEY_LIMITS):
        if not api_key:
            raise ValueError("RIOT_API_KEY is missing - put it in .env (see .env.example)")
        platform = platform.lower()
        if platform not in PLATFORM_TO_REGION:
            raise ValueError(f"Unknown platform {platform!r}")
        self.platform = platform
        self.region = PLATFORM_TO_REGION[platform]
        self.session = requests.Session()
        self.session.headers["X-Riot-Token"] = api_key
        # Limits are enforced per routing host, so keep one limiter per host.
        self.limiters = {platform: RateLimiter(limits), self.region: RateLimiter(limits)}

    def _get(self, host: str, path: str, params: dict | None = None, max_retries: int = 5):
        url = f"https://{host}.api.riotgames.com{path}"
        for attempt in range(max_retries):
            self.limiters[host].wait()
            try:
                resp = self.session.get(url, params=params, timeout=30)
            except (requests.ConnectionError, requests.Timeout):
                time.sleep(2 ** attempt * 5)  # network blip: back off 5s, 10s, 20s...
                continue
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 404:
                return None
            if resp.status_code == 429:
                time.sleep(float(resp.headers.get("Retry-After", 10)))
                continue
            if resp.status_code in (500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if resp.status_code in (401, 403):
                raise PermissionError(
                    f"{resp.status_code} from Riot - dev keys expire every 24h; "
                    "grab a fresh one at https://developer.riotgames.com"
                )
            resp.raise_for_status()
        raise RuntimeError(f"Gave up on {url} after {max_retries} attempts")

    # --- league-exp-v4: ranked ladder entries (includes puuid) -------------
    def league_entries(self, tier: str, division: str = "I", page: int = 1,
                       queue: str = "RANKED_SOLO_5x5") -> list[dict]:
        path = f"/lol/league-exp/v4/entries/{queue}/{tier.upper()}/{division.upper()}"
        return self._get(self.platform, path, {"page": page}) or []

    # --- match-v5 ----------------------------------------------------------
    def match_ids(self, puuid: str, count: int = 20, queue: int | None = 420,
                  start_time: int | None = None, start: int = 0) -> list[str]:
        """start_time is epoch seconds; only games after it are returned.
        start is the paging offset (newest first, at most 100 ids per call)."""
        path = f"/lol/match/v5/matches/by-puuid/{puuid}/ids"
        params = {"count": count, "start": start}
        if queue is not None:
            params["queue"] = queue
        if start_time:
            params["startTime"] = start_time
        return self._get(self.region, path, params) or []

    # --- account-v1: Riot ID (name#tag) -> puuid ---------------------------
    def account_by_riot_id(self, game_name: str, tag_line: str) -> dict | None:
        from urllib.parse import quote
        path = f"/riot/account/v1/accounts/by-riot-id/{quote(game_name)}/{quote(tag_line)}"
        return self._get(self.region, path)

    def match(self, match_id: str) -> dict | None:
        return self._get(self.region, f"/lol/match/v5/matches/{match_id}")

    # --- champion-mastery-v4: all-time mastery per champion (counted since 2016) ---
    def champion_masteries(self, puuid: str) -> list[dict]:
        return self._get(self.platform, f"/lol/champion-mastery/v4/champion-masteries/by-puuid/{puuid}") or []
