"""MeshAnimation exports (package file version 118): skeletal animation sets.

A set has a list of animated bones (matched to a mesh's bones by name) and one motion chunk per
sequence. A chunk holds one key track per bone: rotation and position keys with their times. Key
times are in sequence frames after scaling by NumFrames / TrackTime. Values are returned as stored,
in Unreal space. No Blender dependency.
"""

from dataclasses import dataclass, field

import numpy as np

from .package import Export, Package, PackageError, Reader, read_properties
from .skeletalmesh import read_array

MESH_ANIMATION_CLASS = 'MeshAnimation'


@dataclass
class Track:
    rotations: np.ndarray       # (K, 4) quaternions (x, y, z, w); 1 key = constant
    positions: np.ndarray       # (K, 3) or (1, 3); empty = the bone keeps its reference position
    times: np.ndarray           # (K,) key times in sequence frames


@dataclass
class Notify:
    time: float
    function: str
    object_ref: int


@dataclass
class Sequence:
    name: str
    groups: list
    start_frame: int
    num_frames: int
    rate: float                 # frames per second
    notifies: list
    tracks: list = field(default_factory=list)      # one Track per animated bone
    root_speed: tuple = (0.0, 0.0, 0.0)


@dataclass
class AnimBone:
    name: str
    parent: int
    flags: int = 0


@dataclass
class MeshAnimation:
    name: str
    path: str
    version: int = 0
    bones: list = field(default_factory=list)
    sequences: list = field(default_factory=list)

    def sequence(self, name: str) -> Sequence | None:
        name = name.lower()
        return next((s for s in self.sequences if s.name.lower() == name), None)


def _track(r: Reader) -> Track:
    r.u32()                                         # flags
    rotations = read_array(r, np.dtype(('<f4', 4)))
    positions = read_array(r, np.dtype(('<f4', 3)))
    times = read_array(r, '<f4')
    if len(rotations) not in (1, len(times)) or len(positions) not in (0, 1, len(times)):
        if not (len(times) == 0 and len(rotations) <= 1):
            raise PackageError('animation track key counts do not match')
    return Track(rotations, positions, times)


def read_mesh_animation(pkg: Package, exp: Export) -> MeshAnimation:
    r = pkg.export_reader(exp)
    anim = MeshAnimation(exp.name, exp.path)
    read_properties(r, pkg)
    anim.version = r.i32()
    anim.bones = r.tarray(lambda: AnimBone(pkg.names[r.index()], *reversed((r.u32(), r.i32()))))

    chunks = []
    for _ in range(r.index()):
        root_speed = r.vec3()
        track_time = r.f32()
        r.i32()                                     # start bone
        r.u32()                                     # flags
        read_array(r, '<i4')                        # bone index lookup
        tracks = r.tarray(lambda: _track(r))
        _track(r)                                   # root track (unused by the game's skeletal code)
        chunks.append((root_speed, track_time, tracks))

    def sequence():
        if pkg.file_version >= 115:
            r.f32()                                 # unused
        name = pkg.names[r.index()]
        groups = r.tarray(lambda: pkg.names[r.index()])
        start, frames = r.i32(), r.i32()

        def notify():
            time = r.f32()
            function = pkg.names[r.index()]
            obj = r.index() if pkg.file_version >= 112 else 0
            return Notify(time, function, obj)
        notifies = r.tarray(notify)
        return Sequence(name, groups, start, frames, r.f32(), notifies)
    anim.sequences = r.tarray(sequence)
    if len(chunks) != len(anim.sequences):
        raise PackageError(f'{exp.path}: {len(chunks)} motion chunks for {len(anim.sequences)} sequences')
    for seq, (root_speed, track_time, tracks) in zip(anim.sequences, chunks):
        if len(tracks) < len(anim.bones):
            raise PackageError(f'{exp.path}: {seq.name} has {len(tracks)} tracks for {len(anim.bones)} bones')
        tracks = tracks[:len(anim.bones)]          # a few stock sets store extra, unused tracks
        if track_time > 0:
            scale = seq.num_frames / track_time
            for t in tracks:
                t.times = t.times * scale
        seq.tracks = tracks
        seq.root_speed = root_speed
    return anim


def sample_track(track: Track, frame: float, num_frames: int, rest_position=None):
    """Rotation and position of one track at a frame, interpolated between keys (no looping).

    Rotations use spherical interpolation along the shorter arc. Returns (quaternion (x, y, z, w),
    position); `rest_position` stands in when the track has no position keys.
    """
    times = track.times
    rot, pos = track.rotations, track.positions

    def pick(values, i, j, f):
        if len(values) <= 1:
            return values[0] if len(values) else None
        return values[i] * (1 - f) + values[j] * f

    if len(times) <= 1 or num_frames <= 1 or frame <= 0:
        i = j = 0
        f = 0.0
    else:
        i = int(np.searchsorted(times, frame, side='right')) - 1
        i = min(max(i, 0), len(times) - 1)
        j = min(i + 1, len(times) - 1)
        f = 0.0 if j == i else float((frame - times[i]) / (times[j] - times[i]))
    if len(rot) > 1 and j != i:
        q = _slerp(rot[i], rot[j], f)
    else:
        q = rot[min(i, len(rot) - 1)] if len(rot) > 1 else rot[0]
    p = pick(pos, i, j, f)
    if p is None:
        p = rest_position
    return q, p


def _slerp(a, b, f):
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    cos = float(np.dot(a, b))
    if cos < 0:
        b, cos = -b, -cos
    if cos > 0.9995:
        q = a + (b - a) * f
    else:
        angle = np.arccos(min(cos, 1.0))
        q = (np.sin((1 - f) * angle) * a + np.sin(f * angle) * b) / np.sin(angle)
    return q / np.linalg.norm(q)
