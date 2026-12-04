"""POSTAL 2 DDS textures: mip chains and DDS files that PostEd's texture import accepts.

What PostEd's texture import requires of a DDS file:
- DXT1, DXT3 or DXT5 compression only (no uncompressed DDS);
- the DDSD_LINEARSIZE header flag;
- every mip stored in the file: PostEd uses the file's mips as they are and never builds its own, so a
  file with one level gives a texture without mipmaps;
- mip sizes that halve the way PostEd expects. It reads max(4, w) x max(4, h) / 2 bytes (DXT1) or
  max(4, w) x max(4, h) bytes (DXT3/5) per level, halving with (w + 1) / 2. That agrees with the DDS
  standard only for power-of-two sizes; other sizes make PostEd read the wrong bytes or fail.

Files written here are standard DDS (they also open in other tools) and satisfy all of the above.

No Blender dependency.
"""

import struct
from dataclasses import dataclass, field

import numpy as np

from ...core.bcn import encode_dxt

FORMATS = ('DXT1', 'DXT3', 'DXT5')
MAX_STOCK_SIZE = 4096            # the largest stock POSTAL 2 texture
HEADER_SIZE = 128

DDSD_CAPS = 0x1
DDSD_HEIGHT = 0x2
DDSD_WIDTH = 0x4
DDSD_PIXELFORMAT = 0x1000
DDSD_MIPMAPCOUNT = 0x20000
DDSD_LINEARSIZE = 0x80000
DDPF_FOURCC = 0x4
DDSCAPS_COMPLEX = 0x8
DDSCAPS_TEXTURE = 0x1000
DDSCAPS_MIPMAP = 0x400000


def is_power_of_two(n: int) -> bool:
    return n > 0 and n & (n - 1) == 0


def mip_sizes(width: int, height: int) -> list:
    """The full mip chain, largest first, down to 1x1."""
    sizes = [(width, height)]
    while width > 1 or height > 1:
        width, height = max(1, width >> 1), max(1, height >> 1)
        sizes.append((width, height))
    return sizes


def block_bytes(fmt: str) -> int:
    return 8 if fmt == 'DXT1' else 16


def mip_data_size(fmt: str, width: int, height: int) -> int:
    return max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * block_bytes(fmt)


def nearest_power_of_two(n: int, mode: str) -> int:
    """'UP', 'DOWN' or 'NEAREST' power of two for n (>= 1)."""
    up = 1 << max(0, (n - 1).bit_length())
    down = up >> 1 if up > n else up
    down = max(down, 1)
    if mode == 'UP':
        return up
    if mode == 'DOWN':
        return down
    return up if (up - n) <= (n - down) else down     # ties go up, keeping detail


def check_size(width: int, height: int) -> tuple:
    """(errors, warnings) for a texture of this size."""
    errors, warnings = [], []
    if width < 1 or height < 1:
        errors.append('the image has no pixels')
        return errors, warnings
    if not (is_power_of_two(width) and is_power_of_two(height)):
        errors.append(f'{width}x{height} is not a power of two in both directions; POSTAL 2 textures must be '
                      f'(e.g. 256, 512, 1024). Pick a Power of Two resize option or resize the image')
    if max(width, height) > MAX_STOCK_SIZE:
        warnings.append(f'{width}x{height} is larger than any stock POSTAL 2 texture ({MAX_STOCK_SIZE}); '
                        f'it may not load on every renderer')
    return errors, warnings


def alpha_kind(rgba: np.ndarray) -> str:
    """'OPAQUE' (all alpha 255), 'CUTOUT' (only 0 and 255) or 'SMOOTH'."""
    alpha = rgba[..., 3]
    if alpha.min() == 255:
        return 'OPAQUE'
    if np.all((alpha == 0) | (alpha == 255)):
        return 'CUTOUT'
    return 'SMOOTH'


def choose_format(kind: str) -> str:
    """AUTO format: DXT1 for opaque images and on/off cut-outs (1-bit alpha), DXT5 for smooth alpha."""
    return 'DXT5' if kind == 'SMOOTH' else 'DXT1'


# --- Mip chain ---------------------------------------------------------------------------

_TO_LINEAR = np.array([c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                       for c in (np.arange(256) / 255.0)], dtype=np.float32)


def _to_srgb_bytes(linear: np.ndarray) -> np.ndarray:
    linear = np.clip(linear, 0.0, 1.0)
    srgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(linear, 1 / 2.4) - 0.055)
    return np.floor(srgb * 255 + 0.5).astype(np.uint8)


def build_mips(rgba: np.ndarray, count: int | None = None) -> list:
    """Mip levels (uint8 RGBA, top row first) for a power-of-two image, largest first.

    Each level averages 2x2 pixels of the one above in linear light (gamma-correct), weighting colour by
    alpha so transparent pixels don't darken the edges of cut-outs; alpha is averaged directly.
    """
    sizes = mip_sizes(rgba.shape[1], rgba.shape[0])
    if count is not None:
        sizes = sizes[:max(1, count)]
    levels = [np.ascontiguousarray(rgba, dtype=np.uint8)]
    colour = _TO_LINEAR[rgba[..., :3]]
    alpha = rgba[..., 3].astype(np.float32) / 255.0
    for width, height in sizes[1:]:
        fy = colour.shape[0] // height
        fx = colour.shape[1] // width
        c = colour.reshape(height, fy, width, fx, 3)
        a = alpha.reshape(height, fy, width, fx)
        weight = a.sum(axis=(1, 3))
        weighted = (c * a[..., None]).sum(axis=(1, 3))
        plain = c.mean(axis=(1, 3))
        colour = np.where(weight[..., None] > 1e-6, weighted / np.maximum(weight, 1e-6)[..., None], plain)
        alpha = a.mean(axis=(1, 3))
        level = np.empty((height, width, 4), dtype=np.uint8)
        level[..., :3] = _to_srgb_bytes(colour)
        level[..., 3] = np.floor(alpha * 255 + 0.5).astype(np.uint8)
        levels.append(level)
    return levels


