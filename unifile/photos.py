"""UniFile — Photo library: face detection, geocoding, blur analysis."""
import base64
import hashlib
import io
import json
import os
import threading
from collections.abc import Callable
from functools import lru_cache

from unifile.bootstrap import HAS_CV2, HAS_FACE_RECOGNITION, HAS_REVERSE_GEOCODER

try:
    import cv2 as _cv2
    import numpy as _np
except ImportError:
    pass
try:
    import reverse_geocoder as _rg
except ImportError:
    pass

from unifile.cloud_storage import is_placeholder_file
from unifile.config import _APP_DATA_DIR, _FACE_DB_FILE, load_json_safe, save_json_safe
from unifile.network import NetworkError, request_bytes

_PHOTO_SETTINGS_FILE = os.path.join(_APP_DATA_DIR, 'photo_settings.json')

_PHOTO_DEFAULTS = {
    'enabled': False,
    'folder_preset': 'year_month',
    'geocoding_enabled': True,
    'blur_detection_enabled': True,
    'scene_tagging_enabled': True,
    'enhanced_descriptions': True,
    'blur_threshold': 100.0,
    'face_recognition_enabled': False,
}

_PHOTO_FOLDER_PRESETS = {
    'flat':           {'label': 'Flat (no subfolders)',       'template': ''},
    'year':           {'label': 'Year',                       'template': '{year}/'},
    'year_month':     {'label': 'Year / Month',               'template': '{year}/{month_name}/'},
    'year_month_day': {'label': 'Year / Month / Day',         'template': '{year}/{month_name}/{day}/'},
    'year_city':      {'label': 'Year / City',                'template': '{year}/{city}/'},
    'city_year':      {'label': 'City / Year',                'template': '{city}/{year}/'},
    'scene':          {'label': 'Scene Type',                 'template': '{scene}/'},
    'year_scene':     {'label': 'Year / Scene',               'template': '{year}/{scene}/'},
    'person':         {'label': 'Person',                     'template': '{person}/'},
    'year_person':    {'label': 'Year / Person',              'template': '{year}/{person}/'},
    'person_year':    {'label': 'Person / Year',              'template': '{person}/{year}/'},
}

def load_photo_settings() -> dict:
    try:
        with open(_PHOTO_SETTINGS_FILE, encoding='utf-8') as f:
            s = json.load(f)
        return {**_PHOTO_DEFAULTS, **s}
    except (OSError, ValueError):
        return dict(_PHOTO_DEFAULTS)

def save_photo_settings(settings: dict):
    try:
        with open(_PHOTO_SETTINGS_FILE, 'w', encoding='utf-8') as f:
            json.dump(settings, f, indent=2)
    except OSError:
        pass

# ═══ FACE MODELS ═════════════════════════════════════════════════════════════
# YuNet finds the faces and SFace turns each one into 128 numbers. OpenCV runs both.

_MODELS_DIR = os.path.join(os.path.dirname(__file__), 'models')
_YUNET_FILE = os.path.join(_MODELS_DIR, 'face_detection_yunet_2026may.onnx')
_SFACE_NAME = 'face_recognition_sface_2021dec_int8bq.onnx'
_SFACE_URL = ('https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/'
              'models/face_recognition_sface/' + _SFACE_NAME)
_SFACE_SHA256 = 'fb143eea07838aa532d1c95df5f69899974ea0140e1fba05e94204be13ed74ee'
# YuNet knows faces of about 10 to 300 pixels, so it looks at a small copy for close-ups and a large one for groups.
_FACE_SIZES = (640, 1600)
_FACE_WIDTH = 24  # in pixels of the copy; anything smaller is too blurry to tell people apart
_FACE_SCORE = 0.8
_FACE_LOCK = threading.Lock()  # one OpenCV network can't work on two threads at once


@lru_cache(maxsize=4)
def _is_sface(path: str, _size: int, _changed: int) -> bool:
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest() == _SFACE_SHA256


def sface_file() -> str:
    """Return where the SFace model is, or '' while it still has to be downloaded.

    A damaged model still loads and then mixes people up, so it counts as missing.
    """
    for folder in (_MODELS_DIR, os.path.join(_APP_DATA_DIR, 'models')):
        path = os.path.join(folder, _SFACE_NAME)
        try:
            info = os.stat(path)
            if _is_sface(path, info.st_size, info.st_mtime_ns):
                return path
        except OSError:
            continue
    return ''


