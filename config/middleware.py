CSP = (
    "default-src 'self'; "
    "img-src 'self' data: https://geekdo-images.com https://*.geekdo-images.com "
    'https://boardgamegeek.com https://*.boardgamegeek.com; '
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

SECURITY_HEADERS = {
    'Content-Security-Policy': CSP,
    'Permissions-Policy': ('camera=(), microphone=(), geolocation=(), payment=(), usb=()'),
}


def add_csp_header(headers, path, url):
    for name, value in SECURITY_HEADERS.items():
        headers[name] = value


class ContentSecurityPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response
