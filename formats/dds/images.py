"""Blender images for the DDS exporter: pixels as uint8 RGBA, the images a material uses, texture names."""

from pathlib import Path

import bpy
import numpy as np

IMAGE_EXTENSIONS = {'.png', '.tga', '.bmp', '.jpg', '.jpeg', '.tif', '.tiff', '.dds', '.exr', '.hdr', '.psd',
                    '.pcx', '.webp'}


def texture_name(image) -> str:
    """The texture name for an image: its name without an image file extension. PostEd names an imported
    texture after the file name up to its first '.', so the name must not contain one."""
    name = image.name
    path = Path(name)
    return path.stem if path.suffix.lower() in IMAGE_EXTENSIONS else name


def image_rgba(image) -> np.ndarray:
    """(height, width, 4) uint8 RGBA, top row first, as the texture should store it.

    Byte images give their stored bytes. Float images hold linear, premultiplied values in Blender, so they
    are unpremultiplied and converted to sRGB (unless the image is non-colour data)."""
    width, height = image.size
    if width == 0 or height == 0:
        raise ValueError(f"image '{image.name}' has no pixels (missing file?)")
    count = len(image.pixels)
    channels = count // (width * height)
    px = np.empty(count, dtype=np.float32)
    image.pixels.foreach_get(px)
    px = px.reshape(height, width, channels)[::-1]
    rgba = np.empty((height, width, 4), dtype=np.float32)
    if channels >= 3:
        rgba[..., :3] = px[..., :3]
    else:
        rgba[..., :3] = px[..., :1]
    rgba[..., 3] = px[..., 3] if channels == 4 else (px[..., 1] if channels == 2 else 1.0)
    if image.is_float:
        if image.alpha_mode not in ('CHANNEL_PACKED', 'NONE'):
            a = rgba[..., 3:4]
            rgba[..., :3] = np.where(a > 0, rgba[..., :3] / np.maximum(a, 1e-8), rgba[..., :3])
        if not image.colorspace_settings.is_data:
            c = np.clip(rgba[..., :3], 0.0, 1.0)
            rgba[..., :3] = np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)
    return np.floor(np.clip(rgba, 0.0, 1.0) * 255 + 0.5).astype(np.uint8)


def _tree_images(tree, seen_trees, out):
    if tree is None or tree in seen_trees:
        return
    seen_trees.add(tree)
    for node in tree.nodes:
        if node.type == 'TEX_IMAGE' and node.image is not None and node.image not in out:
            out.append(node.image)
        elif node.type == 'GROUP':
            _tree_images(node.node_tree, seen_trees, out)


def material_images(materials) -> list:
    """Images used by Image Texture nodes of these materials (node groups included), in first-use order."""
    out, seen = [], set()
    for material in materials:
        if material is not None:
            _tree_images(material.node_tree, seen, out)
    return out


def object_images(objects) -> list:
    materials = []
    for obj in objects:
        for slot in getattr(obj, 'material_slots', ()):
            if slot.material is not None and slot.material not in materials:
                materials.append(slot.material)
    return material_images(materials)


def context_image(context):
    """The image the user is most likely looking at: the Image Editor's image, else the active node of the
    active object's material if it is an Image Texture, else that material's first image."""
    space = getattr(context, 'space_data', None)
    if space is not None and space.type == 'IMAGE_EDITOR' and space.image is not None:
        return space.image
    obj = context.active_object
    material = obj.active_material if obj is not None else None
    if material is not None and material.node_tree is not None:
        active = material.node_tree.nodes.active
        if active is not None and active.type == 'TEX_IMAGE' and active.image is not None:
            return active.image
        images = material_images([material])
        if images:
            return images[0]
    return None


def resized_rgba(image, width: int, height: int) -> np.ndarray:
    """Pixels of `image` scaled to width x height with Blender's own scaling (on a temporary copy)."""
    copy = image.copy()
    try:
        copy.scale(width, height)
        return image_rgba(copy)
    finally:
        bpy.data.images.remove(copy)
