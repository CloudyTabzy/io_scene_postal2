"""Hooks the .utx texture importer into Blender: File > Import, the Image Editor's Image menu, and drag
and drop into the Image Editor."""

import bpy
from bpy.types import FileHandler

from .operators import POSTAL2_OT_utx_import

MENU_LABEL = 'POSTAL 2 Textures (.utx)'


class POSTAL2_FH_utx(FileHandler):
    bl_idname = 'POSTAL2_FH_utx'
    bl_label = MENU_LABEL
    bl_import_operator = POSTAL2_OT_utx_import.bl_idname
    bl_file_extensions = '.utx'

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and context.area.type in ('IMAGE_EDITOR', 'VIEW_3D')


def _menu_func_import(self, _context):
    self.layout.operator(POSTAL2_OT_utx_import.bl_idname, text=MENU_LABEL)


def _menu_func_image(self, _context):
    self.layout.operator(POSTAL2_OT_utx_import.bl_idname, text=f'Import {MENU_LABEL}')


def register():
    bpy.types.TOPBAR_MT_file_import.append(_menu_func_import)
    bpy.types.IMAGE_MT_image.append(_menu_func_image)


def unregister():
    bpy.types.IMAGE_MT_image.remove(_menu_func_image)
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func_import)


classes = (
    POSTAL2_FH_utx,
)
