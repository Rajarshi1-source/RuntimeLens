"""SLO guard: stop probes that coincide with a worsening service.

Revoking whenever the error budget burns would disable debugging exactly when it is needed. So the
guard compares against the error ratio recorded at approval and acts only on a clear regression, and
only when a short and a long window agree.
"""
import copy
import functools
import http.client
import json
import os
import urllib.parse
import urllib.request

# Without `or vector(0)` a service with no errors has no 5xx series, so it would read as unknown, not as 0.
QUERY = ('(sum(rate(http_requests_total{{service="{service}",code=~"5.."}}[{window}])) or vector(0))'
         ' / sum(rate(http_requests_total{{service="{service}"}}[{window}]))')


class SloGuard:
    def __init__(self, url=None, short=None, long=None, factor=2.0, floor=0.01):
        self.url = url if url is not None else os.getenv("RL_PROMETHEUS_URL", "")
        self.short = short or os.getenv("RL_SLO_SHORT", "1m")
        self.long = long or os.getenv("RL_SLO_LONG", "5m")
        self.factor, self.floor = factor, floor        # 2x the baseline and at least +1 point

    def _ask(self, promql: str) -> list | None:
        """The series, maybe none. None: no Prometheus, or no valid answer from it."""
        if not self.url:
            return None
        try:
            with urllib.request.urlopen(f"{self.url}/api/v1/query?{urllib.parse.urlencode({'query': promql})}", timeout=2) as response:
                return list(json.load(response)["data"]["result"])
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            return None

    def error_ratio(self, service: str, window: str) -> float | None:
        """None means unknown: no Prometheus, no traffic, or no answer."""
        try:
            value = float(self._ask(QUERY.format(service=service, window=window))[0]["value"][1])
            return None if value != value else value
        except (ValueError, KeyError, IndexError, TypeError):
            return None

    def for_one_pass(self) -> tuple["SloGuard", bool]:
        """A copy that remembers its readings, and whether Prometheus answers. If not, the copy does not ask again,
        so a dead one costs 2 s per pass and not per service."""
        guard, answers = copy.copy(self), self._ask("vector(1)") is not None
        guard.url = self.url if answers else ""
        guard.error_ratio = functools.cache(guard.error_ratio)
        return guard, answers

    def baseline(self, service: str) -> float | None:
        return self.error_ratio(service, self.long)

    def regressed(self, service: str, baseline: float | None) -> bool:
        if baseline is None:
            return False
        limit = max(baseline * self.factor, baseline + self.floor)
        for window in (self.short, self.long):         # stop at the first answer that settles it
            reading = self.error_ratio(service, window)
            if reading is None or reading <= limit:
                return False
        return True
