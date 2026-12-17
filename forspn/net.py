"""HTTP access: TAP queries and file downloads, with retries."""
import csv
import http.client
import io
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "forspn/0.1"
RETRY_STATUS = {429, 500, 502, 503, 504}
# a connection that drops while the body is read raises http.client.IncompleteRead
TRANSIENT = (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)
TAP_TIMEOUT = 900


class HttpError(RuntimeError):
    pass


def fetch(url, params, timeout, tries):
    """GET url and return the response body. Server errors and timeouts are retried."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    wait = 5.0
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRY_STATUS or attempt == tries:
                raise HttpError(f"HTTP {exc.code} for {url}") from exc
        except TRANSIENT as exc:
            if attempt == tries:
                raise HttpError(f"{exc} for {url}") from exc
        time.sleep(wait)
        wait = min(wait * 2, 120.0)
    raise HttpError(f"no response from {url}")


def tap_query(endpoint, adql):
    """Run a synchronous TAP query and return the rows as dictionaries."""
    params = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "MAXREC": 2000000, "QUERY": adql}
    text = fetch(endpoint, params, TAP_TIMEOUT, tries=6).decode("utf-8", "replace")
    # TAP reports a failed query as a VOTable, also when CSV was asked for
    if text.lstrip().startswith("<"):
        raise HttpError(f"TAP error from {endpoint}: {text[:600]}")
    return list(csv.DictReader(io.StringIO(text)))


def download(url, dest):
    """Download url to a temporary file next to dest. Returns (size, file name sent by the server, temporary path)."""
    tmp = dest.with_name(dest.name + ".part")
    wait = 5.0
    for attempt in range(1, 5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=600) as resp, open(tmp, "wb") as out:
                name = resp.headers.get_filename() or ""
                size = 0
                while chunk := resp.read(1 << 20):
                    out.write(chunk)
                    size += len(chunk)
            return size, name, tmp
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRY_STATUS or attempt == 4:
                tmp.unlink(missing_ok=True)
                raise HttpError(f"HTTP {exc.code} for {url}") from exc
        except TRANSIENT as exc:
            if attempt == 4:
                tmp.unlink(missing_ok=True)
                raise HttpError(f"{exc} for {url}") from exc
        time.sleep(wait)
        wait *= 2
    raise HttpError(f"no response from {url}")
