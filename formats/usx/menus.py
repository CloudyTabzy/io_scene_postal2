"""Hooks the .usx importer into Blender: File > Import entry and drag and drop into the 3D viewport."""

import bpy
from bpy.types import FileHandler

from .operators import POSTAL2_OT_usx_import

MENU_LABEL = 'POSTAL 2 Static Meshes (.usx)'


class POSTAL2_FH_usx(FileHandler):
    bl_idname = 'POSTAL2_FH_usx'
    bl_label = MENU_LABEL
    bl_import_operator = POSTAL2_OT_usx_import.bl_idname
    bl_file_extensions = '.usx'

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'


def _menu_func_import(self, _context):
    self.layout.operator(POSTAL2_OT_usx_import.bl_idname, text=MENU_LABEL)


def register():
    bpy.types.TOPBAR_MT_file_import.append(_menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func_import)


classes = (
    POSTAL2_FH_usx,
)
