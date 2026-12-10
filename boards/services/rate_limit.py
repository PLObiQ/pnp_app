import logging

from django.conf import settings
from django.core.cache import caches
from django.http import HttpRequest

logger = logging.getLogger(__name__)


def _get_cache():
    alias = getattr(settings, 'RATE_LIMIT_CACHE_ALIAS', 'default')
    return caches[alias]


def get_client_ip(request: HttpRequest) -> str:
    remote_addr = request.META.get('REMOTE_ADDR', '')
    hops = getattr(settings, 'PROXY_HOPS', 0)
    if hops > 0:
        forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
        addresses = [
            address.strip()
            for address in forwarded_for.split(',')
            if address.strip()
        ]
        if len(addresses) >= hops:
            return addresses[-hops]
        return remote_addr or 'unknown'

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


def rate_limit_exceeded(
    request: HttpRequest,
    key_prefix: str,
    limit: int,
    window_seconds: int,
) -> bool:
    key = f'{key_prefix}{get_client_ip(request)}'
    cache = _get_cache()
    try:
        if cache.add(key, 1, window_seconds):
            return False
        count = cache.incr(key)
    except Exception:
        logger.warning('Rate limit cache failure; allowing request.', exc_info=True)
        return False
    if count > limit:
        logger.warning('rate_limit_exceeded key_prefix=%s', key_prefix)
        return True
    return False
