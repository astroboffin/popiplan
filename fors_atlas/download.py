"""Download science frames and their calibrations from the archive."""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

from .db import now
from .net import HttpError, download
from .tree import used_files

FILE_URL = "https://dataportal.eso.org/dataPortal/file/"
NOT_PUBLIC = "not public"


def wanted(con, frames):
    """(file_id, category, url, expected size) of every file the frames need."""
    out = {}
    sizes = {r["file_id"]: r["size"] for r in con.execute("SELECT file_id, size FROM file")}
    for f in frames:
        # for science frames the size comes from the raw-data table, in kB
        out[f["dp_id"]] = (f["dp_id"], "SCIENCE", FILE_URL + f["dp_id"], int((f["size_kb"] or 0) * 1000))
        row = con.execute("SELECT tree FROM assoc WHERE dp_id=? AND error IS NULL", (f["dp_id"],)).fetchone()
        if not row:
            continue
        for name, category in used_files(json.loads(row["tree"])):
            out.setdefault(name, (name, category, FILE_URL + name, sizes.get(name)))
    return list(out.values())


def target_dir(cfg, file_id):
    # raw frames by date of observation, static tables (M.FORS2...) together
    if file_id.startswith("M."):
        return cfg.rawdir / "static"
    return cfg.rawdir / file_id.split(".", 1)[1][:10]


def intact(path):
    if path.suffix == ".Z":
        return subprocess.run(["gzip", "-t", str(path)], capture_output=True).returncode == 0
    with open(path, "rb") as fh:
        return fh.read(6) == b"SIMPLE"


def fetch_file(cfg, item):
    file_id = item[0]
    folder = target_dir(cfg, file_id)
    folder.mkdir(parents=True, exist_ok=True)
    present = [p for p in folder.glob(file_id + ".*") if p.suffix != ".part"]
    if present and intact(present[0]):
        return file_id, present[0], None
    try:
        _, name, tmp = download(item[2], folder / file_id)
    except HttpError as exc:
        # HttpError carries the status only in its text. 401 is the archive's answer for a
        # frame that is not public yet: the user has to fetch it (see "own_programmes").
        if "HTTP 401" in str(exc):
            return file_id, None, f"{NOT_PUBLIC}: put the file into {folder.relative_to(cfg.data)} by hand"
        return file_id, None, str(exc)
    suffix = name[len(file_id):] if name.startswith(file_id) else ".fits"
    path = folder / (file_id + suffix)
    tmp.replace(path)
    # The sizes the archive announces are estimates, so only the content is checked.
    if not intact(path):
        return file_id, None, "file is damaged"
    return file_id, path, None


def run(cfg, con, frames):
    items = wanted(con, frames)
    have = {r["file_id"] for r in con.execute("SELECT file_id FROM file WHERE status='ok'")}
    todo = [i for i in items if i[0] not in have]
    total = sum(i[3] or 0 for i in todo) / 1e9
    print(f"download: {len(todo)} files to fetch ({total:.2f} GB known size), {len(items) - len(todo)} already here")
    n_bad = n_private = 0
    with ThreadPoolExecutor(cfg.archive["parallel"]) as pool:
        for n, (item, (file_id, path, error)) in enumerate(zip(todo, pool.map(lambda i: fetch_file(cfg, i), todo)), 1):
            con.execute(
                "INSERT INTO file(file_id, category, url, size, path, status, error, updated) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(file_id) DO UPDATE SET path=excluded.path, status=excluded.status, "
                "error=excluded.error, updated=excluded.updated",
                (file_id, item[1], item[2], item[3], str(path.relative_to(cfg.data)) if path else None,
                 "failed" if error else "ok", error, now()))
            private = bool(error) and error.startswith(NOT_PUBLIC)
            n_private += private
            n_bad += bool(error) and not private
            if n % 100 == 0:
                con.commit()
                print(f"  {n}/{len(todo)}")
    con.commit()
    if n_bad:
        print(f"{n_bad} files failed; run the step again to retry them")
    if n_private:
        print(f"{n_private} files are not public; 'fors-atlas status' lists where to put them")
