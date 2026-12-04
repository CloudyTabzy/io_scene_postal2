"""One subpackage per file format. Register new formats in FORMATS."""

from . import ase

FORMATS = (
    ase,
)


def register():
    for fmt in FORMATS:
        fmt.register()


def unregister():
    for fmt in reversed(FORMATS):
        fmt.unregister()
