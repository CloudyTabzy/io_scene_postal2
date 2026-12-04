"""Texture pixel codecs with numpy (bundled with Blender): BC1/BC2/BC3 (DXT1/3/5) and the
uncompressed formats POSTAL 2 uses. All functions work on whole images at once (vectorised per 4x4
block) and use top-down rows, as the game and DDS files store them.

Decoding follows the D3D rules: BC1 has a 4-colour mode (color0 > color1) and a 3-colour mode with a
transparent fourth entry; BC2/BC3 colour blocks always use 4 colours; BC2 alpha is explicit 4-bit; BC3
alpha interpolates 8 values (alpha0 > alpha1) or 6 values plus 0 and 255.
"""

import numpy as np


def _expand565(c: np.ndarray) -> np.ndarray:
    """uint16 RGB565 -> (..., 3) uint16 0..255."""
    r = (c >> 11) & 31
    g = (c >> 5) & 63
    b = c & 31
    return np.stack(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)), axis=-1).astype(np.uint16)


def _blocks(data: bytes, width: int, height: int, block_bytes: int):
    bw, bh = max(1, (width + 3) // 4), max(1, (height + 3) // 4)
    need = bw * bh * block_bytes
    if len(data) < need:
        raise ValueError(f'{len(data)} bytes for a {width}x{height} block image, need {need}')
    return np.frombuffer(data, dtype=np.uint8, count=need).reshape(bh, bw, block_bytes), bw, bh


def _color_block(blocks: np.ndarray, four_colour_only: bool):
    """(bh, bw, 16, 4) uint8 RGBA from the 8-byte colour part of each block."""
    c0 = blocks[..., 0].astype(np.uint16) | (blocks[..., 1].astype(np.uint16) << 8)
    c1 = blocks[..., 2].astype(np.uint16) | (blocks[..., 3].astype(np.uint16) << 8)
    bits = (blocks[..., 4].astype(np.uint32) | (blocks[..., 5].astype(np.uint32) << 8)
            | (blocks[..., 6].astype(np.uint32) << 16) | (blocks[..., 7].astype(np.uint32) << 24))
    e0, e1 = _expand565(c0), _expand565(c1)
    four = (c0 > c1) | four_colour_only
    # D3D9 reference rounding (NVIDIA/Intel hardware is close to it; others differ by about 1).
    p2 = np.where(four[..., None], (2 * e0 + e1 + 1) // 3, (e0 + e1) // 2)
    p3 = np.where(four[..., None], (e0 + 2 * e1 + 1) // 3, 0)
    palette = np.stack((e0, e1, p2, p3), axis=-2)                         # (bh, bw, 4, 3)
    alpha = np.full(palette.shape[:-1], 255, dtype=np.uint16)
    alpha[..., 3] = np.where(four, 255, 0)
    palette = np.concatenate((palette, alpha[..., None]), axis=-1)        # (bh, bw, 4, 4)
    shifts = np.arange(16, dtype=np.uint32) * 2
    indices = (bits[..., None] >> shifts) & 3                              # (bh, bw, 16)
    return np.take_along_axis(palette, indices[..., None].astype(np.int64), axis=-2).astype(np.uint8)


def _bc2_alpha(blocks: np.ndarray) -> np.ndarray:
    nibbles = np.stack((blocks[..., :8] & 15, blocks[..., :8] >> 4), axis=-1).reshape(*blocks.shape[:2], 16)
    return (nibbles * 17).astype(np.uint8)


def _bc3_alpha(blocks: np.ndarray) -> np.ndarray:
    a0 = blocks[..., 0].astype(np.int32)
    a1 = blocks[..., 1].astype(np.int32)
    bits = np.zeros(blocks.shape[:2], dtype=np.uint64)
    for i in range(6):
        bits |= blocks[..., 2 + i].astype(np.uint64) << np.uint64(8 * i)
    eight = a0 > a1
    k = np.arange(1, 7, dtype=np.int32)
    interp8 = ((7 - k) * a0[..., None] + k * a1[..., None] + 3) // 7                  # 6 values
    k5 = np.arange(1, 5, dtype=np.int32)
    interp6 = ((5 - k5) * a0[..., None] + k5 * a1[..., None] + 2) // 5                # 4 values
    six = np.concatenate((interp6, np.zeros_like(a0)[..., None], np.full_like(a0, 255)[..., None]), axis=-1)
    table = np.concatenate((a0[..., None], a1[..., None], np.where(eight[..., None], interp8, six)), axis=-1)
    shifts = (np.arange(16, dtype=np.uint64) * np.uint64(3))
    indices = ((bits[..., None] >> shifts) & np.uint64(7)).astype(np.int64)
    return np.take_along_axis(table, indices, axis=-1).astype(np.uint8)


def _assemble(pixels: np.ndarray, bw: int, bh: int, width: int, height: int) -> np.ndarray:
    """(bh, bw, 16, 4) block pixels -> (height, width, 4) image."""
    image = pixels.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)
    return np.ascontiguousarray(image[:height, :width])


def decode_dxt(data: bytes, width: int, height: int, fmt: str) -> np.ndarray:
    """DXT1/DXT3/DXT5 -> (height, width, 4) uint8 RGBA."""
    if fmt == 'DXT1':
        blocks, bw, bh = _blocks(data, width, height, 8)
        return _assemble(_color_block(blocks, False), bw, bh, width, height)
    blocks, bw, bh = _blocks(data, width, height, 16)
    pixels = _color_block(blocks[..., 8:], True)
    pixels[..., 3] = _bc2_alpha(blocks) if fmt == 'DXT3' else _bc3_alpha(blocks)
    return _assemble(pixels, bw, bh, width, height)


def decode_texture(fmt: str, data: bytes, width: int, height: int, palette=None, masked: bool = False) -> np.ndarray:
    """A POSTAL 2 texture mip -> (height, width, 4) uint8 RGBA, top row first."""
    if fmt in ('DXT1', 'DXT3', 'DXT5'):
        return decode_dxt(data, width, height, fmt)
    count = width * height
    if fmt == 'P8':
        indices = np.frombuffer(data, dtype=np.uint8, count=count).reshape(height, width)
        table = np.array(palette if palette else [(i, i, i, 255) for i in range(256)], dtype=np.uint8)
        if len(table) < 256:
            table = np.concatenate((table, np.zeros((256 - len(table), 4), dtype=np.uint8)))
        table = table.copy()
        table[:, 3] = 255
        if masked:
            table[0, 3] = 0          # masked P8: palette index 0 is transparent
        return table[indices]
    if fmt == 'RGBA8':
        bgra = np.frombuffer(data, dtype=np.uint8, count=count * 4).reshape(height, width, 4)
        return np.ascontiguousarray(bgra[..., [2, 1, 0, 3]])
    if fmt in ('L8', 'G16'):
        dtype = np.uint8 if fmt == 'L8' else np.uint16
        grey = np.frombuffer(data, dtype=dtype, count=count).reshape(height, width)
        grey = grey if fmt == 'L8' else (grey >> 8).astype(np.uint8)
        return np.dstack((grey, grey, grey, np.full_like(grey, 255)))
    raise ValueError(f'unsupported texture format {fmt}')


# --- Encoding --------------------------------------------------------------------------------
#
# Colour endpoints: the principal axis of each block (power iteration on the covariance), the pixels
# furthest along it as endpoints, then least-squares refinement for the chosen indices (stb_dxt's
# method). Flat blocks use exact single-colour tables. Indices are chosen against the palette this
# module's decoder produces, so encode -> decode is consistent.

_EXPAND5 = np.array([(i << 3) | (i >> 2) for i in range(32)], dtype=np.int32)
_EXPAND6 = np.array([(i << 2) | (i >> 4) for i in range(64)], dtype=np.int32)


def _single_colour_table(expand: np.ndarray):
    """For each 8-bit value: endpoint codes (a, b) whose 2/3 * a + 1/3 * b (index 2) is closest,
    preferring endpoints close together (less sensitive to decoder differences)."""
    a = expand[:, None]
    b = expand[None, :]
    value = (2 * a + b + 1) // 3
    spread = np.abs(a - b)
    best = np.empty((256, 2), dtype=np.int32)
    for v in range(256):
        cost = np.abs(value - v) * 1000 + spread
        i = int(np.argmin(cost))
        best[v] = divmod(i, len(expand))
    return best


_SINGLE5 = _single_colour_table(_EXPAND5)
_SINGLE6 = _single_colour_table(_EXPAND6)


def _pack565(rgb: np.ndarray) -> np.ndarray:
    """(..., 3) float 0..255 -> uint16 RGB565 with rounding."""
    q = np.rint(np.clip(rgb, 0, 255) * np.array([31 / 255, 63 / 255, 31 / 255])).astype(np.int32)
    return ((q[..., 0] << 11) | (q[..., 1] << 5) | q[..., 2]).astype(np.int32)


def _unpack565(c: np.ndarray) -> np.ndarray:
    return np.stack((_EXPAND5[(c >> 11) & 31], _EXPAND6[(c >> 5) & 63], _EXPAND5[c & 31]), axis=-1)


def _palette(c0: np.ndarray, c1: np.ndarray, three: bool) -> np.ndarray:
    """(n, 4 or 3, 3) int palette, computed exactly as the decoder does."""
    e0, e1 = _unpack565(c0), _unpack565(c1)
    if three:
        return np.stack((e0, e1, (e0 + e1) // 2), axis=1)
    return np.stack((e0, e1, (2 * e0 + e1 + 1) // 3, (e0 + 2 * e1 + 1) // 3), axis=1)


def _nearest(px: np.ndarray, palette: np.ndarray):
    """Indices (n, 16) of the nearest palette entry per pixel, and the squared errors (n, 16)."""
    d = ((px[:, :, None, :] - palette[:, None, :, :].astype(np.float32)) ** 2).sum(axis=-1)
    idx = np.argmin(d, axis=-1)
    return idx, np.take_along_axis(d, idx[..., None], axis=-1)[..., 0]


_WEIGHTS4 = np.array([0.0, 1.0, 1 / 3, 2 / 3], dtype=np.float32)
_WEIGHTS3 = np.array([0.0, 1.0, 0.5], dtype=np.float32)


def _fit_colours(px: np.ndarray, used: np.ndarray, three: bool):
    """Endpoints (c0, c1 as RGB565 ints) and indices for blocks px (n, 16, 3) float, counting only
    pixels where `used` (n, 16) is true. Endpoint order is fixed by the caller."""
    n = len(px)
    w = used.astype(np.float32)
    count = np.maximum(w.sum(axis=1), 1.0)
    mean = (px * w[..., None]).sum(axis=1) / count[:, None]
    d = (px - mean[:, None, :]) * w[..., None]
    cov = np.einsum('nki,nkj->nij', d, d)
    big = np.where(used[..., None], px, -np.inf).max(axis=1)
    small = np.where(used[..., None], px, np.inf).min(axis=1)
    axis = np.where(np.isfinite(big - small), big - small, 0.0).astype(np.float32)
    for _ in range(4):
        axis = np.einsum('nij,nj->ni', cov, axis)
        norm = np.linalg.norm(axis, axis=1, keepdims=True)
        axis = np.where(norm > 1e-6, axis / np.maximum(norm, 1e-12), 0.0)
    weak = np.linalg.norm(axis, axis=1) < 1e-6
    axis[weak] = np.array([0.299, 0.587, 0.114], dtype=np.float32)
    proj = np.einsum('nki,ni->nk', px - mean[:, None, :], axis)
    hi = np.argmax(np.where(used, proj, -np.inf), axis=1)
    lo = np.argmin(np.where(used, proj, np.inf), axis=1)
    rows = np.arange(n)
    ends = (px[rows, hi], px[rows, lo])
    weights = _WEIGHTS3 if three else _WEIGHTS4

    best_c0, best_c1 = _pack565(ends[0]), _pack565(ends[1])
    best_idx, err = _nearest(px, _palette(best_c0, best_c1, three))
    best_err = (err * w).sum(axis=1)
    for _ in range(2):
        t = weights[best_idx] * w
        s = (1.0 - weights[best_idx]) * w
        aa, ab, bb = (s * s).sum(1), (s * t).sum(1), (t * t).sum(1)
        ap = np.einsum('nk,nki->ni', s, px)
        bp = np.einsum('nk,nki->ni', t, px)
        det = aa * bb - ab * ab
        ok = np.abs(det) > 1e-6
        safe = np.where(ok, det, 1.0)[:, None]
        a = (ap * bb[:, None] - bp * ab[:, None]) / safe
        b = (bp * aa[:, None] - ap * ab[:, None]) / safe
        c0, c1 = _pack565(a), _pack565(b)
        idx, err = _nearest(px, _palette(c0, c1, three))
        total = (err * w).sum(axis=1)
        better = ok & (total < best_err)
        best_c0 = np.where(better, c0, best_c0)
        best_c1 = np.where(better, c1, best_c1)
        best_idx = np.where(better[:, None], idx, best_idx)
        best_err = np.where(better, total, best_err)
    return best_c0, best_c1, best_idx


def _single_colour(px: np.ndarray):
    """Endpoints for flat blocks: index 2 of every pixel reproduces the colour as closely as RGB565 allows."""
    v = np.clip(np.rint(px[:, 0, :]), 0, 255).astype(np.int32)
    r, g, b = _SINGLE5[v[:, 0]], _SINGLE6[v[:, 1]], _SINGLE5[v[:, 2]]
    c0 = (r[:, 0] << 11) | (g[:, 0] << 5) | b[:, 0]
    c1 = (r[:, 1] << 11) | (g[:, 1] << 5) | b[:, 1]
    return c0, c1, np.full((len(px), 16), 2, dtype=np.int64)


def _order_four(c0, c1, idx):
    """4-colour blocks need c0 > c1: swap where needed (indices 0<->1, 2<->3); equal endpoints use index 0."""
    swap = c0 < c1
    remap = np.array([1, 0, 3, 2])
    idx = np.where(swap[:, None], remap[idx], idx)
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    idx = np.where((c0 == c1)[:, None], 0, idx)
    return c0, c1, idx


def _order_three(c0, c1, idx):
    """3-colour blocks (DXT1 with transparency) need c0 <= c1: swap where needed (indices 0<->1)."""
    swap = c0 > c1
    remap = np.array([1, 0, 2, 3])
    idx = np.where(swap[:, None], remap[idx], idx)
    return np.where(swap, c1, c0), np.where(swap, c0, c1), idx


def _colour_blocks(px: np.ndarray, transparent: np.ndarray | None) -> np.ndarray:
    """(n, 8) uint8 colour blocks. `transparent` (n, 16) marks DXT1 pixels to encode as index 3."""
    n = len(px)
    c0 = np.zeros(n, dtype=np.int32)
    c1 = np.zeros(n, dtype=np.int32)
    idx = np.zeros((n, 16), dtype=np.int64)
    has_alpha = transparent.any(axis=1) if transparent is not None else np.zeros(n, dtype=bool)
    opaque = ~has_alpha
    flat = opaque & ((px.max(axis=1) - px.min(axis=1)).max(axis=1) <= 0)
    for mask, three in ((flat, None), (opaque & ~flat, False), (has_alpha, True)):
        if not mask.any():
            continue
        sub = px[mask]
        if three is None:
            a, b, i = _order_four(*_single_colour(sub))
        elif not three:
            a, b, i = _order_four(*_fit_colours(sub, np.ones(sub.shape[:2], dtype=bool), False))
        else:
            used = ~transparent[mask]
            a, b, i = _fit_colours(sub, used, True)
            none_used = ~used.any(axis=1)
            a, b = np.where(none_used, 0, a), np.where(none_used, 0, b)
            a, b, i = _order_three(a, b, i)
            i = np.where(used, i, 3)
        c0[mask], c1[mask], idx[mask] = a, b, i
    bits = (idx.astype(np.uint32) << (np.arange(16, dtype=np.uint32) * 2)).sum(axis=1, dtype=np.uint64)
    out = np.empty((n, 8), dtype=np.uint8)
    out[:, 0], out[:, 1] = c0 & 255, c0 >> 8
    out[:, 2], out[:, 3] = c1 & 255, c1 >> 8
    for k in range(4):
        out[:, 4 + k] = (bits >> np.uint64(8 * k)) & np.uint64(255)
    return out


def _alpha_table(a0: np.ndarray, a1: np.ndarray) -> np.ndarray:
    """(n, 8) BC3 alpha values, exactly as the decoder computes them."""
    k = np.arange(1, 7)
    eight = ((7 - k) * a0[:, None] + k * a1[:, None] + 3) // 7
    k5 = np.arange(1, 5)
    six = np.concatenate((((5 - k5) * a0[:, None] + k5 * a1[:, None] + 2) // 5,
                          np.zeros((len(a0), 1), dtype=a0.dtype), np.full((len(a0), 1), 255, dtype=a0.dtype)), axis=1)
    rest = np.where((a0 > a1)[:, None], eight, six)
    return np.concatenate((a0[:, None], a1[:, None], rest), axis=1)


def _bc3_alpha_blocks(alpha: np.ndarray) -> np.ndarray:
    """(n, 8) uint8 BC3 alpha blocks: the better of the 8-value mode (min..max) and the 6-value mode
    (range of the values strictly between 0 and 255, plus exact 0 and 255)."""
    a = alpha.astype(np.int32)
    best = None
    inner = (a > 0) & (a < 255)
    lo6 = np.where(inner, a, 255).min(axis=1)
    hi6 = np.where(inner, a, 0).max(axis=1)
    lo6, hi6 = np.where(inner.any(axis=1), lo6, 0), np.where(inner.any(axis=1), hi6, 0)
    for a0, a1 in ((a.max(axis=1), a.min(axis=1)), (lo6, hi6)):
        table = _alpha_table(a0, a1)
        d = (a[:, :, None] - table[:, None, :]) ** 2
        idx = np.argmin(d, axis=-1)
        err = np.take_along_axis(d, idx[..., None], axis=-1)[..., 0].sum(axis=1)
        if best is None:
            best = [a0, a1, idx, err]
        else:
            better = err < best[3]
            best = [np.where(better, a0, best[0]), np.where(better, a1, best[1]),
                    np.where(better[:, None], idx, best[2]), np.where(better, err, best[3])]
    a0, a1, idx = best[0], best[1], best[2]
    bits = (idx.astype(np.uint64) << (np.arange(16, dtype=np.uint64) * np.uint64(3))).sum(axis=1, dtype=np.uint64)
    out = np.empty((len(a), 8), dtype=np.uint8)
    out[:, 0], out[:, 1] = a0, a1
    for k in range(6):
        out[:, 2 + k] = (bits >> np.uint64(8 * k)) & np.uint64(255)
    return out


def _bc2_alpha_blocks(alpha: np.ndarray) -> np.ndarray:
    q = (alpha.astype(np.int32) * 15 + 127) // 255
    return (q[:, 0::2] | (q[:, 1::2] << 4)).astype(np.uint8)


def to_blocks(rgba: np.ndarray) -> tuple:
    """(height, width, 4) uint8 -> ((n, 16, 4) uint8 block pixels in row-major block order, bw, bh).
    Images smaller than a block, or not a multiple of 4, repeat their last row/column."""
    height, width = rgba.shape[:2]
    bw, bh = (width + 3) // 4, (height + 3) // 4
    padded = np.pad(rgba, ((0, bh * 4 - height), (0, bw * 4 - width), (0, 0)), mode='edge')
    blocks = padded.reshape(bh, 4, bw, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * bw, 16, 4)
    return blocks, bw, bh


CHUNK_BLOCKS = 16384      # blocks per encoding pass (bounds the temporary arrays to a few tens of MB)


def encode_dxt(rgba: np.ndarray, fmt: str, alpha_threshold: int = 128) -> bytes:
    """(height, width, 4) uint8 RGBA, top row first -> DXT1/DXT3/DXT5 block data.
    DXT1 encodes pixels with alpha below `alpha_threshold` as transparent (1-bit alpha)."""
    if fmt not in ('DXT1', 'DXT3', 'DXT5'):
        raise ValueError(f'unsupported DXT format {fmt}')
    blocks, _bw, _bh = to_blocks(np.ascontiguousarray(rgba, dtype=np.uint8))
    out = []
    for start in range(0, len(blocks), CHUNK_BLOCKS):
        chunk = blocks[start:start + CHUNK_BLOCKS]
        px = chunk[..., :3].astype(np.float32)
        alpha = chunk[..., 3]
        if fmt == 'DXT1':
            transparent = alpha < alpha_threshold
            out.append(_colour_blocks(px, transparent if transparent.any() else None))
        else:
            alpha_part = _bc2_alpha_blocks(alpha) if fmt == 'DXT3' else _bc3_alpha_blocks(alpha)
            out.append(np.concatenate((alpha_part, _colour_blocks(px, None)), axis=1))
    return b''.join(part.tobytes() for part in out)