# --- DDS file ------------------------------------------------------------------------------

def header(width: int, height: int, mip_count: int, fmt: str) -> bytes:
    flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT | DDSD_LINEARSIZE
    caps = DDSCAPS_TEXTURE
    if mip_count > 1:
        flags |= DDSD_MIPMAPCOUNT
        caps |= DDSCAPS_COMPLEX | DDSCAPS_MIPMAP
    pixel_format = struct.pack('<II4sI4I', 32, DDPF_FOURCC, fmt.encode('ascii'), 0, 0, 0, 0, 0)
    data = (b'DDS ' + struct.pack('<7I', 124, flags, height, width, mip_data_size(fmt, width, height), 0, mip_count)
            + bytes(44) + pixel_format + struct.pack('<5I', caps, 0, 0, 0, 0))
    assert len(data) == HEADER_SIZE
    return data


def dds_bytes(levels: list, fmt: str, alpha_threshold: int = 128) -> bytes:
    """A complete DDS file from mip levels (uint8 RGBA arrays, largest first)."""
    if fmt not in FORMATS:
        raise ValueError(f'POSTAL 2 DDS textures are DXT1, DXT3 or DXT5, not {fmt}')
    height, width = levels[0].shape[:2]
    parts = [header(width, height, len(levels), fmt)]
    for level in levels:
        data = encode_dxt(level, fmt, alpha_threshold)
        assert len(data) == mip_data_size(fmt, level.shape[1], level.shape[0])
        parts.append(data)
    return b''.join(parts)


def read_header(data: bytes) -> dict:
    """The fields of a DDS header that matter for POSTAL 2 (raises ValueError if it isn't a DDS file)."""
    if len(data) < HEADER_SIZE or data[:4] != b'DDS ':
        raise ValueError('not a DDS file')
    size, flags, height, width, linear_size, _depth, mip_count = struct.unpack_from('<7I', data, 4)
    pf_size, pf_flags, fourcc = struct.unpack_from('<II4s', data, 76)
    caps = struct.unpack_from('<I', data, 108)[0]
    return {'size': size, 'flags': flags, 'height': height, 'width': width, 'linear_size': linear_size,
            'mip_count': mip_count, 'pf_size': pf_size, 'pf_flags': pf_flags,
            'fourcc': fourcc.decode('latin-1'), 'caps': caps}


@dataclass
class TexturePlan:
    """One image to export: its name, pixels and the choices made for it, plus what to tell the user."""
    name: str
    rgba: np.ndarray | None = None
    fmt: str = ''
    alpha: str = ''
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)


FILE_NAME_FORBIDDEN = set('<>:"/|?*') | {chr(92)}


def check_texture_name(name: str) -> tuple:
    """(errors, warnings) for a texture's file name (without .dds). PostEd names the imported texture after
    the file name, cut at its first '.', and reads names as Latin-1."""
    errors, warnings = [], []
    if not name:
        errors.append('the texture has no name')
        return errors, warnings
    try:
        name.encode('latin-1')
    except UnicodeEncodeError:
        errors.append(f"'{name}': PostEd reads names as Latin-1; this name has other characters. Rename the image")
    bad = sorted(set(name) & FILE_NAME_FORBIDDEN)
    if bad:
        errors.append(f"'{name}': {' '.join(bad)} can't be used in a file name. Rename the image")
    if '.' in name:
        warnings.append(f"'{name}': PostEd names the texture '{name.split('.', 1)[0]}' (it cuts the file name at "
                        f"the first '.'), so materials named '{name}' won't find it. Rename the image")
    return errors, warnings


def plan_texture(name: str, rgba: np.ndarray, requested: str) -> TexturePlan:
    """Pick the format and collect errors, warnings and PostEd hints for one image."""
    plan = TexturePlan(name, rgba)
    height, width = rgba.shape[:2]
    for errors, warnings in (check_texture_name(name), check_size(width, height)):
        plan.errors += errors
        plan.warnings += warnings
    plan.alpha = alpha_kind(rgba)
    plan.fmt = choose_format(plan.alpha) if requested == 'AUTO' else requested
    if plan.fmt == 'DXT1' and plan.alpha == 'SMOOTH':
        plan.warnings.append(f"'{name}': DXT1 keeps only on/off alpha; its smooth alpha becomes a cut-out. "
                             f"Use DXT5 (or Auto) to keep it")
    # bMasked can only be set in PostEd's import dialog (it is read-only on the texture afterwards).
    if plan.alpha == 'OPAQUE':
        pass
    elif plan.fmt == 'DXT1':
        plan.notes.append(f"'{name}': cut-out alpha. When importing it in PostEd, tick Masked in the import "
                          f"dialog; it can't be changed later")
    else:
        plan.notes.append(f"'{name}': has alpha. When importing it in PostEd, tick Alpha Texture (smooth "
                          f"transparency) or Masked (cut-out; can't be changed later) in the import dialog")
    return plan
