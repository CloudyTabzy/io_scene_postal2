"""POSTAL 2 material graphs as plain data, for building Blender materials.

A static mesh section points at a material: a Texture, or a Shader / Combiner / FinalBlend / modifier
whose properties point at further materials. read_material() follows those references through the
package library and returns a tree of MaterialNode objects; textures carry their decoded mip data.

Covered (stock static meshes use these): Texture (and texture subclasses), Shader, Combiner,
FinalBlend, TexScaler, TexPanner, TexRotator, TexOscillator, TexCoordSource, TexEnvMap, TexMatrix,
ColorModifier, MaterialSwitch, ConstantColor, VertexColor. Anything else becomes an 'unknown' node
that still follows its 'Material' or 'FallbackMaterial'. Property defaults are the script defaults.

No Blender dependency.
"""

import struct
from dataclasses import dataclass, field

from .library import PackageLibrary
from .package import PackageError, read_properties
from .texture import TEXTURE_CLASSES, Texture, property_values, read_texture

MAX_DEPTH = 16

# Script enums (Engine/Classes/*.uc).
OUTPUT_BLENDING = ('NORMAL', 'MASKED', 'MODULATE', 'TRANSLUCENT', 'INVISIBLE', 'BRIGHTEN', 'DARKEN')
FRAMEBUFFER_BLENDING = ('OVERWRITE', 'MODULATE', 'ALPHA_BLEND', 'ALPHA_MODULATE', 'TRANSLUCENT', 'DARKEN',
                        'BRIGHTEN', 'INVISIBLE')
COMBINE_OPERATION = ('MATERIAL1', 'MATERIAL2', 'MULTIPLY', 'ADD', 'SUBTRACT', 'ALPHA_BLEND_WITH_MASK',
                     'ADD_WITH_MASK_MODULATION', 'MASK')
ALPHA_OPERATION = ('MASK', 'MULTIPLY', 'ADD', 'MATERIAL1', 'MATERIAL2')

# Material-valued properties per class (followed recursively).
MATERIAL_INPUTS = {
    'Shader': ('Diffuse', 'Opacity', 'Specular', 'SpecularityMask', 'SelfIllumination', 'SelfIlluminationMask', 'Detail'),
    'Combiner': ('Material1', 'Material2', 'Mask'),
    'FinalBlend': ('Material',),
    'MaterialSwitch': (),
}
MODIFIER_CLASSES = ('TexScaler', 'TexPanner', 'TexRotator', 'TexOscillator', 'TexCoordSource', 'TexEnvMap',
                    'TexMatrix', 'TexModifier', 'ColorModifier', 'OpacityModifier', 'Modifier')


@dataclass
class MaterialNode:
    kind: str                    # texture, shader, combiner, final_blend, modifier, constant, vertex_color, unknown, missing
    name: str
    path: str                    # 'Package.Group.Name'
    class_name: str = ''
    props: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)      # property name -> MaterialNode
    texture: Texture | None = None
    error: str = ''

    def walk(self):
        yield self
        for child in self.inputs.values():
            yield from child.walk()


def _color(data: bytes):
    """A 'Color' struct property: bytes B, G, R, A (script declaration order) -> (r, g, b, a)."""
    if len(data) < 4:
        return (255, 255, 255, 255)
    b, g, r, a = data[:4]
    return (r, g, b, a)


def _rotator(data: bytes):
    return struct.unpack('<3i', data[:12]) if len(data) >= 12 else (0, 0, 0)


def _object_array(data: bytes):
    from .package import Reader
    r = Reader(data)
    return [r.index() for _ in range(r.index())]


def read_material(library: PackageLibrary, pkg, ref: int) -> MaterialNode | None:
    """The material graph for an object reference in `pkg` (None for a null reference)."""
    if not ref:
        return None
    return _read(library, library.resolve(pkg, ref), pkg.object_path(ref), {}, 0)


def read_material_path(library: PackageLibrary, full_path: str) -> MaterialNode:
    return _read(library, library.resolve_path(full_path), full_path, {}, 0)


