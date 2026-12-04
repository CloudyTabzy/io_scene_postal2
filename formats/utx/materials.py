"""Blender images and node materials from POSTAL 2 material graphs (formats/ue2/material.py).

The game's fixed-function materials map onto a Principled BSDF:
- Texture: an Image Texture (clamped textures extend instead of repeating).
- Shader: Diffuse → Base Color; Opacity → alpha (the opacity material's alpha channel);
  SelfIllumination → emission; OutputBlending picks clip/blend; TwoSided turns off backface culling.
- Combiner: Mix nodes for its colour operation (Material1/2, multiply, add, subtract, alpha blend with
  mask, add with mask modulation, mask) and math nodes for its alpha operation; Modulate2X/4X scale.
- FinalBlend: alpha blending, alpha test (AlphaRef) and TwoSided on top of its material.
- TexScaler / TexCoordSource: a Mapping / UV Map node on the coordinates below them. Animated
  modifiers (panner, rotator, oscillator) and environment maps show their material unanimated.
- ConstantColor: an RGB value. VertexColor: the mesh's 'Col' colour attribute.
- Unknown or missing materials fall back to a flat preview colour.

What the game shows depends on its lighting and renderer; this is a close, editable approximation.
"""

import colorsys
import zlib

import bpy
import numpy as np

from ...core.bcn import decode_texture

COLOR_ATTRIBUTE = 'Col'
X_STEP = 280


def preview_color(name: str):
    hue = (zlib.crc32(name.encode('utf-8')) % 360) / 360.0
    r, g, b = colorsys.hsv_to_rgb(hue, 0.45, 0.85)
    return (r, g, b, 1.0)


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


# --- Images ------------------------------------------------------------------------------

def texture_image(texture, pack: bool = True, cache: dict | None = None):
    """A Blender image for a decoded POSTAL 2 texture (first mip with data), reused by path."""
    if cache is not None and texture.path in cache:
        return cache[texture.path]
    image = next((i for i in bpy.data.images if i.get('postal2_path') == texture.path), None)
    if image is None:
        mip = next((m for m in texture.mips if m.data), None)
        if mip is None:
            return None
        rgba = decode_texture(texture.format, mip.data, mip.width, mip.height, texture.palette, texture.masked)
        pixels = (rgba[::-1].astype(np.float32) / 255.0).ravel()      # Blender rows go bottom-up
        image = bpy.data.images.new(texture.name, mip.width, mip.height, alpha=True)
        image.pixels.foreach_set(pixels)
        image.update()
        image['postal2_path'] = texture.path
        image['postal2_format'] = texture.format
        if pack:
            image.pack()
    if cache is not None:
        cache[texture.path] = image
    return image


# --- Materials ---------------------------------------------------------------------------

class _Result:
    """Outputs of one material node: colour and alpha (sockets or constants), plus render hints."""

    def __init__(self, color, alpha=1.0, emission=None, mode='OPAQUE', two_sided=False, alpha_ref=0.5):
        self.color = color          # NodeSocket or (r, g, b, a) linear
        self.alpha = alpha          # NodeSocket or float
        self.emission = emission
        self.mode = mode            # OPAQUE, CLIP, BLEND, ADD
        self.two_sided = two_sided
        self.alpha_ref = alpha_ref


