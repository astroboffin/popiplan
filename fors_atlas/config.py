"""Configuration file and the paths derived from it."""
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    root: Path
    raw: dict

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        with open(path, "rb") as fh:
            return cls(path.parent, tomllib.load(fh))

    def _path(self, key):
        return (self.root / self.raw["paths"][key]).resolve()

    @property
    def data(self):
        return self._path("data")

    @property
    def site(self):
        return self._path("site")

    @property
    def pipeline(self):
        return self._path("pipeline")

    @property
    def db_path(self):
        return self.data / "fors-atlas.sqlite"

    @property
    def cache(self):
        return self.data / "cache"

    @property
    def rawdir(self):
        return self.data / "raw"

    @property
    def calib(self):
        return self.data / "calib"

    @property
    def reduced(self):
        return self.data / "reduced"

    @property
    def products(self):
        return self.data / "products"

    @property
    def work(self):
        return self.data / "work"

    def below_data(self, text):
        """The text with the paths under the data directory written relative to it.

        Recipes and Python errors name files by their full path, and their messages
        go into the database and onto the pages.
        """
        return text.replace(f"{self.data}/", "")

    @property
    def scope(self):
        return self.raw["scope"]

    @property
    def archive(self):
        return self.raw["archive"]

    @property
    def catalogues(self):
        return self.raw["catalogues"]

    @property
    def pages(self):
        return self.raw["pages"]

    @property
    def jobs(self):
        return int(self.raw["reduce"]["jobs"])

    @property
    def batch(self):
        return int(self.raw["reduce"]["batch"])

    @property
    def keep_intermediate(self):
        return bool(self.raw["reduce"]["keep_intermediate"])
