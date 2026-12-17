"""Overview diagram of fors-atlas: what each step needs from outside, does and stores.

    .venv/bin/python docs/architecture.py docs/architecture.svg

The wording of the steps is that of the table "How it hangs together" in DEVELOPER.md:
change both together.
"""
import sys
import textwrap
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Rectangle

INK, INK2, LINE, SOFT = "#191919", "#666666", "#c9c9c9", "#f4f4f4"
BLUE, BLUE_SOFT = "#257de0", "#e4effc"
CRITICAL, WARNING, OPTIONAL = "#dc3c3d", "#e09c00", "#8a8a8a"

fig = plt.figure(figsize=(11.69, 8.27))
ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis("off")

def box(x, y, w, h, title, sub="", edge=LINE, face="white", stripe=None, bold=False, third=""):
    ax.add_patch(FancyBboxPatch((x, y - h / 2), w, h, boxstyle="round,pad=0,rounding_size=0.006",
                                fc=face, ec=edge, lw=0.9, zorder=2))
    if stripe:
        ax.add_patch(Rectangle((x, y - h / 2 + 0.004), 0.006, h - 0.008, fc=stripe, ec="none", zorder=3))
    tx = x + (0.016 if stripe else 0.011)
    if third:
        ax.text(tx, y + 0.0205, title, fontsize=8.6, color=INK, va="center", zorder=4)
        ax.text(tx, y - 0.001, sub, fontsize=7.1, color=INK, va="center", zorder=4)
        ax.text(tx, y - 0.0205, third, fontsize=6.9, color=INK2, va="center", style="italic", zorder=4)
    elif sub:
        ax.text(tx, y + 0.011, title, fontsize=8.6, color=INK, va="center", weight="bold" if bold else "normal", zorder=4)
        ax.text(tx, y - 0.013, sub, fontsize=7.1, color=INK2, va="center", zorder=4)
    else:
        ax.text(tx, y, title, fontsize=8.6, color=INK, va="center", weight="bold" if bold else "normal", zorder=4)

def arrow(x0, y0, x1, y1):
    ax.add_patch(FancyArrowPatch((x0, y0), (x1, y1), arrowstyle="-|>", mutation_scale=7, lw=0.8,
                                 color=INK2, shrinkA=0, shrinkB=0, zorder=1))

# ---------------------------------------------------------------- title
ax.text(0.03, 0.962, "fors-atlas: what it needs, what it does, where it stores", fontsize=15, color=INK, weight="bold")
ax.text(0.03, 0.936, "From the ESO archive to a web site: data of planetary nebulae (PNe) taken with FORS1 and FORS2, "
        "the imagers and spectrographs at ESO's Very Large Telescope.", fontsize=8.6, color=INK2)
ax.text(0.98, 0.03, "State of 17 December 2026", fontsize=7.4, color=INK2, va="center", ha="right")

RX, RW = 0.03, 0.22       # resources
SX, SW = 0.275, 0.205     # steps
DX, DW = 0.505, 0.20      # storage
for x, label in ((RX, "NEEDED FROM OUTSIDE"), (SX, "STEP, IN THIS ORDER"), (DX, "STORED ON DISK")):
    ax.text(x, 0.906, label, fontsize=7.6, color=INK2, weight="bold")
ax.plot([0.03, DX + DW], [0.897, 0.897], color=LINE, lw=0.8)

H = 0.058
steps = [  # name, what a call does (as in DEVELOPER.md), y, where it stores, what
    ("frames", "fetches all frame lists", 0.855, "data/cache", "lists of all FORS science frames"),
    ("catalogues", "fetches all tables", 0.703, "data/cache", "six catalogue tables"),
    ("match", "ties frames and binary entries to PNe", 0.548, "database", "PNe, their frames, binary entries"),
    ("assoc", "only frames without a calibration list", 0.476, "database", "calibration files each frame needs"),
    ("download", "only files not stored intact", 0.400, "data/raw", "frames and calibrations, 109 GB"),
    ("images", "only PNe with an unhandled frame", 0.324, "data/products", "stacks per filter, colour images"),
    ("spectra", "only unhandled frames", 0.248, "data/products", "2D and 1D spectra, plots"),
    ("phase3", "matches ESO's spectra to the frames", 0.172, "database", "links to spectra reduced by ESO"),
    ("site", "writes all pages", 0.100, "site/", "static pages, one per PN"),
]
ypos = {name: y for name, _, y, _, _ in steps}
for name, again, y, store, detail in steps:
    box(SX, y, SW, H, name, again, edge=BLUE, face=BLUE_SOFT, bold=True)
    box(DX, y, DW, H, store, detail, face=SOFT)
    arrow(SX + SW, y, DX, y)

