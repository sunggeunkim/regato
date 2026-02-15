import httpx
import logging

logger = logging.getLogger(__name__)


async def send_webhook(url: str, payload: dict) -> bool:
    """Send HTTP POST webhook notification. Returns True if successful."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            return True
    except Exception as e:
        logger.warning(f"Webhook failed for {url}: {e}")
        return False
