"""Import options for POSTAL 2 animation packages (.ukx): skeletal meshes and their animations."""

from bpy.props import BoolProperty, EnumProperty, StringProperty

from ...core.transform import TransformMixin
from ..usx.properties import MATERIAL_NAMING_ITEMS

FACING_ITEMS = (
    ('FRONT', 'Front View (-Y)',
     "Turn characters to face -Y, Blender's front: the Front view (Numpad 1) shows their face"),
    ('GAME', 'As in Game (+X)',
     'Keep the orientation the game gives the mesh: characters face +X, lined up with static meshes '
     'imported from .usx packages'),
)


class UkxImportMixin(TransformMixin):
    # Meshes
    mesh_filter: StringProperty(
        name='Meshes', default='*',
        description='Comma-separated name patterns (* and ? wildcards, case-insensitive) of the skeletal '
                    'meshes to import')
    create_collections: BoolProperty(
        name='Collections', default=True, description='Put the imported objects in a collection per package')
    arrange_row: BoolProperty(
        name='Arrange in Row', default=True,
        description='When several meshes are imported, place them side by side instead of on top of each other')
    facing: EnumProperty(name='Facing', items=FACING_ITEMS, default='FRONT')
    use_mesh_origin: BoolProperty(
        name='Game Origin', default=False,
        description="Offset the mesh by its MeshOrigin like the game, so the object origin is where the "
                    "actor's location would be (for characters, the middle of the collision cylinder). "
                    "Off: the mesh's own origin, usually between the feet")

    # Head and skins
    head_mesh: StringProperty(
        name='Head', default='',
        description="Skeletal mesh to attach to the head bone the way the game attaches a character's head, "
                    "as Package.Name. It is searched like texture packages. Empty: no head")
    head_bone: StringProperty(
        name='Head Bone', default='',
        description='Bone the head is attached to. Empty: the bone whose name ends in "head"')
    skins: StringProperty(
        name='Skins', default='',
        description='Materials replacing the mesh\'s own, by slot, as comma-separated Package.Group.Name '
                    'paths (an empty entry keeps that slot\'s material). The game sets these per character')
    head_skins: StringProperty(
        name='Head Skins', default='', description='Like Skins, for the head mesh')

    # Animation
    import_animations: BoolProperty(
        name='Animations', default=True,
        description='Import the animation sequences as actions (named Mesh.Sequence, kept with a fake user). '
                    'The armature itself is left in its rest pose')
    animation_set: StringProperty(
        name='Animation Set', default='',
        description="MeshAnimation to use, as Package.Name. Empty: the mesh's default set, else a set in the "
                    "same package whose name matches the mesh's")
    animation_filter: StringProperty(
        name='Sequences', default='*',
        description='Comma-separated name patterns (* and ? wildcards, case-insensitive) of the sequences '
                    'to import')

    # Materials
    material_naming: EnumProperty(name='Material Names', items=MATERIAL_NAMING_ITEMS, default='NAME')
    reuse_materials: BoolProperty(
        name='Reuse Materials', default=True,
        description='Use an existing Blender material made from the same game material (or a user material '
                    'with the same name) instead of creating a new one')
    import_textures: BoolProperty(
        name='Textures', default=True,
        description="Build node materials from the game's materials and textures (searched next to the "
                    ".ukx, in its sibling Textures/StaticMeshes/System/Animations folders, and in the "
                    "POSTAL 2 folder set in the add-on preferences)")
    pack_images: BoolProperty(
        name='Pack Images', default=True,
        description='Pack the decoded textures into the .blend file, so they are saved with it')
    preview_colors: BoolProperty(
        name='Preview Colors', default=True,
        description='Give newly created materials a distinct viewport color')
