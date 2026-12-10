import ipaddress
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from fastapi import FastAPI, Request
from app.core.config import settings

import re
_TRUSTED_PROXIES = []
for c in re.split(r"[,;]", getattr(settings, "TRUSTED_PROXY_CIDRS", "") or ""):
    c = c.strip()
    if c:
        try:
            _TRUSTED_PROXIES.append(ipaddress.ip_network(c))
        except ValueError:
            pass

def get_real_ip(request: Request) -> str:
    # Defense-in-depth re-check of the same TRUSTED_PROXY_CIDRS uvicorn's
    # ProxyHeadersMiddleware was just told to honor via entrypoint.sh's
    # --forwarded-allow-ips. By the time this runs, request.client.host has
    # ALREADY been rewritten by that middleware to the real client IP (if the
    # direct TCP peer was a trusted proxy) or left as the direct peer
    # (otherwise) — see entrypoint.sh for why --forwarded-allow-ips="*" made
    # this check meaningless (it let uvicorn rewrite scope["client"] from
    # ANY peer using the attacker-controlled left-most X-Forwarded-For
    # entry, before this function ever ran). This function's own logic now
    # mostly just re-confirms uvicorn's result; it still matters for local
    # dev / tests run without --proxy-headers.
    peer = request.client.host if request.client else "0.0.0.0"
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if any(peer_ip in net for net in _TRUSTED_PROXIES):
        fwd = request.headers.get("X-Forwarded-For")
        if fwd:
            return fwd.split(",")[-1].strip()
    return peer

limiter = Limiter(key_func=get_real_ip)

def setup_rate_limiting(app: FastAPI):
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
