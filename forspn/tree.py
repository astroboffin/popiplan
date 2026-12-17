"""Walk the calibration tree that the archive returns for a science frame."""

# Branches that no reduction step here uses: acquisition images, imaging standard
# stars (zero points come from Gaia or the static tables) and the inputs of the
# telluric correction.
SKIP = ("ACQUISIT", "STD_IMA", "FLX_STD", "MOLECUL", "AUTO_MOLECULES", "EOP_PARAM", "WAVE_INCLUDE")


def branches(node, prefix):
    """Child nodes whose category starts with prefix."""
    return [c for c in node["children"] if c["category"].startswith(prefix)]


def files_of(node, category):
    """Names of the files of one category in a node."""
    return [name for name, cat in node["files"] if cat == category]


def static_file(node, category):
    """Name of the static table of a category among the children of a node, or None."""
    for child in node["children"]:
        names = files_of(child, category)
        if names:
            return names[0]
    return None


def used_files(node):
    """(name, category) of every file in the tree outside the skipped branches."""
    out = list(node["files"])
    for child in node["children"]:
        if not child["category"].startswith(SKIP):
            out += used_files(child)
    return out
