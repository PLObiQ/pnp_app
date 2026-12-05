from django.conf import settings
from django.core.cache import cache


def get_client_ip(request):
    remote_addr = request.META.get('REMOTE_ADDR', '')
    trusted_proxies = getattr(settings, 'TRUSTED_PROXY_IPS', set())
    if not remote_addr or remote_addr not in trusted_proxies:
        return remote_addr or 'unknown'

    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    addresses = [address.strip() for address in forwarded_for.split(',') if address.strip()]
    if not addresses:
        return remote_addr
    for address in reversed(addresses):
        if address not in trusted_proxies:
            return address
    return remote_addr


def rate_limit_exceeded(request, key_prefix, limit, window_seconds):
    key = f'{key_prefix}{get_client_ip(request)}'
    try:
        if cache.add(key, 1, window_seconds):
            return False
        count = cache.incr(key)
    except Exception:
        return False
    return count > limit
