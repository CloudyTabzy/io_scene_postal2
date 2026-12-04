"""Writes a small synthetic POSTAL 2 static mesh package (.usx, file version 118) for tests.

The repository must not contain game files, so the importer tests generate their input here.
Geometry is defined in Blender space and converted to Unreal space with the default import
transform (x, -y, z), so the expected Blender values are exact.
"""

import struct
from pathlib import Path

SIZE = 10.0

# Cube in Blender space, faces counter-clockwise seen from outside.
CUBE_CORNERS = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
                (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
# (quad, smoothing mask, material slot): bottom, top, front, right, back, left (faceted)
CUBE_SIDES = [((0, 3, 2, 1), 1, 1), ((4, 5, 6, 7), 2, 1), ((0, 1, 5, 4), 4, 0),
              ((1, 2, 6, 5), 8, 0), ((2, 3, 7, 6), 16, 0), ((3, 0, 4, 7), 0, 0)]
# Two separate tetrahedra (Blender space, outward winding), offset along X.
TETRA = [(0, 0, 0), (4, 0, 0), (0, 4, 0), (0, 0, 4)]
TETRA_FACES = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
HULL_OFFSETS = [(30.0, 0.0, 0.0), (-30.0, 0.0, 0.0)]


def to_unreal(p):
    return (p[0], -p[1], p[2])


def cube_triangles():
    """[(blender corner positions x3, mask, material, side index)] in file order."""
    tris = []
    for side, (quad, mask, material) in enumerate(CUBE_SIDES):
        a, b, c, d = (tuple(SIZE * v for v in CUBE_CORNERS[i]) for i in quad)
        tris.append(((a, b, c), mask, material, side))
        tris.append(((a, c, d), mask, material, side))
    return tris


# Which quad corner (0..3) and cube vertex each triangle corner uses: (a, b, c) and (a, c, d).
TRI_QUAD_CORNERS = ((0, 1, 2), (0, 2, 3))
QUAD_UV = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))


def uv(channel, tri_index, corner):
    """Stored UV (V as kept in the package, i.e. already flipped). Like a real unwrap, the two
    triangles of a side share UVs along their diagonal, so they can be joined into a quad."""
    side, half = divmod(tri_index, 2)
    qu, qv = QUAD_UV[TRI_QUAD_CORNERS[half][corner]]
    return (round(0.1 * side + 0.08 * qu + 0.5 * channel, 4), round(0.05 * side + 0.08 * qv + 0.25 * channel, 4))


def color(tri_index, corner):
    """Per cube vertex, so shared corners have the same color."""
    side, half = divmod(tri_index, 2)
    vertex = CUBE_SIDES[side][0][TRI_QUAD_CORNERS[half][corner]]
    return ((vertex * 30 + 10) % 256, (vertex * 70 + 5) % 256, (vertex * 45 + 90) % 256, 255)


def compact(v: int) -> bytes:
    negative, v = v < 0, abs(v)
    first = (0x80 if negative else 0) | (v & 0x3F)
    v >>= 6
    out = bytearray([first | (0x40 if v else 0)])
    while v:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
    return bytes(out)


def f32(*values) -> bytes:
    return struct.pack(f'<{len(values)}f', *values)


def i32(*values) -> bytes:
    return struct.pack(f'<{len(values)}i', *values)


def u16(*values) -> bytes:
    return struct.pack(f'<{len(values)}H', *values)


