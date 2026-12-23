"""UniFile — Duplicate detection: perceptual hash, BK-tree, progressive dedup,
audio fingerprinting, and similar-content detection.

Inspired by Czkawka, Duplicate Cleaner Pro, dupeGuru, and pHash."""
import hashlib
import math
import os
import subprocess
from array import array
from collections import defaultdict
from dataclasses import dataclass, replace

from unifile import keep_rules
from unifile.bootstrap import HAS_PILLOW
from unifile.cloud_storage import is_placeholder_file

# PIL/cv2 availability is tracked via HAS_PILLOW (imported from bootstrap);
# the earlier try-imports here never set a flag and went unused.


# ── Audio fingerprint support (optional: chromaprint/fpcalc) ─────────────────
_HAS_FPCALC = None  # lazy-detected

def _find_fpcalc() -> str:
    """Find the fpcalc binary (Chromaprint CLI). Returns path or empty string."""
    global _HAS_FPCALC
    if _HAS_FPCALC is not None:
        return _HAS_FPCALC

    # Try common locations
    import shutil
    fpcalc = shutil.which('fpcalc')
    if fpcalc:
        _HAS_FPCALC = fpcalc
        return fpcalc

    # Windows: check common install paths
    import sys
    if sys.platform == 'win32':
        for candidate in [
            os.path.expandvars(r'%LOCALAPPDATA%\fpcalc\fpcalc.exe'),
            os.path.expandvars(r'%PROGRAMFILES%\Chromaprint\fpcalc.exe'),
            os.path.join(os.path.dirname(sys.executable), 'fpcalc.exe'),
        ]:
            if os.path.isfile(candidate):
                _HAS_FPCALC = candidate
                return candidate

    _HAS_FPCALC = ''
    return ''


def _audio_fingerprint(filepath: str, duration: int = 120) -> tuple:
    """Compute audio fingerprint using Chromaprint/fpcalc.
    Returns (duration_secs, fingerprint_list) or (0, []) on failure."""
    fpcalc = _find_fpcalc()
    if not fpcalc:
        return (0, [])
    try:
        result = subprocess.run(
            [fpcalc, '-raw', '-length', str(duration), filepath],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        )
        if result.returncode != 0:
            return (0, [])

        dur = 0
        fp_data = []
        for line in result.stdout.strip().split('\n'):
            if line.startswith('DURATION='):
                dur = int(line.split('=', 1)[1])
            elif line.startswith('FINGERPRINT='):
                fp_data = [int(x) for x in line.split('=', 1)[1].split(',') if x.strip()]
        return (dur, fp_data)
    except (subprocess.TimeoutExpired, FileNotFoundError, ValueError, OSError):
        return (0, [])


def _packed_fingerprint(filepath: str) -> bytes:
    """Return the length and the fingerprint in one compact value, or nothing on failure."""
    dur, fp = _audio_fingerprint(filepath)
    return array('I', [dur, *(number & 0xFFFFFFFF for number in fp)]).tobytes() if fp else b''


def _fingerprint_similarity(fp1: list, fp2: list) -> float:
    """Compare two Chromaprint fingerprints. Returns similarity 0.0-1.0.
    Uses popcount of XOR to compute bit-level similarity (like Hamming distance)."""
    if not fp1 or not fp2:
        return 0.0
    # Compare overlapping portion
    length = min(len(fp1), len(fp2))
    if length == 0:
        return 0.0

    total_bits = length * 32
    diff_bits = 0
    for i in range(length):
        xor = fp1[i] ^ fp2[i]
        # Popcount
        diff_bits += bin(xor & 0xFFFFFFFF).count('1')

    return 1.0 - (diff_bits / total_bits)


AUDIO_EXTS = {'.mp3', '.flac', '.wav', '.ogg', '.m4a', '.aac', '.wma',
              '.opus', '.ape', '.aiff', '.aif'}

# ── Perceptual Hash Deduplication ────────────────────────────────────────────

def _compute_phash(filepath: str, hash_size: int = 8) -> str:
    """Compute perceptual hash of an image using average hash algorithm.
    Pure Python implementation using PIL - no heavy ML dependencies.
    Returns hex string of the hash, or empty string on failure."""
    try:
        from PIL import Image
        # `with` guarantees the underlying file handle is closed. Critical on
        # Windows where lingering handles block subsequent move/rename ops.
        with Image.open(filepath) as img:
            if img.mode == 'P' and 'transparency' in img.info:
                img = img.convert('RGBA')
            img = img.convert('L').resize((hash_size + 1, hash_size), Image.LANCZOS)
            pixels = img.tobytes()
        # Difference hash (dHash): compare adjacent pixels
        bits = []
        for row in range(hash_size):
            for col in range(hash_size):
                bits.append(pixels[row * (hash_size + 1) + col] < pixels[row * (hash_size + 1) + col + 1])
        return ''.join('1' if b else '0' for b in bits)
    except Exception:
        return ''

