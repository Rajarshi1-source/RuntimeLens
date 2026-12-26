"""Who a worker is. In Kubernetes it sends a token that the cluster made for its pod, and the cluster says whose it is.

The lab has no cluster to ask, so Compose uses one static token for all workers. Nothing falls back to that:
RL_WORKLOAD_AUTH must name one of the two.
"""
import hashlib
import http.client
import json
import logging
import os
import ssl
import time
import urllib.request
import uuid

log = logging.getLogger("runtimelens")
AUDIENCE = "runtimelens"                               # not the API server's own audience, so a default token is useless here
ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount/"
POD = "authentication.kubernetes.io/pod-uid"


class Unavailable(Exception):
    """The cluster gave no answer. That is neither yes nor no."""


class TokenReviewer:
    def __init__(self, url: str, ca_file: str | None, token_file: str, cache_s=60.0):
        self.url, self.token_file, self.cache_s = url + "/apis/authentication.k8s.io/v1/tokenreviews", token_file, cache_s
        self.known: dict[str, tuple[float, tuple[str, uuid.UUID]]] = {}
        self.http = urllib.request.build_opener(       # never through a proxy: the request carries two tokens
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_file)))

    def review(self, token: str) -> tuple[str, uuid.UUID] | None:
        """The account and pod a token was made for, or None. A deleted pod's token works for cache_s at most."""
        if token.count(".") != 2:                      # not a service account token, so do not bother the cluster
            return None
        key, now = hashlib.sha256(token.encode()).hexdigest(), time.monotonic()
        found = self.known.get(key)
        if found and found[0] > now:
            return found[1]
        owner = self._ask(token)
        self.known = {k: v for k, v in list(self.known.items()) if v[0] > now}
        if owner:
            self.known[key] = (now + self.cache_s, owner)
        return owner

    def _ask(self, token: str) -> tuple[str, uuid.UUID] | None:
        body = {"apiVersion": "authentication.k8s.io/v1", "kind": "TokenReview",
                "spec": {"token": token, "audiences": [AUDIENCE]}}
        try:
            with open(self.token_file, encoding="utf-8") as handle:        # each time, because it is rotated
                own = handle.read().strip()
            request = urllib.request.Request(self.url, json.dumps(body).encode(), headers={
                "Authorization": "Bearer " + own, "Content-Type": "application/json"})
            with self.http.open(request, timeout=2) as response:
                status = json.load(response)["status"]
            if not status.get("authenticated") or AUDIENCE not in status.get("audiences", ()):
                return None
            user = status["user"]
            pod = (user.get("extra") or {}).get(POD)
            return (user["username"], uuid.UUID(pod[0])) if pod else None  # made by hand, so it belongs to no pod
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as error:
            log.warning("token review failed: %s %s", type(error).__name__, getattr(error, "code", ""))
            raise Unavailable from None


def workload_reviewer() -> TokenReviewer | None:
    """None means static tokens."""
    choice = os.getenv("RL_WORKLOAD_AUTH")
    if choice == "static":
        return None
    if choice != "kubernetes":
        raise SystemExit("Set RL_WORKLOAD_AUTH to 'kubernetes', or to 'static' for a lab where all workers share one token")
    host, port = os.getenv("KUBERNETES_SERVICE_HOST"), os.getenv("KUBERNETES_SERVICE_PORT", "443")
    url = os.getenv("RL_KUBE_API") or (host and f"https://{f'[{host}]' if ':' in host else host}:{port}")
    if not url:
        raise SystemExit("RL_WORKLOAD_AUTH=kubernetes works inside a cluster. Outside one, set RL_KUBE_API")
    return TokenReviewer(url, os.getenv("RL_KUBE_CA_FILE", ACCOUNT + "ca.crt") or None,
                         os.getenv("RL_KUBE_TOKEN_FILE", ACCOUNT + "token"))
