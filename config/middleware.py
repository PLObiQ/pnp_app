CSP = (
    "default-src 'self'; "
    "img-src 'self' data: https://geekdo-images.com https://*.geekdo-images.com "
    "https://boardgamegeek.com https://*.boardgamegeek.com; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def add_csp_header(headers, path, url):
    headers['Content-Security-Policy'] = CSP


class ContentSecurityPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', CSP)
        return response
