"""POSTAL 2 textures and materials in Blender: texture packages (.utx) imported as images, and node
materials built from the game's material graphs (used by the .usx importer).

Pipeline: formats/ue2 reads textures and material graphs (plain data), core/bcn.py decodes the pixels,
materials.py builds Blender images and node trees. Operators and menus wrap the .utx import for the UI.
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
