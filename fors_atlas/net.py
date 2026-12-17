"""HTTP access: TAP queries and file downloads, with retries."""
import csv
import http.client
import io
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "fors-atlas/0.1"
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


def reachable(url):
    """Whether the host of url accepts a connection. Spares the long wait for an answer from a site that is down."""
    parts = urllib.parse.urlsplit(url)
    try:
        socket.create_connection((parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)), 15).close()
    except OSError:
        return False
    return True


def tap_params(adql):
    return {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "MAXREC": 2000000, "QUERY": adql}


def tap_rows(body, endpoint):
    """The rows of a TAP answer in CSV as dictionaries."""
    text = body.decode("utf-8", "replace")
    # TAP reports a failed query as a VOTable, also when CSV was asked for
    if text.lstrip().startswith("<"):
        raise HttpError(f"TAP error from {endpoint}: {text[:600]}")
    return list(csv.DictReader(io.StringIO(text)))


def tap_query(endpoint, adql):
    """Run a synchronous TAP query and return the rows as dictionaries."""
    return tap_rows(fetch(endpoint, tap_params(adql), TAP_TIMEOUT, tries=6), endpoint)


def tap_async(endpoint, adql):
    """Run a TAP query as an asynchronous job and return the rows as dictionaries.

    endpoint is the address for synchronous queries, as in tap_query. A service that
    refuses those when it is busy still queues a job and runs it when it can.
    """
    jobs = endpoint.rsplit("/", 1)[0] + "/async"
    data = urllib.parse.urlencode({**tap_params(adql), "PHASE": "RUN"}).encode()
    try:
        req = urllib.request.Request(jobs, data=data, headers={"User-Agent": USER_AGENT})
        # the service answers with a redirect to the new job, which urllib follows
        with urllib.request.urlopen(req, timeout=120) as resp:
            job = resp.url
            resp.read()
    except urllib.error.HTTPError as exc:
        raise HttpError(f"HTTP {exc.code} for {jobs}") from exc
    except TRANSIENT as exc:
        raise HttpError(f"{exc} for {jobs}") from exc
    if job.rstrip("/") == jobs:
        raise HttpError(f"no job created at {jobs}")
    deadline = time.monotonic() + TAP_TIMEOUT
    while True:
        phase = fetch(job + "/phase", {}, 120, tries=4).decode().strip()
        if phase == "COMPLETED":
            return tap_rows(fetch(job + "/results/result", {}, TAP_TIMEOUT, tries=4), endpoint)
        if phase in ("ERROR", "ABORTED"):
            raise HttpError(f"asynchronous query at {jobs} ended as {phase}")
        if time.monotonic() > deadline:
            raise HttpError(f"asynchronous query at {jobs} not finished after {TAP_TIMEOUT} s")
        time.sleep(3)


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
