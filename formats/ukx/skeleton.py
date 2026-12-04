"""Skeleton maths for POSTAL 2 skeletal meshes, with no Blender dependency (numpy only).

Spaces:
- Unreal space: the package data as stored (left-handed).
- Mirror space: Unreal space with Y negated, quaternions with Y and W negated. It is right-handed,
  so it maps onto Blender without a mirror. In it, a child bone's world matrix is
  parent_world @ T(position) @ R(conjugate(rotation)) and the root's is T(position) @ R(rotation).

Quaternions are (x, y, z, w) arrays throughout this module.
"""

import math

import numpy as np

MIRROR = np.diag([1.0, -1.0, 1.0, 1.0])            # Unreal <-> mirror space (its own inverse)
QUAT_MIRROR = np.array([1.0, -1.0, 1.0, -1.0])

# Blender bones point along their local Y axis; the game's bones along their local X axis. A bone's
# Blender matrix is its game matrix @ BONE_AXES (a -90 degree turn about Z).
BONE_AXES = np.array([[0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
BONE_AXES_QUAT = np.array([0.0, 0.0, -math.sqrt(0.5), math.sqrt(0.5)])

# How the game attaches a character's head to the body's head bone: this rotation (Pitch, Yaw, Roll)
# and offset relative to the bone, then the head mesh's own RotOrigin/MeshScale/MeshOrigin.
HEAD_ROTATION = (0, -16384, 16384)
HEAD_OFFSET = (-0.8, 0.0, 0.0)


def quat_multiply(a, b):
    """Hamilton product of (..., 4) arrays in (x, y, z, w) order."""
    ax, ay, az, aw = np.moveaxis(np.asarray(a, np.float64), -1, 0)
    bx, by, bz, bw = np.moveaxis(np.asarray(b, np.float64), -1, 0)
    return np.stack([aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw,
                     aw * bw - ax * bx - ay * by - az * bz], axis=-1)


def quat_conjugate(q):
    return np.asarray(q, np.float64) * np.array([-1.0, -1.0, -1.0, 1.0])


def quat_rotate(q, v):
    """Rotate (..., 3) vectors by (..., 4) unit quaternions."""
    qv = np.concatenate([np.asarray(v, np.float64), np.zeros(np.shape(v)[:-1] + (1,))], axis=-1)
    return quat_multiply(quat_multiply(q, qv), quat_conjugate(q))[..., :3]


def quat_matrix(q):
    x, y, z, w = np.asarray(q, np.float64) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def clean_rotations(rotations, fallback):
    """Normalise stored quaternions. Keys of (near) zero length, which a few stock sequences contain,
    take the previous good key (or `fallback`). Returns (quaternions, number of repaired keys)."""
    q = np.array(rotations, np.float64).reshape(-1, 4)
    norms = np.linalg.norm(q, axis=1)
    bad = norms < 1e-4
    q[~bad] /= norms[~bad, None]
    previous = np.asarray(fallback, np.float64)
    for i in range(len(q)):
        if bad[i]:
            q[i] = previous
        previous = q[i]
    repaired = int(np.count_nonzero(bad) + np.count_nonzero(np.abs(norms[~bad] - 1.0) > 0.01))
    return q, repaired


MAX_POSITION = 1e5      # game units; larger stored offsets are damaged keys (one stock sequence has 4e6)


def clean_positions(positions, fallback):
    """Position keys that are not finite or absurdly large take the previous good key (or `fallback`).
    Returns (positions, number of repaired keys)."""
    p = np.array(positions, np.float64).reshape(-1, 3)
    bad = ~np.isfinite(p).all(axis=1) | (np.abs(np.nan_to_num(p, nan=np.inf)).max(axis=1, initial=0) > MAX_POSITION)
    previous = np.asarray(fallback, np.float64)
    for i in range(len(p)):
        if bad[i]:
            p[i] = previous
        previous = p[i]
    return p, int(np.count_nonzero(bad))


def rotator_matrix(pitch: int, yaw: int, roll: int) -> np.ndarray:
    """3x3 rotation of an Unreal rotator (65536 units per turn), columns = the rotated local axes."""
    p, y, r = (a * 2.0 * math.pi / 65536.0 for a in (pitch, yaw, roll))
    sp, cp, sy, cy, sr, cr = math.sin(p), math.cos(p), math.sin(y), math.cos(y), math.sin(r), math.cos(r)
    rows = np.array([[cp * cy, cp * sy, sp],
                     [sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp],
                     [-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp]])
    return rows.T


def mesh_to_actor(rot_origin, mesh_scale, mesh_origin, use_origin=True) -> np.ndarray:
    """4x4, Unreal space: how the game places a mesh in its actor (rotate, scale, minus origin)."""
    m = np.eye(4)
    m[:3, :3] = rotator_matrix(*rot_origin) @ np.diag(mesh_scale)
    if use_origin:
        m[:3, 3] = -(m[:3, :3] @ np.asarray(mesh_origin, np.float64))
    return m


def mirrored_bone(bone):
    """(rotation, position) of a bone in mirror space."""
    return np.asarray(bone.rotation, np.float64) * QUAT_MIRROR, np.asarray(bone.position, np.float64) * MIRROR[:3, :3].diagonal()


def local_rotation(q, is_root: bool):
    """The rotation a bone applies relative to its parent, in mirror space."""
    return np.asarray(q, np.float64) if is_root else quat_conjugate(q)


def bind_matrices(bones) -> list:
    """World 4x4 matrices of the reference pose, in mirror space."""
    out = []
    for i, b in enumerate(bones):
        q, p = mirrored_bone(b)
        m = np.eye(4)
        m[:3, :3] = quat_matrix(local_rotation(q, i == 0))
        m[:3, 3] = p
        out.append(m if i == 0 else out[b.parent] @ m)
    return out


def head_attachment(head_mesh) -> np.ndarray:
    """4x4, mirror space: head mesh space -> the body's head bone space, as the game attaches it."""
    offset = np.eye(4)
    offset[:3, 3] = np.asarray(HEAD_OFFSET) * MIRROR[:3, :3].diagonal()
    rotation = np.eye(4)
    rotation[:3, :3] = rotator_matrix(*HEAD_ROTATION)
    rotation = MIRROR @ rotation @ MIRROR
    placement = MIRROR @ mesh_to_actor(head_mesh.rot_origin, head_mesh.mesh_scale, head_mesh.mesh_origin) @ MIRROR
    return offset @ rotation @ placement


def bone_lengths(bones, bind) -> np.ndarray:
    """A display length per bone: the distance to its farthest child, else half its parent's."""
    n = len(bones)
    lengths = np.zeros(n)
    for i in range(1, n):
        p = bones[i].parent
        lengths[p] = max(lengths[p], np.linalg.norm(bind[i][:3, 3] - bind[p][:3, 3]))
    extent = max((np.linalg.norm(m[:3, 3] - bind[0][:3, 3]) for m in bind), default=1.0)
    floor = max(extent * 0.02, 1e-3)
    for i in range(n):
        if lengths[i] < floor:
            lengths[i] = max(lengths[bones[i].parent] * 0.5 if i else floor, floor)
    return lengths


def pose_basis_keys(bone_rotation, bone_position, is_root, rotations, positions, scale=1.0):
    """Blender pose-bone keys (matrix_basis) for one bone's animation track.

    bone_rotation/bone_position: the bone's reference pose as stored (Unreal space);
    rotations (K, 4) and positions (P, 3): the track's keys as stored (cleaned of zero-length keys).
    Returns (quaternions (K, 4) in Blender's (w, x, y, z) order, locations (P, 3)). The armature's
    own placement cancels out, so only `scale` (Blender units per game unit) matters.
    """
    q0 = local_rotation(np.asarray(bone_rotation, np.float64) * QUAT_MIRROR, is_root)
    p0 = np.asarray(bone_position, np.float64) * MIRROR[:3, :3].diagonal()
    qk = local_rotation(np.asarray(rotations, np.float64) * QUAT_MIRROR, is_root)
    inverse_rest = quat_conjugate(quat_multiply(q0, BONE_AXES_QUAT))
    basis = quat_multiply(quat_multiply(inverse_rest, qk), BONE_AXES_QUAT)
    basis /= np.linalg.norm(basis, axis=-1, keepdims=True)
    # Keep consecutive keys on the same hemisphere, so the curves interpolate the short way.
    for i in range(1, len(basis)):
        if np.dot(basis[i], basis[i - 1]) < 0:
            basis[i] = -basis[i]
    if len(basis) and basis[0][3] < 0 and len(basis) == 1:
        basis[0] = -basis[0]
    locations = np.zeros((0, 3))
    if len(positions):
        pk = np.asarray(positions, np.float64) * MIRROR[:3, :3].diagonal()
        locations = quat_rotate(np.broadcast_to(inverse_rest, (len(pk), 4)), pk - p0) * scale
    return basis[:, [3, 0, 1, 2]], locations
