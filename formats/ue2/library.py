"""Find and cache POSTAL 2 packages across folders, and resolve object references between them.

A material path like 'MRT_Cave.RockSand' names its package first. The game finds packages through
its configured paths (Textures, StaticMeshes, System, ...); here, a list of folders is searched for
<name>.utx / .usx / .u / .ukx. A reference inside a package is an export (positive) or an import
(negative, pointing into another package by path).

No Blender dependency.
"""

from pathlib import Path

from .package import Export, Package, PackageError, load_package

PACKAGE_EXTENSIONS = ('.utx', '.usx', '.u', '.ukx')


def game_folders(start) -> list:
    """Folders the game would search, guessed from a file inside a POSTAL 2 install (or a copy laid out
    the same way): the file's folder, then sibling Textures, StaticMeshes, System, Animations."""
    folder = Path(start).parent if Path(start).is_file() else Path(start)
    candidates = [folder] + [folder.parent / name for name in ('Textures', 'StaticMeshes', 'System', 'Animations')]
    return [c for c in candidates if c.is_dir()]


class PackageLibrary:
    def __init__(self, folders=(), packages=()):
        self.folders = []
        for folder in folders:
            folder = Path(folder)
            if folder.is_dir() and folder not in self.folders:
                self.folders.append(folder)
        self._cache = {}                 # lower-case name -> Package or None
        self.missing = set()             # package names that could not be found
        self.errors = {}                 # package name -> error text
        for pkg in packages:
            self._cache[pkg.path.stem.lower()] = pkg
        self._index = None

    def _files(self) -> dict:
        if self._index is None:
            self._index = {}
            for folder in self.folders:
                for path in folder.iterdir():
                    if path.suffix.lower() in PACKAGE_EXTENSIONS:
                        self._index.setdefault(path.stem.lower(), []).append(path)
        return self._index

    def get(self, name: str) -> Package | None:
        key = name.lower()
        if key in self._cache:
            return self._cache[key]
        pkg = None
        paths = sorted(self._files().get(key, []), key=lambda p: PACKAGE_EXTENSIONS.index(p.suffix.lower()))
        for path in paths:
            try:
                pkg = load_package(path)
                break
            except (OSError, PackageError) as e:
                self.errors[name] = str(e)
        if pkg is None and name not in self.errors:
            self.missing.add(name)
        self._cache[key] = pkg
        return pkg

    @staticmethod
    def find_export(pkg: Package, path: str) -> Export | None:
        """Export by its path inside the package ('Group.Name'), case-insensitive; a bare name also
        matches an export with that name in any group when it is unique."""
        wanted = path.lower()
        by_name = []
        for exp in pkg.exports:
            if (exp.path or exp.name).lower() == wanted:
                return exp
            if exp.name.lower() == wanted.rsplit('.', 1)[-1]:
                by_name.append(exp)
        return by_name[0] if len(by_name) == 1 else None

    def resolve(self, pkg: Package, ref: int):
        """(package, export, full path) for an object reference, or None if it can't be found."""
        if ref > 0:
            exp = pkg.export(ref)
            return pkg, exp, f'{pkg.path.stem}.{exp.path or exp.name}'
        if ref < 0:
            full = pkg.object_path(ref)
            return self.resolve_path(full)
        return None

    def resolve_path(self, full_path: str):
        package_name, _, inner = full_path.partition('.')
        target = self.get(package_name)
        if target is None or not inner:
            return None
        exp = self.find_export(target, inner)
        if exp is None:
            return None
        return target, exp, f'{target.path.stem}.{exp.path or exp.name}'
