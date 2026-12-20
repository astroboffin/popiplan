# Publishing the POPIPlaN catalogue

Where the catalogue lives on the web, who keeps which part, and what to do after a change.
`README.md` and `DEVELOPER.md` describe the tool; this file describes where its results go.

## The three places

| What | Where | Kept by |
|---|---|---|
| The tool, its manuals, and releases with the database | the repository `astroboffin/popiplan` on GitHub | Henri Boffin |
| The pages: the index and one page per nebula, 16 MB | the folder `Research/PNe/POPIPlaN/` of the site `astroboffin.github.io` | Henri Boffin |
| The products: every picture and every FITS file, 42 GB | the ETC server of ESO, under `https://etc.eso.org/popiplan/products/` | Jakob Vinther |

The pages hold no data. Every picture and every file link on them is a full address on the
ETC server (`products_url` in `config.toml`). A GitHub Pages site may hold 1 GB at most,
which is why the products are not on GitHub.

The pages name the product files one by one. Pages and products therefore have to come
from the same database: after a new reduction, first the products go to the ETC server,
then the pages to the site.

## Making the pages

The pages are made from the database alone. This needs Python and `uv`, but neither the
FORS pipeline nor the products:

    git clone https://github.com/astroboffin/popiplan.git
    cd popiplan
    uv sync
    mkdir -p data
    gunzip -c popiplan-<date>.sqlite.gz > data/popiplan.sqlite    # from the newest release
    .venv/bin/popiplan site

The result is in `site/`: `index.html` and the folders `pn` and `static`. The same database
and the same version of the tool give the same files, so a second run changes nothing.
Open `site/index.html` in a browser to look at the pages before publishing them.
The index uses the style sheet and the banner picture of the site around it (`../../../default.css`,
`../../../images/`), so its menu bar and banner show only once the pages are in the clone of the
site repository.

## Putting the pages on the site

In a clone of the site repository:

    rsync -a --delete <popiplan>/site/ Research/PNe/POPIPlaN/
    git add Research/PNe/POPIPlaN
    git commit -m "POPIPlaN catalogue of <date>"
    git push

`--delete` removes pages of nebulae that are no longer in the catalogue; it touches nothing
outside that folder. Each release also carries the finished pages as
`popiplan-pages-<date>.zip`, for unpacking into the folder without making them.

## After a change

| What changed | What to do | Who |
|---|---|---|
| Text about the survey, the people, the papers | Edit the pages of the site around the catalogue. The tool is not involved. | Henri Boffin |
| The catalogue pages: title, wording, columns, footer, look | Edit `config.toml`, `popiplan/templates/` or `popiplan/static/` (`DEVELOPER.md`, "Where to change things"), make the pages, put them on the site. | Henri Boffin |
| The data: new frames, a nebula added, a failed frame reduced | Run the steps concerned where the pipeline is installed (`DEVELOPER.md`, "Updating when there is new information"). Upload the products to the ETC server. Make a release with the new database. Make the pages and put them on the site. | the reduction and the release: whoever runs it; the upload: Jakob Vinther |

## Making a release

After a reduction, in the directory of the tool:

    .venv/bin/popiplan site
    gzip -c data/popiplan.sqlite > popiplan-<date>.sqlite.gz
    (cd site && zip -q -r ../popiplan-pages-<date>.zip .)

`popiplan site` comes first: it numbers the nebulae that are new on the pages, and the
database of the release has to hold those numbers.

Then, on GitHub, "Releases", "Draft a new release", with the date as the tag and the two
files attached. The database holds what the pages show and more: every selected frame, its
calibrations, and the outcome of each recipe.

## The products on the ETC server

The web server of the ETC serves the product files under `/popiplan/products/` and nothing
else of the catalogue. Only Jakob Vinther can upload there. An upload sends
`data/products/` as it is; files that did not change are not sent again. The setting that
makes the address work belongs to the deployment of the ETC and has to be kept when the
ETC is released or moved.

## To know

- If the pages show no pictures, the address in `products_url` does not answer. Open one
  picture address from a page directly to see what the server says.
- A page edited by hand in the site repository is overwritten by the next update.
- The catalogue number of a nebula is fixed. `popiplan site` gives the next free number to
  each nebula that is new on the pages and stores it in the database. Always make the pages
  from the database of the newest release, and make a release when new nebulae were
  numbered: two copies of the database that number new nebulae separately can give the same
  number to different nebulae.
- The pages can be put on the site automatically after every change of the tool. GitHub
  needs a key for that, which only the owner of the site repository can create. It is not
  set up.
