# Changelog

All notable changes to the Evoto Python SDK are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Starting with 3.0.1, each release names the Evoto desktop version it is built
for.

## [3.0.2] - 2026-12-30

Evoto version: 8.2.0 (build 400 or later)

Earlier builds, including earlier 8.2.0 builds, do not have the features
below. What happens there is noted for each one.

### Added

- `evoto.framing`, a local detector that sorts library images by how much of
  the person they show: `full_body`, `partial_body`, `close_up`, or
  `unassigned` when nobody is recognized. It runs without network requests or
  credits. Start a task with `detect()` for a list of images or a whole
  project, then follow it through events, `detect_status()` or
  `wait_for_detect()`, or stop it with `cancel_detect()`. Earlier builds reject
  these calls with `ApiError` code `404`.
- Preset overlay. `evoto.preset.apply_to_image()` and
  `evoto.preset.apply_to_image_async()` accept
  `mode=evoto.PresetApplyMode.OVERLAY`, which merges the preset onto an
  image's current effects instead of replacing them. The default is still
  `PresetApplyMode.REPLACE`. The images must be loaded in the current project;
  otherwise the host returns error code `412`. **Earlier builds ignore `mode`
  and replace the existing effects**, so check the Evoto build before relying
  on it.
- `evoto.preset.apply_presets()` and `evoto.preset.apply_presets_async()`,
  which apply several presets to images in the current project in the order
  given. Earlier builds reject these calls with error code `400`.
- A framing detection example in `demo/framing_detect_demo`, and overlay and
  multi-preset options in `demo/preset_demo`.
- A guide, `docs/guides/deleting-images.md`: what each way of deleting images
  and projects does to the image record, the cache and the original file, how
  to wait until a deletion is done, and how to delete images after an export.

## [3.0.1] - 2026-10-29

Evoto version: 8.1.0

### Added

- `crop_transparent` export option, which trims fully transparent margins
  from exported images that have an alpha channel, such as PNG and TIFF.
  Enable it with `ExportOptions.crop_transparent()` for
  `evoto.export.start_with_custom()`, or with `crop_transparent=True` for
  `evoto.export.start_with_export_preset()`. Off by default. Requires Evoto
  8.1.0 or later; earlier versions silently ignore it. With JPEG output the
  host rejects the request with `ApiError` code `400`.

### Fixed

- The export example in `README.md` called `ExportOptions.to_dict()`, which
  does not exist. It now calls `ExportOptions.build()`.

## [3.0.0] - 2026-09-02

First public release.

### Added

- Python APIs for the Evoto plugin host: `evoto.project`, `evoto.image`,
  `evoto.preset`, `evoto.export` with `evoto.export_options`,
  `evoto.watcher`, `evoto.user`, `evoto.metadata`, `evoto.library`,
  `evoto.culling`, `evoto.edit`, `evoto.face` and `evoto.host`.
- Example plugins under `demo/`.
- Guides on the threading model, connection handshake, silent mode, plugin
  manifest, error handling and IPC protocol, plus the generated Python API
  reference.
