import httpx
import pytest

from app.retry import RateLimitError, backoff, send


def client_from(*responses):
    """A client whose server returns the given responses in order."""
    queue = list(responses)

    def handler(request):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_retries_429_using_retry_after():
    waits = []
    client = client_from(httpx.Response(429, headers={"retry-after": "3"}), httpx.Response(200))
    assert send(client, "GET", "https://x.test", sleep=waits.append).status_code == 200
    assert waits == [3.0]


def test_waits_for_github_rate_limit_reset():
    waits = []
    limited = httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1010"})
    client = client_from(limited, httpx.Response(200))
    send(client, "GET", "https://x.test", sleep=waits.append, clock=lambda: 1000)
    assert waits == [10.0]


def test_long_rate_limit_stops_with_clear_error():
    limited = httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "5000"})
    with pytest.raises(RateLimitError, match="4000 seconds"):
        send(client_from(limited), "GET", "https://x.test", sleep=lambda s: None, clock=lambda: 1000)


def test_github_burst_limit_is_retried():
    waits = []
    limited = httpx.Response(403, headers={"x-ratelimit-remaining": "4000", "retry-after": "30"})
    assert send(client_from(limited, httpx.Response(200)), "GET", "https://x.test",
                sleep=waits.append).status_code == 200
    assert waits == [30.0]


def test_plain_403_is_not_retried():
    client = client_from(httpx.Response(403))
    assert send(client, "GET", "https://x.test", sleep=lambda s: 1 / 0).status_code == 403


def test_network_errors_and_5xx_back_off_then_give_up():
    waits = []
    client = client_from(httpx.ConnectError("down"), *[httpx.Response(503)] * 3)
    assert send(client, "GET", "https://x.test", sleep=waits.append, rand=lambda: 0.0).status_code == 503
    assert waits == [1, 2, 4]


def test_timeout_is_retried_and_raised_after_last_attempt():
    waits = []
    client = client_from(*[httpx.ReadTimeout("The read operation timed out")] * 3)
    with pytest.raises(httpx.ReadTimeout):
        send(client, "GET", "https://x.test", attempts=3, sleep=waits.append, rand=lambda: 0.5)
    assert waits == [1.5, 2.5]


def test_backoff_jitter_stays_within_one_second():
    assert backoff(3, rand=lambda: 0.0) == 8
    assert 8 <= backoff(3) < 9
