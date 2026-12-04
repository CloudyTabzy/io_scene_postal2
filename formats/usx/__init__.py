"""Static mesh packages (.usx): import POSTAL 2 StaticMesh exports into Blender.

Pipeline: formats/ue2 reads the package (plain data) -> importer builds Blender meshes,
materials and MCDCX collision objects. Operators and menus wrap it for the UI.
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
