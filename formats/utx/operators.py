"""Import operator for POSTAL 2 texture packages: textures become Blender images."""

import fnmatch
from pathlib import Path

from bpy.props import BoolProperty, CollectionProperty, StringProperty
from bpy.types import Context, Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper

from ..ue2.package import PackageError, load_package
from ..ue2.texture import SUPPORTED_FORMATS, TEXTURE_CLASSES, read_texture
from .materials import texture_image


def _name_filter(patterns: str):
    compiled = [p.strip().lower() for p in patterns.split(',') if p.strip()] or ['*']
    return lambda name, path: any(fnmatch.fnmatchcase(name.lower(), p) or fnmatch.fnmatchcase(path.lower(), p)
                                  for p in compiled)


def import_textures(paths, name_filter: str = '*', pack: bool = True):
    """(images, warnings) for the textures of these packages that match the filter."""
    wanted = _name_filter(name_filter)
    images, warnings, skipped, cache = [], [], {}, {}
    for path in map(Path, paths):
        try:
            pkg = load_package(path)
        except (OSError, PackageError) as e:
            warnings.append(f'{path.name}: {e}')
            continue
        for exp in pkg.exports:
            if exp.class_name not in TEXTURE_CLASSES or not wanted(exp.name, exp.path or exp.name):
                continue
            try:
                texture = read_texture(pkg, exp, f'{pkg.path.stem}.{exp.path or exp.name}')
            except (PackageError, IndexError, ValueError) as e:
                warnings.append(f'{path.name}: {exp.path}: {e}')
                continue
            if texture.format not in SUPPORTED_FORMATS:
                skipped[texture.format] = skipped.get(texture.format, 0) + 1
                continue
            try:
                image = texture_image(texture, pack, cache)
            except ValueError as e:
                warnings.append(f'{texture.path}: {e}')
                continue
            if image is not None and image not in images:
                images.append(image)
    for fmt, count in sorted(skipped.items()):
        warnings.append(f'{count} texture(s) in format {fmt} skipped (not supported)')
    return images, warnings


class POSTAL2_OT_utx_import(Operator, ImportHelper):
    bl_idname = 'postal2.utx_import'
    bl_label = 'Import POSTAL 2 Textures'
    bl_description = 'Import the textures of POSTAL 2 texture packages (.utx) as Blender images'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.utx'
    filter_glob: StringProperty(default='*.utx', options={'HIDDEN'}, maxlen=255)
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})

    name_filter: StringProperty(
        name='Textures', default='*',
        description='Comma-separated name patterns (* and ? wildcards, case-insensitive), matched against '
                    'texture names and Group.Name paths')
    pack_images: BoolProperty(
        name='Pack Images', default=True,
        description='Pack the decoded textures into the .blend file, so they are saved with it')

    def invoke(self, context: Context, event):
        return self.invoke_popup(context)

    def draw(self, context: Context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, 'name_filter')
        layout.prop(self, 'pack_images')

    def _paths(self) -> list:
        if self.directory and self.files:
            return [Path(self.directory, f.name) for f in self.files if f.name.lower().endswith('.utx')]
        return [Path(self.filepath)] if self.filepath else []

    def execute(self, context: Context):
        paths = self._paths()
        if not paths:
            self.report({'ERROR'}, 'No .utx package selected')
            return {'CANCELLED'}
        images, warnings = import_textures(paths, self.name_filter, self.pack_images)
        for warning in warnings[:10]:
            self.report({'WARNING'}, warning)
        if not images:
            self.report({'WARNING'}, f'No textures matched "{self.name_filter}"')
            return {'CANCELLED'}
        space = getattr(context, 'space_data', None)
        if space is not None and space.type == 'IMAGE_EDITOR':
            space.image = images[0]
        self.report({'INFO'}, f'Imported {len(images)} texture(s) as images')
        return {'FINISHED'}


classes = (
    POSTAL2_OT_utx_import,
)
