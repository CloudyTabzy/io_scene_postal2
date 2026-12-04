"""Import options for POSTAL 2 static mesh packages (.usx).

Defaults stay faithful to the package data; options that deviate from it (for easier editing)
default to off.
"""

from bpy.props import BoolProperty, EnumProperty, StringProperty

from ...core.transform import TransformMixin

GEOMETRY_SOURCE_ITEMS = (
    ('RAW', 'Original Triangles',
     'The source triangles stored with each mesh, as they were imported into the editor: smoothing '
     'groups, every UV channel and vertex colours'),
    ('RENDER', 'Render Buffers',
     "The built vertex and index buffers the game draws: split vertices and the game's own normals"),
)

VERTEX_COLOR_ITEMS = (
    ('AUTO', 'Auto', 'Create a color attribute only for meshes whose colors are not all white'),
    ('ALWAYS', 'Always', 'Always create a color attribute'),
    ('NEVER', 'Never', 'Never import vertex colors'),
)

MATERIAL_NAMING_ITEMS = (
    ('NAME', 'Object Name',
     "The material's object name (e.g. 'Catnip'). PostEd matches this name when the mesh is exported "
     "back as ASE"),
    ('PATH', 'Full Path',
     "Package.Group.Name (e.g. 'StuffSkins.Catnip'). Unique, but must be renamed before exporting"),
)


class UsxImportMixin(TransformMixin):
    # Meshes
    mesh_filter: StringProperty(
        name='Meshes', default='*',
        description='Comma-separated name patterns (* and ? wildcards, case-insensitive), matched '
                    'against mesh names and Group.Name paths')
    create_collections: BoolProperty(
        name='Collections', default=True,
        description='Put the meshes in a collection per package, with a child collection per package group')
    arrange_grid: BoolProperty(
        name='Arrange in Grid', default=True,
        description='When several meshes are imported, spread the objects out so they do not overlap. '
                    'Only object locations change; mesh data stays at the origin, as in the package')

    # Geometry
    geometry_source: EnumProperty(name='Geometry', items=GEOMETRY_SOURCE_ITEMS, default='RAW')
    use_smoothing_groups: BoolProperty(
        name='Smoothing Groups', default=True,
        description='Rebuild shading from the smoothing groups: sharp edges between faces that share no '
                    'group, flat faces where the group is 0. Off: every face is flat')
    store_smoothing_masks: BoolProperty(
        name='Keep Smoothing Masks', default=True,
        description="Store each face's original smoothing group bits in the 'postal2_smoothing' face attribute")
    join_quads: BoolProperty(
        name='Triangles to Quads', default=False,
        description='Join triangle pairs into quads where nothing is lost (same smoothing, material, UVs and '
                    'colors, no sharp edge). Easier to edit, but no longer the exact game topology')
    import_normals: BoolProperty(
        name='Game Normals', default=False,
        description="Apply the normals from the game's vertex buffer as custom normals")

    # Attributes and materials
    vertex_colors: EnumProperty(name='Vertex Colors', items=VERTEX_COLOR_ITEMS, default='AUTO')
    material_naming: EnumProperty(name='Material Names', items=MATERIAL_NAMING_ITEMS, default='NAME')
    reuse_materials: BoolProperty(
        name='Reuse Materials', default=True,
        description='Use an existing Blender material with the same name instead of creating a new one')
    import_textures: BoolProperty(
        name='Textures', default=True,
        description="Build node materials from the game's materials and textures (texture packages are "
                    "searched next to the .usx, in its sibling Textures/StaticMeshes/System folders, and in "
                    "the POSTAL 2 folder set in the add-on preferences)")
    pack_images: BoolProperty(
        name='Pack Images', default=True,
        description='Pack the decoded textures into the .blend file, so they are saved with it')
    preview_colors: BoolProperty(
        name='Preview Colors', default=True,
        description='Give newly created materials a distinct viewport color, so material sections are '
                    'visible without textures')

    # Collision
    import_collision: BoolProperty(
        name='MCDCX Collision', default=True,
        description="Import the mesh's MCDCX collision hulls as MCDCX_ objects (wireframe, parented to the mesh)")
    split_collision_hulls: BoolProperty(
        name='Split Hulls', default=True,
        description='One MCDCX_ object per closed hull, as they were authored. Off: all hulls in one object')
