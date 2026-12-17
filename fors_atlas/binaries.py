"""Binary central stars: the list kept by David Jones at www.drdjones.net/bcspn.

The page has no data file, so its HTML tables are read: one table of close binaries
without a title, and titled tables for the other kinds.
"""
import re
from html.parser import HTMLParser

from astropy import units as u
from astropy.coordinates import SkyCoord

from .archive import write_csv
from .net import HttpError, fetch

# Title of a table on the page -> (what its entries are called here, whether they count
# as binaries or as candidates). A table with a title that is not listed is taken as
# candidates under its own title.
SECTIONS = {
    "": ("close binary", True),
    "Extragalactic binary PNe": ("close binary, extragalactic", True),
    "Composite spectra with no variability (may include some symbiotics)": ("composite spectrum", False),
    "Binary pre-PNe": ("binary in a pre-planetary nebula", True),
    "Long period binaries": ("long-period binary", True),
    "Binaries detected by I- or J-band excess": ("infrared excess", False),
    "Visual binaries": ("visual binary", True),
    "Possible PNe": ("close binary in a possible planetary nebula", True),
    "Possible Triples": ("possible triple system", False),
}
# tables that do not list binary central stars: chance alignments and non-detections
LEFT_OUT = ("Unlikely Trinaries", "Photometric non-detections")
PERIOD_COLUMNS = ("Period (days)", "Orbital Period (days)", "Orbital period (days)", "Period")
# columns that are not carried into the note on an entry
PLAIN_COLUMNS = PERIOD_COLUMNS + (
    "PN", "RA", "Dec", "Phot. type", "Spectroscopy", "Morphology", "ADF", "References", "Reference",
    "Distance (kpc)", "Nebula Diam. (pc)", "PNN M_v")


class Tables(HTMLParser):
    """The tables of a page as rows of cell texts, each with the bold title that stands before it."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.title = ""
        self.text = None     # collects the text of the cell or the bold run being read
        self.inside = False  # within a table

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append({"title": self.title, "rows": []})
            self.title, self.inside = "", True
        elif tag == "tr" and self.inside:
            self.tables[-1]["rows"].append([])
        elif (tag in ("td", "th") and self.inside) or (tag == "b" and not self.inside):
            self.text = []

    def handle_endtag(self, tag):
        if tag == "table":
            self.inside = False
        elif self.text is not None and tag in ("td", "th", "b"):
            text = " ".join("".join(self.text).split())
            self.text = None
            if tag == "b":
                self.title = text
            elif self.tables[-1]["rows"]:
                self.tables[-1]["rows"][-1].append(text)

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)


def value(cell):
    # the page writes a dash for "none"
    return "" if cell in ("–", "-", "—") else cell


def entries_of(page):
    """One dictionary per binary or candidate on the page."""
    parser = Tables()
    parser.feed(page)
    updated = re.search(r"Last updated\s+([^<]+)", page)
    entries = []
    for number, table in enumerate(parser.tables):
        rows = [r for r in table["rows"] if r]
        # the first table is the main list; a bold word in the introduction is not its title
        title = "" if number == 0 else table["title"]
        if not rows or "RA" not in rows[0] or title.startswith(LEFT_OUT):
            continue
        kind, certain = SECTIONS.get(title, (title, False))
        for row in rows[1:]:
            cells = {head: value(cell) for head, cell in zip(rows[0], row)}
            name = cells["PN"].lstrip("*")
            try:
                # typographic minus signs occur in the declinations
                where = SkyCoord(cells["RA"], re.sub("[−–]", "-", cells["Dec"]), unit=(u.hourangle, u.deg))
            except ValueError:
                continue
            flagged = cells["PN"].startswith("*")
            entries.append({
                "name": name, "kind": kind, "certain": int(certain and not flagged),
                # one star: variability not conclusively binary; two: published as binary, now uncertain
                "flag": cells["PN"][:len(cells["PN"]) - len(name)],
                "ra": f"{where.ra.deg:.5f}", "dec": f"{where.dec.deg:.5f}",
                "period": next((cells[c] for c in PERIOD_COLUMNS if cells.get(c)), ""),
                "phot_type": cells.get("Phot. type", ""), "spectroscopy": cells.get("Spectroscopy", ""),
                "note": "; ".join(f"{head}: {cell}" for head, cell in cells.items()
                                  if cell and head not in PLAIN_COLUMNS),
                "refs": cells.get("References") or cells.get("Reference", ""),
                "updated": updated.group(1).strip() if updated else "",
            })
    return entries


def fetch_list(cfg):
    url = cfg.catalogues.get("binaries")
    if not url:
        print("binary central stars: no address under 'binaries' in config.toml, left out")
        return
    entries = entries_of(fetch(url, {}, 120, tries=3).decode("utf-8", "replace"))
    if not entries:
        # an answer without tables means the page has changed: the earlier list is kept
        raise HttpError(f"binary central stars: no table found at {url}")
    write_csv(cfg.cache / "bcspn.csv", entries)
    print(f"binary central stars: {len(entries)} entries, {sum(int(e['certain']) for e in entries)} of them "
          f"certain; list of {entries[0]['updated'] or 'unknown date'}")
