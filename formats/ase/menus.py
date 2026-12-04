"""Hooks the ASE exporter into Blender: File > Export entry and the collection-exporter file handler."""

import bpy
from bpy.types import FileHandler

from .operators import POSTAL2_OT_ase_export, POSTAL2_OT_ase_export_collection

MENU_LABEL = 'POSTAL 2 Static Mesh (.ase)'


class POSTAL2_FH_ase(FileHandler):
    bl_idname = 'POSTAL2_FH_ase'
    bl_label = MENU_LABEL
    bl_export_operator = POSTAL2_OT_ase_export_collection.bl_idname
    bl_file_extensions = '.ase'


def _menu_func_export(self, _context):
    self.layout.operator(POSTAL2_OT_ase_export.bl_idname, text=MENU_LABEL)


def register():
    bpy.types.TOPBAR_MT_file_export.append(_menu_func_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_menu_func_export)


classes = (
    POSTAL2_FH_ase,
)
