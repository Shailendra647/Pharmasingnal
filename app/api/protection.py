"""Security headers and request protection middleware."""

from flask import request, g
import time


def add_security_headers(response):
    """Add security headers to all responses."""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    csp = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self';"
    )
    response.headers["Content-Security-Policy"] = csp
    return response


def rate_limit_key():
    """Generate a rate-limit key based on IP."""
    return request.remote_addr or "unknown"


def init_protection(app):
    """Initialize security protection on the Flask app."""
    app.after_request(add_security_headers)
