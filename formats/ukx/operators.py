"""Import operator for POSTAL 2 animation packages (skeletal meshes)."""

from pathlib import Path

from bpy.props import CollectionProperty, StringProperty
from bpy.types import Context, Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper

from ...core.transform import draw_transform_panel, get_unreal_to_blender_matrix, resolve_transform_settings
from ...settings import game_folder_paths
from ..ue2.package import PackageError
from ..usx.operators import _panel
from .importer import UkxImportOptions, import_packages
from .properties import UkxImportMixin

OPTION_NAMES = (
    'mesh_filter', 'create_collections', 'arrange_row', 'facing', 'use_mesh_origin', 'head_mesh', 'head_bone',
    'skins', 'head_skins', 'import_animations', 'animation_set', 'animation_filter', 'material_naming',
    'reuse_materials', 'preview_colors', 'import_textures', 'pack_images',
)


class POSTAL2_OT_ukx_import(Operator, ImportHelper, UkxImportMixin):
    bl_idname = 'postal2.ukx_import'
    bl_label = 'Import POSTAL 2 Skeletal Meshes'
    bl_description = 'Import skeletal meshes (characters, animals, weapons) and their animations from POSTAL 2 packages (.ukx)'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.ukx'
    filter_glob: StringProperty(default='*.ukx', options={'HIDDEN'}, maxlen=255)
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context: Context, event):
        return self.invoke_popup(context)

    def draw(self, context: Context):
        layout = self.layout

        body = _panel(layout, 'postal2_ukx_meshes', 'Meshes')
        if body:
            body.prop(self, 'mesh_filter')
            body.prop(self, 'facing')
            body.prop(self, 'use_mesh_origin')
            body.prop(self, 'create_collections')
            body.prop(self, 'arrange_row')

        body = _panel(layout, 'postal2_ukx_head', 'Head & Skins')
        if body:
            body.prop(self, 'head_mesh')
            col = body.column()
            col.enabled = bool(self.head_mesh.strip())
            col.prop(self, 'head_bone')
            col.prop(self, 'head_skins')
            body.prop(self, 'skins')

        body = _panel(layout, 'postal2_ukx_animation', 'Animation')
        if body:
            body.prop(self, 'import_animations')
            col = body.column()
            col.enabled = self.import_animations
            col.prop(self, 'animation_set')
            col.prop(self, 'animation_filter')

        body = _panel(layout, 'postal2_ukx_materials', 'Materials')
        if body:
            body.prop(self, 'import_textures')
            col = body.column()
            col.enabled = self.import_textures
            col.prop(self, 'pack_images')
            body.prop(self, 'material_naming')
            body.prop(self, 'reuse_materials')
            body.prop(self, 'preview_colors')

        draw_transform_panel(layout, self)

    def _paths(self) -> list:
        if self.directory and self.files:
            return [Path(self.directory, f.name) for f in self.files if f.name.lower().endswith('.ukx')]
        return [Path(self.filepath)] if self.filepath else []

    def execute(self, context: Context):
        paths = self._paths()
        if not paths:
            self.report({'ERROR'}, 'No .ukx package selected')
            return {'CANCELLED'}
        transform = resolve_transform_settings(self, context.scene)
        options = UkxImportOptions(
            **{name: getattr(self, name) for name in OPTION_NAMES},
            matrix=get_unreal_to_blender_matrix(transform.scale, transform.forward_axis, transform.up_axis),
            texture_folders=tuple(game_folder_paths(context)))
        try:
            result = import_packages(context, paths, options)
        except (PackageError, OSError) as e:
            self.report({'ERROR'}, f'POSTAL 2 import: {e}')
            return {'CANCELLED'}

        for warning in result.warnings[:10]:
            self.report({'WARNING'}, warning)
        for warning in result.warnings[10:]:
            print(f'POSTAL 2 import warning: {warning}')
        if not result.armatures:
            self.report({'WARNING'}, f'No skeletal meshes matched "{self.mesh_filter}"')
            return {'CANCELLED'}
        message = f'Imported {len(result.armatures)} skeletal meshes ({result.triangles} triangles'
        if result.heads:
            message += f', {len(result.heads)} heads'
        if result.actions:
            message += f', {result.actions} actions'
        self.report({'INFO'}, message + ')')
        return {'FINISHED'}


classes = (
    POSTAL2_OT_ukx_import,
)