def download_sface(folder: str = '', cancel: Callable[[], bool] | None = None) -> str:
    """Download SFace into ``folder``, by default the app data folder, and return its path."""
    folder = folder or os.path.join(_APP_DATA_DIR, 'models')
    data = request_bytes(_SFACE_URL, timeout=60, retries=2, provider='opencv_zoo', cancel=cancel).content
    if hashlib.sha256(data).hexdigest() != _SFACE_SHA256:
        raise NetworkError('the downloaded face model is damaged', code='bad_checksum', provider='opencv_zoo')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, _SFACE_NAME)
    with open(path + '.tmp', 'wb') as f:
        f.write(data)
    os.replace(path + '.tmp', path)
    return path


def _model_bytes(path: str):
    # OpenCV can't open a path with letters outside the Windows code page, so it gets the bytes.
    return _np.fromfile(path, _np.uint8)


@lru_cache(maxsize=1)
def _face_finder():
    return _cv2.FaceDetectorYN.create(
        'onnx', _model_bytes(_YUNET_FILE), _np.empty(0, _np.uint8), (320, 320), _FACE_SCORE)


@lru_cache(maxsize=1)
def _face_reader():
    return _cv2.FaceRecognizerSF.create('onnx', _model_bytes(sface_file()), _np.empty(0, _np.uint8))


def _find_faces(image):
    """Return the picture, upright and at most 1600 pixels long, and one YuNet row per face in it."""
    from PIL import ImageOps
    image.draft('RGB', (_FACE_SIZES[-1],) * 2)
    image = ImageOps.exif_transpose(image).convert('RGB')
    image.thumbnail((_FACE_SIZES[-1],) * 2)
    img = _cv2.cvtColor(_np.asarray(image), _cv2.COLOR_RGB2BGR)
    h, w = img.shape[:2]
    faces = []
    for size in _FACE_SIZES:
        scale = min(1.0, size / max(h, w))
        copy = _cv2.resize(img, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=_cv2.INTER_AREA)
        with _FACE_LOCK:
            _face_finder().setInputSize((copy.shape[1], copy.shape[0]))
            rows = _face_finder().detect(copy)[1]
        for row in rows if rows is not None else ():
            wide_enough = row[2] >= _FACE_WIDTH
            row[:14] /= scale
            x, y = row[0] + row[2] / 2, row[1] + row[3] / 2
            if wide_enough and not any(f[0] <= x <= f[0] + f[2] and f[1] <= y <= f[1] + f[3] for f in faces):
                faces.append(row)
        if scale == 1.0:
            break
    return img, faces


def _read_face(img, face):
    """Return the 128 numbers for one face from ``_find_faces``, scaled to length 1."""
    with _FACE_LOCK:
        encoding = _face_reader().feature(_face_reader().alignCrop(img, face))[0]
        return encoding / _np.linalg.norm(encoding)


def _face_thumbnail(img, face) -> str:
    """Cut out a face with some room around it, as a 96x96 JPEG in base64."""
    from PIL import Image as _PILImage
    x, y, w, h = face[:4]
    half = max(w, h) * 0.7
    box = [round(float(v)) for v in (x + w / 2 - half, y + h / 2 - half, x + w / 2 + half, y + h / 2 + half)]
    thumb = _PILImage.fromarray(_cv2.cvtColor(img, _cv2.COLOR_BGR2RGB)).crop(box).resize((96, 96), _PILImage.LANCZOS)
    buf = io.BytesIO()
    thumb.save(buf, format='JPEG', quality=75)
    return base64.b64encode(buf.getvalue()).decode('ascii')


# ═══ FACE RECOGNITION DATABASE ═══════════════════════════════════════════════

_FACE_MODEL = 'sface_2021dec'
# 1 minus the cosine. OpenCV's 0.637 is for comparing two photos; an album of 300 people already gets mixed up with it.
_FACE_TOLERANCE = 0.55


def load_face_db() -> dict:
    """Load the saved people. Those from an older version keep all but their numbers, which SFace can't compare."""
    db = load_json_safe(_FACE_DB_FILE, {}, expected_type=dict)
    db.setdefault('faces', {})
    if db.get('model') != _FACE_MODEL:
        for face in db['faces'].values():
            face['encodings'] = []
            face['relearn'] = True
        db.update(model=_FACE_MODEL, tolerance=_FACE_TOLERANCE)
    return db


