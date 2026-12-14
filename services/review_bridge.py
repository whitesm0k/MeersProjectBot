"""Private API client. Never forward the bridge credential on redirects."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ReviewError(Exception):
    pass


def guild_id():
    return os.getenv('DISCORD_GUILD_ID', '').strip()


def enabled():
    return bool(os.getenv('MEERS_SITE_URL') or os.getenv('REVIEW_BRIDGE_TOKEN'))


def validate():
    url = urllib.parse.urlsplit(os.getenv('MEERS_SITE_URL', ''))
    local = url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1')
    if not url.hostname or (url.scheme != 'https' and not local) or url.username or url.query or url.fragment:
        raise ValueError('MEERS_SITE_URL must be a direct HTTPS URL')
    if len(os.getenv('REVIEW_BRIDGE_TOKEN', '')) < 32 or not guild_id().isdigit():
        raise ValueError('Check REVIEW_BRIDGE_TOKEN and DISCORD_GUILD_ID')


def api(path, payload):
    validate()
    headers = {'X-Review-Bridge-Token': os.environ['REVIEW_BRIDGE_TOKEN'],
               'X-Discord-Guild': guild_id(), 'Content-Type': 'application/json'}
    url = os.environ['MEERS_SITE_URL'].rstrip('/') + '/api/bridge/reviews' + path
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=12) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 403, 409, 429) and exc.headers.get_content_type() == 'application/json':
            raise ReviewError(json.load(exc)['error']) from exc
        raise


def submit(item):
    return api('', dict(author_id=str(item['author_id']), product=item['product'],
                        text=item['text'], rating=item['rating']))


def sync(tracked):
    return api('/sync', {'tracked': tracked})


def update(rid, status, **extra):
    return api('/' + urllib.parse.quote(rid, safe='') + '/status', {'status': status, **extra})