def _hamming_distance(hash1: str, hash2: str) -> int:
    """Compute Hamming distance between two binary hash strings."""
    if len(hash1) != len(hash2):
        return 999
    return sum(c1 != c2 for c1, c2 in zip(hash1, hash2, strict=True))

class _BKTree:
    """BK-tree for efficient nearest-neighbor search under Hamming distance.
    Reduces O(n²) all-pairs comparison to ~O(n log n) for sparse matches."""

    def __init__(self, distance_fn):
        self._dist = distance_fn
        self._root = None  # (item, {distance: child_node})

    def insert(self, item):
        if self._root is None:
            self._root = (item, {})
            return
        node = self._root
        while True:
            d = self._dist(item, node[0])
            if d in node[1]:
                node = node[1][d]
            else:
                node[1][d] = (item, {})
                return

    def query(self, item, threshold):
        """Return all items within `threshold` distance of `item`."""
        if self._root is None:
            return []
        results = []
        stack = [self._root]
        while stack:
            node = stack.pop()
            d = self._dist(item, node[0])
            if d <= threshold:
                results.append((node[0], d))
            for edge_d, child in node[1].items():
                if d - threshold <= edge_d <= d + threshold:
                    stack.append(child)
        return results


IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tif', '.tiff', '.webp'}
_PHASH_IMAGE_EXTS = IMAGE_EXTS | {'.heic', '.heif', '.avif', '.jxl'}


def quality(filepath: str) -> tuple[int, int]:
    """Return how many pixels a picture has and the bitrate of a recording, 0 for what isn't known."""
    from unifile.metadata import MetadataExtractor
    if os.path.splitext(filepath)[1].lower() in AUDIO_EXTS:
        return 0, MetadataExtractor._extract_audio(filepath).get('bitrate', 0)
    meta = MetadataExtractor._extract_image(filepath)
    return meta.get('width', 0) * meta.get('height', 0), 0


def cluster_semantic_embeddings(embeddings: dict[str, list[float]], threshold: float = 0.92,
                                keep_going=lambda: None):
    """Cluster image embeddings by cosine similarity.

    Embeddings are compared in blocks so a large image collection does not
    allocate one unbounded all-pairs matrix.  Union-find keeps transitive
    matches together: if A matches B and B matches C, all three remain in one
    review group even when A/C fall just below the threshold.  *keep_going* is called
    during the comparison and may raise to end it.

    Returns ``[(paths, strongest_similarity), ...]`` for groups containing at
    least two images.
    """
    threshold = min(0.99, max(0.80, float(threshold)))
    values = [(str(path), vector) for path, vector in embeddings.items()
              if vector and all(isinstance(item, (int, float)) for item in vector)]
    if len(values) < 2:
        return []

    paths = [path for path, _ in values]
    parent = list(range(len(paths)))
    rank = [0] * len(paths)

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left, right):
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            return
        if rank[left_root] < rank[right_root]:
            left_root, right_root = right_root, left_root
        parent[right_root] = left_root
        if rank[left_root] == rank[right_root]:
            rank[left_root] += 1

    edges = []
    try:
        import numpy as np
        dimensions = {len(vector) for _, vector in values}
        if len(dimensions) == 1 and next(iter(dimensions), 0) > 0:
            matrix = np.asarray([vector for _, vector in values], dtype=np.float32)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix = matrix / np.clip(norms, 1e-12, None)
            block_size = 256
            for start in range(0, len(paths), block_size):
                keep_going()
                end = min(len(paths), start + block_size)
                scores = matrix[start:end] @ matrix.T
                for local_index in range(end - start):
                    left = start + local_index
                    candidates = np.flatnonzero(scores[local_index, left + 1:] >= threshold)
                    for offset in candidates.tolist():
                        right = left + 1 + int(offset)
                        similarity = float(scores[local_index, right])
                        union(left, right)
                        edges.append((left, right, similarity))
        else:
            raise ValueError("embedding dimensions differ")
    except (ImportError, ValueError, TypeError):
        for left in range(len(values)):
            vector_left = values[left][1]
            norm_left = math.sqrt(sum(value * value for value in vector_left))
            if not norm_left:
                continue
            for right in range(left + 1, len(values)):
                keep_going()
                vector_right = values[right][1]
                if len(vector_left) != len(vector_right):
                    continue
                norm_right = math.sqrt(sum(value * value for value in vector_right))
                if not norm_right:
                    continue
                similarity = sum(a * b for a, b in zip(vector_left, vector_right, strict=True))
                similarity /= norm_left * norm_right
                if similarity >= threshold:
                    union(left, right)
                    edges.append((left, right, similarity))

    groups = defaultdict(list)
    for index, path in enumerate(paths):
        groups[find(index)].append(path)
    strongest = defaultdict(float)
    for left, right, similarity in edges:
        strongest[find(left)] = max(strongest[find(left)], similarity)
    return [
        (members, strongest[root])
        for root, members in groups.items()
        if len(members) >= 2
    ]


