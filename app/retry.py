import time

import httpx

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_WAIT = 60.0  # longer than this, we stop and tell the user instead of hanging


class RateLimitError(RuntimeError):
    pass


def is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code in RETRY_STATUSES:
        return True
    # GitHub reports an exhausted rate limit as 403 with zero requests remaining.
    return response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0"


def wait_seconds(response: httpx.Response, attempt: int, now: float) -> float:
    retry_after = response.headers.get("retry-after", "")
    if retry_after.isdigit():
        return float(retry_after)
    reset = response.headers.get("x-ratelimit-reset", "")
    if response.headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
        return max(0.0, int(reset) - now)
    return float(2**attempt)  # 1, 2, 4 ... seconds


def send(client: httpx.Client, method: str, url: str, *, attempts: int = 4,
         sleep=time.sleep, clock=time.time, **kwargs) -> httpx.Response:
    """Send a request, retrying on rate limits, server errors and network errors.

    Returns the final response, which may still be an error: the caller decides.
    """
    for attempt in range(attempts):
        last_try = attempt == attempts - 1
        try:
            response = client.request(method, url, **kwargs)
        except httpx.TransportError:
            if last_try:
                raise
            sleep(2**attempt)
            continue
        if last_try or not is_rate_limited(response):
            return response
        wait = wait_seconds(response, attempt, clock())
        if wait > MAX_WAIT:
            raise RateLimitError(f"Rate limit reached; it resets in about {int(wait)} seconds")
        sleep(wait)
    raise AssertionError("unreachable")
