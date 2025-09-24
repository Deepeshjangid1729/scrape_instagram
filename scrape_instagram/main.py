import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import List, Optional

import aiohttp
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from cachetools import TTLCache
import platform
import uvicorn

# Windows event loop fix
if platform.system() == "Windows":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# FastAPI app
app = FastAPI(title="Instagram Reels Scraper API", version="1.0.0")

# Cache with TTL 15 min
cache = TTLCache(maxsize=200, ttl=900)


# Models
class ReelData(BaseModel):
    id: str
    reel_url: str
    video_url: Optional[str]
    thumbnail_url: Optional[str]
    caption: Optional[str]
    posted_at: Optional[str]
    views: Optional[int]
    likes: Optional[int]
    comments: Optional[int]


class ScrapeResponse(BaseModel):
    username: str
    total_reels: int
    reels: List[ReelData]
    scraped_at: str
    execution_time: float
    cached: bool = False
    method: str = "http"


# Scraper function
async def scrape_instagram_reels(username: str, limit: int = 20) -> List[ReelData]:
    url = f"https://www.instagram.com/{username}/"

    async with aiohttp.ClientSession() as session:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        }

        async with session.get(url, headers=headers) as resp:
            if resp.status == 404:
                raise HTTPException(status_code=404, detail=f"User '{username}' not found")
            html = await resp.text()

    # Extract JSON data
    shared_data_match = re.search(r'window\._sharedData = ({.*?});</script>', html)
    if not shared_data_match:
        raise HTTPException(status_code=500, detail="Failed to extract Instagram data")

    shared_data = json.loads(shared_data_match.group(1))
    try:
        edges = (
            shared_data["entry_data"]["ProfilePage"][0]["graphql"]["user"]
            ["edge_owner_to_timeline_media"]["edges"]
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Unexpected Instagram page structure")

    reels = []
    for edge in edges[:limit]:
        node = edge["node"]
        reel_id = node.get("id")
        reel_url = f"https://www.instagram.com/p/{node.get('shortcode')}/"
        thumbnail_url = node.get("display_url")
        caption_edges = node.get("edge_media_to_caption", {}).get("edges", [])
        caption = caption_edges[0]["node"]["text"] if caption_edges else None
        posted_at = datetime.fromtimestamp(node.get("taken_at_timestamp")).isoformat()
        views = node.get("video_view_count")
        likes = node.get("edge_liked_by", {}).get("count")
        comments = node.get("edge_media_to_comment", {}).get("count")
        video_url = node.get("video_url") if node.get("is_video") else None

        reels.append(
            ReelData(
                id=reel_id,
                reel_url=reel_url,
                video_url=video_url,
                thumbnail_url=thumbnail_url,
                caption=caption,
                posted_at=posted_at,
                views=views,
                likes=likes,
                comments=comments,
            )
        )
    return reels


# API endpoints
@app.get("/scrape", response_model=ScrapeResponse)
async def scrape(username: str = Query(..., regex="^[a-zA-Z0-9._]+$"), limit: int = 20):
    start = time.time()
    cache_key = f"{username}_{limit}"

    if cache_key in cache:
        cached_data = cache[cache_key].copy()
        cached_data["cached"] = True
        cached_data["execution_time"] = time.time() - start
        return ScrapeResponse(**cached_data)

    try:
        reels = await scrape_instagram_reels(username, limit)
    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    execution_time = time.time() - start
    response = {
        "username": username,
        "total_reels": len(reels),
        "reels": [r.dict() for r in reels],
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "execution_time": execution_time,
        "cached": False,
        "method": "http",
    }

    cache[cache_key] = response.copy()
    return ScrapeResponse(**response)


# Global error handler
@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


# Run API
if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, log_level="info")
