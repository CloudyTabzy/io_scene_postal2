"""Animation packages (.ukx): import POSTAL 2 skeletal meshes as armatures with skinned meshes, the
game's head attachment, and their animation sequences as actions.

Pipeline: formats/ue2 reads the package (plain data) -> skeleton.py does the bone maths (numpy) ->
importer builds Blender objects. Operators and menus wrap it for the UI.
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
