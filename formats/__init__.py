"""One subpackage per file format. Register new formats in FORMATS.

ue2/ holds the plain-data package readers shared by the importers; it registers nothing.
"""

from . import ase, usx

FORMATS = (
    ase,
    usx,
)


def register():
    for fmt in FORMATS:
        fmt.register()


def unregister():
    for fmt in reversed(FORMATS):
        fmt.unregister()