class FaceDB:
    """Persistent face encoding database with clustering and matching."""

    def __init__(self):
        self._db = load_face_db()
        self._enc_cache = {}  # face_id -> numpy array, one row per encoding

    @property
    def tolerance(self):
        return self._db.get('tolerance', _FACE_TOLERANCE)

    def set_tolerance(self, val: float):
        self._db['tolerance'] = max(0.3, min(0.9, val))

    def face_count(self) -> int:
        return len(self._db.get('faces', {}))

    def relearn(self) -> tuple[int, list[str]]:
        """Read everyone saved by an older version again, once, from their saved picture.

        Returns how many people that worked for and the names of the others.
        """
        from PIL import Image as _PILImage
        done, unread = 0, []
        for face_id, face in self._db['faces'].items():
            if not face.get('relearn'):
                continue
            try:
                picture = _PILImage.open(io.BytesIO(base64.b64decode(face.get('thumbnail', ''))))
                img, found = _find_faces(picture)
            except (OSError, ValueError):
                found = []
            if len(found):
                face['encodings'] = [_read_face(img, max(found, key=lambda row: row[2] * row[3])).tolist()]
                self._enc_cache.pop(face_id, None)
                done += 1
            else:
                unread.append(face.get('label', face_id))
            del face['relearn']
        return done, unread

    def _get_np_encodings(self, face_id: str):
        """Lazy-convert stored lists to numpy arrays."""
        if face_id not in self._enc_cache:
            self._enc_cache[face_id] = _np.array(self._db['faces'][face_id].get('encodings', []))
        return self._enc_cache[face_id]

    def match(self, encoding) -> str:
        """Match a 128-dim encoding against known faces. Returns face_id or ''."""
        best_id = ''
        best_dist = self.tolerance
        for face_id in self._db.get('faces', {}):
            known = self._get_np_encodings(face_id)
            if not len(known):
                continue
            min_dist = 1.0 - float((known @ encoding).max())
            if min_dist < best_dist:
                best_dist = min_dist
                best_id = face_id
        return best_id

    def add_or_update(self, encoding, thumbnail_b64: str = '') -> str:
        """Match encoding or create new cluster. Returns label string."""
        face_id = self.match(encoding)
        enc_list = encoding.tolist() if hasattr(encoding, 'tolist') else list(encoding)
        if face_id:
            # Add encoding to existing face (cap at 20)
            face = self._db['faces'][face_id]
            if len(face.get('encodings', [])) < 20:
                face['encodings'].append(enc_list)
                if face_id in self._enc_cache:
                    del self._enc_cache[face_id]
            face['sample_count'] = face.get('sample_count', 0) + 1
            if thumbnail_b64 and not face.get('thumbnail'):
                face['thumbnail'] = thumbnail_b64
            return face.get('label', face_id)
        else:
            # Create new face cluster
            nid = self._db.get('next_id', 1)
            face_id = f"face_{nid:04d}"
            self._db['next_id'] = nid + 1
            label = f"Person_{nid}"
            self._db.setdefault('faces', {})[face_id] = {
                'label': label,
                'encodings': [enc_list],
                'thumbnail': thumbnail_b64,
                'sample_count': 1,
            }
            return label

    def rename(self, face_id: str, new_label: str):
        """Rename a face cluster. It takes the place of a person of that name who couldn't be recognized."""
        faces = self._db.get('faces', {})
        new_label = new_label.strip()
        if face_id not in faces or faces[face_id].get('label') == new_label:
            return
        faces[face_id]['label'] = new_label
        for other_id, other in list(faces.items()):
            # Someone the next scan still has to learn again isn't lost.
            lost = not other.get('encodings') and not other.get('relearn')
            if other_id != face_id and other.get('label') == new_label and lost:
                faces[face_id]['sample_count'] = faces[face_id].get('sample_count', 0) + other.get('sample_count', 0)
                self.delete(other_id)

    def delete(self, face_id: str):
        """Delete a face cluster."""
        self._db.get('faces', {}).pop(face_id, None)
        self._enc_cache.pop(face_id, None)

    def get_all_summaries(self) -> list:
        """Return list of dicts: {id, label, sample_count, thumbnail, relearn, matchable}."""
        result = []
        for fid, data in self._db.get('faces', {}).items():
            result.append({
                'id': fid,
                'label': data.get('label', fid),
                'sample_count': data.get('sample_count', 0),
                'thumbnail': data.get('thumbnail', ''),
                'relearn': data.get('relearn', False),
                'matchable': bool(data.get('encodings')),
            })
        return result

    def save(self) -> bool:
        return save_json_safe(_FACE_DB_FILE, self._db)