class PackageWriter:
    def __init__(self):
        self.names = []
        self.imports = []   # (class_package, class_name, outer, name)
        self.exports = []   # (class_ref, outer, name, build(serial_offset) -> bytes)

    def name(self, text: str) -> int:
        if text not in self.names:
            self.names.append(text)
        return self.names.index(text)

    def add_import(self, class_package, class_name, outer, name) -> int:
        self.imports.append((self.name(class_package), self.name(class_name), outer, self.name(name)))
        return -len(self.imports)

    def add_export(self, class_ref, outer, name, build) -> int:
        self.name(name)
        self.exports.append((class_ref, outer, name, build))
        return len(self.exports)

    def write(self, path: Path):
        self.name('None')
        for _class_ref, _outer, _name, build in self.exports:
            build(0)  # dry run: registers every name the export data uses before the table is written
        name_table = b''.join(compact(len(n) + 1) + n.encode('latin-1') + b'\0' + i32(0) for n in self.names)
        import_table = b''.join(compact(cp) + compact(cn) + i32(outer) + compact(n) for cp, cn, outer, n in self.imports)
        header_size = 64
        name_offset = header_size
        import_offset = name_offset + len(name_table)
        offset = import_offset + len(import_table)
        blobs, table = [], b''
        for class_ref, outer, name, build in self.exports:
            blob = build(offset)
            blobs.append(blob)
            table += (compact(class_ref) + compact(0) + i32(outer) + compact(self.name(name)) + i32(0x70001)
                      + compact(len(blob)) + compact(offset))
            offset += len(blob)
        export_offset = offset
        header = (struct.pack('<IHHI', 0x9E2A83C1, 118, 2, 1)
                  + i32(len(self.names), name_offset, len(self.exports), export_offset, len(self.imports), import_offset)
                  + bytes(16) + i32(1, len(self.exports), len(self.names)))
        path.write_bytes(header + name_table + import_table + b''.join(blobs) + table)


def _props(w: PackageWriter, materials, flags) -> bytes:
    out = b''
    if materials is not None:
        array = compact(len(materials))
        for ref in materials:
            ref_bytes = compact(ref)
            array += compact(w.name('Material')) + bytes([5 | (5 << 4), len(ref_bytes)]) + ref_bytes
            array += compact(w.name('EnableCollision')) + bytes([3 | 0x80])
            array += compact(w.name('None'))
        out += compact(w.name('Materials')) + bytes([9 | (5 << 4), len(array)]) + array
    for flag in flags:
        out += compact(w.name(flag)) + bytes([3 | 0x80])
    return out + compact(w.name('None'))


def _box() -> bytes:
    return f32(-SIZE, -SIZE, -SIZE, SIZE, SIZE, SIZE) + b'\x01'


def _static_mesh(w, serial_offset, materials, flags, raw, render, collision_ref) -> bytes:
    """raw: [(unreal positions x3, uvs per channel, colors x3, material, mask)];
    render: (positions, normals, colors, uv_streams, indices, sections)."""
    positions, normals, colors, uv_streams, indices, sections = render
    head = _props(w, materials, flags) + _box() + f32(0, 0, 0, SIZE * 2)
    head += compact(len(sections)) + b''.join(i32(0) + u16(*s) for s in sections)
    head += _box()
    head += compact(len(positions)) + b''.join(f32(*p, *n) for p, n in zip(positions, normals)) + i32(0)
    head += compact(len(colors)) + b''.join(bytes(c) for c in colors) + i32(0)
    head += compact(len(colors)) + b''.join(bytes(c) for c in colors) + i32(0)
    head += compact(len(uv_streams)) + b''.join(
        compact(len(s)) + b''.join(f32(*t) for t in s) + i32(0, 0) for s in uv_streams)
    head += compact(len(indices)) + u16(*indices) + i32(0)
    head += compact(0) + i32(0)                         # wireframe indices
    head += compact(collision_ref) + compact(0) + compact(0)
    body = compact(len(raw))
    for corners, uvs, cols, material, mask in raw:
        body += b''.join(f32(*p) for p in corners) + i32(len(uvs))
        for channel in uvs:
            body += b''.join(f32(*t) for t in channel)
        body += b''.join(bytes(c) for c in cols) + i32(material) + struct.pack('<I', mask)
    lazy_end = serial_offset + len(head) + 4 + len(body)
    return head + i32(lazy_end) + body + i32(8) + compact(0)


