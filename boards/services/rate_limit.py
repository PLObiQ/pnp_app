import logging

from django.conf import settings
from django.core.cache import caches
from django.http import HttpRequest

logger = logging.getLogger(__name__)


def _get_cache():
    alias = getattr(settings, 'RATE_LIMIT_CACHE_ALIAS', 'default')
    return caches[alias]


def get_client_ip(request: HttpRequest) -> str:
    """Zwróć adres klienta, licząc zaufane proxy od końca X-Forwarded-For.

    Przy braku zaufanych proxy lub zbyt krótkim nagłówku używany jest
    REMOTE_ADDR, żeby nie dało się podszyć adresu lewymi wpisami nagłówka.
    """
    remote_addr = request.META.get('REMOTE_ADDR', '')
    hops = getattr(settings, 'PROXY_HOPS', 0)
    if hops <= 0:
        return remote_addr or 'unknown'

    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    addresses = [address.strip() for address in forwarded_for.split(',') if address.strip()]
    if len(addresses) >= hops:
        return addresses[-hops]
    return remote_addr or 'unknown'


def rate_limit_exceeded(
    request: HttpRequest,
    key_prefix: str,
    limit: int,
    window_seconds: int,
) -> bool:
    """Sprawdź limit w oknie czasowym dla adresu klienta.

    Przy awarii cache żądanie jest przepuszczane (fail-open), żeby limit nie
    blokował aplikacji, gdy cache jest niedostępny.
    """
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
