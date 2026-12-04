"""Smoothing-group assignment for ASE export, following how POSTAL 2 builds static mesh normals.

What the game does:
- A face's smoothing is a 32-bit mask. In ASE, a single group is written as a number (1..32);
  several groups only survive as a quoted list ("1,5"), because PostEd cuts an unquoted value at
  the first comma. An empty value means faceted (no group).
- A triangle corner's normal averages every triangle of the whole mesh whose corner lies within
  POSITION_TOLERANCE on each axis and whose mask shares a bit with this triangle's mask.

Blender instead smooths around each vertex across smooth edges only. To reproduce that:
- Each smooth region (faces joined by smooth edges) gets a group. A region containing a sharp
  edge that does not separate it (a crease ending inside a smooth surface) is split into
  overlapping sub-regions, so faces along the crease carry two groups and the crease stays sharp.
- Groups that come within the tolerance anywhere (shared edge, single vertex, another object) must
  differ: a graph colouring with 32 colours. When more than 32 meet in one place, some must share;
  the merge that changes the normals least (most similar surface directions there) is chosen.

No Blender dependency: the builder passes plain data in.
"""

import heapq
from collections import defaultdict, deque
from dataclasses import dataclass, field
from math import floor

POSITION_TOLERANCE = 0.008
GROUP_COUNT = 32
# Face attribute (INT) holding original masks, written by the .usx importer.
STORED_MASKS_ATTRIBUTE = 'postal2_smoothing'


@dataclass
class SmoothingMesh:
    """One exported object, in export space."""
    polygons: list                      # vertex indices per face (the exporter passes loop triangles)
    positions: list                     # (x, y, z) per vertex, as exported
    flat: list                          # per polygon: flat shaded
    sharp_edges: set                    # (a, b) vertex pairs with a < b
    stored_masks: list | None = None    # per polygon, unsigned (e.g. kept by the .usx importer)


@dataclass
class SmoothingResult:
    masks: list = field(default_factory=list)        # per mesh: per polygon mask
    used_stored: list = field(default_factory=list)  # per mesh: stored masks were exported
    unresolved_conflicts: int = 0   # touching group pairs forced to share (more than 32 needed)
    split_regions: int = 0          # regions that needed several groups because of a crease


def _edge_faces(mesh: SmoothingMesh) -> dict:
    edges = defaultdict(list)
    for face, poly in enumerate(mesh.polygons):
        count = len(poly)
        for i in range(count):
            a, b = poly[i], poly[(i + 1) % count]
            edges[(a, b) if a < b else (b, a)].append(face)
    return edges


def _is_smooth(mesh: SmoothingMesh, edge, faces) -> bool:
    """Blender shades across an edge only with exactly two smooth faces and no sharp mark."""
    return (len(faces) == 2 and edge not in mesh.sharp_edges
            and not mesh.flat[faces[0]] and not mesh.flat[faces[1]])


def stored_masks_usable(mesh: SmoothingMesh, edges: dict | None = None) -> bool:
    """Stored masks still describe the mesh's current shading: flat faces have no group, and two
    faces share a bit across an edge exactly where Blender shades smoothly."""
    masks = mesh.stored_masks
    if masks is None or len(masks) != len(mesh.polygons):
        return False
    if any(flat and mask for flat, mask in zip(mesh.flat, masks)):
        return False
    for edge, faces in (edges or _edge_faces(mesh)).items():
        if len(faces) == 2:
            a, b = faces
            if (masks[a] & masks[b] != 0) != _is_smooth(mesh, edge, faces):
                return False
    return True


