"""Catalogues of planetary nebulae: SIMBAD, MASH and the Gaia central stars of Chornay & Walton (2021)."""
import time
import urllib.parse

from .archive import write_csv
from .net import HttpError, fetch, tap_query

SIMBAD_COLUMNS = "main_id, ra, dec, otype, galdim_majaxis, galdim_minaxis, sp_type, rvz_radvel"
RA_STRIP = 15  # degrees
# VizieR tables: MASH (Parker et al. 2006, Miszalski et al. 2008) and
# Chornay & Walton 2021, A&A 656, A110 (Gaia EDR3 central stars, positions and status from HASH)
VIZIER_TABLES = {
    "mash1": "V/127A/mash1",
    "mash2": "V/127A/mash2",
    "chornay2021": "J/A+A/656/A110/tablea1",
}


def vizier_table(endpoint, source):
    """Return all rows of a VizieR table through the ASU interface (tab-separated)."""
    url = f"{endpoint}?-source={urllib.parse.quote(source)}&-out.all&-out.max=unlimited"
    # a busy server sometimes answers with the comment header alone
    for attempt in range(4):
        lines = [ln for ln in fetch(url, {}, 300, tries=5).decode("utf-8", "replace").splitlines()
                 if ln and not ln.startswith("#")]
        if len(lines) > 3:
            break
        time.sleep(20)
    else:
        raise HttpError(f"no table in the answer of {url}")
    # header, units, dashes, then the data
    names = lines[0].split("\t")
    return [dict(zip(names, (cell.strip() for cell in ln.split("\t")))) for ln in lines[3:]]


def identifiers(simbad, where):
    """(main_id, identifier) rows of the SIMBAD objects that satisfy the condition."""
    rows = tap_query(simbad, f"SELECT b.main_id, ids.ids FROM basic AS b JOIN ids ON ids.oidref = b.oid WHERE {where}")
    return [{"main_id": r["main_id"], "id": i} for r in rows for i in r["ids"].split("|")]


def fetch_catalogues(cfg):
    cat = cfg.catalogues
    simbad = cat["simbad_tap"]
    rows = tap_query(simbad, f"SELECT {SIMBAD_COLUMNS} FROM basic WHERE otype IN ('PN', 'PN?')")
    # The table "ids" holds all identifiers of an object in one row, separated by "|".
    # Joining "ident" instead (one row per identifier) runs into the gateway timeout
    # of the service; strips of right ascension keep each answer small as well.
    ident = []
    for ra in range(0, 360, RA_STRIP):
        ident += identifiers(simbad, f"b.otype IN ('PN', 'PN?') AND b.ra >= {ra} AND b.ra < {ra + RA_STRIP}")
    extra = cfg.scope.get("extra_objects", [])
    if extra:
        names = ",".join("'" + n.replace("'", "''") + "'" for n in extra)
        found = tap_query(simbad, (
            f"SELECT DISTINCT b.main_id, b.ra, b.dec, b.otype, b.galdim_majaxis, b.galdim_minaxis, "
            f"b.sp_type, b.rvz_radvel FROM basic AS b JOIN ident AS i ON i.oidref = b.oid WHERE i.id IN ({names})"))
        known = {r["main_id"] for r in rows}
        new = [r for r in found if r["main_id"] not in known]
        if new:
            ids = ",".join("'" + r["main_id"].replace("'", "''") + "'" for r in new)
            ident += identifiers(simbad, f"b.main_id IN ({ids})")
            rows += new
        print(f"extra objects: {len(found)} of {len(extra)} found in SIMBAD")
    write_csv(cfg.cache / "simbad_pn.csv", rows)
    write_csv(cfg.cache / "simbad_pn_ident.csv", ident)
    print(f"SIMBAD: {len(rows)} objects, {len(ident)} identifiers")
    for name, source in VIZIER_TABLES.items():
        table = vizier_table(cat["vizier"], source)
        write_csv(cfg.cache / f"{name}.csv", table)
        print(f"{source}: {len(table)} rows")
