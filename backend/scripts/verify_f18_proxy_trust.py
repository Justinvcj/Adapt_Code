"""
Standalone proof for the F-18 fix (spoofable client IP in rate limiting).

Exercises uvicorn's real ProxyHeadersMiddleware / _TrustedHosts directly
against two configs: the old `--forwarded-allow-ips="*"` and the new
`--forwarded-allow-ips="$TRUSTED_PROXY_CIDRS"` (entrypoint.sh). No live
server or real Google LB IP is needed — this is the exact same class
uvicorn runs, driven with the attacker's and Google's roles played by
hand-built ASGI scopes.

Run: python backend/scripts/verify_f18_proxy_trust.py
"""
from uvicorn.middleware.proxy_headers import _TrustedHosts

GOOGLE_RANGES = ["35.191.0.0/16", "130.211.0.0/22"]
GOOGLE_LB_IP = "35.191.4.4"       # inside the trusted range
ATTACKER_DIRECT_IP = "203.0.113.9"  # NOT a Google range — can't reach Cloud Run this way in
                                     # practice, but prove the logic holds even if it could
SPOOFED_CLAIM = "9.9.9.9"           # whatever the attacker puts in their own X-Forwarded-For
REAL_CLIENT_IP = "198.51.100.7"     # what Google's LB actually appends


def resolve(trusted_hosts_config, direct_peer_ip, x_forwarded_for):
    trusted = _TrustedHosts(trusted_hosts_config)
    if direct_peer_ip not in trusted:
        # Middleware leaves scope["client"] alone — direct peer IS the result.
        return direct_peer_ip
    host, _port = trusted.get_trusted_client_address(x_forwarded_for)
    return host


print("=== OLD behavior: --forwarded-allow-ips=\"*\" ===")
# Attacker connects straight to the (hypothetical) exposed port and sets an
# arbitrary X-Forwarded-For. With always_trust=True, uvicorn takes hosts[0]
# — the attacker's own claim — no matter who actually connected.
old_result = resolve("*", ATTACKER_DIRECT_IP, f"{SPOOFED_CLAIM}, {REAL_CLIENT_IP}")
print(f"  attacker-controlled X-Forwarded-For: '{SPOOFED_CLAIM}, {REAL_CLIENT_IP}'")
print(f"  rate-limit key uvicorn would hand the app: {old_result}")
assert old_result == SPOOFED_CLAIM, "expected the old config to trust the spoofed claim"
print("  -> CONFIRMED: old config lets the client pick its own rate-limit key.\n")

print("=== NEW behavior: --forwarded-allow-ips=\"35.191.0.0/16,130.211.0.0/22\" ===")
# Same attacker, connecting directly (not through Google) with the same forged header.
new_result_attacker = resolve(",".join(GOOGLE_RANGES), ATTACKER_DIRECT_IP, f"{SPOOFED_CLAIM}, {REAL_CLIENT_IP}")
print(f"  attacker connects directly, claims X-Forwarded-For: '{SPOOFED_CLAIM}, {REAL_CLIENT_IP}'")
print(f"  rate-limit key: {new_result_attacker}")
assert new_result_attacker == ATTACKER_DIRECT_IP, "untrusted peer's own IP must be used, header ignored"
print("  -> header is ignored entirely; the TCP peer IP is used.\n")

# Now the genuine path: Google's LB is the direct peer (the only way to
# reach Cloud Run in production), and it appends the real client IP as the
# right-most entry after whatever the client itself sent.
new_result_real = resolve(",".join(GOOGLE_RANGES), GOOGLE_LB_IP, f"{SPOOFED_CLAIM}, {REAL_CLIENT_IP}")
print(f"  Google LB ({GOOGLE_LB_IP}) connects directly, header: '{SPOOFED_CLAIM}, {REAL_CLIENT_IP}'")
print(f"  rate-limit key: {new_result_real}")
assert new_result_real == REAL_CLIENT_IP, "expected the right-most (Google-appended) entry to win"
print("  -> CONFIRMED: new config picks the real client IP Google appended, ignores the client's own claim.\n")

print("ALL CHECKS PASSED")
