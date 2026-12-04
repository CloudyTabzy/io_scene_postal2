"""Import operator for POSTAL 2 static mesh packages."""

from pathlib import Path

from bpy.props import CollectionProperty, StringProperty
from bpy.types import Context, Operator, OperatorFileListElement, UILayout
from bpy_extras.io_utils import ImportHelper

from ...core.transform import draw_transform_panel, get_unreal_to_blender_matrix, resolve_transform_settings
from ...settings import game_folder_paths
from ..ue2.package import PackageError
from .importer import UsxImportOptions, import_packages
from .properties import UsxImportMixin

OPTION_NAMES = (
    'mesh_filter', 'create_collections', 'arrange_grid', 'geometry_source', 'use_smoothing_groups',
    'store_smoothing_masks', 'join_quads', 'import_normals', 'vertex_colors', 'material_naming',
    'reuse_materials', 'preview_colors', 'import_collision', 'split_collision_hulls', 'import_textures',
    'pack_images',
)


def _panel(layout: UILayout, idname: str, label: str, default_closed: bool = False):
    header, body = layout.panel(idname, default_closed=default_closed)
    header.label(text=label)
    if body:
        body.use_property_split = True
        body.use_property_decorate = False
    return body


class POSTAL2_OT_usx_import(Operator, ImportHelper, UsxImportMixin):
    bl_idname = 'postal2.usx_import'
    bl_label = 'Import POSTAL 2 Static Meshes'
    bl_description = 'Import static meshes from POSTAL 2 packages (.usx)'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.usx'
    filter_glob: StringProperty(default='*.usx', options={'HIDDEN'}, maxlen=255)
    # Multiple files from the file browser or drag and drop.
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context: Context, event):
        # File browser when no file is given; options popup for drag and drop.
        return self.invoke_popup(context)

    def draw(self, context: Context):
        layout = self.layout

        body = _panel(layout, 'postal2_usx_meshes', 'Meshes')
        if body:
            body.prop(self, 'mesh_filter')
            body.prop(self, 'create_collections')
            body.prop(self, 'arrange_grid')

        body = _panel(layout, 'postal2_usx_geometry', 'Geometry')
        if body:
            body.prop(self, 'geometry_source')
            raw = self.geometry_source == 'RAW'
            col = body.column()
            col.enabled = raw
            col.prop(self, 'use_smoothing_groups')
            col.prop(self, 'store_smoothing_masks')
            body.prop(self, 'join_quads')
            col = body.column()
            col.enabled = not raw
            col.prop(self, 'import_normals')

        body = _panel(layout, 'postal2_usx_materials', 'Materials & Colors')
        if body:
            body.prop(self, 'import_textures')
            col = body.column()
            col.enabled = self.import_textures
            col.prop(self, 'pack_images')
            body.prop(self, 'material_naming')
            body.prop(self, 'reuse_materials')
            body.prop(self, 'preview_colors')
            body.prop(self, 'vertex_colors')

        body = _panel(layout, 'postal2_usx_collision', 'Collision')
        if body:
            body.prop(self, 'import_collision')
            col = body.column()
            col.enabled = self.import_collision
            col.prop(self, 'split_collision_hulls')

        draw_transform_panel(layout, self)

    def _paths(self) -> list:
        if self.directory and self.files:
            return [Path(self.directory, f.name) for f in self.files if f.name.lower().endswith('.usx')]
        return [Path(self.filepath)] if self.filepath else []

    def execute(self, context: Context):
        paths = self._paths()
        if not paths:
            self.report({'ERROR'}, 'No .usx package selected')
            return {'CANCELLED'}

        transform = resolve_transform_settings(self, context.scene)
        options = UsxImportOptions(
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
        if len(result.warnings) > 10:
            self.report({'WARNING'}, f'... and {len(result.warnings) - 10} more warnings (see the console)')
            for warning in result.warnings[10:]:
                print(f'POSTAL 2 import warning: {warning}')
        if not result.objects:
            self.report({'WARNING'}, f'No static meshes matched "{self.mesh_filter}"')
            return {'CANCELLED'}
        message = f'Imported {len(result.objects)} static meshes ({result.triangles} triangles'
        if result.collision_objects:
            message += f', {len(result.collision_objects)} collision hulls'
        if result.skipped_triangles:
            message += f', {result.skipped_triangles} degenerate triangles skipped'
        self.report({'INFO'}, message + ')')
        return {'FINISHED'}


classes = (
    POSTAL2_OT_usx_import,
)