def physical_files(file_entries: list, keep_going=lambda: None) -> tuple[list, dict, dict]:
    """Reduce *file_entries* to one entry for each file that is really on the disk.

    Returns the entries, the other hard-linked names of each, and the size and
    modified time every path had. A second path to the very same name, such as a
    folder that is also reachable through a mounted drive, is dropped: deleting
    that "copy" would delete the only one.
    """
    entries, links, stamps = [], {}, {}
    first_path, names = {}, {}
    for path, size in file_entries:
        keep_going()
        try:
            info = os.stat(path)
        except OSError:
            entries.append((path, size))
            continue
        stamps[path] = (info.st_size, info.st_mtime_ns)
        identity = (info.st_dev, info.st_ino) if info.st_ino else path
        real = os.path.normcase(os.path.realpath(path))
        if identity not in first_path:
            first_path[identity], names[identity] = path, {real}
            entries.append((path, info.st_size))  # it may have grown since the folder was read
        elif info.st_nlink > 1 and real not in names[identity]:
            names[identity].add(real)
            links.setdefault(first_path[identity], []).append(path)
    return entries, links, stamps


def outer_folder(path: str, folders) -> str:
    """Return the nearest of *folders* that *path* is in, or an empty text."""
    while (parent := os.path.dirname(path)) != path:
        if parent in folders:
            return parent
        path = parent
    return ''


class ScanCancelled(Exception):
    """The scan was told to stop."""


@dataclass(slots=True)
class DupInfo:
    """What a scan found out about one file of a group."""
    group_id: int = 0
    is_original: bool = True   # the copy that stays, picked by the keep rules
    detail: str = ''
    is_perceptual: bool = False
    is_semantic: bool = False
    linked_to: str = ''        # another name for this file, which already shares its space
    stamp: tuple | None = None  # size and modified time when it was scanned
    kind: str = 'Exact'
    reason: str = ''           # the keep rules that decided
    protected: bool = False    # it stays whatever the rules decide
    pixels: int = 0            # only look-alikes differ in these two, 0 is unknown
    bitrate: int = 0
    changed: bool = False      # it isn't what it was when the scan was saved
    files: int = 0             # how many are in it, for a folder
    with_folder: str = ''      # the folder it's in, when that one is listed as a whole and decided there

    @property
    def stays(self) -> bool:
        """Whether it can't be ticked by itself."""
        return self.protected or bool(self.with_folder)


def mark_folders(found: dict[str, DupInfo]) -> None:
    """Note for everything in *found* whether a folder it's in is listed as a whole."""
    folders = {path for path, info in found.items() if info.kind == 'Folder'}
    for path, info in found.items():
        info.with_folder = outer_folder(path, folders) if folders else ''


