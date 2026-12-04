"""ASE (ASCII Scene Export) static meshes, as read by PostEd's static mesh importer.

Pipeline: builder (Blender -> model) -> writer (model -> text). Operators, UI and menu
hooks wrap that pipeline for Blender.
"""

import bpy

from . import menus, operators, properties, ui

# Property groups first: operators and the scene settings reference them.
classes = (
    *properties.classes,
    *ui.classes,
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
