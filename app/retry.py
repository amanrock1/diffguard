import random
import time

import httpx

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_WAIT = 60.0  # longer than this, we stop and tell the user instead of hanging


class RateLimitError(RuntimeError):
    pass


def is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code in RETRY_STATUSES:
        return True
    # GitHub uses 403 for its limits: zero requests remaining (hourly limit), or a
    # Retry-After header (too many requests in a short time).
    headers = response.headers
    return response.status_code == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)


def backoff(attempt: int, rand=random.random) -> float:
    """1, 2, 4 ... seconds plus up to 1 s of random jitter, so many clients
    retrying at once don't all hit the server at the same moment."""
    return 2**attempt + rand()


def wait_seconds(response: httpx.Response, attempt: int, now: float, rand=random.random) -> float:
    retry_after = response.headers.get("retry-after", "")
    if retry_after.isdigit():
        return float(retry_after)
    reset = response.headers.get("x-ratelimit-reset", "")
    if response.headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
        return max(0.0, int(reset) - now)
    return backoff(attempt, rand)


def send(client: httpx.Client, method: str, url: str, *, attempts: int = 4,
         sleep=time.sleep, clock=time.time, rand=random.random, **kwargs) -> httpx.Response:
    """Send a request, retrying on rate limits, server errors and network errors
    (including timeouts).

    Returns the final response, which may still be an error: the caller decides.
    If the last attempt raises a network error, that exception is raised.
    """
    for attempt in range(attempts):
        last_try = attempt == attempts - 1
        try:
            response = client.request(method, url, **kwargs)
        except httpx.TransportError:
            if last_try:
                raise
            sleep(backoff(attempt, rand))
            continue
        if last_try or not is_rate_limited(response):
            return response
        wait = wait_seconds(response, attempt, clock(), rand)
        if wait > MAX_WAIT:
            raise RateLimitError(f"Rate limit reached; it resets in about {int(wait)} seconds")
        sleep(wait)
    raise AssertionError("unreachable")
