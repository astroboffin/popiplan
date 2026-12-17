"""Science frames and programmes from the raw-data table of the ESO archive (dbo.raw)."""
import csv

from .net import tap_query

FRAME_COLUMNS = (
    "dp_id, instrument, object, target, ob_name, ra, dec, date_obs, exposure, gris_path, slit_path, "
    "filter_path, det_chip1id, dp_type, dp_tech, ins_mode, tpl_id, prog_id, release_date, access_estsize")


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        if rows:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def read_csv(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def frames_path(cfg, instrument, mode):
    return cfg.cache / f"frames_{instrument}_{mode}.csv"


def fetch_frames(cfg):
    """Store the metadata of all science frames of the configured instruments and modes."""
    tap = cfg.archive["tap"]
    for instrument in cfg.scope["instruments"]:
        for mode in cfg.scope["modes"]:
            rows = tap_query(tap, (
                f"SELECT {FRAME_COLUMNS} FROM dbo.raw WHERE instrument='{instrument}' "
                f"AND dp_cat='SCIENCE' AND ins_mode='{mode}'"))
            write_csv(frames_path(cfg, instrument, mode), rows)
            print(f"{instrument} {mode}: {len(rows)} science frames")
    instruments = ",".join(f"'{i}'" for i in cfg.scope["instruments"])
    rows = tap_query(tap, (
        "SELECT prog_id, prog_title, pi_coi, count(*) AS n FROM dbo.raw "
        f"WHERE instrument IN ({instruments}) AND dp_cat='SCIENCE' GROUP BY prog_id, prog_title, pi_coi"))
    write_csv(cfg.cache / "programmes.csv", rows)
    print(f"{len(rows)} programmes")


def load_frames(cfg):
    frames = []
    for instrument in cfg.scope["instruments"]:
        for mode in cfg.scope["modes"]:
            path = frames_path(cfg, instrument, mode)
            if not path.exists():
                raise SystemExit(f"{path} is missing: run 'fors-atlas frames' first")
            frames += read_csv(path)
    return frames
