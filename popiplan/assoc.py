"""Calibration association of science frames, from the calSelector service of the archive.

For each science frame the service returns the raw calibrations and static tables
needed to reduce it, as a flat list (a DataLink VOTable) and as a tree that says
which calibration belongs to which step.
"""
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from .db import now
from .net import HttpError, fetch

CDATA = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)


def parse_links(votable):
    """Rows of the DataLink table as dictionaries."""
    fields = re.findall(r'<FIELD name="([^"]+)"', votable)
    rows = []
    for tr in re.findall(r"<TR>(.*?)</TR>", votable, flags=re.S):
        cells = re.findall(r"<TD\s*/>|<TD>(.*?)</TD>", tr, flags=re.S)
        rows.append(dict(zip(fields, (CDATA.sub(r"\1", c).strip() for c in cells))))
    return rows


def parse_tree(node):
    messages = node.find("messages")
    return {
        "category": node.get("category"),
        "type": node.get("type"),
        "complete": node.get("complete") == "true",
        "certified": node.get("certified") == "true",
        "files": [(f.get("name"), f.get("category")) for f in node.find("mainFiles").findall("file")],
        "messages": [m.text or "" for m in messages] if messages is not None else [],
        "children": [parse_tree(c) for c in node.find("associatedFiles").findall("association")],
    }


def incomplete(tree):
    """Categories of the nodes that the service marks as incomplete."""
    found = [] if tree["complete"] else [tree["category"]]
    for child in tree["children"]:
        found += incomplete(child)
    return found


def fetch_one(cfg, dp_id):
    votable = fetch(cfg.archive["datalink"],
                    {"ID": f"ivo://eso.org/ID?{dp_id}", "eso_download": "calSelector_raw2raw"},
                    180, tries=4).decode("utf-8", "replace")
    links = parse_links(votable)
    tree_url = next((r["access_url"] for r in links if r.get("eso_category") == "ASSOCIATION_TREE"), None)
    if not tree_url:
        raise HttpError(f"no association tree for {dp_id}: {votable[:300]}")
    tree = parse_tree(ET.fromstring(fetch(tree_url, {}, 180, tries=4)))
    files = []
    for r in links:
        if r.get("semantics") != "#calibration":
            continue
        size = int(r["content_length"]) if r.get("content_length", "").isdigit() else None
        files.append((r["access_url"].rsplit("/", 1)[-1], r["eso_category"], r["access_url"], size))
    return tree, files


def run(cfg, con, frames):
    """Fetch and store the association of each frame that has none yet."""
    done = {r[0] for r in con.execute("SELECT dp_id FROM assoc WHERE error IS NULL")}
    todo = [f["dp_id"] for f in frames if f["dp_id"] not in done]
    print(f"calibration association: {len(todo)} frames to query, {len(frames) - len(todo)} already known")

    def task(dp_id):
        try:
            return dp_id, fetch_one(cfg, dp_id), None
        except (HttpError, ET.ParseError, KeyError) as exc:
            return dp_id, None, str(exc)

    n_bad = 0
    with ThreadPoolExecutor(cfg.archive["parallel"]) as pool:
        for n, (dp_id, result, error) in enumerate(pool.map(task, todo), 1):
            if error:
                n_bad += 1
                con.execute("INSERT OR REPLACE INTO assoc(dp_id, fetched, error) VALUES (?,?,?)",
                            (dp_id, now(), error))
            else:
                tree, files = result
                con.execute(
                    "INSERT OR REPLACE INTO assoc(dp_id, category, complete, certified, messages, tree, fetched, error) "
                    "VALUES (?,?,?,?,?,?,?,NULL)",
                    (dp_id, tree["category"], int(not incomplete(tree)), int(tree["certified"]),
                     "; ".join(tree["messages"] + ["incomplete: " + c for c in incomplete(tree)]),
                     json.dumps(tree), now()))
                con.execute("DELETE FROM assoc_file WHERE dp_id=?", (dp_id,))
                con.executemany("INSERT OR IGNORE INTO assoc_file(dp_id, file_id, category) VALUES (?,?,?)",
                                [(dp_id, f[0], f[1]) for f in files])
                con.executemany(
                    "INSERT INTO file(file_id, category, url, size) VALUES (?,?,?,?) "
                    "ON CONFLICT(file_id) DO UPDATE SET url=excluded.url, size=coalesce(excluded.size, size)",
                    [(f[0], f[1], f[2], f[3]) for f in files])
            # committed frame by frame: other steps may write to the database meanwhile
            con.commit()
            if n % 500 == 0:
                print(f"  {n}/{len(todo)}", flush=True)
    con.commit()
    if n_bad:
        print(f"{n_bad} frames got no answer; run the step again to retry them")
