"""SLO guard: stop probes that coincide with a worsening service.

Revoking whenever the error budget burns would disable debugging exactly when it is needed. So the
guard compares against the error ratio recorded at approval and acts only on a clear regression, and
only when a short and a long window agree.
"""
import json
import os
import urllib.parse
import urllib.request

QUERY = ('sum(rate(http_requests_total{{service="{service}",code=~"5.."}}[{window}]))'
         ' / sum(rate(http_requests_total{{service="{service}"}}[{window}]))')


class SloGuard:
    def __init__(self, url=None, short=None, long=None, factor=2.0, floor=0.01):
        self.url = url if url is not None else os.getenv("RL_PROMETHEUS_URL", "")
        self.short = short or os.getenv("RL_SLO_SHORT", "1m")
        self.long = long or os.getenv("RL_SLO_LONG", "5m")
        self.factor, self.floor = factor, floor        # 2x the baseline and at least +1 point

    def error_ratio(self, service: str, window: str) -> float | None:
        """None means unknown: no Prometheus, no traffic, or no answer."""
        if not self.url:
            return None
        query = urllib.parse.urlencode({"query": QUERY.format(service=service, window=window)})
        try:
            with urllib.request.urlopen(f"{self.url}/api/v1/query?{query}", timeout=2) as response:
                result = json.load(response)["data"]["result"]
            value = float(result[0]["value"][1]) if result else None
            return None if value is None or value != value else value
        except (OSError, ValueError, KeyError, IndexError):
            return None

    def baseline(self, service: str) -> float | None:
        return self.error_ratio(service, self.long)

    def regressed(self, service: str, baseline: float | None) -> bool:
        if baseline is None:
            return False
        limit = max(baseline * self.factor, baseline + self.floor)
        readings = [self.error_ratio(service, w) for w in (self.short, self.long)]
        return all(r is not None and r > limit for r in readings)
