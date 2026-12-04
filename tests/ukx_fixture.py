"""Writes a synthetic POSTAL 2 animation package (.ukx) and a texture package it refers to.

Layout (like a game install): <root>/Animations/TestChars.ukx and <root>/Textures/OtherTex.utx.

TestChars.ukx holds:
- Abc_Body: a three-bone character (Root, Spine, 'Body Head') facing +Y as stored (RotOrigin yaw -16384
  turns it to +X, like the game's characters). A closed box body, a closed nose pyramid in front, and
  a sliver triangle through the Spine and head joints. UV seams make several wedges share a point.
  Materials: TestChars.Skin and TestChars.Plain (embedded textures). Default animation: animAbc.
- Abc_Stripped: the same mesh stored the way some packages do, with no base mesh: only a LOD model's
  render data (packed skinning stream with shared points, skin points, soft sections and indices).
- HeadA: a head (bones NODE_Parent, jaw) with its own nose in front and RotOrigin yaw -16384, using
  OtherTex.Faces.Skin: a different material with the same object name as the body's.
- animAbc: sequences 'idle' (track time half the frame count, so key times scale by 2) and 'wave'
  (one zero-length rotation key, and one more track than bones).
"""

import math
import struct
from pathlib import Path

from usx_fixture import PackageWriter, compact, f32, i32, u16
from utx_fixture import none, texture_export

ROT_ORIGIN = (0, -16384, 0)
MESH_ORIGIN = (0.0, 0.0, 45.0)

# Bones: (name, parent, rotation (x, y, z, w) as stored, position relative to the parent).
BONES = [
    ('Root', 0, (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0)),
    ('Spine', 0, (0.0, 0.0, 0.0, 1.0), (0.0, 3.0, 40.0)),
    # Oriented like the game's biped head bones: X up the neck (the game's head attachment relies on it).
    ('Body Head', 1, (math.sqrt(0.5), 0.0, math.sqrt(0.5), 0.0), (0.0, 0.0, 30.0)),
]
SPINE_JOINT, HEAD_JOINT = (0.0, 3.0, 40.0), (0.0, 3.0, 70.0)     # their own rotations don't move them

HEAD_BONES = [
    ('NODE_Parent', 0, (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0)),
    ('jaw', 0, (0.0, 0.0, 0.0, 1.0), (0.0, 1.0, -2.0)),
]


def _orient(points, tris):
    """Order each triangle the way the game stores them: counter-clockwise seen from outside once Y is
    mirrored (Unreal space is left-handed)."""
    m = [(x, -y, z) for x, y, z in points]
    used = sorted({i for t in tris for i in t})
    centre = [sum(m[i][k] for i in used) / len(used) for k in range(3)]
    out = []
    for a, b, c in tris:
        u = [m[b][k] - m[a][k] for k in range(3)]
        v = [m[c][k] - m[a][k] for k in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        mid = [(m[a][k] + m[b][k] + m[c][k]) / 3 - centre[k] for k in range(3)]
        out.append((a, b, c) if sum(n[k] * mid[k] for k in range(3)) > 0 else (a, c, b))
    return out


def _box(x0, x1, y0, y1, z0, z1):
    """8 corners and 12 triangles."""
    p = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    return p, _orient(p, [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])


def _nose(points):
    return _orient(points, [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)])