RH = 0.066
resources = [  # title, what it is, how critical, y, colour, steps it feeds
    ("ESO archive: frame query", "lists every FORS exposure ever taken", "no substitute", 0.855, CRITICAL, ["frames"]),
    ("SIMBAD (CDS, Strasbourg)", "database of objects: name, position, type", "3 sites; kept after the first fetch",
     0.779, WARNING, ["catalogues"]),
    ("VizieR (CDS, Strasbourg)", "library of published catalogues and tables", "5 sites; kept after the first fetch",
     0.703, WARNING, ["catalogues"]),
    ("List of binary central stars", "web page kept by David Jones", "1 page; optional", 0.627, OPTIONAL, ["catalogues"]),
    ("ESO archive: calibration lists", "says which calibrations a frame needs", "no substitute", 0.476, CRITICAL, ["assoc"]),
    ("ESO archive: file download", "delivers the raw frames and calibrations", "no substitute", 0.400, CRITICAL, ["download"]),
    ("Gaia archive (ESA)", "star positions for the image astrometry", "no substitute; kept per PN",
     0.324, CRITICAL, ["images"]),
    ("FORS pipeline on this machine", "ESO's reduction software for FORS data", "no substitute; built once",
     0.248, CRITICAL, ["images", "spectra"]),
    ("ESO archive: product query", "lists the spectra ESO reduced itself", "no substitute", 0.172, CRITICAL, ["phase3"]),
]
for title, what, critical, y, colour, feeds in resources:
    box(RX, y, RW, RH, title, what, edge=colour, stripe=colour, third=critical)
    for name in feeds:
        arrow(RX + RW, y, SX, ypos[name] + (0.012 if y > ypos[name] + 0.02 else -0.012 if y < ypos[name] - 0.02 else 0))
for name, text in (("match", "nothing from outside:\nworks from the stored lists"),
                   ("site", "nothing from outside:\nworks from database and products")):
    ax.text(RX + RW, ypos[name], text, fontsize=7.3, color=INK2, va="center", ha="right", style="italic", linespacing=1.35)

# ---------------------------------------------------------------- legend
ly = 0.03
ax.text(RX, ly, "Colour of a box on the left:", fontsize=7.4, color=INK2, va="center")
lx = RX + 0.155
for colour, label in ((CRITICAL, "no substitute: its step stops"), (WARNING, "several sites, needed once, then kept"),
                      (OPTIONAL, "optional: only its feature is missing")):
    ax.add_patch(Rectangle((lx, ly - 0.008), 0.006, 0.016, fc=colour, ec="none"))
    ax.text(lx + 0.011, ly, label, fontsize=7.4, color=INK, va="center")
    lx += 0.03 + 0.0052 * len(label)

# ---------------------------------------------------------------- text panel
PX, PW = 0.745, 0.235
ax.plot([PX - 0.02, PX - 0.02], [0.055, 0.905], color=LINE, lw=0.8)
y = 0.906

def heading(text):
    global y
    ax.text(PX, y, text, fontsize=9.6, color=INK, weight="bold", va="top")
    y -= 0.03

def para(text, bullet=False):
    global y
    lines = textwrap.wrap(text, 41 if bullet else 43)
    for i, line in enumerate(lines):
        if bullet and i == 0:
            ax.text(PX, y, "•", fontsize=8.2, color=INK2, va="top")
        ax.text(PX + (0.012 if bullet else 0), y, line, fontsize=8.2, color=INK, va="top")
        y -= 0.0215
    y -= 0.007

heading("Once per installation")
para("The code comes from GitLab. The FORS pipeline is built into sw/fors, which needs compilers and the curl "
     "headers. The Python environment goes into .venv, with the tested library versions.")
y -= 0.012
heading("Every call of a step")
para("The first three steps and the site do all their work again. The steps that download and reduce only add "
     "what is missing, so a run can be stopped and continued, and new archive data are added by running the "
     "steps again. The line under each step says which it is.")
y -= 0.012
heading("When something is unavailable")
para("ESO archive: nothing new can be selected or downloaded. What is on disk can still be reduced and published.", True)
para("Pipeline: no images and no spectra.", True)
para("Gaia archive: the image step stops at the first PN whose reference stars are not stored yet.", True)
para("SIMBAD or VizieR: a new installation cannot tie frames to PNe. A running one uses its stored tables.", True)
para("Binary list: only the binary line, tag and filter are missing.", True)
y -= 0.012
heading("Size of the full set")
para("792 PNe and 9,114 frames. 109 GB of raw data, about 40 GB of products (estimated), about 200 GB of "
     "disk while it runs.")

for path in sys.argv[1:]:
    fig.savefig(path, dpi=110)
