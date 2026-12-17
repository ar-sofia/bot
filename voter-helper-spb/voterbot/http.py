"""HTTP-слой. Исключения намеренно не содержат URL и тел запросов с ключами."""
import json
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

class RemoteError(Exception):
    def __init__(self, status=0, retry_after=0):
        super().__init__(f"Ошибка внешнего API ({status or 'network'})")
        self.status, self.retry_after = status, retry_after

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def post_json(url, payload, *, headers=None, timeout=30):
    req = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                  headers={"Content-Type":"application/json", **(headers or {})}, method="POST")
    try:
        with build_opener(NoRedirect()).open(req, timeout=timeout) as r:
            data = r.read(2_000_001)
            if len(data) > 2_000_000:
                raise RemoteError()
            return json.loads(data)
    except HTTPError as error:
        delay = 0
        try:
            delay = int(json.loads(error.read(16384)).get("parameters", {}).get("retry_after", 0))
        except (ValueError, TypeError, AttributeError):
            pass
        finally:
            error.close()
        raise RemoteError(error.code, delay) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise RemoteError() from None