class ProgressiveDuplicateDetector:
    """Multi-stage duplicate detection pipeline for files.

    Stage 1: Group by file size (zero I/O — eliminates ~80-95% of candidates)
    Stage 2: Hash first 64KB of each file (prefix hash)
    Stage 3: Hash last 64KB of each file (suffix hash)
    Stage 4: Full SHA-256 content hash for final confirmation
    Stage 5 (optional): Perceptual hash for image near-duplicates
    Stage 6 (optional): CLIP/SigLIP image embeddings for semantic near-duplicates
    Stage 7 (optional): Audio fingerprinting
    Stage 8 (optional): Similar videos, also trimmed ones, with FFmpeg

    Results:
        dup_map:  {filepath: DupInfo} where DupInfo has group_id, is_original, detail
    """

    PARTIAL_SIZE = 65536   # 64KB prefix/suffix
    PHASH_THRESHOLD = 4    # Hamming distance ≤4 = near-duplicate

    DupInfo = DupInfo

    AUDIO_SIM_THRESHOLD = 0.85  # 85% fingerprint similarity = duplicate audio

    def __init__(self, enable_perceptual=True, enable_audio=True, phash_threshold=4,
                 enable_semantic=False, semantic_threshold=0.92,
                 semantic_embedder=None, semantic_model_dir=None,
                 semantic_provider='auto', semantic_batch_size=32, rules=None,
                 store=None, enable_video=False):
        self.rules = keep_rules.normalize(rules)
        self.store = store  # what earlier scans worked out, see duplicate_store
        self.enable_perceptual = enable_perceptual and HAS_PILLOW
        self.enable_audio = enable_audio
        self.enable_video = enable_video
        self.phash_threshold = phash_threshold
        self.enable_semantic = bool(enable_semantic)
        self.semantic_threshold = min(0.99, max(0.80, float(semantic_threshold)))
        self.semantic_embedder = semantic_embedder
        self.semantic_model_dir = semantic_model_dir
        self.semantic_provider = semantic_provider
        self.semantic_batch_size = max(1, int(semantic_batch_size))
        self.dup_map = {}        # filepath → DupInfo
        self.unreadable = set()  # files nothing could be read from, so they weren't compared
        self.more_videos = ''    # says how many look like one with exact copies, which isn't compared with them
        self._group_counter = 0
        self._cancel = None
        self._stamps = {}
        self._links = {}
        self._root, self._small = '', {}
        self._progress = None

    def _keep_going(self) -> None:
        if self._cancel is not None and self._cancel():
            raise ScanCancelled

    def _fact(self, filepath: str, kind: str, compute):
        """Return what *compute* says about a file, without reading one that an earlier scan knows."""
        return self.store.fact(filepath, kind, compute) if self.store else compute(filepath)

    def _next_group(self) -> int:
        self._group_counter += 1
        return self._group_counter

    def _add_group(self, paths: list, kind: str = 'Exact', match: str = '', known: dict | None = None) -> None:
        """List *paths* as copies of each other. Which one stays is settled at the end.

        *known* has the quality of each one when that was already worked out.
        """
        found = {}
        for path in paths:
            found[path] = info = self.DupInfo(kind=kind, stamp=self._stamps.get(path), is_semantic=kind == 'Semantic')
            if kind not in ('Exact', 'Folder'):  # exact copies are the same in both
                info.is_perceptual = True
                if known is None:
                    self._keep_going()
                info.pixels, info.bitrate = known[path] if known else quality(path)
        gid = self._next_group()
        for info in found.values():
            info.group_id = gid
            info.detail = f"Group {gid}" + (f" ({kind.lower()}{match})" if kind != 'Exact' else "")
        self.dup_map.update(found)

    def _find_folders(self, log_cb=None) -> None:
        """List folders that are the same through every level as one group each."""
        if not self._root or not (self.dup_map or self._links):
            return
        from unifile.folder_compare import contents, identical_folders
        names = {name: first for first, others in self._links.items() for name in (first, *others)}
        sizes = {**self._small, **{path: stamp[0] for path, stamp in self._stamps.items()}}

        def content(path):
            first = names.get(path, path)
            if first in self.dup_map:
                return self.dup_map[first].group_id
            if path in names:
                return first
            if not sizes[path]:
                return 0  # the groups start at 1
            if path not in self._small:
                return None  # it was compared, and there's no copy of it
            if sizes[path] >= self.PARTIAL_SIZE:
                return self._fact(path, 'all', self._hash_full)
            return self._fact(path, 'start', self._hash_start)

        groups = identical_folders(self._root, sizes, {*self.dup_map, *names}, content, self._keep_going)
        for folders in groups:
            first_with = {}
            self._add_group(folders, 'Folder')
            for folder in folders:
                now, info = contents(folder, self._keep_going), self.dup_map[folder]
                *info.stamp, number = now.identity()
                info.stamp, info.files = tuple(info.stamp), len(now.files)
                if (other := first_with.setdefault(number, folder)) != folder:
                    info.linked_to = other
        if log_cb and groups:
            log_cb(f"  [DEDUP] {len(groups)} group(s) of identical folders")

    def detect(self, file_entries: list, log_cb=None, progress_cb=None, cancel=None, root='', small=None) -> dict:
        """Run the full progressive pipeline on a list of (Path, size) tuples.

        Args:
            file_entries: list of (filepath_str, file_size) for files only (no folders)
            log_cb:       optional logging callback
            progress_cb:  optional (current, total) progress callback
            cancel:       optional check. ScanCancelled is raised soon after it returns True,
                          and ``dup_map`` holds what was found until then
            root:         optional folder. The ones below it that are identical through every level
                          are listed as one group, instead of all the files in them
            small:        {filepath: size} of the files in *root* that aren't compared by themselves

        Returns:
            dict mapping filepath → DupInfo for ALL duplicates found.
            Files not in the dict are unique.
        """
        self.dup_map.clear()
        self.unreadable.clear()
        self.more_videos = ''
        self._group_counter = 0
        self._cancel = cancel
        self._root, self._small = root, small or {}
        self._progress = progress_cb
        in_cloud = set()
        for path, _size in file_entries:
            self._keep_going()
            if is_placeholder_file(path):
                in_cloud.add(path)
        if in_cloud:
            file_entries = [entry for entry in file_entries if entry[0] not in in_cloud]
            if log_cb:
                log_cb(f"  [DEDUP] {len(in_cloud)} cloud only, not compared")
        entries, self._links, self._stamps = physical_files(file_entries, self._keep_going)
        hidden = len(file_entries) - len(entries) - sum(len(names) for names in self._links.values())
        if log_cb and hidden:
            log_cb(f"  [DEDUP] {hidden} path(s) lead to a file that's already in the list")
        try:
            self._find_duplicates(entries, log_cb, progress_cb)
        finally:  # a stopped scan keeps what it found
            self._add_links()
            self._settle_groups()
        if log_cb and self.unreadable:
            log_cb(f"  [DEDUP] {len(self.unreadable)} couldn't be read, not compared")
        return self.dup_map

    def _settle_groups(self) -> None:
        """Pick the copy to keep in every group."""
        mark_folders(self.dup_map)
        groups = defaultdict(list)
        for path, info in self.dup_map.items():
            groups[info.group_id].append((path, info))
        for members in groups.values():
            if all(info.with_folder for _path, info in members):  # nothing is left to decide about these
                for path, _info in members:
                    del self.dup_map[path]
                continue
            keep_rules.settle(members, self.rules)
            kept = next(os.path.basename(path) for path, info in members if info.is_original)
            for _path, info in members:
                role = (f"original ({info.reason})" if info.is_original
                        else f"already linked to {os.path.basename(info.linked_to)}" if info.linked_to
                        else f"{'near-' if info.is_perceptual else ''}duplicate of {kept}")
                info.detail = f"{info.detail}: {role}"

    def _add_links(self) -> None:
        """List hard links next to the file they already share their space with."""
        for first, names in self._links.items():
            if first not in self.dup_map:
                self._add_group([first])
            for name in names:
                self.dup_map[name] = replace(self.dup_map[first], linked_to=first, stamp=self._stamps.get(name))

    def _find_duplicates(self, file_entries: list, log_cb=None, progress_cb=None) -> None:
        """Run every stage and fill ``dup_map``."""
        if len(file_entries) < 2:
            return

        # ── Stage 1: Group by size ───────────────────────────────────────────
        if log_cb:
            log_cb(f"  [DEDUP] Stage 1: Grouping {len(file_entries)} files by size…")
        size_groups = {}
        for fpath, fsize in file_entries:
            if fsize > 0:
                size_groups.setdefault(fsize, []).append(fpath)

        # Eliminate unique sizes
        candidates = {sz: paths for sz, paths in size_groups.items() if len(paths) > 1}
        n_candidates = sum(len(p) for p in candidates.values())
        n_eliminated = len(file_entries) - n_candidates
        if log_cb:
            log_cb(f"  [DEDUP] Stage 1: {n_eliminated} unique sizes eliminated, "
                   f"{n_candidates} candidates in {len(candidates)} size groups")
        if not candidates:
            self._run_optional_stages(file_entries, log_cb)
            return

        # ── Stage 2: Prefix hash (first 64KB) ───────────────────────────────
        if log_cb:
            log_cb(f"  [DEDUP] Stage 2: Prefix hash ({n_candidates} files)…")
        prefix_groups = {}
        step = 0
        for sz, paths in candidates.items():
            bucket = {}
            for fpath in paths:
                step += 1
                if progress_cb:
                    progress_cb(step, n_candidates)
                h = self._fact(fpath, 'start', self._hash_start)
                if h:
                    bucket.setdefault(h, []).append(fpath)
            for h, group_paths in bucket.items():
                if len(group_paths) > 1:
                    prefix_groups[(sz, h)] = group_paths

        n_prefix = sum(len(p) for p in prefix_groups.values())
        if log_cb:
            log_cb(f"  [DEDUP] Stage 2: {n_prefix} files share prefix hashes")
        if not prefix_groups:
            self._run_optional_stages(file_entries, log_cb)
            return

        # ── Stage 3: Suffix hash (last 64KB) ────────────────────────────────
        if log_cb:
            log_cb(f"  [DEDUP] Stage 3: Suffix hash ({n_prefix} files)…")
        suffix_groups = {}
        for (sz, ph), paths in prefix_groups.items():
            if sz < self.PARTIAL_SIZE:
                # File is small enough that prefix covered entire file — already confirmed
                suffix_groups[(sz, ph, 'full')] = paths
                continue
            bucket = {}
            for fpath in paths:
                h = self._fact(fpath, 'end', self._hash_end)
                if h:
                    bucket.setdefault(h, []).append(fpath)
            for sh, group_paths in bucket.items():
                if len(group_paths) > 1:
                    suffix_groups[(sz, ph, sh)] = group_paths

        n_suffix = sum(len(p) for p in suffix_groups.values())
        if log_cb:
            log_cb(f"  [DEDUP] Stage 3: {n_suffix} files share prefix+suffix hashes")
        if not suffix_groups:
            self._run_optional_stages(file_entries, log_cb)
            return

        # ── Stage 4: Full content hash ───────────────────────────────────────
        if log_cb:
            log_cb(f"  [DEDUP] Stage 4: Full SHA-256 ({n_suffix} files)…")
        total_dup_files = 0
        for paths in self._identical(suffix_groups):
            self._add_group(paths)
            total_dup_files += len(paths) - 1

        if log_cb:
            log_cb(f"  [DEDUP] Stage 4: {self._group_counter} duplicate groups, "
                   f"{total_dup_files} duplicate files")

        self._run_optional_stages(file_entries, log_cb)

    def _identical(self, suffix_groups: dict):
        """Yield each group that's the same from the first byte to the last, as soon as it's known."""
        for key, paths in suffix_groups.items():
            if key[0] < self.PARTIAL_SIZE:
                # Prefix hash already covered entire file — no need to re-hash
                yield paths
                continue
            bucket = {}
            for fpath in paths:
                h = self._fact(fpath, 'all', self._hash_full)
                if h:
                    bucket.setdefault(h, []).append(fpath)
            yield from (group for group in bucket.values() if len(group) > 1)

    def _run_optional_stages(self, file_entries: list, log_cb=None):
        """Run what comes after the exact copies in a stable, non-overwriting order."""
        self._find_folders(log_cb)
        self._run_perceptual(file_entries, log_cb)
        self._run_semantic(file_entries, log_cb)
        self._run_audio_fingerprint(file_entries, log_cb)
        self._run_videos(file_entries, log_cb)

    def _run_perceptual(self, file_entries: list, log_cb=None):
        """Stage 5: Find near-duplicate images via perceptual hashing."""
        if not self.enable_perceptual:
            return
        # Collect image files not already flagged as exact duplicates
        images = [(fp, sz) for fp, sz in file_entries
                  if os.path.splitext(fp)[1].lower() in _PHASH_IMAGE_EXTS
                  and fp not in self.dup_map]
        if len(images) < 2:
            return
        if log_cb:
            log_cb(f"  [DEDUP] Stage 5: Perceptual hashing {len(images)} images…")

        # Compute dHash for each image
        phashes = {}
        for fpath, _ in images:
            self._keep_going()
            ph = self._fact(fpath, 'picture', _compute_phash)
            if ph:
                phashes[fpath] = ph
            else:
                self._note_unreadable(fpath)

        if len(phashes) < 2:
            return

        # BK-tree for efficient nearest-neighbor search — O(n log n) vs O(n²)
        paths = list(phashes.keys())
        tree = _BKTree(lambda a, b: _hamming_distance(phashes[a], phashes[b]))
        for p in paths:
            self._keep_going()
            tree.insert(p)

        assigned = set()
        n_perceptual = 0
        for p in paths:
            if p in assigned:
                continue
            self._keep_going()
            neighbors = tree.query(p, self.phash_threshold)
            group = [item for item, dist in neighbors if item not in assigned or item == p]
            if len(group) > 1:
                assigned.update(group)
                self._add_group(group, 'Visual')
                n_perceptual += len(group) - 1

        if log_cb and n_perceptual > 0:
            log_cb(f"  [DEDUP] Stage 5: {n_perceptual} near-duplicate images found")

    def _run_semantic(self, file_entries: list, log_cb=None):
        """Stage 6: Find semantic image matches with a local ONNX encoder."""
        if not self.enable_semantic:
            return
        images = [
            (fp, sz) for fp, sz in file_entries
            if os.path.splitext(fp)[1].lower() in _PHASH_IMAGE_EXTS
            and fp not in self.dup_map
        ]
        if len(images) < 2:
            return

        embedder = self.semantic_embedder
        if embedder is None:
            try:
                from unifile.clip_duplicates import OnnxClipEmbedder, default_clip_model_dir
                embedder = OnnxClipEmbedder(
                    self.semantic_model_dir or default_clip_model_dir(),
                    provider=self.semantic_provider,
                    batch_size=self.semantic_batch_size,
                )
            except (ImportError, ValueError, OSError) as exc:
                if log_cb:
                    log_cb(f"  [DEDUP] Stage 6: Skipped ({exc})")
                return

        is_available = getattr(embedder, 'is_available', None)
        if is_available is not None and not is_available():
            detail = getattr(embedder, 'error', '') or 'local CLIP/SigLIP model unavailable'
            if log_cb:
                log_cb(f"  [DEDUP] Stage 6: Skipped ({detail})")
            return

        if log_cb:
            log_cb(
                f"  [DEDUP] Stage 6: Encoding {len(images)} images for semantic matches "
                f"(threshold {self.semantic_threshold:.2f})…"
            )
        try:
            embeddings = {}
            for start in range(0, len(images), self.semantic_batch_size):
                self._keep_going()
                batch = [fp for fp, _ in images[start:start + self.semantic_batch_size]]
                embeddings.update(embedder.embed_paths(batch) or {})
                for path in batch:
                    if path not in embeddings:
                        self._note_unreadable(path)
        except ScanCancelled:
            raise
        except Exception as exc:
            if log_cb:
                log_cb(f"  [DEDUP] Stage 6: Skipped ({exc})")
            return
        if not embeddings:
            return

        groups = cluster_semantic_embeddings(embeddings, self.semantic_threshold, self._keep_going)
        n_semantic = 0
        for members, similarity in groups:
            members = [path for path in members if path not in self.dup_map]
            if len(members) < 2:
                continue
            self._add_group(members, 'Semantic', f" {similarity:.0%} match")
            n_semantic += len(members) - 1
        if log_cb and n_semantic:
            log_cb(f"  [DEDUP] Stage 6: {n_semantic} semantic near-duplicate images found")

    def _run_audio_fingerprint(self, file_entries: list, log_cb=None):
        """Stage 6: Find similar audio files via Chromaprint acoustic fingerprinting."""
        if not self.enable_audio:
            return
        if not _find_fpcalc():
            if log_cb:
                log_cb("  [DEDUP] Stage 6: Skipped (fpcalc not found — install Chromaprint)")
            return

        # Collect audio files not already flagged as exact duplicates
        audio_files = [(fp, sz) for fp, sz in file_entries
                       if os.path.splitext(fp)[1].lower() in AUDIO_EXTS
                       and fp not in self.dup_map]
        if len(audio_files) < 2:
            return
        if log_cb:
            log_cb(f"  [DEDUP] Stage 6: Audio fingerprinting {len(audio_files)} files…")

        # Compute fingerprints
        fingerprints = {}
        for fpath, _ in audio_files:
            self._keep_going()
            dur, *fp = array('I', self._fact(fpath, 'sound', _packed_fingerprint) or bytes(4))
            if fp and dur > 5:  # skip very short clips
                fingerprints[fpath] = (dur, fp)
            elif not fp:
                self._note_unreadable(fpath)

        if len(fingerprints) < 2:
            return

        # Compare all pairs (audio collections are typically smaller than image sets)
        assigned = set()
        n_audio_dups = 0

        # Group by similar duration first to reduce comparisons
        dur_buckets = defaultdict(list)
        for fpath, (dur, fp) in fingerprints.items():
            bucket = dur // 10  # 10-second buckets
            dur_buckets[bucket].append(fpath)
            # Also add to adjacent buckets for edge cases
            dur_buckets[bucket - 1].append(fpath)
            dur_buckets[bucket + 1].append(fpath)

        compared = set()
        for bucket_paths in dur_buckets.values():
            for i in range(len(bucket_paths)):
                for j in range(i + 1, len(bucket_paths)):
                    self._keep_going()
                    p1, p2 = bucket_paths[i], bucket_paths[j]
                    pair_key = (min(p1, p2), max(p1, p2))
                    if pair_key in compared or p1 in assigned or p2 in assigned:
                        continue
                    compared.add(pair_key)

                    sim = _fingerprint_similarity(
                        fingerprints[p1][1], fingerprints[p2][1])
                    if sim >= self.AUDIO_SIM_THRESHOLD:
                        self._add_group([p1, p2], 'Audio', f" {sim:.0%} match")
                        assigned.update({p1, p2})
                        n_audio_dups += 1

        if log_cb and n_audio_dups > 0:
            log_cb(f"  [DEDUP] Stage 6: {n_audio_dups} similar audio pairs found")

    def _run_videos(self, file_entries: list, log_cb=None):
        """Stage 8: Find videos that show the same thing, also when one of them was trimmed."""
        if not self.enable_video:
            return
        from unifile.similar_videos import VIDEO_EXTS, Finder, find_ffmpeg, video_of
        if not find_ffmpeg():
            if log_cb:
                log_cb("  [DEDUP] Stage 8: Skipped (FFmpeg isn't on this PC)")
            return
        videos = [path for path, _size in file_entries
                  if os.path.splitext(path)[1].lower() in VIDEO_EXTS and path not in self.dup_map]
        copied = list({info.group_id: path for path, info in self.dup_map.items() if info.kind == 'Exact'
                       and os.path.splitext(path)[1].lower() in VIDEO_EXTS}.values()) if videos else []
        total = len(videos) + len(copied)
        finder = Finder()

        def look_at_all(paths, first):
            for number, path in enumerate(paths, start=first):
                self._keep_going()
                if log_cb:
                    log_cb(f"  [DEDUP] Stage 8: Looking at video {number:,} of {total:,}…")
                if self._progress:
                    self._progress(number - 1, total)
                if video := video_of(path, self._fact, self._keep_going):
                    finder.add(path, video, self._keep_going)
                else:
                    self._note_unreadable(path)

        try:
            look_at_all(videos if total > 1 else [], 1)
        finally:  # a stopped scan keeps the ones it found
            groups = finder.groups()
            for paths, match in groups:
                self._add_group(paths, 'Video', f" {match:.0%} match",
                                {path: finder.videos[path].quality for path in paths})
        if log_cb and groups:
            log_cb(f"  [DEDUP] Stage 8: {len(groups)} group(s) of similar videos")
        alone = [path for path in videos if path in finder.videos and path not in self.dup_map]
        look_at_all(copied if alone else [], len(videos) + 1)
        if more := sum(not finder.matches[path].keys().isdisjoint(copied) for path in alone):
            self.more_videos = (
                f"{more:,} more video{' looks' if more == 1 else 's look'} like one that has exact copies. "
                f"Remove those copies and scan again to see {'it' if more == 1 else 'them'}.")
            if log_cb:
                log_cb(f"  [DEDUP] Stage 8: {self.more_videos}")

    def _note_unreadable(self, filepath: str) -> None:
        """Count a file that gave no hash because it can't be opened, not one that's only damaged."""
        try:
            with open(filepath, 'rb') as f:
                f.read(1)
        except OSError:
            self.unreadable.add(filepath)

    def _hash_start(self, filepath: str) -> str:
        """Hash the first 64KB. A file can be longer by now than it was listed with."""
        return self._hash_partial(filepath, offset=0, size=self.PARTIAL_SIZE)

    def _hash_end(self, filepath: str) -> str:
        """Hash the last 64KB a file has now."""
        return self._hash_partial(filepath, offset=-self.PARTIAL_SIZE, size=self.PARTIAL_SIZE)

    def _hash_partial(self, filepath: str, offset: int, size: int) -> str:
        """Hash a portion of a file. A negative offset counts from the end. Returns hex digest or None."""
        self._keep_going()
        try:
            h = hashlib.sha256()
            with open(filepath, 'rb') as f:
                f.seek(offset if offset >= 0 else max(0, os.fstat(f.fileno()).st_size + offset))
                remaining = size
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    h.update(chunk)
                    remaining -= len(chunk)
            return h.hexdigest()
        except OSError:
            self.unreadable.add(filepath)
            return None

    def _hash_full(self, filepath: str) -> str:
        """Full SHA-256 hash of a file. Returns hex digest or None."""
        try:
            h = hashlib.sha256()
            with open(filepath, 'rb') as f:
                while True:
                    self._keep_going()
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    h.update(chunk)
            return h.hexdigest()
        except OSError:
            self.unreadable.add(filepath)
            return None