def open_face_db(log: Callable[[str], None], cancel: Callable[[], bool] | None = None) -> FaceDB | None:
    """Get the face models and the saved people ready for a scan. Returns None when faces can only be counted."""
    try:
        if not sface_file():
            log("  [FACE] Downloading the face recognition model from OpenCV (about 11 MB, only once)")
            download_sface(cancel=cancel)
        face_db = FaceDB()
        _face_reader()
        done, unread = face_db.relearn()
    except Exception as exc:
        log(f"  [FACE] This scan counts faces but can't name people: {exc}")
        return None
    if done:
        log(f"  [FACE] Learned {done} saved face(s) again for the new face model")
    if unread:
        log(f"  [FACE] No face found in the saved picture of {', '.join(unread)}. The Face Library says what to do.")
    if done or unread:
        face_db.save()
    return face_db


# ═══ FACE DETECTION HELPERS ═════════════════════════════════════════════════

def _detect_faces_full(filepath: str, face_db: 'FaceDB') -> dict:
    """Find the faces in a photo and name each one.
    Returns {'face_count': int, 'persons': [str], 'primary_person': str}, with a count of -1 and
    an 'error' text when the photo can't be read."""
    if is_placeholder_file(filepath):
        return {'face_count': 0, 'persons': [], 'primary_person': ''}
    try:
        from PIL import Image as _PILImage
        with _PILImage.open(filepath) as photo:
            img, faces = _find_faces(photo)
        persons = [face_db.add_or_update(_read_face(img, face), _face_thumbnail(img, face)) for face in faces]
        # Primary person = most frequent across scan, fallback to first
        primary = persons[0] if persons else ''
        return {'face_count': len(persons), 'persons': persons, 'primary_person': primary}
    except Exception as exc:
        return {'face_count': -1, 'persons': [], 'primary_person': '', 'error': f"couldn't look for faces ({exc})"}


def _detect_faces_count_only(filepath: str) -> int:
    """Count the faces in a photo without naming them. Returns -1 on error."""
    if not HAS_FACE_RECOGNITION or is_placeholder_file(filepath):
        return -1
    try:
        from PIL import Image as _PILImage
        with _PILImage.open(filepath) as photo:
            return len(_find_faces(photo)[1])
    except Exception:
        return -1


_PHOTO_SCENES = [
    'portrait', 'group_photo', 'selfie', 'landscape', 'cityscape',
    'architecture', 'food', 'pet', 'wildlife', 'macro', 'night',
    'beach', 'mountain', 'sunset', 'event', 'wedding', 'sports',
    'street', 'travel', 'screenshot', 'document', 'art', 'other',
]

@lru_cache(maxsize=2048)
def _reverse_geocode(lat: float, lon: float) -> dict:
    """Reverse geocode GPS coords -> {city, country}. Cached."""
    if not HAS_REVERSE_GEOCODER:
        return {}
    try:
        # Mode 1 looks it up right here. The default starts a process for every processor, for each new place.
        results = _rg.search(((lat, lon),), mode=1, verbose=False)
        if results:
            r = results[0]
            return {
                'city': r.get('name', ''),
                'country': r.get('cc', ''),
            }
    except Exception:
        pass
    return {}

def _compute_blur_score(filepath: str) -> float:
    """Compute blur score via Laplacian variance. Lower = blurrier. Returns -1 on error."""
    if not HAS_CV2 or is_placeholder_file(filepath):
        return -1.0
    try:
        img = _cv2.imread(filepath, _cv2.IMREAD_GRAYSCALE)
        if img is None:
            return -1.0
        h, w = img.shape[:2]
        if max(h, w) > 1024:
            scale = 1024 / max(h, w)
            img = _cv2.resize(img, (int(w * scale), int(h * scale)))
        return float(_cv2.Laplacian(img, _cv2.CV_64F).var())
    except Exception:
        return -1.0


