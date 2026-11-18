"""Public-host-only Access verification. Never authenticate a Django user from a header."""
import json
from functools import lru_cache
from pathlib import Path
from django.conf import settings

PUBLIC_HOST = 'cost.ban-butterfly.top'
ISSUER = 'https://nexus-vscode.cloudflareaccess.com'
AUDIENCE = 'b948002a6d39b74f16355ec2d31ad72954c9c034a8b8103c6b608cec504fb015'

@lru_cache(maxsize=2)
def _read_config(path, stamp):
    return json.loads(Path(path).read_text(encoding='utf-8'))

def configuration():
    path = Path(getattr(settings, 'CLOUDFLARE_ACCESS_CONFIG', '/config/cloudflare-access.json'))
    return _read_config(str(path), path.stat().st_mtime_ns)

@lru_cache(maxsize=1)
def key_client():
    import jwt
    return jwt.PyJWKClient(ISSUER + '/cdn-cgi/access/certs', cache_jwk_set=True, lifespan=300, timeout=5)

def verify(request):
    """Called before session/CSRF/auth middleware; no JWT or exception details are logged."""
    host = request.get_host().split(':', 1)[0].lower()
    if host != PUBLIC_HOST:
        # A misconfigured tunnel must not rewrite the public Host to a trusted LAN/Tailnet Host.
        if request.META.get('HTTP_CF_CONNECTING_IP') or request.META.get('HTTP_CF_RAY'):
            return False
        return True
    try:
        config = configuration()
        policy = config.get('email_policy', 'local')
        emails = config.get('allowed_emails')
        if (config.get('enabled') is not True or config.get('issuer') != ISSUER or config.get('audience') != AUDIENCE
                or policy not in ('local', 'access_application')):
            return False
        if policy == 'local' and (
            not isinstance(emails, list) or not emails or len(emails) > 50
            or any(not isinstance(e, str) or '@' not in e or '*' in e for e in emails)
        ):
            return False
        token = request.META.get('HTTP_CF_ACCESS_JWT_ASSERTION', '')
        if not isinstance(token, str) or not 40 <= len(token) <= 16384:
            return False
        import jwt
        key = key_client().get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=['RS256'], audience=AUDIENCE, issuer=ISSUER,
                            leeway=30, options={'require': ['exp', 'iat', 'iss', 'aud', 'sub', 'email', 'type']})
        if claims['type'] != 'app' or not isinstance(claims['email'], str):
            return False
        email = claims['email'].strip().casefold()
        subject = claims['sub']
        if email.count('@') != 1 or not all(email.split('@')) or any(c.isspace() for c in email):
            return False
        if not isinstance(subject, str) or not subject.strip():
            return False
        if policy == 'local' and email not in {e.strip().casefold() for e in emails}:
            return False
        request.cloudflare_access_identity = {'email': email, 'sub': subject}
        return True
    except Exception:
        # Missing config, unavailable keys, malformed/forged/expired JWT: fail closed.
        return False
