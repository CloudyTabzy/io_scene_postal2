"""Rebuild the normals POSTAL 2 computes for a static mesh from its smoothing masks.

The game ignores normals in the ASE file and builds its own when the mesh is imported: every
triangle gets its unit face normal; a triangle corner's normal is the normalised sum of the face
normals of all triangles (itself included) that have a corner within POSITION_TOLERANCE on each axis
and whose smoothing mask shares a bit with this triangle's mask. Each triangle counts once, with no
area or angle weight.

No Blender dependency: positions and faces come from the built ASE model.
"""

from collections import defaultdict
from math import floor

from .smoothing import POSITION_TOLERANCE


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _unit(v):
    length = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) ** 0.5
    return (v[0] / length, v[1] / length, v[2] / length) if length > 0.0 else (0.0, 0.0, 0.0)


def triangle_normal(a, b, c):
    """Unit normal of triangle (a, b, c) by the right-hand rule, (0, 0, 0) when degenerate."""
    u, v = _sub(b, a), _sub(c, a)
    return _unit((u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]))


def game_corner_normals(positions, faces, masks, tolerance=POSITION_TOLERANCE):
    """positions: (x, y, z) per vertex; faces: (a, b, c) vertex indices per triangle; masks: smoothing
    mask per triangle. Returns per triangle a tuple of 3 unit corner normals ((0, 0, 0) if none)."""
    normals = [triangle_normal(positions[a], positions[b], positions[c]) for a, b, c in faces]

    def cell(p):
        return (floor(p[0] / tolerance), floor(p[1] / tolerance), floor(p[2] / tolerance))

    grid = defaultdict(list)                  # cell -> (triangle, corner position)
    for t, face in enumerate(faces):
        for v in face:
            grid[cell(positions[v])].append((t, positions[v]))

    result = []
    for t, face in enumerate(faces):
        mask = masks[t]
        corners = []
        for v in face:
            p = positions[v]
            cx, cy, cz = cell(p)
            seen = set()
            sx = sy = sz = 0.0
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for g, q in grid.get((cx + dx, cy + dy, cz + dz), ()):
                            if g in seen or not (g == t or masks[g] & mask):
                                continue
                            if (abs(p[0] - q[0]) <= tolerance and abs(p[1] - q[1]) <= tolerance
                                    and abs(p[2] - q[2]) <= tolerance):
                                seen.add(g)
                                n = normals[g]
                                sx += n[0]
                                sy += n[1]
                                sz += n[2]
            corners.append(_unit((sx, sy, sz)))
        result.append(tuple(corners))
    return result
