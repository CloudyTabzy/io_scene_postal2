"""One subpackage per file format. Register new formats in FORMATS.

ue2/ holds the plain-data package readers shared by the importers; it registers nothing.
utx/ also builds the node materials the .usx and .ukx importers use; dds/ exports textures.
"""

from . import ase, dds, ukx, usx, utx

FORMATS = (
    ase,
    usx,
    ukx,
    utx,
    dds,
)


def register():
    for fmt in FORMATS:
        fmt.register()


def unregister():
    for fmt in reversed(FORMATS):
        fmt.unregister()