class _UnionFind:
    def __init__(self, items):
        self.parent = {i: i for i in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _face_normal(positions, poly):
    """Unit normal of a polygon (Newell's method), (0, 0, 0) when degenerate."""
    nx = ny = nz = 0.0
    count = len(poly)
    for i in range(count):
        x0, y0, z0 = positions[poly[i]]
        x1, y1, z1 = positions[poly[(i + 1) % count]]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return _unit((nx, ny, nz))


def _unit(v):
    length = (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) ** 0.5
    return (v[0] / length, v[1] / length, v[2] / length) if length > 0.0 else (0.0, 0.0, 0.0)


def _computed_groups(mesh: SmoothingMesh, edges: dict, result: SmoothingResult) -> list:
    """Per polygon: list of local group ids from sharp edges and flat faces (empty = faceted)."""
    face_count = len(mesh.polygons)
    smooth_neighbours = defaultdict(list)
    vertex_links = defaultdict(list)     # vertex -> smooth face pairs meeting along an edge at it
    regions = _UnionFind(range(face_count))
    for edge, faces in edges.items():
        if _is_smooth(mesh, edge, faces):
            a, b = faces
            smooth_neighbours[a].append(b)
            smooth_neighbours[b].append(a)
            regions.union(a, b)
            for v in edge:
                vertex_links[v].append((a, b))
    region_of = [regions.find(f) for f in range(face_count)]
    members = defaultdict(list)
    for face, region in enumerate(region_of):
        if smooth_neighbours[face]:      # a face without smooth edges is shaded flat anyway
            members[region].append(face)

    # Fans: the faces Blender smooths together around one vertex (joined by smooth edges there).
    # Faces of one region meeting at a vertex in different fans (separated around that vertex by
    # sharp edges) must not share a group: the game would smooth them together there.
    vertex_faces = defaultdict(list)
    for face, poly in enumerate(mesh.polygons):
        if smooth_neighbours[face]:
            for v in poly:
                vertex_faces[v].append(face)
    keep_apart = defaultdict(set)
    region_fans = defaultdict(list)
    for v, faces in vertex_faces.items():
        by_region = defaultdict(list)
        for face in faces:
            by_region[region_of[face]].append(face)
        if all(len(group) < 2 for group in by_region.values()):
            continue
        fans = _UnionFind(faces)
        for a, b in vertex_links[v]:
            fans.union(a, b)
        by_fan = defaultdict(list)
        for face in faces:
            by_fan[fans.find(face)].append(face)
        for fan in by_fan.values():
            if len(fan) > 1:
                region_fans[region_of[fan[0]]].append(sorted(fan))
        for group in by_region.values():
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    if fans.find(a) != fans.find(b):
                        keep_apart[a].add(b)
                        keep_apart[b].add(a)

    groups = [[] for _ in range(face_count)]
    next_id = 0

    def add_group(faces):
        nonlocal next_id
        for face in faces:
            groups[face].append(next_id)
        next_id += 1

    for region in sorted(members):
        faces = members[region]
        if not any(keep_apart[f] for f in faces):
            add_group(faces)
            continue
        # Split into overlapping sub-regions grown fan by fan, never taking in a face that must stay
        # apart from one already inside. Every fan without such a pair ends up inside one
        # sub-region, so the game smooths it like Blender. A fan with such a pair (at the tip of a
        # crease) cannot be: there every other pair of its faces is covered.
        result.split_regions += 1
        fans = sorted(region_fans[region])
        whole = [fan for fan in fans if all(keep_apart[f].isdisjoint(fan) for f in fan)]
        fans_of = defaultdict(list)
        for fan in whole:
            for face in fan:
                fans_of[face].append(fan)

        def shares(faces_):
            common = set(groups[faces_[0]])
            for face in faces_[1:]:
                common.intersection_update(groups[face])
            return bool(common)

        def grow(seed):
            # Only through fans no earlier group covers: later groups stay small and local, so
            # they touch (and constrain) few other groups.
            inside = set(seed)
            queue = deque(sorted(seed))
            while queue:
                for fan in fans_of[queue.popleft()]:
                    new = [g for g in fan if g not in inside]
                    if (new and all(keep_apart[g].isdisjoint(inside) for g in new)
                            and not shares(fan)):
                        inside.update(new)
                        queue.extend(new)
            return inside

        for fan in whole:
            if not shares(fan):
                add_group(grow(fan))
        for fan in fans:
            for i, a in enumerate(fan):
                for b in fan[i + 1:]:
                    if b not in keep_apart[a] and not shares([a, b]):
                        add_group(grow([a, b]))
    return groups


def assign_smoothing(meshes: list) -> SmoothingResult:
    result = SmoothingResult()
    preferred = []           # preferred bit per node (stored bit) or None
    face_nodes = []          # per mesh: list of nodes per polygon
    cliques = []

    for mesh in meshes:
        edges = _edge_faces(mesh)
        if stored_masks_usable(mesh, edges):
            result.used_stored.append(True)
            bit_node = {}
            for mask in mesh.stored_masks:
                for bit in range(GROUP_COUNT):
                    if mask >> bit & 1 and bit not in bit_node:
                        bit_node[bit] = len(preferred)
                        preferred.append(bit)
            face_nodes.append([[bit_node[bit] for bit in range(GROUP_COUNT) if mask >> bit & 1]
                               for mask in mesh.stored_masks])
            cliques.append(sorted(bit_node.values()))
        else:
            result.used_stored.append(False)
            base = len(preferred)
            local = _computed_groups(mesh, edges, result)
            count = max((g for groups in local for g in groups), default=-1) + 1
            preferred.extend([None] * count)
            face_nodes.append([[base + g for g in groups] for groups in local])

    neighbours = [set() for _ in preferred]
    merge_cost = defaultdict(float)   # (a, b), a < b: how much sharing a group would change normals

    def link(a, b, cost=None):
        if a == b:
            return
        neighbours[a].add(b)
        neighbours[b].add(a)
        if cost is not None:
            merge_cost[(a, b) if a < b else (b, a)] += cost

    # Bits kept from one stored mesh must stay distinct, so its smoothing is reproduced exactly.
    for clique in cliques:
        for i, a in enumerate(clique):
            for b in clique[i + 1:]:
                link(a, b)

    # Groups touching anywhere within the tolerance (any mesh) must differ. For each contact point
    # keep every group's averaged surface direction there, to price forced merges.
    points = defaultdict(dict)    # exact position -> {node: summed face normals at that position}
    for mesh, nodes in zip(meshes, face_nodes):
        for face, poly in enumerate(mesh.polygons):
            if not nodes[face]:
                continue
            normal = _face_normal(mesh.positions, poly)
            for v in poly:
                at = points[tuple(mesh.positions[v])]
                for n in nodes[face]:
                    sx, sy, sz = at.get(n, (0.0, 0.0, 0.0))
                    at[n] = (sx + normal[0], sy + normal[1], sz + normal[2])
    for at in points.values():
        for n, total in at.items():
            at[n] = _unit(total)

    def contact(here, there):
        for a, na in here.items():
            for b, nb in there.items():
                if a != b:
                    link(a, b, 1.0 - (na[0] * nb[0] + na[1] * nb[1] + na[2] * nb[2]))

    grid = defaultdict(list)
    for position, at in points.items():
        grid[tuple(floor(c / POSITION_TOLERANCE) for c in position)].append((position, at))
    for (cx, cy, cz), entries in grid.items():
        for position, at in entries:
            ordered = sorted(at.items())
            for i, (a, na) in enumerate(ordered):
                for b, nb in ordered[i + 1:]:
                    link(a, b, 1.0 - (na[0] * nb[0] + na[1] * nb[1] + na[2] * nb[2]))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for other, other_at in grid.get((cx + dx, cy + dy, cz + dz), ()):
                            # Each unordered pair of distinct positions is handled once.
                            if other <= position or not all(
                                    abs(p - q) <= POSITION_TOLERANCE for p, q in zip(position, other)):
                                continue
                            contact(at, other_at)

    colors = [-1] * len(preferred)
    saturation = [set() for _ in preferred]    # groups already used by coloured neighbours
    heap = []

    def assign(n, color):
        colors[n] = color
        for x in neighbours[n]:
            if colors[x] < 0 and color not in saturation[x]:
                saturation[x].add(color)
                heapq.heappush(heap, (-len(saturation[x]), -len(neighbours[x]), x))

    def pick(n):
        used = saturation[n]
        if preferred[n] is not None and preferred[n] not in used:
            return preferred[n]
        for c in range(GROUP_COUNT):
            if c not in used:
                return c
        # More than 32 groups needed here: share with the groups whose normals would change least.
        cost = [0.0] * GROUP_COUNT
        touching = [0] * GROUP_COUNT
        for x in neighbours[n]:
            if colors[x] >= 0:
                key = (n, x) if n < x else (x, n)
                if key in merge_cost:
                    cost[colors[x]] += merge_cost[key]
                    touching[colors[x]] += 1
        best = min(range(GROUP_COUNT), key=lambda c: (cost[c], touching[c], c))
        result.unresolved_conflicts += touching[best]
        return best

    # Stored bits first, so they keep their original values wherever possible.
    for n in range(len(preferred)):
        if preferred[n] is not None:
            assign(n, pick(n))
    # Then DSATUR (most constrained group first) with a lazy max-heap.
    for n in range(len(preferred)):
        if colors[n] < 0:
            heapq.heappush(heap, (-len(saturation[n]), -len(neighbours[n]), n))
    while heap:
        neg_sat, _, n = heapq.heappop(heap)
        if colors[n] >= 0 or -neg_sat != len(saturation[n]):
            continue  # already coloured, or a stale entry
        assign(n, pick(n))

    masks = []
    for nodes in face_nodes:
        mesh_masks = []
        for face in nodes:
            mask = 0
            for n in face:
                mask |= 1 << colors[n]
            mesh_masks.append(mask)
        masks.append(mesh_masks)
    result.masks = masks
    return result