def _read(library, resolved, path, memo, depth) -> MaterialNode:
    if resolved is None:
        return MaterialNode('missing', path.rsplit('.', 1)[-1], path, error='package or object not found')
    pkg, exp, full = resolved
    key = (str(pkg.path), exp.index)
    if key in memo:
        return memo[key]
    cls = exp.class_name
    node = MaterialNode('unknown', exp.name, full, cls)
    memo[key] = node
    if depth > MAX_DEPTH:
        node.error = 'material graph too deep'
        return node
    try:
        if cls == 'Cubemap':
            # The pixels live in six face textures (Faces[6]); preview the first one, unprojected.
            values = property_values(pkg, read_properties(pkg.export_reader(exp), pkg))
            faces = [values.get('Faces' if i == 0 else f'Faces[{i}]', 0) for i in range(6)]
            face = next((ref for ref in faces if isinstance(ref, int) and ref), 0)
            node.kind = 'modifier'
            node.props = {'env_map': True}
            if face:
                node.inputs['Material'] = _read(library, library.resolve(pkg, face), pkg.object_path(face),
                                                memo, depth + 1)
            return node
        if cls in TEXTURE_CLASSES:
            node.kind = 'texture'
            node.texture = read_texture(pkg, exp, full)
            if not any(m.data for m in node.texture.mips):
                # Procedural textures (Fire.WetTexture, IceTexture, ...) store no pixels: the game draws
                # them at run time from a source texture. Show that one.
                values = property_values(pkg, read_properties(pkg.export_reader(exp), pkg))
                source = values.get('SourceTexture') or values.get('GlassTexture') or 0
                if isinstance(source, int) and source:
                    node.kind, node.texture, node.props = 'modifier', None, {'animated': True}
                    node.inputs['Material'] = _read(library, library.resolve(pkg, source), pkg.object_path(source),
                                                    memo, depth + 1)
            return node
        r = pkg.export_reader(exp)
        props = read_properties(r, pkg)
    except (PackageError, IndexError, ValueError, struct.error) as e:
        node.error = str(e)
        return node
    raw = {p.name: p for p in props}
    values = property_values(pkg, props)

    def follow(name):
        ref = values.get(name, 0)
        if isinstance(ref, int) and ref:
            node.inputs[name] = _read(library, library.resolve(pkg, ref), pkg.object_path(ref), memo, depth + 1)

    if cls == 'Shader':
        node.kind = 'shader'
        node.props = {'output_blending': OUTPUT_BLENDING[min(values.get('OutputBlending', 0), 6)],
                      'two_sided': bool(values.get('TwoSided', False)),
                      'detail_scale': values.get('DetailScale', 8.0)}
        for name in MATERIAL_INPUTS['Shader']:
            follow(name)
    elif cls == 'Combiner':
        node.kind = 'combiner'
        node.props = {'operation': COMBINE_OPERATION[min(values.get('CombineOperation', 0), 7)],
                      'alpha_operation': ALPHA_OPERATION[min(values.get('AlphaOperation', 0), 4)],
                      'invert_mask': bool(values.get('InvertMask', False)),
                      'modulate': 4.0 if values.get('Modulate4X') else 2.0 if values.get('Modulate2X') else 1.0}
        for name in MATERIAL_INPUTS['Combiner']:
            follow(name)
    elif cls == 'FinalBlend':
        node.kind = 'final_blend'
        node.props = {'blending': FRAMEBUFFER_BLENDING[min(values.get('FrameBufferBlending', 0), 7)],
                      'alpha_test': bool(values.get('AlphaTest', False)),
                      'alpha_ref': values.get('AlphaRef', 0),
                      'two_sided': bool(values.get('TwoSided', False)),
                      'z_write': bool(values.get('ZWrite', True))}
        follow('Material')
    elif cls == 'ConstantColor':
        node.kind = 'constant'
        node.props = {'color': _color(raw['Color'].data) if 'Color' in raw else (255, 255, 255, 255)}
    elif cls == 'VertexColor':
        node.kind = 'vertex_color'
    elif cls == 'MaterialSwitch':
        node.kind = 'modifier'
        materials = _object_array(raw['Materials'].data) if 'Materials' in raw else []
        current = values.get('Current', 0)
        choice = materials[current] if 0 <= current < len(materials) else values.get('Material', 0)
        node.props = {'switch': True}
        if choice:
            node.inputs['Material'] = _read(library, library.resolve(pkg, choice), pkg.object_path(choice), memo, depth + 1)
    elif cls in MODIFIER_CLASSES:
        node.kind = 'modifier'
        node.props = {
            'u_scale': values.get('UScale', 1.0), 'v_scale': values.get('VScale', 1.0),
            'u_offset': values.get('UOffset', 0.0), 'v_offset': values.get('VOffset', 0.0),
            'uv_channel': values.get('SourceChannel', 0) if cls == 'TexCoordSource' else None,
            'env_map': cls == 'TexEnvMap',
            'animated': cls in ('TexPanner', 'TexRotator', 'TexOscillator'),
            'color': _color(raw['Color'].data) if 'Color' in raw else None,
            'two_sided': bool(values.get('RenderTwoSided', True)) if cls == 'ColorModifier' else False,
        }
        if cls == 'TexRotator' and 'Rotation' in raw:
            node.props['rotation'] = _rotator(raw['Rotation'].data)
        follow('Material')
    else:
        follow('Material')
        if 'Material' not in node.inputs:
            follow('FallbackMaterial')
    return node
