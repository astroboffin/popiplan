"""Report on the selection, the calibration association, the downloads and the reduction."""
from collections import Counter

from .db import usable
from .download import target_dir, wanted


# instrument mode of the frames each reduction step handles
MODES = {"images": "IMG", "spectra": "LSS"}


def table(rows, header):
    widths = [max(len(str(r[i])) for r in [header] + rows) for i in range(len(header))]
    for r in [header] + rows:
        print("  " + "  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip())


def reduction(con, step, used, pn_ids):
    """What a reduction step has made of its frames so far, with the most frequent reasons."""
    marks = ",".join("?" * len(pn_ids))
    rows = con.execute(
        f"SELECT s.dp_id, s.status, s.message FROM frame_status s JOIN frame f USING(dp_id) "
        f"WHERE s.step=? AND f.pn_id IN ({marks})", (step, *pn_ids)).fetchall()
    handled = {r["dp_id"] for r in rows}
    todo = sum(1 for f in used if f["ins_mode"] == MODES[step] and f["dp_id"] not in handled)
    if not rows and not todo:
        return
    status = Counter(r["status"] for r in rows)
    print(f"\n{step}: " + ", ".join([f"{k} {v}" for k, v in sorted(status.items())]
                                    + ([f"not yet handled {todo}"] if todo else [])))
    problems = Counter(r["message"] for r in rows if r["status"] != "ok")
    problems.update(r["message"] for r in rows if r["status"] == "ok" and "header only" in r["message"])
    for message, n in problems.most_common(12):
        print(f"  {n:5d}  {message[:130]}")


def run(cfg, con, pn_ids):
    marks = ",".join("?" * len(pn_ids))
    frames = con.execute(f"SELECT * FROM frame WHERE pn_id IN ({marks})", pn_ids).fetchall()
    condition, own = usable(cfg)
    used = con.execute(f"SELECT * FROM frame WHERE {condition} AND pn_id IN ({marks})", (*own, *pn_ids)).fetchall()
    supplied = [f for f in used if not f["public"]]
    print(f"{len(pn_ids)} PNe, {len(frames)} science frames "
          f"({sum(1 for f in frames if not f['public'])} not yet public"
          + (f", {len(supplied)} of them used as frames of own programmes" if supplied else "") + ")")
    counts = Counter((f["instrument"], f["ins_mode"], f["match_class"]) for f in frames)
    table([[*k, v] for k, v in sorted(counts.items())], ["instrument", "mode", "class", "frames"])

    known = {r["dp_id"]: r for r in con.execute("SELECT dp_id, complete, error, tree, messages FROM assoc")}
    asked = [known[f["dp_id"]] for f in used if f["dp_id"] in known]
    print(f"\ncalibration association: {len(asked)} of {len(used)} frames asked")
    if asked:
        failed = sum(1 for a in asked if a["error"])
        incomplete = Counter(a["messages"] for a in asked if not a["error"] and not a["complete"])
        print(f"  complete {sum(1 for a in asked if a['complete'])}, incomplete {sum(incomplete.values())}, "
              f"no answer {failed}")
        for message, n in incomplete.most_common(8):
            print(f"    {n:5d}  {message[:110]}")

    files = wanted(con, used)
    state = {r["file_id"]: r["status"] for r in con.execute("SELECT file_id, status FROM file")}
    here = [f for f in files if state.get(f[0]) == "ok"]
    missing = [f for f in files if state.get(f[0]) != "ok"]
    size = sum(f[3] or 0 for f in missing) / 1e9
    unknown = sum(1 for f in missing if not f[3])
    print(f"\nfiles needed: {len(files)}; downloaded {len(here)}; to download {len(missing)} "
          f"({size:.1f} GB compressed" + (f", {unknown} of unknown size" if unknown else "") + ")")
    by_category = Counter()
    volume = Counter()
    for f in files:
        by_category[f[1]] += 1
        volume[f[1]] += (f[3] or 0) / 1e9
    table([[c, n, f"{volume[c]:.2f}"] for c, n in by_category.most_common(12)], ["category", "files", "GB"])
    absent = [f for f in supplied if state.get(f["dp_id"]) != "ok"]
    if absent:
        print(f"\nnot public: to be put into {cfg.data} by hand, then run 'fors-atlas download'")
        for f in absent:
            print(f"  {target_dir(cfg, f['dp_id']).relative_to(cfg.data)}/{f['dp_id']}.fits.Z")

    for step in MODES:
        reduction(con, step, used, pn_ids)
    products = Counter(r[0] for r in con.execute(
        f"SELECT kind FROM product WHERE pn_id IN ({marks})", pn_ids))
    if products:
        print("\nproducts: " + ", ".join(f"{k} {v}" for k, v in sorted(products.items())))
