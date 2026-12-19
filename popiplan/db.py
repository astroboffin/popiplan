"""SQLite database: what was selected, downloaded, reduced and produced."""
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS programme(
    prog_id TEXT PRIMARY KEY, title TEXT, pi_coi TEXT);

-- one row per planetary nebula with at least one selected frame
CREATE TABLE IF NOT EXISTS pn(
    pn_id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name TEXT, png TEXT,
    ra REAL, dec REAL, glon REAL, glat REAL, coord_source TEXT,
    simbad_id TEXT, otype TEXT, sp_type TEXT, rv REAL, simbad_maj_arcmin REAL, simbad_min_arcmin REAL,
    mash_status TEXT, mash_name TEXT, mash_maj_arcsec REAL, mash_min_arcsec REAL,
    mash_morph TEXT, mash_cs TEXT, mash_comments TEXT,
    hash_status TEXT, hash_radius_arcsec REAL,
    gaia_id TEXT, gaia_ra REAL, gaia_dec REAL, gaia_g REAL, gaia_bp_rp REAL,
    gaia_plx REAL, gaia_plx_err REAL, gaia_reliability REAL,
    dist_pc REAL, dist_lo_pc REAL, dist_hi_pc REAL,
    in_popiplan INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pn_ident(
    pn_id INTEGER REFERENCES pn, ident TEXT, PRIMARY KEY(pn_id, ident));
-- entries of the list of binary central stars that belong to a PN; certain = 0 for candidates
CREATE TABLE IF NOT EXISTS pn_binary(
    pn_id INTEGER REFERENCES pn, name TEXT, kind TEXT, certain INTEGER, flag TEXT, period TEXT,
    phot_type TEXT, spectroscopy TEXT, note TEXT, refs TEXT, updated TEXT, sep_arcsec REAL);
CREATE INDEX IF NOT EXISTS pn_binary_pn ON pn_binary(pn_id);
-- catalogue number of a nebula, given once and quoted outside the catalogue. By slug and not
-- by pn_id: the row of a nebula left without frames and products is deleted from pn, and the
-- nebula gets its number back if it returns.
CREATE TABLE IF NOT EXISTS pn_number(slug TEXT PRIMARY KEY, number INTEGER NOT NULL UNIQUE);

-- selected raw science frames (one file per chip)
CREATE TABLE IF NOT EXISTS frame(
    dp_id TEXT PRIMARY KEY, pn_id INTEGER REFERENCES pn, match_class TEXT, sep_arcmin REAL,
    instrument TEXT, ins_mode TEXT, dp_tech TEXT, dp_type TEXT,
    object TEXT, target TEXT, ob_name TEXT, ra REAL, dec REAL,
    date_obs TEXT, night TEXT, exposure REAL, filter TEXT, grism TEXT, slit TEXT, chip TEXT,
    tpl_id TEXT, prog_id TEXT, release_date TEXT, public INTEGER, size_kb REAL);
CREATE INDEX IF NOT EXISTS frame_pn ON frame(pn_id);

-- calibration association of a science frame, as returned by the archive
CREATE TABLE IF NOT EXISTS assoc(
    dp_id TEXT PRIMARY KEY REFERENCES frame, category TEXT, complete INTEGER, certified INTEGER,
    messages TEXT, tree TEXT, fetched TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS assoc_file(
    dp_id TEXT REFERENCES frame, file_id TEXT, category TEXT, PRIMARY KEY(dp_id, file_id));
CREATE INDEX IF NOT EXISTS assoc_file_id ON assoc_file(file_id);

-- every file to download: science frames, raw calibrations, static tables
CREATE TABLE IF NOT EXISTS file(
    file_id TEXT PRIMARY KEY, category TEXT, url TEXT, size INTEGER,
    path TEXT, status TEXT, error TEXT, updated TEXT);

-- recipe runs; key is a hash of recipe, inputs and parameters
CREATE TABLE IF NOT EXISTS job(
    key TEXT PRIMARY KEY, recipe TEXT, label TEXT, status TEXT, message TEXT,
    outdir TEXT, seconds REAL, updated TEXT);

-- outcome of each processing step for each science frame
CREATE TABLE IF NOT EXISTS frame_status(
    dp_id TEXT REFERENCES frame, step TEXT, status TEXT, message TEXT, updated TEXT,
    PRIMARY KEY(dp_id, step));

-- what the web site links to
CREATE TABLE IF NOT EXISTS product(
    product_id INTEGER PRIMARY KEY, pn_id INTEGER REFERENCES pn, kind TEXT, label TEXT,
    path TEXT UNIQUE, instrument TEXT, setup TEXT, chip TEXT, exptime REAL, n_frames INTEGER,
    date_obs TEXT, prog_ids TEXT, dp_ids TEXT, meta TEXT, updated TEXT);
CREATE INDEX IF NOT EXISTS product_pn ON product(pn_id);
-- facts about the reduction that the pages state; the pages are also made where no pipeline is installed
CREATE TABLE IF NOT EXISTS run_info(key TEXT PRIMARY KEY, value TEXT);
"""


def connect(cfg):
    cfg.data.mkdir(parents=True, exist_ok=True)
    # several steps may run at the same time; a writer waits this long for another to commit
    con = sqlite3.connect(cfg.db_path, timeout=900)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def set_status(con, dp_id, step, status, message):
    con.execute(
        "INSERT OR REPLACE INTO frame_status(dp_id, step, status, message, updated) VALUES (?,?,?,?,?)",
        (dp_id, step, status, message[:2000], now()))


def usable(cfg):
    """SQL condition, and its parameters, for the frames the steps work on.

    These are the public frames and the frames of the programmes under
    "own_programmes", which are not released yet and whose files the user supplies.
    """
    own = cfg.scope.get("own_programmes", [])
    return f"(public=1 OR prog_id IN ({','.join('?' * len(own))}))", own


def frames_of(cfg, con, pn_ids, mode):
    """Usable selected frames of the given PNe in one instrument mode."""
    condition, own = usable(cfg)
    marks = ",".join("?" * len(pn_ids))
    return con.execute(
        f"SELECT * FROM frame WHERE {condition} AND ins_mode=? AND pn_id IN ({marks}) ORDER BY date_obs, dp_id",
        (*own, mode, *pn_ids)).fetchall()


def processed(con, step):
    """dp_ids that a step has dealt with before.

    "waiting" frames lacked their file or their calibration list, and "error" frames
    met an error of the tool itself (guard.py): both are looked at again. "skipped"
    and "failed" ones are only redone on request.
    """
    return {r[0] for r in con.execute(
        "SELECT dp_id FROM frame_status WHERE step=? AND status NOT IN ('waiting', 'error')", (step,))}