def write_fixture(path) -> dict:
    """Write the package and return the expected Blender-side values."""
    path = Path(path)
    w = PackageWriter()
    engine = w.add_import('Core', 'Package', 0, 'Engine')
    core = w.add_import('Core', 'Package', 0, 'Core')
    cls = {name: w.add_import('Core', 'Class', engine if name != 'Package' else core, name)
           for name in ('StaticMesh', 'Model', 'Polys', 'Package')}
    textures = w.add_import('Core', 'Package', 0, 'TestTex')
    brick = w.add_import('Engine', 'Texture', textures, 'Brick')

    # Cube: raw triangles + unwelded render buffers grouped by material section.
    tris = cube_triangles()
    raw, by_section = [], {0: [], 1: []}
    for t, (corners, mask, material, side) in enumerate(tris):
        uvs = [[uv(c, t, k) for k in range(3)] for c in range(2)]
        cols = [color(t, k) for k in range(3)]
        raw.append(([to_unreal(p) for p in corners], uvs, cols, material, mask))
        by_section[material].append(t)
    positions, normals, colors, uv0, uv1, indices, sections = [], [], [], [], [], [], []
    for material in (0, 1):
        first = len(indices)
        for t in by_section[material]:
            corners, uvs, cols = raw[t][0], raw[t][1], raw[t][2]
            nx, ny, nz = _face_normal(tris[t][0])
            for k in range(3):
                indices.append(len(positions))
                positions.append(corners[k])
                normals.append(to_unreal((nx, ny, nz)))
                colors.append(cols[k])
                uv0.append(uvs[0][k])
                uv1.append(uvs[1][k])
        count = len(by_section[material])
        sections.append((first, 0, len(positions) - 1, count, count))
    cube_render = (positions, normals, colors, [uv0, uv1], indices, sections)

    # Plain quad: one material, white, one UV channel, no collision.
    quad = [(-5.0, -5.0, 0.0), (5.0, -5.0, 0.0), (5.0, 5.0, 0.0), (-5.0, 5.0, 0.0)]
    plain_raw = []
    for corners in ((0, 1, 2), (0, 2, 3)):
        plain_raw.append(([to_unreal(quad[i]) for i in corners], [[(quad[i][0] / 10, quad[i][1] / 10) for i in corners]],
                          [(255, 255, 255, 255)] * 3, 0, 1))
    plain_render = ([to_unreal(p) for p in quad], [(0.0, 0.0, 1.0)] * 4, [(255, 255, 255, 255)] * 4,
                    [[(p[0] / 10, p[1] / 10) for p in quad]], [0, 1, 2, 0, 2, 3], [(0, 0, 3, 2, 2)])

    props_group = w.add_export(cls['Package'], 0, 'Props', lambda off: compact(w.name('None')))
    model_ref = len(w.exports) + 3   # cube, plain, then the model
    w.add_export(cls['StaticMesh'], props_group, 'SM_TestBox',
                 lambda off: _static_mesh(w, off, [brick, 0], ['UseSimpleBoxCollision'], raw, cube_render, model_ref))
    w.add_export(cls['StaticMesh'], 0, 'SM_Plain',
                 lambda off: _static_mesh(w, off, [brick], [], plain_raw, plain_render, 0))
    polys_ref = len(w.exports) + 2
    w.add_export(cls['Model'], 0, 'Model0', lambda off: (
        compact(w.name('None')) + _box() + f32(0, 0, 0, 1) + compact(0) * 5 + i32(0, 0) + compact(polys_ref)))
    hull_polys = []
    for offset in HULL_OFFSETS:
        for face in TETRA_FACES:
            verts = [to_unreal(tuple(TETRA[i][a] + offset[a] for a in range(3))) for i in face]
            hull_polys.append(list(reversed(verts)))  # the editor stores collision corners reversed
    w.add_export(cls['Polys'], 0, 'Polys0', lambda off: (
        compact(w.name('None')) + i32(len(hull_polys), len(hull_polys)) + b''.join(
            compact(3) + bytes(48) + b''.join(f32(*v) for v in poly) + i32(0) + compact(0) * 5 + f32(0)
            for poly in hull_polys)))
    w.write(path)

    return {
        'cube_tris': tris,
        'cube_uv': lambda channel, t, k: (uv(channel, t, k)[0], 1.0 - uv(channel, t, k)[1]),
        'cube_color': color,
        'cube_masks': [mask for _, mask, _, _ in tris],
        'cube_materials': [material for _, _, material, _ in tris],
        'cube_render_normals': [_face_normal(tris[t][0]) for m in (0, 1) for t in by_section[m] for _ in range(3)],
        'hull_count': len(HULL_OFFSETS),
        'hull_faces': len(TETRA_FACES),
    }


def _face_normal(corners):
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = corners
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = (nx * nx + ny * ny + nz * nz) ** 0.5
    return nx / length, ny / length, nz / length
