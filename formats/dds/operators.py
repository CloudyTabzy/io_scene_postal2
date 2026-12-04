"""DDS texture export operator: Blender images -> DDS files PostEd imports (see writer.py for the rules)."""

import os
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Context, Operator
from bpy_extras.io_utils import ExportHelper

from .images import context_image, image_rgba, object_images, resized_rgba, texture_name
from .writer import build_mips, dds_bytes, is_power_of_two, nearest_power_of_two, plan_texture

SOURCE_ITEMS = (
    ('IMAGE', 'Image', 'Export one image to the chosen file'),
    ('SELECTED', 'Selected Objects',
     "Export every image used by the selected objects' materials into the chosen folder, each as <name>.dds"),
)
FORMAT_ITEMS = (
    ('AUTO', 'Auto', 'DXT1 for opaque images and on/off (cut-out) alpha, DXT5 for smooth alpha'),
    ('DXT1', 'DXT1', 'Smallest (4 bits per pixel). No alpha, or on/off alpha for cut-outs'),
    ('DXT3', 'DXT3', 'Colour plus 16 sharp alpha levels (8 bits per pixel). Good for crisp masks'),
    ('DXT5', 'DXT5', 'Colour plus smooth interpolated alpha (8 bits per pixel). Best for soft transparency'),
)
RESIZE_ITEMS = (
    ('NONE', 'Keep', 'Export only images whose sizes are already powers of two'),
    ('NEAREST', 'Nearest', 'Scale other sizes to the nearest power of two'),
    ('UP', 'Up', 'Scale other sizes up to the next power of two'),
    ('DOWN', 'Down', 'Scale other sizes down to the previous power of two'),
)

last_export = []        # [(path, plan, mip count)] of the most recent export, for tests and reports


class POSTAL2_OT_dds_export(Operator, ExportHelper):
    bl_idname = 'postal2.dds_export'
    bl_label = 'Export POSTAL 2 Texture'
    bl_description = ('Export images as DDS textures for PostEd: DXT1, DXT3 or DXT5 with a full mipmap chain, '
                      'power-of-two sizes only')
    bl_options = {'REGISTER'}

    filename_ext = '.dds'
    filter_glob: StringProperty(default='*.dds', options={'HIDDEN'}, maxlen=255)

    source: EnumProperty(name='Source', items=SOURCE_ITEMS, default='IMAGE')
    image_name: StringProperty(name='Image', description='The image to export')
    dxt_format: EnumProperty(name='Format', items=FORMAT_ITEMS, default='AUTO')
    mipmaps: BoolProperty(
        name='Mipmaps', default=True,
        description='Store the full mipmap chain. PostEd keeps the mipmaps of a DDS file as they are and never '
                    'builds its own, so without them the texture shimmers in the distance. Turn off only for '
                    'HUD and menu textures')
    power_of_two: EnumProperty(
        name='Power of Two', items=RESIZE_ITEMS, default='NONE',
        description='POSTAL 2 textures must be powers of two in both directions (PostEd refuses others)')
    alpha_threshold: IntProperty(
        name='Cut-out Threshold', min=1, max=255, default=128,
        description='DXT1: pixels with alpha below this become transparent, the rest opaque')

    def invoke(self, context: Context, event):
        if self.source == 'IMAGE' and not self.image_name:
            image = context_image(context)
            if image is not None:
                self.image_name = image.name
        image = bpy.data.images.get(self.image_name) if self.image_name else None
        if image is not None and self.source == 'IMAGE':
            folder = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else ''
            self.filepath = os.path.join(folder, texture_name(image) + self.filename_ext)
        elif not self.filepath:
            self.filepath = bpy.path.ensure_ext(bpy.path.basename(bpy.data.filepath)[:-6] or 'textures', '.dds')
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context: Context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, 'source')
        if self.source == 'IMAGE':
            layout.prop_search(self, 'image_name', bpy.data, 'images')
        else:
            count = len(object_images(context.selected_objects))
            layout.label(text=f'{count} image(s) from the selected objects, saved as <name>.dds', icon='INFO')
        layout.prop(self, 'dxt_format')
        col = layout.column()
        col.enabled = self.dxt_format in ('AUTO', 'DXT1')
        col.prop(self, 'alpha_threshold')
        layout.prop(self, 'mipmaps')
        layout.prop(self, 'power_of_two')

    def _targets(self, context: Context) -> list:
        if self.source == 'IMAGE':
            image = bpy.data.images.get(self.image_name)
            if image is None:
                return []
            return [(image, Path(bpy.path.ensure_ext(self.filepath, self.filename_ext)))]
        folder = Path(self.filepath).parent if self.filepath else Path('.')
        return [(image, folder / f'{texture_name(image)}{self.filename_ext}')
                for image in object_images(context.selected_objects)]

    def execute(self, context: Context):
        global last_export
        last_export = []
        targets = self._targets(context)
        if not targets:
            self.report({'ERROR'}, 'No image to export' if self.source == 'IMAGE'
                        else 'The selected objects use no images')
            return {'CANCELLED'}

        plans, errors, seen = [], [], {}
        for image, path in targets:
            key = str(path).lower()
            if key in seen:
                errors.append(f"'{image.name}' and '{seen[key]}' would both be written to {path.name}. Rename one")
                continue
            seen[key] = image.name
            try:
                rgba = image_rgba(image)
                height, width = rgba.shape[:2]
                resized = None
                if self.power_of_two != 'NONE' and not (is_power_of_two(width) and is_power_of_two(height)):
                    resized = (nearest_power_of_two(width, self.power_of_two),
                               nearest_power_of_two(height, self.power_of_two))
                    rgba = resized_rgba(image, *resized)
            except (ValueError, RuntimeError) as e:
                errors.append(str(e))
                continue
            plan = plan_texture(path.stem, rgba, self.dxt_format)
            if resized:
                plan.notes.append(f"'{plan.name}': scaled from {width}x{height} to {resized[0]}x{resized[1]}")
            errors += plan.errors
            plans.append((path, plan))

        if errors:
            for error in errors:
                self.report({'ERROR'}, error)
            return {'CANCELLED'}

        written = []
        for path, plan in plans:
            levels = build_mips(plan.rgba) if self.mipmaps else [plan.rgba]
            data = dds_bytes(levels, plan.fmt, self.alpha_threshold)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except OSError as e:
                self.report({'ERROR'}, f'Could not write {path}: {e}')
                return {'CANCELLED'}
            last_export.append((path, plan, len(levels)))
            height, width = plan.rgba.shape[:2]
            written.append(f'{path.name} ({width}x{height} {plan.fmt}, {len(levels)} mips)')
            for warning in plan.warnings:
                self.report({'WARNING'}, warning)
            for note in plan.notes:
                self.report({'INFO'}, note)
        self.report({'INFO'}, f'Exported {len(written)} texture(s): ' + ', '.join(written[:6])
                    + (f' and {len(written) - 6} more' if len(written) > 6 else ''))
        return {'FINISHED'}


classes = (
    POSTAL2_OT_dds_export,
)
