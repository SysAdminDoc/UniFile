"""Windows Property System metadata bridge.

Reads Windows Shell properties (rating, keywords/tags, title, author,
comment, subject) as read-only fields during file scan. These are the
properties visible in Explorer's Details pane and searchable via Windows
Search.

Non-Windows platforms get no-op stubs so callers don't need conditionals.
"""
import os
import sys

_IS_WINDOWS = sys.platform == 'win32'
_PROPERTIES = {
    'title': 'System.Title',
    'author': 'System.Author',
    'subject': 'System.Subject',
    'comment': 'System.Comment',
    'keywords': 'System.Keywords',
    'rating': 'System.Rating',
}


def read_shell_properties(filepath: str) -> dict:
    """Read a file's details from the Windows property store, on any thread.

    Returns a dict with keys: title, author, subject, comment, keywords,
    rating. Missing or empty properties are omitted. Returns {} on non-Windows
    or on any failure.
    """
    if not _IS_WINDOWS or not os.path.isfile(filepath):
        return {}
    try:
        import pythoncom
        from win32com.propsys import propsys
    except ImportError:
        return {}

    props = {}
    pythoncom.CoInitialize()  # every thread that uses COM needs its own
    store = None
    try:
        store = propsys.SHGetPropertyStoreFromParsingName(os.path.abspath(filepath))
        for key, windows_name in _PROPERTIES.items():
            value = _as_text(key, store.GetValue(propsys.PSGetPropertyKeyFromName(windows_name)).GetValue())
            if value:
                props[key] = value
    except (pythoncom.com_error, ValueError):  # no details, or a damaged file
        pass
    finally:
        store = None  # lets go of the file
        pythoncom.CoUninitialize()
    return props


def _as_text(key: str, value) -> str:
    if not value:
        return ''
    if key == 'rating':  # Windows counts from 1 to 99
        return str(min(5, (int(value) + 12) // 25 + 1))
    if isinstance(value, list | tuple):
        return '; '.join(str(part).strip() for part in value if str(part).strip())
    return str(value).strip()


def merge_with_metadata(existing: dict, shell_props: dict) -> dict:
    """Merge shell properties into existing metadata without overwriting.

    Shell properties are stored with a `_shell_` prefix when they conflict
    with existing metadata fields. Non-conflicting fields are added directly.
    """
    if not shell_props:
        return existing
    result = dict(existing)
    for key, val in shell_props.items():
        if key in result and result[key]:
            result[f'_shell_{key}'] = val
        else:
            result[key] = val
    return result
