# Attribution

UniFile adapts ideas from the projects below, and code from some of them. Where
a project's license doesn't allow reuse under MIT, only its documented behavior
was followed and no source was copied.

| Project | License | What UniFile uses |
|---------|---------|-------------------|
| [TagStudio](https://github.com/TagStudioDev/TagStudio) | GPL-3.0 | Inspiration for tag library data model (hierarchical tags, aliases, entry fields, color coding). UniFile's implementation in `unifile/tagging/` is a clean-room re-implementation. |
| [FileOrganizer](https://github.com/SysAdminDoc/FileOrganizer) | MIT | Same author. Upstream foundation: 7-level classification pipeline, Ollama integration, PyQt6 GUI scaffolding, 384+ categories. |
| [Local-File-Organizer](https://github.com/QiuYannnn/Local-File-Organizer) | MIT | Inspiration for sorting files with local vision models. |
| [classifier](https://github.com/bhrigu123/classifier) | MIT | `.classifier.conf` extension-to-category file format compatibility in `unifile/files.py:import_classifier_config()`. |
| [mnamer](https://github.com/jkwill87/mnamer) | MIT | Media provider abstraction + `guessit` filename parsing in `unifile/media/providers.py`. |
| [RoboBasket](https://www.robobasket.com/) | Proprietary | The idea behind Folder Rules (`unifile/folder_rules/`): folders with ordered rules, watching, a preview, custom tags, an activity log and saved layouts. Based on its public website only. |
| [FolderFresh](https://github.com/Trihedron1240/FolderFresh) | GPL-3.0 | Behavior described in its README and engine document: condition groups, chained actions, pattern tokens, first match wins and undo. Folder Rules is a clean-room implementation. |

## Notes

- **FolderFresh is GPL-3.0** and **RoboBasket is closed source**. Folder Rules
  was written from their public descriptions. FolderFresh's source code wasn't
  read or copied.
- **TagStudio is GPL-3.0**, which would normally prevent redistribution under
  MIT. UniFile does *not* include verbatim TagStudio source code. The tag
  library schema and CRUD layer in `unifile/tagging/` were written from scratch
  against the public TagStudio data model documentation. If you plan to
  redistribute UniFile's tagging code separately, double-check that your own
  usage stays on the right side of this boundary.
- TMDb and OMDb lookups require user-owned credentials through Media Lookup
  settings or the `API_KEY_TMDB` / `API_KEY_OMDB` environment variables.
  UniFile does not ship shared fallback keys.
- If you believe attribution is missing or incorrect, please open an issue.

## Face recognition models

Both come from [OpenCV Zoo](https://github.com/opencv/opencv_zoo) and are used
unchanged. Their licenses are in `unifile/models/`, and both allow commercial
use.

| Model | License | Where it comes from |
|-------|---------|---------------------|
| [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), by Shiqi Yu and others | MIT | `face_detection_yunet_2026may.onnx`, kept in this repository. |
| [SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface), contributed by Yaoyao Zhong | Apache-2.0 | `face_recognition_sface_2021dec_int8bq.onnx`, put into the packaged app by `make build` and downloaded on first use everywhere else. |

## Map data

| Data | License | What UniFile uses |
|------|---------|-------------------|
| [Natural Earth](https://www.naturalearthdata.com) 5.1.2 | Public domain | The coasts, lakes, borders and city names on the photo map. `tools/build_world_map.py` packs them into `unifile/world_map.json.gz`. |

## Third-party runtime dependencies

Core + optional dependencies are listed in `requirements.txt` and
`pyproject.toml`. Notable runtime dependencies with their licenses:

| Package | License |
|---------|---------|
| PyQt6   | GPL-3.0 / commercial |
| SQLAlchemy | MIT |
| Pillow  | MIT-CMU |
| OpenCV (opencv-python-headless) | Apache-2.0 |
| rapidfuzz | MIT |
| send2trash | BSD-3 |
| mutagen | GPL-2.0-or-later |
| pypdf   | BSD-3 |
| puremagic | MIT |
| pypdfium2 (with PDFium) | BSD-3 / Apache-2.0 |
| PyWinRT (`winrt-*`, Windows only) | MIT |
| RapidOCR with PaddleOCR's models (not on Windows) | Apache-2.0 |
| guessit | LGPL-3 |

UniFile's own source code is MIT. **The packaged Windows app is distributed
under GPL v3**, because it contains PyQt6, which Riverbank offers under GPL v3
or a commercial license. The ZIP has a `licenses` folder with the GPL v3 text,
the license of every package inside it and links to their source code. If you
pass the packaged app on, do it under GPL v3 and keep that folder and the
source links with it.
