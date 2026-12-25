"""Pure ASGI middleware: opens the request scope and drives entry gating."""
import re
import secrets

from .spec import subject_ref

_TRACEPARENT = re.compile(rb"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


class LensMiddleware:
    """subject_header must be set by a trusted gateway after authentication, never by the client."""

    def __init__(self, app, engine):
        self.app, self.engine = app, engine
        self.header = engine.policy.subject_header.lower().encode()
        self.salt = engine.policy.subject_salt

    async def __call__(self, scope, receive, send):
        engine = self.engine
        if scope["type"] != "http" or not engine.probes:   # idle path: one dict truth test
            return await self.app(scope, receive, send)
        subject = trace = None
        for name, value in scope["headers"]:
            if name == self.header:
                subject = subject_ref(self.salt, value)              # the raw header bytes
            elif name == b"traceparent" and (match := _TRACEPARENT.match(value)):
                trace = match.group(1).decode()
        if subject not in engine.by_subject:               # a bystander: no scope, no trace id, no lock
            return await self.app(scope, receive, send)
        handle = engine.enter(subject, trace or secrets.token_hex(16))
        try:
            return await self.app(scope, receive, send)
        finally:
            engine.exit(handle)
