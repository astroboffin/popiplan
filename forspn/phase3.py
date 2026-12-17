"""Reduced spectra that ESO already offers (Phase 3) for the selected long-slit frames.

A product is tied to a raw frame by its start time, which the archive gives for
both. The products are only listed with their archive links, not downloaded.
"""
import json
from datetime import datetime

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from .archive import read_csv, write_csv
from .db import frames_of, now
from .net import tap_query

FILE_URL = "https://dataportal.eso.org/dataPortal/file/"
SAME_START = 2.0 / 86400.0   # days
UPPER_CHIPS = ("CCID20-14-5-3", "Norma III")   # chip 1 of the MIT and of the E2V mosaic


def mjd(date_obs):
    return (datetime.fromisoformat(date_obs[:23]) - datetime(1858, 11, 17)).total_seconds() / 86400.0


def run(cfg, con, pn_ids):
    cache = cfg.cache / "phase3_spectra.csv"
    if not cache.exists():
        write_csv(cache, tap_query(cfg.archive["tap"], (
            "SELECT dp_id, obs_collection, target_name, s_ra, s_dec, proposal_id, t_min, t_exptime, em_min, em_max, snr "
            "FROM ivoa.ObsCore WHERE instrument_name IN ('FORS1', 'FORS2') AND dataproduct_type = 'spectrum'")))
    rows = [r for r in read_csv(cache) if r["t_min"]]
    rows.sort(key=lambda r: float(r["t_min"]))
    starts = np.array([float(r["t_min"]) for r in rows])
    n = 0
    listed = set()
    position = {r["pn_id"]: SkyCoord(r["ra"] * u.deg, r["dec"] * u.deg)
                for r in con.execute("SELECT pn_id, ra, dec FROM pn")}
    # The two chips of an exposure start together, so the time does not say which chip a
    # product comes from. It is listed with the upper chip, where the target is placed.
    frames = sorted(frames_of(cfg, con, pn_ids, "LSS"), key=lambda f: f["chip"] not in UPPER_CHIPS)
    for f in frames:
        t = mjd(f["date_obs"])
        for k in range(np.searchsorted(starts, t - SAME_START), np.searchsorted(starts, t + SAME_START)):
            r = rows[k]
            if r["dp_id"] in listed:
                continue
            listed.add(r["dp_id"])
            # ESO extracts every object on the slit; the distance tells which one is the PN
            separation = position[f["pn_id"]].separation(
                SkyCoord(float(r["s_ra"]) * u.deg, float(r["s_dec"]) * u.deg)).arcsec
            meta = {"collection": r["obs_collection"], "target": r["target_name"],
                    "separation_arcsec": round(float(separation), 1),
                    "wave_min": round(float(r["em_min"]) * 1e10) if r["em_min"] else None,
                    "wave_max": round(float(r["em_max"]) * 1e10) if r["em_max"] else None,
                    "snr": float(r["snr"]) if r["snr"] else None}
            con.execute(
                "INSERT OR REPLACE INTO product(pn_id, kind, label, path, instrument, setup, exptime, date_obs, "
                "prog_ids, dp_ids, meta, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (f["pn_id"], "eso_phase3", r["dp_id"], FILE_URL + r["dp_id"], f["instrument"], f["grism"],
                 float(r["t_exptime"]) if r["t_exptime"] else None, f["date_obs"], r["proposal_id"], f["dp_id"],
                 json.dumps(meta), now()))
            n += 1
    con.commit()
    print(f"{n} ESO Phase 3 spectra belong to the selected long-slit frames")
