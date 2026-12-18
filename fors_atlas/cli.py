"""Command line: fors-atlas <step> [--pn NAME ...] [--all]."""
import argparse
import sys
from pathlib import Path

from . import archive, assoc, catalogues, download, match
from .config import Config
from .db import connect, usable
from .match import norm_ident, png_of

STEPS = {
    "frames": "list all science frames of the configured instruments and modes (ESO archive)",
    "catalogues": "fetch the PN catalogues (SIMBAD, MASH, Gaia central stars, binary central stars)",
    "match": "tie frames to PNe and fill the database",
    "assoc": "ask the archive which calibrations each selected frame needs",
    "download": "download science frames and calibrations",
    "images": "reduce the imaging frames, stack them and make colour images",
    "spectra": "reduce the long-slit frames and make quick-look plots",
    "phase3": "list the reduced spectra ESO already offers for the selected PNe",
    "site": "generate the web site",
    "status": "report what is selected, downloaded, reduced and failed",
    "check": "report whether the pipeline, the tools and the Python libraries are in place",
}


def resolve_targets(cfg, con, args):
    """pn_id list for --pn names, --all, or the targets of the configuration file."""
    names = args.pn or ([] if args.all else cfg.scope["targets"])
    rows = con.execute("SELECT pn_id, name, png FROM pn").fetchall()
    if not names:
        return [r["pn_id"] for r in rows]
    index = {}
    for r in rows:
        index[norm_ident(r["name"])] = r["pn_id"]
        index[norm_ident(r["png"])] = r["pn_id"]
    for r in con.execute("SELECT pn_id, ident FROM pn_ident"):
        index.setdefault(norm_ident(r["ident"]), r["pn_id"])
    ids = []
    for name in names:
        key = norm_ident(png_of(name) or name)
        if key not in index:
            raise SystemExit(f"'{name}' is not a PN with selected frames (see 'fors-atlas status --all')")
        ids.append(index[key])
    return sorted(set(ids))


def main():
    parser = argparse.ArgumentParser(prog="fors-atlas", description=__doc__)
    parser.add_argument("step", choices=STEPS, help="; ".join(f"{k}: {v}" for k, v in STEPS.items()))
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--pn", action="append", help="work on this PN only (repeatable)")
    parser.add_argument("--all", action="store_true", help="work on every PN in scope, ignoring 'targets'")
    parser.add_argument("--retry", action="store_true",
                        help="reduce again what was reduced or has failed before")
    args = parser.parse_args()
    # a step may run for hours with its output in a file: there each line should appear when it is printed
    sys.stdout.reconfigure(line_buffering=True)
    cfg = Config.load(args.config)

    if args.step == "frames":
        return archive.fetch_frames(cfg)
    if args.step == "catalogues":
        return catalogues.fetch_catalogues(cfg)
    if args.step == "match":
        return match.run(cfg)
    if args.step == "check":
        from . import check
        return check.run(cfg)

    con = connect(cfg)
    pn_ids = resolve_targets(cfg, con, args)
    marks = ",".join("?" * len(pn_ids))
    condition, own = usable(cfg)
    frames = con.execute(
        f"SELECT * FROM frame WHERE {condition} AND pn_id IN ({marks}) ORDER BY date_obs, dp_id",
        (*own, *pn_ids)).fetchall()
    if args.step == "assoc":
        return assoc.run(cfg, con, frames)
    if args.step == "download":
        return download.run(cfg, con, frames)
    if args.step in ("images", "spectra"):
        from . import images, spectra, status
        from .guard import Guard
        from .pipeline import Pipeline
        module = images if args.step == "images" else spectra
        pipe, guard = Pipeline(cfg, con, args.retry), Guard(cfg, con, args.step)
        # in batches, so that the intermediate files of one batch are gone before the next starts
        for start in range(0, len(pn_ids), cfg.batch):
            batch = pn_ids[start:start + cfg.batch]
            try:
                with guard.batch(f"PNe {start + 1} to {start + len(batch)} of {len(pn_ids)}"):
                    module.run(cfg, con, pipe, guard, batch, args.retry)
            finally:
                if not cfg.keep_intermediate:
                    pipe.cleanup()
        status.reduction(con, args.step, frames, pn_ids)
        if guard.errors:
            print(f"\n{guard.errors} error(s) of the tool itself, with tracebacks in {guard.log}. "
                  f"The next 'fors-atlas {args.step}' takes the frames concerned up again.")
            return 1
        return None
    if args.step == "phase3":
        from . import phase3
        return phase3.run(cfg, con, pn_ids)
    if args.step == "site":
        from . import website
        return website.run(cfg, con)
    if args.step == "status":
        from . import status
        return status.run(cfg, con, pn_ids)


if __name__ == "__main__":
    sys.exit(main())