class MaterialBuilder:
    def __init__(self, material, uv_maps, pack_images=True, image_cache=None):
        self.material = material
        self.tree = material.node_tree
        self.nodes = self.tree.nodes
        self.links = self.tree.links
        self.uv_maps = list(uv_maps) or ['UVMap']
        self.pack_images = pack_images
        self.image_cache = image_cache if image_cache is not None else {}
        self.uses_vertex_color = False
        self.missing = []           # paths of materials/textures that could not be read

    # sockets and constants
    def _node(self, kind, depth, **attrs):
        node = self.nodes.new(kind)
        node.location = (-X_STEP * (depth + 1), -180 * (len(self.nodes) % 6))
        for key, value in attrs.items():
            setattr(node, key, value)
        return node

    def _link(self, value, socket):
        """Connect a socket, or set a constant (float or RGBA tuple) as the input's value."""
        if isinstance(value, bpy.types.NodeSocket):
            self.links.new(value, socket)
        else:
            socket.default_value = value

    def _mix(self, blend, a, b, factor, depth, clamp=True):
        node = self._node('ShaderNodeMix', depth, data_type='RGBA', blend_type=blend, clamp_result=clamp)
        sockets = {s.identifier: s for s in node.inputs}
        self._link(factor, sockets['Factor_Float'])
        self._link(a, sockets['A_Color'])
        self._link(b, sockets['B_Color'])
        return node.outputs['Result']

    def _math(self, operation, a, b, depth, clamp=True):
        node = self._node('ShaderNodeMath', depth, operation=operation, use_clamp=clamp)
        self._link(a, node.inputs[0])
        self._link(b, node.inputs[1])
        return node.outputs[0]

    # graph
    def build(self, root):
        self.nodes.clear()
        output = self.nodes.new('ShaderNodeOutputMaterial')
        output.location = (300, 0)
        bsdf = self.nodes.new('ShaderNodeBsdfPrincipled')
        bsdf.location = (0, 0)
        self.links.new(bsdf.outputs[0], output.inputs['Surface'])
        bsdf.inputs['Roughness'].default_value = 0.9
        bsdf.inputs['Specular IOR Level'].default_value = 0.1
        result = self._eval(root, None, 0) if root is not None else _Result(preview_color(self.material.name))
        self._link(result.color, bsdf.inputs['Base Color'])
        if result.emission is not None:
            self._link(result.emission, bsdf.inputs['Emission Color'])
            bsdf.inputs['Emission Strength'].default_value = 1.0
        if result.mode == 'CLIP':
            clipped = self._math('GREATER_THAN', result.alpha, result.alpha_ref, 0)
            self._link(clipped, bsdf.inputs['Alpha'])
        elif result.mode == 'BLEND':
            self._link(result.alpha, bsdf.inputs['Alpha'])
            self.material.surface_render_method = 'BLENDED'
        elif result.mode == 'ADD':
            # Additive in the game (glows, light cones): approximate with alpha = brightness, and emission.
            brightness = self._node('ShaderNodeRGBToBW', 0)
            self._link(result.color, brightness.inputs[0])
            self.links.new(brightness.outputs[0], bsdf.inputs['Alpha'])
            if result.emission is None:
                self._link(result.color, bsdf.inputs['Emission Color'])
                bsdf.inputs['Emission Strength'].default_value = 1.0
            self.material.surface_render_method = 'BLENDED'
        self.material.use_backface_culling = not result.two_sided
        base = result.color if not isinstance(result.color, bpy.types.NodeSocket) else None
        self.material.diffuse_color = base if base else preview_color(self.material.name)
        return result

    def _eval(self, node, uv, depth) -> _Result:
        if node is None:
            return _Result((1.0, 1.0, 1.0, 1.0))
        kind = node.kind
        if kind == 'texture':
            return self._texture(node, uv, depth)
        if kind == 'shader':
            return self._shader(node, uv, depth)
        if kind == 'combiner':
            return self._combiner(node, uv, depth)
        if kind == 'final_blend':
            return self._final_blend(node, uv, depth)
        if kind == 'modifier':
            return self._modifier(node, uv, depth)
        if kind == 'constant':
            r, g, b, a = node.props['color']
            return _Result((srgb_to_linear(r / 255), srgb_to_linear(g / 255), srgb_to_linear(b / 255), 1.0), a / 255)
        if kind == 'vertex_color':
            self.uses_vertex_color = True
            attr = self._node('ShaderNodeVertexColor', depth, layer_name=COLOR_ATTRIBUTE)
            return _Result(attr.outputs['Color'], attr.outputs['Alpha'])
        if 'Material' in node.inputs:          # unknown class with a material below
            return self._eval(node.inputs['Material'], uv, depth + 1)
        self.missing.append(node.path)
        return _Result(preview_color(node.name))

    def _texture(self, node, uv, depth):
        tex = node.texture
        image = texture_image(tex, self.pack_images, self.image_cache) if tex is not None else None
        if image is None:
            self.missing.append(node.path)
            return _Result(preview_color(node.name))
        image_node = self._node('ShaderNodeTexImage', depth, image=image,
                                extension='EXTEND' if (tex.u_clamp or tex.v_clamp) else 'REPEAT')
        if uv is not None:                      # otherwise the mesh's first UV map (the default)
            self.links.new(uv, image_node.inputs['Vector'])
        mode = 'CLIP' if tex.masked else 'BLEND' if tex.alpha_texture else 'OPAQUE'
        return _Result(image_node.outputs['Color'], image_node.outputs['Alpha'], mode=mode,
                       two_sided=tex.two_sided)

    def _shader(self, node, uv, depth):
        props = node.props
        diffuse = self._eval(node.inputs.get('Diffuse'), uv, depth + 1)
        alpha = diffuse.alpha
        if 'Opacity' in node.inputs:
            alpha = self._eval(node.inputs['Opacity'], uv, depth + 1).alpha
        emission = None
        if 'SelfIllumination' in node.inputs:
            illum = self._eval(node.inputs['SelfIllumination'], uv, depth + 1)
            emission = illum.color
            if 'SelfIlluminationMask' in node.inputs:
                mask = self._eval(node.inputs['SelfIlluminationMask'], uv, depth + 1)
                emission = self._mix('MIX', (0.0, 0.0, 0.0, 1.0), illum.color, mask.alpha, depth)
        blending = props['output_blending']
        has_opacity = 'Opacity' in node.inputs
        if blending == 'MASKED':
            mode = 'CLIP'
        elif blending in ('TRANSLUCENT', 'BRIGHTEN'):
            mode = 'BLEND' if has_opacity else 'ADD'
        elif blending in ('MODULATE', 'DARKEN', 'INVISIBLE'):
            mode = 'BLEND'
        else:                                   # normal: Opacity blends, else the Diffuse's own mode
            mode = 'BLEND' if has_opacity else diffuse.mode
        if blending == 'INVISIBLE':
            alpha = 0.0
        return _Result(diffuse.color, alpha, emission, mode, props['two_sided'] or diffuse.two_sided,
                       diffuse.alpha_ref)

    def _combiner(self, node, uv, depth):
        p = node.props
        m1 = self._eval(node.inputs.get('Material1'), uv, depth + 1)
        m2 = self._eval(node.inputs.get('Material2'), uv, depth + 1)
        mask = self._eval(node.inputs['Mask'], uv, depth + 1) if 'Mask' in node.inputs else m1
        mask_alpha = mask.alpha
        if p['invert_mask']:
            mask_alpha = self._math('SUBTRACT', 1.0, mask_alpha, depth)
        op = p['operation']
        if op == 'MATERIAL1':
            color = m1.color
        elif op == 'MATERIAL2':
            color = m2.color
        elif op in ('MULTIPLY', 'ADD', 'SUBTRACT'):
            color = self._mix(op, m1.color, m2.color, 1.0, depth)
        elif op == 'ALPHA_BLEND_WITH_MASK':
            color = self._mix('MIX', m2.color, m1.color, mask_alpha, depth)
        elif op == 'ADD_WITH_MASK_MODULATION':
            color = self._mix('ADD', m1.color, m2.color, mask_alpha, depth)
        else:                                   # MASK: colour from the mask
            color = mask.color
        if p['modulate'] != 1.0:
            factor = (p['modulate'], p['modulate'], p['modulate'], 1.0)
            color = self._mix('MULTIPLY', color, factor, 1.0, depth, clamp=True)
        aop = p['alpha_operation']
        if aop == 'MASK':
            alpha = mask_alpha
        elif aop == 'MULTIPLY':
            alpha = self._math('MULTIPLY', m1.alpha, m2.alpha, depth)
        elif aop == 'ADD':
            alpha = self._math('ADD', m1.alpha, m2.alpha, depth)
        elif aop == 'MATERIAL1':
            alpha = m1.alpha
        else:
            alpha = m2.alpha
        return _Result(color, alpha, None, 'OPAQUE', m1.two_sided or m2.two_sided)

    def _final_blend(self, node, uv, depth):
        p = node.props
        inner = self._eval(node.inputs.get('Material'), uv, depth + 1)
        blending = p['blending']
        mode = {'ALPHA_BLEND': 'BLEND', 'ALPHA_MODULATE': 'BLEND', 'TRANSLUCENT': 'ADD', 'MODULATE': 'BLEND',
                'BRIGHTEN': 'ADD', 'DARKEN': 'BLEND', 'INVISIBLE': 'BLEND'}.get(blending, 'OPAQUE')
        alpha = 0.0 if blending == 'INVISIBLE' else inner.alpha
        ref = p['alpha_ref'] / 255.0 if p['alpha_ref'] else 0.5
        if p['alpha_test'] and mode == 'OPAQUE':
            mode = 'CLIP'
        return _Result(inner.color, alpha, inner.emission, mode, p['two_sided'] or inner.two_sided, ref)

    def _modifier(self, node, uv, depth):
        p = node.props
        child = node.inputs.get('Material')
        if p.get('uv_channel') is not None:
            channel = min(p['uv_channel'], len(self.uv_maps) - 1)
            uv = self._node('ShaderNodeUVMap', depth, uv_map=self.uv_maps[channel]).outputs['UV']
        if (p.get('u_scale', 1.0), p.get('v_scale', 1.0), p.get('u_offset', 0.0), p.get('v_offset', 0.0)) != (1.0, 1.0, 0.0, 0.0):
            mapping = self._node('ShaderNodeMapping', depth)
            if uv is None:
                uv = self._node('ShaderNodeUVMap', depth + 1, uv_map=self.uv_maps[0]).outputs['UV']
            self.links.new(uv, mapping.inputs['Vector'])
            mapping.inputs['Scale'].default_value = (p['u_scale'], p['v_scale'], 1.0)
            # The game computes v' = scale * v + offset with v pointing down; Blender's v points up
            # (v_b = 1 - v), which turns the offset into 1 - scale - offset.
            mapping.inputs['Location'].default_value = (p['u_offset'], 1.0 - p['v_scale'] - p['v_offset'], 0.0)
            uv = mapping.outputs['Vector']
        result = self._eval(child, uv, depth + 1)
        if p.get('color') is not None:
            r, g, b, a = p['color']
            tint = (srgb_to_linear(r / 255), srgb_to_linear(g / 255), srgb_to_linear(b / 255), 1.0)
            result.color = self._mix('MULTIPLY', result.color, tint, 1.0, depth)
            result.alpha = self._math('MULTIPLY', result.alpha, a / 255, depth)
            result.two_sided = result.two_sided or p.get('two_sided', False)
        return result


def build_material(material, root, uv_maps, pack_images=True, image_cache=None) -> MaterialBuilder:
    """Fill `material` with nodes for the material graph `root` (a formats.ue2.material.MaterialNode)."""
    if material.node_tree is None:
        material.use_nodes = True
    builder = MaterialBuilder(material, uv_maps, pack_images, image_cache)
    builder.build(root)
    return builder
