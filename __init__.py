"""POSTAL 2 Import-Export: Blender tools for POSTAL 2 (Unreal Engine 2) assets.

Layout:
    core/       format-independent helpers (transforms, traversal, materials)
    formats/    one subpackage per file format (ase/ ...)
    settings.py Scene.postal2 root settings + Properties panel
"""

if 'bpy' in locals():
    # "Reload Scripts" re-runs only this file. Drop the cached submodules so the
    # imports below load fresh code. Removing them from sys.modules is not enough:
    # `from . import x` returns the package attribute `x` if it still exists.
    import sys
    for _name in [name for name in sys.modules if name.startswith(f'{__name__}.')]:
        del sys.modules[_name]
        globals().pop(_name[len(__name__) + 1:], None)

import bpy  # noqa: E402  (must come after the reload check above)

from . import core, formats, settings  # noqa: E402

# Registration order matters: settings.py points at property groups from core and formats.
_MODULES = (
    core,
    formats,
    settings,
)


def register():
    for module in _MODULES:
        module.register()


def unregister():
    for module in reversed(_MODULES):
        module.unregister()
