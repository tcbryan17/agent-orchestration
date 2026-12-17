"""Per-IP rate limiting and a daily spend cap for the public API, hand-rolled and in memory.

Same design as the sibling project `multimodal-doc-rag` (its ratelimit.py), cut down to what
this API needs. **Per-process**: the counts live in this process's memory, which is correct
only while the API runs as one machine (ADR 0006 will say so for hosting). A restart forgets
the IP counts and daily reservations. The OpenRouter key's credit limit survives restarts.

The limiter is a sliding-window log: for each IP we keep the times of its accepted requests
and count those inside the window. Unlike a fixed window it has no burst-at-the-boundary
loophole, and it can say exactly how long until the next request is allowed. Rejected
requests are not recorded, so hammering a 429 does not extend your own ban.
"""

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from ipaddress import IPv6Address, ip_address

from fastapi import Request

# Bound on distinct IPs remembered, so a client rotating source addresses cannot grow memory
# without limit. Least recently seen IPs are dropped first.
MAX_TRACKED_IPS = 10_000


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_s: int = 0  # whole seconds, at least 1 when not allowed


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_tracked: int = MAX_TRACKED_IPS,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._limit = limit
        self._window_s = window_s
        self._clock = clock
        self._max_tracked = max_tracked
        # Routes run on several threads; the lock makes check-then-record atomic.
        self._lock = threading.Lock()
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, key: str) -> Decision:
        """Record the request and allow it, or refuse it and say when to retry."""
        now = self._clock()
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                hits = self._hits[key] = deque()
                while len(self._hits) > self._max_tracked:
                    self._hits.popitem(last=False)
            else:
                self._hits.move_to_end(key)
            while hits and now - hits[0] >= self._window_s:
                hits.popleft()
            if len(hits) >= self._limit:
                return Decision(False, max(1, math.ceil(hits[0] + self._window_s - now)))
            hits.append(now)
            return Decision(True)


def client_ip(request: Request, trusted_proxy_hops: int) -> str:
    """The address to rate-limit.

    Default (0 hops): the TCP peer, the only address a client cannot fake. Behind a proxy the
    peer is the proxy for everyone, so we read `X-Forwarded-For`: each trusted proxy appends
    the address it saw on the right, so with N trusted hops we take the Nth entry from the
    right. Too high lets a client pick its own bucket; too low limits the proxy as one visitor.
    A header with fewer entries than N falls back to the peer.
    """
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_hops <= 0:
        return peer
    parts = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    if len(parts) < trusted_proxy_hops:
        return peer
    try:
        address = ip_address(parts[-trusted_proxy_hops].strip())
    except ValueError:
        return peer
    if isinstance(address, IPv6Address):
        return str(address.ipv4_mapped or address)
    return str(address)


class DailySpend:
    """A UTC-day dollar cap across all runs, using reserve then settle.

    Starting a run reserves its worst case (the per-run `Limits.max_usd`) so ten runs started
    at once cannot together overshoot the day's cap; when the run ends the reservation is
    replaced by what it really cost. Settled spend resets at 00:00 UTC; open reservations
    carry over until the run settles, with the cost booked on the day it settles.
    """

    def __init__(
        self, cap_usd: Decimal, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._cap = cap_usd
        self._now = now
        self._lock = threading.Lock()
        self._day = now().date()
        self._settled = Decimal(0)
        self._reserved = Decimal(0)

    def _roll(self) -> None:
        today = self._now().date()
        if today != self._day:
            self._day, self._settled = today, Decimal(0)

    def reserve(self, amount: Decimal) -> bool:
        with self._lock:
            self._roll()
            if self._settled + self._reserved + amount > self._cap:
                return False
            self._reserved += amount
            return True

    def settle(self, reserved: Decimal, actual: Decimal) -> None:
        with self._lock:
            self._roll()
            self._reserved -= reserved
            self._settled += actual

    @property
    def spent(self) -> Decimal:
        with self._lock:
            self._roll()
            return self._settled + self._reserved

    def seconds_until_reset(self) -> int:
        now = self._now()
        tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
        return max(1, math.ceil((tomorrow - now).total_seconds()))
