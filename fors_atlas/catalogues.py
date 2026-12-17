"""Catalogues of planetary nebulae: SIMBAD, MASH and the Gaia central stars of Chornay & Walton (2021)."""
import re
import time
import urllib.parse

from . import binaries
from .archive import write_csv
from .net import TAP_TIMEOUT, HttpError, fetch, reachable, tap_async, tap_params, tap_rows

SIMBAD_COLUMNS = "main_id, ra, dec, otype, galdim_majaxis, galdim_minaxis, sp_type, rvz_radvel"
RA_STRIP = 15  # degrees
# VizieR tables: MASH (Parker et al. 2006, Miszalski et al. 2008) and
# Chornay & Walton 2021, A&A 656, A110 (Gaia EDR3 central stars, positions and status from HASH)
VIZIER_TABLES = {
    "mash1": "V/127A/mash1",
    "mash2": "V/127A/mash2",
    "chornay2021": "J/A+A/656/A110/tablea1",
}


class Sites:
    """The sites of one service, the CDS and its mirrors, asked in turn until one answers."""

    def __init__(self, service, urls):
        self.service = service
        self.urls = list(urls)

    def ask(self, question):
        """question(url) of the first site that answers. That site is asked first from then on."""
        problems = []
        for url in list(self.urls):
            host = urllib.parse.urlsplit(url).hostname
            if not reachable(url):
                problems.append(f"{host}: no connection")
                continue
            try:
                answer = question(url)
            except HttpError as exc:
                # the text of the error ends with the address, which is long for a query
                problems.append(f"{host}: {str(exc).split(' for http')[0][:120]}")
                continue
            self.urls.remove(url)
            self.urls.insert(0, url)
            return answer
        raise HttpError(f"{self.service}: no site answered ({'; '.join(problems)})")


def simbad_rows(url, adql, busy):
    """Rows of a SIMBAD TAP query at one site; busy holds the sites that refused a synchronous query."""
    if url not in busy:
        try:
            return tap_rows(fetch(url, tap_params(adql), TAP_TIMEOUT, tries=3), url)
        except HttpError as exc:
            # HttpError carries the status only in its text. After a server error (503 with
            # "TAP service too busy", 504 from its gateway) the query goes in again as an
            # asynchronous job, which SIMBAD queues. Other errors are final for this site,
            # like the 404 of a site that is down.
            if not re.search(r"HTTP 5\d\d", str(exc)):
                raise
            busy.add(url)
    return tap_async(url, adql)


def vizier_table(endpoint, source):
    """Return all rows of a VizieR table through the ASU interface (tab-separated)."""
    url = f"{endpoint}?-source={urllib.parse.quote(source)}&-out.all&-out.max=unlimited"
    # A busy server sometimes answers with the comment header alone or with part of the
    # table, and nothing in the answer says so. An answer therefore counts only when the
    # next one has the same number of lines.
    counts = []
    for attempt in range(6):
        lines = [ln for ln in fetch(url, {}, 300, tries=5).decode("utf-8", "replace").splitlines()
                 if ln and not ln.startswith("#")]
        counts.append(len(lines))
        if len(lines) > 3 and counts[-2:-1] == [len(lines)]:
            break
        if len(lines) <= 3:
            time.sleep(20)
    else:
        raise HttpError(f"answers of {counts} lines, no two alike in a row, for {url}")
    # header, units, dashes, then the data
    names = lines[0].split("\t")
    return [dict(zip(names, (cell.strip() for cell in ln.split("\t")))) for ln in lines[3:]]


def identifiers(simbad, where):
    """(main_id, identifier) rows of the SIMBAD objects that satisfy the condition."""
    rows = simbad(f"SELECT b.main_id, ids.ids FROM basic AS b JOIN ids ON ids.oidref = b.oid WHERE {where}")
    return [{"main_id": r["main_id"], "id": i} for r in rows for i in r["ids"].split("|")]


def fetch_catalogues(cfg):
    # Each source on its own: one that is down must not keep the others from being updated.
    problems = []
    for source in (fetch_simbad, fetch_vizier, binaries.fetch_list):
        try:
            source(cfg)
        except HttpError as exc:
            problems.append(f"catalogues: {exc}")
    if problems:
        # every table is written only after it has arrived complete, so the earlier ones are intact
        names = ["simbad_pn", "simbad_pn_ident", *VIZIER_TABLES, "bcspn"]
        kept = all((cfg.cache / f"{name}.csv").exists() for name in names)
        raise SystemExit("\n".join(problems) + "\n" + (
            f"The tables fetched earlier stay in {cfg.cache}; the other steps use them."
            if kept else "Run this step again later: 'fors-atlas match' needs these tables."))


def fetch_simbad(cfg):
    cat = cfg.catalogues
    sites = Sites("SIMBAD", cat["simbad_tap"])
    busy = set()

    def simbad(adql):
        return sites.ask(lambda url: simbad_rows(url, adql, busy))

    rows = simbad(f"SELECT {SIMBAD_COLUMNS} FROM basic WHERE otype IN ('PN', 'PN?')")
    # The table "ids" holds all identifiers of an object in one row, separated by "|".
    # Joining "ident" instead (one row per identifier) runs into the gateway timeout
    # of the service; strips of right ascension keep each answer small as well.
    ident = []
    for ra in range(0, 360, RA_STRIP):
        ident += identifiers(simbad, f"b.otype IN ('PN', 'PN?') AND b.ra >= {ra} AND b.ra < {ra + RA_STRIP}")
    extra = cfg.scope.get("extra_objects", [])
    if extra:
        names = ",".join("'" + n.replace("'", "''") + "'" for n in extra)
        found = simbad(
            f"SELECT DISTINCT b.main_id, b.ra, b.dec, b.otype, b.galdim_majaxis, b.galdim_minaxis, "
            f"b.sp_type, b.rvz_radvel FROM basic AS b JOIN ident AS i ON i.oidref = b.oid WHERE i.id IN ({names})")
        known = {r["main_id"] for r in rows}
        new = [r for r in found if r["main_id"] not in known]
        if new:
            ids = ",".join("'" + r["main_id"].replace("'", "''") + "'" for r in new)
            ident += identifiers(simbad, f"b.main_id IN ({ids})")
            rows += new
        print(f"extra objects: {len(found)} of {len(extra)} found in SIMBAD")
    write_csv(cfg.cache / "simbad_pn.csv", rows)
    write_csv(cfg.cache / "simbad_pn_ident.csv", ident)
    print(f"SIMBAD: {len(rows)} objects, {len(ident)} identifiers from {urllib.parse.urlsplit(sites.urls[0]).hostname}"
          + (" (asynchronous queries, the site was busy)" if sites.urls[0] in busy else ""))


def fetch_vizier(cfg):
    vizier = Sites("VizieR", cfg.catalogues["vizier"])
    for name, source in VIZIER_TABLES.items():
        table = vizier.ask(lambda url: vizier_table(url, source))
        write_csv(cfg.cache / f"{name}.csv", table)
        print(f"{source}: {len(table)} rows from {urllib.parse.urlsplit(vizier.urls[0]).hostname}")
