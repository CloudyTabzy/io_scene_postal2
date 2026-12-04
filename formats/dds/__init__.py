"""DDS textures for POSTAL 2: export Blender images as the DXT1/DXT3/DXT5 DDS files PostEd imports.

Pipeline: images.py reads Blender pixels -> writer.py builds the mip chain, checks the PostEd rules and
writes the file (codec in core/bcn.py). Operators and menus wrap it for the UI.
"""

import bpy

from . import menus, operators

classes = (
    *operators.classes,
    *menus.classes,
)

_register_classes, _unregister_classes = bpy.utils.register_classes_factory(classes)


def register():
    _register_classes()
    menus.register()


def unregister():
    menus.unregister()
    _unregister_classes()
