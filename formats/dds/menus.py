"""Hooks the DDS exporter into Blender: File > Export and the Image Editor's Image menu."""

import bpy

from .operators import POSTAL2_OT_dds_export

MENU_LABEL = 'POSTAL 2 Texture (.dds)'


def _menu_func_export(self, _context):
    self.layout.operator(POSTAL2_OT_dds_export.bl_idname, text=MENU_LABEL)


def _menu_func_image(self, context):
    image = getattr(context.space_data, 'image', None)
    self.layout.separator()
    op = self.layout.operator(POSTAL2_OT_dds_export.bl_idname, text=f'Export as {MENU_LABEL}')
    op.source = 'IMAGE'
    op.image_name = image.name if image is not None else ''


def register():
    bpy.types.TOPBAR_MT_file_export.append(_menu_func_export)
    bpy.types.IMAGE_MT_image.append(_menu_func_image)


def unregister():
    bpy.types.IMAGE_MT_image.remove(_menu_func_image)
    bpy.types.TOPBAR_MT_file_export.remove(_menu_func_export)


classes = ()
