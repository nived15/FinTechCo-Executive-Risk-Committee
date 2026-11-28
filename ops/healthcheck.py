"""Health check and retry helper for the FinTechCo payment gateway (simulated).

The upstream payment processor's SLA is a response within 5 seconds.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable

LOGGER = logging.getLogger("payment_gateway.healthcheck")

HEALTH_URL_VAR = "PAYMENT_GATEWAY_HEALTH_URL"
DEFAULT_HEALTH_URL = "http://localhost:8080/health"
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_ATTEMPTS = 5
RETRY_DELAY_SECONDS = 0.1
RETRYABLE_STATUSES = frozenset({502, 503, 504})


def fetch_status(url: str, timeout: float) -> int:
    """Return the HTTP status of a GET; connection errors and timeouts are 504."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 504


def check_with_retry(
    url: str,
    correlation_id: str,
    fetch: Callable[[str, float], int] = fetch_status,
) -> bool:
    """Call the upstream until it returns 200 or the attempts run out."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        status = fetch(url, REQUEST_TIMEOUT_SECONDS)
        LOGGER.info(
            json.dumps(
                {"correlation_id": correlation_id, "attempt": attempt, "status": status}
            )
        )
        if status == 200:
            return True
        if status not in RETRYABLE_STATUSES:
            return False
        if attempt < MAX_ATTEMPTS:
            time.sleep(RETRY_DELAY_SECONDS)
    return False


def main() -> int:
    """Exit 0 when the gateway is healthy, 1 otherwise."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    url = os.environ.get(HEALTH_URL_VAR, DEFAULT_HEALTH_URL)
    if not url.startswith(("http://", "https://")):
        LOGGER.error("%s must be an http(s) URL", HEALTH_URL_VAR)
        return 1
    return 0 if check_with_retry(url, "txn_req_healthcheck") else 1


if __name__ == "__main__":
    raise SystemExit(main())