def build_mesh_data():
    """Points, wedges (point, u, v), triangles (wedge x3, material) and influences for Abc_Body."""
    box_p, box_t = _box(-10.0, 10.0, -6.0, 6.0, 20.0, 70.0)
    nose_p = [(0.0, 12.0, 50.0), (-2.0, 6.0, 48.0), (2.0, 6.0, 48.0), (0.0, 6.0, 53.0)]
    nose_t = _nose(nose_p)
    points = box_p + nose_p + [SPINE_JOINT, HEAD_JOINT]
    triangles = [(t, 0) for t in box_t] + [(tuple(8 + i for i in t), 1) for t in nose_t]
    triangles.append(((12, 13, 8), 1))     # a sliver through both joints, so their vertices are used
    wedge_index, wedges, tri_wedges = {}, [], []
    for face, (tri, material) in enumerate(triangles):
        corners = []
        for k, point in enumerate(tri):
            uv = (round((point * 0.13 + face // 2 * 0.07) % 1.0, 4), round((k * 0.31 + face // 2 * 0.11) % 1.0, 4))
            key = (point, uv)
            if key not in wedge_index:
                wedge_index[key] = len(wedges)
                wedges.append((point, *uv))
            corners.append(wedge_index[key])
        tri_wedges.append((tuple(corners), material, 1 << (face % 3)))
    influences = []
    for i, (x, y, z) in enumerate(points):
        if i == 12:
            influences.append((1.0, i, 1))
        elif i == 13:
            influences.append((1.0, i, 2))
        elif i >= 8:
            influences.append((1.0, i, 1))
        elif z < 30:
            influences += [(0.5, i, 0), (0.5, i, 1)]
        else:
            influences += [(0.6, i, 1), (0.4, i, 2)]
    return points, wedges, tri_wedges, influences


def build_head_data():
    box_p, box_t = _box(-4.0, 4.0, -5.0, 5.0, -4.0, 8.0)
    nose_p = [(0.0, 9.0, 2.0), (-1.0, 5.0, 1.0), (1.0, 5.0, 1.0), (0.0, 5.0, 3.0)]
    nose_t = _nose(nose_p)
    points = box_p + nose_p
    tris = [(t, 0) for t in box_t] + [(tuple(8 + i for i in t), 0) for t in nose_t]
    wedges = [(i, (i % 4) / 4, (i // 4) / 4) for i in range(len(points))]
    tri_wedges = [(t, m, 0) for t, m in tris]
    influences = [(1.0, i, 1 if p[2] < 0 else 0) for i, p in enumerate(points)]
    return points, wedges, tri_wedges, influences


class _Blob:
    """Export data with lazy arrays, which store their absolute end offset in the file."""

    def __init__(self, offset: int):
        self.offset = offset
        self.data = b''

    def add(self, b: bytes):
        self.data += b

    def lazy(self, payload: bytes):
        self.data += i32(self.offset + len(self.data) + 4 + len(payload)) + payload


def _array(items, pack) -> bytes:
    return compact(len(items)) + b''.join(pack(x) for x in items)


def _bones(w, bones) -> bytes:
    children = [sum(1 for j, b in enumerate(bones) if j and b[1] == i) for i in range(len(bones))]
    return _array(list(enumerate(bones)), lambda ib: (
        compact(w.name(ib[1][0])) + struct.pack('<I', 0) + f32(*ib[1][2], *ib[1][3]) + f32(1.0, 1.0, 1.0, 1.0)
        + i32(children[ib[0]], ib[1][1])))


def _lod_mesh_head(w, textures, materials, rot_origin, mesh_origin) -> bytes:
    out = none(w) + f32(-50, -50, -50, 50, 50, 50) + b'\x01' + f32(0, 0, 0, 100)
    out += i32(2, 0) + compact(0)                                   # version 2, vertex count, no verts
    out += _array(textures, compact)
    out += f32(1.0, 1.0, 1.0) + f32(*mesh_origin) + i32(*rot_origin)
    out += compact(0) + compact(0) + compact(0) + compact(0)        # face levels, faces, collapse, wedges
    out += _array(materials, lambda t: struct.pack('<Ii', 0, t))
    out += f32(1.0, 0.02, 1.0) + i32(10) + f32(0.0, 0.0)
    return out


def _skinning_stream(wedges, influences, num_points):
    """Pack wedges/influences the way the engine's LOD models store them. Wedges must be sorted by
    point, so each point's first wedge introduces it. Returns (stream words, shared point count)."""
    uses = [0] * num_points
    for point, _u, _v in wedges:
        uses[point] += 1
    by_point = {}
    for weight, point, bone in influences:
        by_point.setdefault(point, []).append((weight, bone))
    words, slots, seen = [], {}, set()
    for point, u, v in wedges:
        if point in seen:
            words.append(0xF0000000 | slots[point] * 6)
        else:
            seen.add(point)
            infl = by_point[point]
            head = (len(infl) - 1) << 28
            if uses[point] > 1:
                head |= 1 << 31
                slots[point] = len(slots)
            for k, (weight, bone) in enumerate(infl):
                word = (round(weight * 65535) << 12) | (bone * 6)
                words.append(word | head if k == 0 else word)
        words += list(struct.unpack('<2I', f32(u, v)))
    return words + [0xFFFFFFFF], len(slots)


def _stripped_lod(points, wedges, tri_wedges, influences):
    """A LOD model with only render data. Returns its bytes builder (needs the blob for lazy arrays)."""
    order = sorted(range(len(wedges)), key=lambda k: (wedges[k][0], k))
    new_index = {old: new for new, old in enumerate(order)}
    sorted_wedges = [wedges[k] for k in order]
    stream, shared = _skinning_stream(sorted_wedges, influences, len(points))
    faces = sorted(((tuple(new_index[c] for c in t), m) for t, m, _s in tri_wedges), key=lambda f: f[1])
    sections, first = [], 0
    for material in sorted({m for _t, m in faces}):
        count = sum(1 for _t, m in faces if m == material)
        used = [c for t, m in faces if m == material for c in t]
        sections.append((material, 0, min(used), max(used), count * 3, 0, 0, first, count))
        first += count
    indices = [c for t, _m in faces for c in t]

    def write(blob: _Blob):
        blob.add(_array(stream, lambda x: struct.pack('<I', x)))
        blob.add(_array(points, lambda p: f32(*p) + struct.pack('<I', 0)))
        blob.add(i32(len(sorted_wedges)))
        blob.add(_array(sections, lambda s: u16(*s)) + compact(0))
        blob.add(_array(indices, lambda x: u16(x)) + i32(0) + compact(0) + i32(0))
        blob.add(i32(0, 0, 0) + compact(0))
        for _ in range(4):
            blob.lazy(compact(0))
        blob.add(f32(1.0, 0.02) + i32(shared, 4, 0, 0))
    return write


def skeletal_mesh_export(w, bones, points, wedges, tri_wedges, influences, textures, materials,
                         rot_origin=ROT_ORIGIN, mesh_origin=(0.0, 0.0, 0.0), animation=0, stripped=False):
    def build(offset):
        blob = _Blob(offset)
        blob.add(_lod_mesh_head(w, textures, materials, rot_origin, mesh_origin))
        blob.add(compact(0))                                       # old points
        blob.add(_bones(w, bones))
        blob.add(compact(animation) + i32(len(bones)) + compact(0) + compact(0))
        blob.add(compact(0) + compact(0) + compact(0))             # attach sockets
        if stripped:
            blob.add(compact(1))
            _stripped_lod(points, wedges, tri_wedges, influences)(blob)
            blob.add(compact(0))
            for _ in range(6):
                blob.lazy(compact(0))
        else:
            blob.add(compact(0) + compact(0))                      # no LOD models, unused reference
            blob.lazy(_array(points, lambda p: f32(*p)))
            blob.lazy(_array(wedges, lambda x: u16(x[0]) + f32(x[1], x[2])))
            blob.lazy(_array(tri_wedges, lambda t: u16(*t[0]) + bytes([t[1], 0]) + struct.pack('<I', t[2])))
            blob.lazy(_array(influences, lambda x: f32(x[0]) + u16(x[1], x[2])))
            blob.lazy(compact(0))
            blob.lazy(compact(0))
        return blob.data
    return build


def _quat_axis(axis, angle):
    s = math.sin(angle / 2)
    return tuple(a * s for a in axis) + (math.cos(angle / 2),)


ANIM_BONES = ['Root', 'Spine', 'Body Head']
# Per sequence: (name, frames, rate, track time, tracks: [(rotations, positions, times)]).
SEQUENCES = [
    ('idle', 10, 30.0, 5.0, [
        ([(0, 0, 0, 1), _quat_axis((0, 0, 1), 0.4)], [(0, 0, 0), (0, 4, 0)], [0.0, 4.5]),
        ([(0, 0, 0, 1), _quat_axis((1, 0, 0), 0.6), _quat_axis((0, 1, 0), -0.5)], [(0, 3, 40)], [0.0, 2.0, 4.5]),
        ([_quat_axis((0, 0, 1), 0.9)], [], [0.0]),
    ]),
    ('wave', 4, 15.0, 4.0, [
        ([(0, 0, 0, 1)], [(0, 0, 0)], [0.0]),
        ([(0, 0, 0, 1), (0, 0, 0, 0), _quat_axis((0, 0, 1), -0.7)], [(0, 3, 40)] * 3, [0.0, 1.0, 3.0]),
        ([_quat_axis((1, 0, 0), 0.3)], [], [0.0]),
        ([(0, 0, 0, 1)], [], [0.0]),                                # one track more than bones
    ]),
]


def mesh_animation_export(w):
    def track(t):
        rotations, positions, times = t
        return (struct.pack('<I', 0) + _array(rotations, lambda q: f32(*q)) + _array(positions, lambda p: f32(*p))
                + _array(times, f32))

    def build(offset):
        out = none(w) + i32(0)
        out += _array(ANIM_BONES, lambda n: compact(w.name(n)) + struct.pack('<I', 0) + i32(0))
        out += compact(len(SEQUENCES))
        for _name, _frames, _rate, track_time, tracks in SEQUENCES:
            out += f32(0, 0, 0, track_time) + i32(0) + struct.pack('<I', 0) + _array([0] * len(ANIM_BONES), i32)
            out += _array(tracks, track) + track(([(0, 0, 0, 1)], [], []))
        out += compact(len(SEQUENCES))
        for name, frames, rate, _track_time, _tracks in SEQUENCES:
            out += f32(0.0) + compact(w.name(name)) + compact(0) + i32(0, frames) + compact(0) + f32(rate)
        return out
    return build


def write_fixture(root) -> dict:
    root = Path(root)
    (root / 'Animations').mkdir(parents=True, exist_ok=True)
    (root / 'Textures').mkdir(parents=True, exist_ok=True)

    # --- Textures/OtherTex.utx: a material named like one in the character package ---------------
    w = PackageWriter()
    engine = w.add_import('Core', 'Package', 0, 'Engine')
    core = w.add_import('Core', 'Package', 0, 'Core')
    texture_cls = w.add_import('Core', 'Class', engine, 'Texture')
    package_cls = w.add_import('Core', 'Class', core, 'Package')
    faces = w.add_export(package_cls, 0, 'Faces', lambda off: none(w))
    w.add_export(texture_cls, faces, 'Skin', texture_export(w, 'RGBA8', [(4, 4, bytes([0, 0, 200, 255] * 16))]))
    w.write(root / 'Textures' / 'OtherTex.utx')

    # --- Animations/TestChars.ukx -----------------------------------------------------------------
    w = PackageWriter()
    engine = w.add_import('Core', 'Package', 0, 'Engine')
    other = w.add_import('Core', 'Package', 0, 'OtherTex')
    other_faces = w.add_import('Core', 'Package', other, 'Faces')
    cls = {n: w.add_import('Core', 'Class', engine, n) for n in ('Texture', 'SkeletalMesh', 'MeshAnimation')}
    other_skin = w.add_import('Engine', 'Texture', other_faces, 'Skin')
    skin = w.add_export(cls['Texture'], 0, 'Skin', texture_export(w, 'RGBA8', [(4, 4, bytes([0, 200, 0, 255] * 16))]))
    plain = w.add_export(cls['Texture'], 0, 'Plain', texture_export(w, 'RGBA8', [(4, 4, bytes([200, 0, 0, 255] * 16))]))
    w.add_export(cls['Texture'], 0, 'SkinB', texture_export(w, 'RGBA8', [(4, 4, bytes([90, 90, 90, 255] * 16))]))
    points, wedges, tri_wedges, influences = build_mesh_data()
    head = build_head_data()
    anim_index = len(w.exports) + 4                                  # animAbc is added after the three meshes
    w.add_export(cls['SkeletalMesh'], 0, 'Abc_Body', skeletal_mesh_export(
        w, BONES, points, wedges, tri_wedges, influences, [skin, plain], [0, 1], mesh_origin=MESH_ORIGIN,
        animation=anim_index))
    w.add_export(cls['SkeletalMesh'], 0, 'Abc_Stripped', skeletal_mesh_export(
        w, BONES, points, wedges, tri_wedges, influences, [skin, plain], [0, 1], stripped=True))
    w.add_export(cls['SkeletalMesh'], 0, 'HeadA', skeletal_mesh_export(w, HEAD_BONES, *head, [other_skin], [0]))
    assert w.add_export(cls['MeshAnimation'], 0, 'animAbc', mesh_animation_export(w)) == anim_index
    w.write(root / 'Animations' / 'TestChars.ukx')

    return {
        'points': points, 'wedges': wedges, 'triangles': tri_wedges, 'influences': influences,
        'head_points': head[0], 'nose': 8, 'head_nose': 8, 'spine_joint': 12, 'head_joint': 13,
        'sequences': SEQUENCES, 'bones': BONES,
    }
