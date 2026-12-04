"""Hooks the .ukx importer into Blender: File > Import entry and drag and drop into the 3D viewport."""

import bpy
from bpy.types import FileHandler

from .operators import POSTAL2_OT_ukx_import

MENU_LABEL = 'POSTAL 2 Skeletal Meshes (.ukx)'


class POSTAL2_FH_ukx(FileHandler):
    bl_idname = 'POSTAL2_FH_ukx'
    bl_label = MENU_LABEL
    bl_import_operator = POSTAL2_OT_ukx_import.bl_idname
    bl_file_extensions = '.ukx'

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'


def _menu_func_import(self, _context):
    self.layout.operator(POSTAL2_OT_ukx_import.bl_idname, text=MENU_LABEL)


def register():
    bpy.types.TOPBAR_MT_file_import.append(_menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func_import)


classes = (
    POSTAL2_FH_ukx,
)