# ══════════════════════════════════════════════════════════════════════════════
# CONFLICT RESOLUTION ENGINE
# Detects destination path collisions and resolves them via configurable strategy.
# ══════════════════════════════════════════════════════════════════════════════

class ConflictResolver:
    """Detects and resolves destination path conflicts among FileItems."""

    STRATEGIES = ('auto_suffix', 'keep_newest', 'keep_largest', 'skip')

    @staticmethod
    def detect(items) -> dict:
        """Return {dest_path: [list of FileItems]} for paths with >1 item."""
        by_dest = {}
        for it in items:
            if not it.selected or it.status != "Pending":
                continue
            dp = it.full_dst.lower() if it.full_dst else ''
            if dp:
                by_dest.setdefault(dp, []).append(it)
        return {k: v for k, v in by_dest.items() if len(v) > 1}

    @staticmethod
    def resolve(conflicts: dict, strategy: str, items: list) -> int:
        """Resolve conflicts. Returns count of adjustments made."""
        count = 0
        for dest_path, dupes in conflicts.items():
            if strategy == 'auto_suffix':
                # Keep first, suffix the rest
                for i, it in enumerate(dupes[1:], start=1):
                    stem, ext = os.path.splitext(it.full_dst)
                    it.full_dst = f"{stem}_{i:03d}{ext}"
                    it.display_name = os.path.basename(it.full_dst)
                    count += 1
            elif strategy == 'keep_newest':
                # Sort by mtime descending, deselect all but newest
                ranked = sorted(dupes, key=lambda x: os.path.getmtime(x.full_src)
                                if os.path.exists(x.full_src) else 0, reverse=True)
                for it in ranked[1:]:
                    it.selected = False
                    it.detail = "Conflict: kept newest"
                    count += 1
            elif strategy == 'keep_largest':
                ranked = sorted(dupes, key=lambda x: x.size, reverse=True)
                for it in ranked[1:]:
                    it.selected = False
                    it.detail = "Conflict: kept largest"
                    count += 1
            elif strategy == 'skip':
                for it in dupes[1:]:
                    it.selected = False
                    it.detail = "Conflict: skipped"
                    count += 1
        return count
