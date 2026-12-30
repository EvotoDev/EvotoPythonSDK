# Deleting Images and Projects

This guide describes the ways to delete images and projects with the Evoto Python SDK, and what happens to the image record, the cache and the original file in each case. Every method comes with an example you can run as is. The last section shows how to export with one or several presets and delete the images automatically once the export has finished, and the difference between passing several presets to one `start_with_custom` call and calling it once per preset. The content applies to local projects.

## 1. Overview

| # | Method | Image record | Cache (thumbnails, previews, AI analysis results, edit settings, etc.) | Original file | Can be restored from the Evoto Recycle Bin |
| --- | --- | --- | --- | --- | --- |
| 1 | `image.delete`, default `recycle` | Kept, marked as in the Recycle Bin | Only a small part (effect previews) is deleted; **most of it is kept** | Not touched | Yes |
| 2 | `image.delete`, `remove` | **Deleted immediately** | **Deleted immediately, all of it** | Not touched | No |
| 3 | `image.delete`, `trash` | Deleted immediately | Deleted immediately, all of it | The original and its `.xmp` sidecar are moved to the system Trash | No |
| 4 | `project.delete` | Kept; the project and its images are marked as in the Recycle Bin | Only a small part is deleted; **most of it is kept**, and so is the project folder | Not touched | Yes (the whole project) |

The cache kept by methods 1 and 4 is deleted 30 days after the items went to the Recycle Bin, the next time Evoto **quits normally** (see section 3).

## 2. Each method and an example

Before running the examples:

- Put a `plugin.json` next to your script. The SDK reads the plugin ID from it when connecting; without it, `evoto.connect()` fails with `plugin_id is required`:

    ```json
    {"id": "delete_images_example", "name": "Delete images example", "version": "1.0.0", "entry": "main.py", "dependencies": []}
    ```

- Replace the image IDs and project IDs in the examples with your own. You can look up image IDs with `evoto.image.list(project_id, data_mode=True)`.

### Method 1: `image.delete`, default `recycle`

What happens:

- The images disappear from the project and go to the Evoto Recycle Bin, where they can be restored.
- Only the effect previews are deleted right away. The thumbnail folder, AI analysis results, edit settings and **most of the cache are kept**, because a restore needs them.
- The original file is not touched.

```python
import evoto
from evoto.core.api_fields import DeleteMode

evoto.connect()
try:
    # RECYCLE is the default when delete_mode is omitted
    result = evoto.image.delete([101, 102], delete_mode=DeleteMode.RECYCLE)
    print(result)  # {'accepted': True, 'requested_count': 2, 'status': 'deleting', 'success': True}
finally:
    evoto.shutdown()
```

### Method 2: `image.delete`, `remove`

What happens:

- The image record and the image's entire cache folder are deleted right away.
- The original file is not touched.
- The images do not go to the Evoto Recycle Bin and cannot be restored. To work on them again, import the originals again.
- It also works on images already in the Recycle Bin (deleted earlier with method 1, or in a project deleted with method 4); they are cleaned up right away as well.

```python
import evoto
from evoto.core.api_fields import DeleteMode

evoto.connect()
try:
    result = evoto.image.delete([101, 102], delete_mode=DeleteMode.REMOVE)
    print(result)  # {'accepted': True, 'requested_count': 2, 'status': 'deleting', 'success': True}
finally:
    evoto.shutdown()
```

The response only means Evoto has accepted the request; the deletion runs in the background. To wait until it has actually finished, use `delete_images_and_cache` from section 4.

### Method 3: `image.delete`, `trash`

What happens:

- As with method 2, the image record and the entire cache folder are deleted right away.
- In addition, the original file and the `.xmp` file with the same name in the same folder are moved to the system Trash (virtual copies have no original of their own, so nothing is moved for them). The originals can be recovered from the Trash; they cannot be restored in Evoto.
- Evoto asks Finder to move the files, which needs the macOS permission "Allow Evoto to control Finder" (System Settings → Privacy & Security → Automation). The first time, macOS shows a permission prompt; click OK.

```python
import evoto
from evoto.core.api_fields import DeleteMode

evoto.connect()
try:
    result = evoto.image.delete([101, 102], delete_mode=DeleteMode.TRASH)
    print(result)  # {'accepted': True, 'requested_count': 2, 'status': 'deleting', 'success': True}
finally:
    evoto.shutdown()
```

### Method 4: `project.delete`

What happens:

- The project is disabled and moved to the Evoto Recycle Bin, its images are marked as in the Recycle Bin, and the whole project can be restored.
- As with method 1, only a small part of the cache is deleted right away; **most of the cache and the project folder are kept**.
- The original files are not touched.
- The result is the same with or without `data_mode=True`.
- The SDK has no command to permanently delete a project or empty the Recycle Bin. To clean up right away, see section 4.

```python
import evoto

evoto.connect()
try:
    result = evoto.project.delete(1059945)
    print(result)  # {'success': True}
finally:
    evoto.shutdown()
```

## 3. Behavior common to all methods

- **Deletion is asynchronous**: `image.delete` returns `{"accepted": true, "status": "deleting"}` as soon as Evoto accepts the request; the actual deletion runs in the background.
- **One deletion at a time**: calling `image.delete` while a previous deletion is still running raises `ApiError` with `code` 409 ("Another image delete task is running"). Try again a little later.
- **No "finished" notification**: the SDK receives no event when a deletion completes. To confirm it has finished, retry while the call is refused, then check with `image.info` whether the images are gone (`ApiError.code` is 404 when an image no longer exists).
- **Deleting an original also deletes its virtual copies**: you do not need to pass their IDs separately.
- **Delete after Evoto has finished with the images**: if an image is still open in Edit and AI processing is still running, part of its cache may not be removed. Delete images after their processing and export have completed.
- **Use `data_mode=True` to list images of other projects**: without it, `evoto.image.list(project_id)` only returns the images of the project currently open in Evoto, and an empty list for other projects.
- **The Recycle Bin is cleaned up only when Evoto quits normally**: images and projects left in the Recycle Bin by methods 1 and 4 are permanently deleted after 30 days (image records, cache folders and project folders; the original files are not touched), but only when Evoto quits normally. If Evoto stays open, or is force-quit, expired items are deleted at the next normal quit.

## 4. Delete immediately and wait until done (with a timeout)

Method 2 (`remove`) is all you need. Because deletion is asynchronous and there is no completion notification, `delete_images_and_cache` below:

1. calls `remove`; if it is refused (a previous deletion is still running), waits a moment and tries again;
2. calls `remove` again for the same images: if it is refused, this deletion is still running; once it is accepted, the deletion has finished, the images no longer exist, and this second call has nothing to delete;
3. checks with `image.info` that each image is gone, and returns the IDs that were deleted and any that are still present;
4. stops with `DeleteTimeout` when the deadline passes instead of waiting forever. When `DeleteTimeout.started` is `True`, the deletion had already started and Evoto will finish it; check again a little later.

### Example 5: delete a batch of images and wait until it is done

```python
import time

import evoto
from evoto.core._internal.exceptions import ApiError
from evoto.core.api_fields import DeleteMode

CONFLICT = 409   # a previous delete is still running
NOT_FOUND = 404


class DeleteTimeout(Exception):
    """The delete was not confirmed before the deadline.

    started is True when Evoto had already accepted the delete: it keeps running and
    finishes later, so check again later instead of assuming nothing happened.
    """

    def __init__(self, message, started):
        super().__init__(message)
        self.started = started


def _call_delete(image_ids, deadline, poll_s, started):
    # While Evoto is busy with an earlier delete, wait and retry until the deadline.
    while True:
        try:
            return evoto.image.delete(image_ids, delete_mode=DeleteMode.REMOVE)
        except ApiError as e:
            if e.code != CONFLICT:
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                state = "was started and is still running" if started else "was not started"
                raise DeleteTimeout(f"Evoto was still busy at the deadline; the delete {state}", started)
            time.sleep(min(poll_s, remaining))


def delete_images_and_cache(image_ids, *, timeout_s=600.0, poll_s=1.0):
    """Remove images from Evoto together with their thumbnails and cache files.

    Original image files are kept. Returns {"deleted": [...], "still_present": [...]};
    raises DeleteTimeout if Evoto has not finished within timeout_s.
    """
    image_ids = list(dict.fromkeys(int(i) for i in image_ids))
    if not image_ids:
        return {"deleted": [], "still_present": []}
    deadline = time.monotonic() + timeout_s
    _call_delete(image_ids, deadline, poll_s, started=False)
    # Evoto sends no "finished" notice. A second call for the same images is refused while
    # the first delete runs; once it is accepted, the first delete has finished and these
    # images no longer exist, so the second call has nothing left to delete.
    _call_delete(image_ids, deadline, poll_s, started=True)
    still_present = []
    for image_id in image_ids:
        try:
            evoto.image.info(image_id, include_metadata=False)
            still_present.append(image_id)
        except ApiError as e:
            if e.code != NOT_FOUND:
                raise
    return {"deleted": [i for i in image_ids if i not in still_present], "still_present": still_present}


if __name__ == "__main__":
    evoto.connect()
    try:
        print(delete_images_and_cache([101, 102, 103], timeout_s=600))
        # {'deleted': [101, 102, 103], 'still_present': []}
    except DeleteTimeout as e:
        print("Not finished in time:", e, "started:", e.started)
    finally:
        evoto.shutdown()
```

### Example 6: delete a whole project together with its images and cache

Delete all images of the project first, then the project. This uses `delete_images_and_cache` and `DeleteTimeout` from example 5 (saved as `delete_images.py` in the same folder).

```python
import evoto
from delete_images import DeleteTimeout, delete_images_and_cache


def delete_project_and_cache(project_id, *, timeout_s=600.0):
    # data_mode=True also lists the images of projects that are not open in Evoto
    images = evoto.image.list(project_id, data_mode=True)
    result = delete_images_and_cache([img["id"] for img in images], timeout_s=timeout_s)
    if result["still_present"]:
        raise RuntimeError(f"images not deleted: {result['still_present']}")
    return evoto.project.delete(project_id)


if __name__ == "__main__":
    evoto.connect()
    try:
        print(delete_project_and_cache(1059945))  # {'success': True}
    except DeleteTimeout as e:
        print("Not finished in time:", e, "started:", e.started)
    finally:
        evoto.shutdown()
```

Afterwards only a small project folder (tens to a little over a hundred KB) is left; it is removed after 30 days, when Evoto quits normally.

## 5. Export with presets, then delete the images from Evoto

Export first. Once the export has finished, use `delete_images_and_cache` from section 4 to delete the images that were exported successfully from Evoto. Exports are started with `evoto.export.start_with_custom`, which can apply one preset or several presets at once.

### `start_with_custom`: one preset, several presets, or one call per preset

| How you call it | Export tasks | `export_dir_id` | Output folders | File names | Export results |
| --- | --- | --- | --- | --- | --- |
| One call with 1 preset | 1 | 1 | 1 | Same as the original | 1 per image |
| One call with several presets | 1 | 1 | **1**, holding the output of every preset | From the second copy of an image on, a number is added, for example `A01.jpg`, `A01_(2).jpg` | 1 per image per preset |
| One call per preset | 1 per call | 1 per call | 1 per call, each can be different | Same as the original | 1 per image in each export |

- One call takes a single export folder (`export_dir`), so **one call cannot put different presets into different folders**. To get one folder per preset, call `start_with_custom` once per preset, each with its own folder.
- When one call uses several presets, the file names do not tell you which preset a file was made with, and the `preset_suit_id` of each export result is the image's own current effect, not the preset applied by the export, so it cannot tell them apart either. If you need to know, use one call per preset.
- `start_with_export_preset` creates several export tasks when it is given several export settings, but its response contains the `export_dir_id` of only one of them, so there is no way to follow the others. Use `start_with_custom` when you want to delete images after exporting.

### Deleting the images after the export

`ExportWatcher` in example 7 takes care of this:

- `watcher.start(...)` starts one export with `start_with_custom` and returns its `export_dir_id`.
- `watcher.when_finished([export_dir_id, ...], on_finished)` calls your `on_finished(results)` once, after **all** the listed exports have finished. `results` holds each export's state (`completed` / `failed`) and its results (`image_id`, `status`, `output_path`).
- `on_finished` runs on `ExportWatcher`'s own background thread and may call the SDK. The examples delete images with `delete_exported_images(results)`: it deletes only the images that were exported **successfully in all** of these exports, and keeps any image with a failed result so the export can be retried.
- How it works inside: `ExportWatcher` registers `evoto.export.on_completed` / `on_failed` callbacks and calls `evoto.export.subscribe` with its own listener ID, so it only receives events for the exports it started. SDK callbacks run on the SDK's own thread and must not call SDK commands, so the callback only puts the event in a queue for the background thread. If the background thread receives no event for a while (60 seconds by default), it checks the unfinished exports with `evoto.export.query` in case an event was missed.

Keep in mind:

- When the same images are exported several times (for example once per preset in example 10), start **all** of these exports first, then pass all their `export_dir_id`s to `when_finished` together. The images are then deleted only after all of them have finished.
- `ExportWatcher` only knows the exports passed to `when_finished`. If an image is also being exported elsewhere (manually in the Evoto interface, or by another script), it does not know about that export and may delete the image before that export has finished.
- Which exports to wait for is kept only in the script's memory. If the script exits, Evoto restarts or the connection drops, images in exports that have not finished are not deleted automatically.

### Example 7: `export_watcher.py`

Put it in the same folder as example 5 from section 4 (saved as `delete_images.py`).

```python
"""Run your code when exports have finished, then delete the exported images from Evoto.

Evoto calls back when an export completes or fails. SDK callbacks must not call the SDK, so the
callback only queues the event; a background thread records the results and calls your function
once every export you asked about has finished. Your function runs on that background thread and
may call the SDK, for example to delete images.
"""
import queue
import threading
import uuid

import evoto
from evoto.core.api_fields import ExportItemStatus, ExportState

from delete_images import DeleteTimeout, delete_images_and_cache

FINAL_STATES = (ExportState.COMPLETED, ExportState.FAILED)


class ExportWatcher:
    def __init__(self, check_every_s=60.0):
        self.listener_uuid = str(uuid.uuid4())
        self._check_every_s = check_every_s
        self._results = {}     # export_dir_id -> {"state": ..., "items": [...]}, finished exports only
        self._waiting = []     # [(export_dir_ids, on_finished)]
        self._jobs = queue.Queue()
        evoto.export.on_completed(self._on_event)
        evoto.export.on_failed(self._on_event)
        evoto.export.subscribe(self.listener_uuid)
        self._worker = threading.Thread(target=self._run, name="export-watcher", daemon=True)
        self._worker.start()

    def start(self, project_id, export_dir, preset_suit_ids, image_ids):
        """Start one export with start_with_custom. Returns its export_dir_id."""
        started = evoto.export.start_with_custom(
            project_id, export_dir, preset_suit_ids,
            imageIds=image_ids, export_listener_uuid=self.listener_uuid)
        return started["export_dir_id"]

    def when_finished(self, export_dir_ids, on_finished):
        """Call on_finished(results) once every export in export_dir_ids has finished.
        results: {export_dir_id: {"state": "completed" | "failed", "items": [...]}}"""
        self._jobs.put(("wait", (list(export_dir_ids), on_finished)))

    def close(self):
        evoto.export.off_completed(self._on_event)
        evoto.export.off_failed(self._on_event)
        evoto.export.unsubscribe()
        self._jobs.put(("stop", None))
        self._worker.join()

    # ---- SDK thread: only queue the event -----------------------------------------

    def _on_event(self, data):
        self._jobs.put(("event", data))

    # ---- background thread --------------------------------------------------------

    def _run(self):
        while True:
            try:
                kind, data = self._jobs.get(timeout=self._check_every_s)
            except queue.Empty:
                self._check_unfinished()   # no event for a while: ask Evoto in case one was missed
                continue
            if kind == "stop":
                return
            if kind == "event":
                self._results[data.get("export_dir_id")] = {"state": data.get("state"),
                                                            "items": data.get("items", [])}
            else:
                self._waiting.append(data)
            self._call_ready()

    def _check_unfinished(self):
        unfinished = {i for ids, _ in self._waiting for i in ids if i not in self._results}
        for export_dir_id in unfinished:
            for task in evoto.export.query(export_dir_id=export_dir_id, include_items=True).get("items", []):
                if task.get("state") in FINAL_STATES:
                    self._results[export_dir_id] = {"state": task["state"], "items": task.get("items", [])}
        self._call_ready()

    def _call_ready(self):
        still_waiting = []
        for export_dir_ids, on_finished in self._waiting:
            if all(i in self._results for i in export_dir_ids):
                try:
                    on_finished({i: self._results[i] for i in export_dir_ids})
                except Exception as e:   # keep the watcher alive
                    print("on_finished raised:", repr(e))
            else:
                still_waiting.append((export_dir_ids, on_finished))
        self._waiting = still_waiting


def delete_exported_images(results, timeout_s=600.0):
    """Delete the images that were exported successfully in every one of the given exports.
    An image with a failed result in any of them is kept so the export can be retried."""
    succeeded, failed = set(), set()
    for result in results.values():
        for item in result["items"]:
            if item.get("status") == ExportItemStatus.SUCCEEDED:
                succeeded.add(item.get("image_id"))
            else:
                failed.add(item.get("image_id"))
    report = {"deleted": [], "still_present": [], "kept_failed": sorted(failed)}
    to_delete = sorted(succeeded - failed)
    if to_delete:
        try:
            report.update(delete_images_and_cache(to_delete, timeout_s=timeout_s))
        except DeleteTimeout as e:
            report["error"] = f"delete not confirmed in time: {e} (started={e.started})"
    return report
```

### Example 8: one preset, exported into one folder

```python
"""One preset, one start_with_custom call: the files go into one folder.
The images are deleted from Evoto after the export has finished."""
import threading

import evoto
from export_watcher import ExportWatcher, delete_exported_images

PROJECT_ID = 1060200
IMAGE_IDS = [4401, 4402, 4403]
EXPORT_ROOT = "/Users/me/Exports"

done = threading.Event()


def on_finished(results):
    # Runs on the watcher's background thread after the export has finished.
    for export_dir_id, result in results.items():
        print(f"export {export_dir_id}: {result['state']}, {len(result['items'])} results")
    print(delete_exported_images(results))
    done.set()


evoto.connect()
watcher = ExportWatcher()
try:
    export_dir_id = watcher.start(PROJECT_ID, f"{EXPORT_ROOT}/job-001", ["7991119"], IMAGE_IDS)
    watcher.when_finished([export_dir_id], on_finished)
    # A plugin would keep running and do other work here. This example just waits.
    if not done.wait(3600):
        print("the export has not finished after an hour")
finally:
    watcher.close()
    evoto.shutdown()
```

### Example 9: several presets in one call, all exported into the same folder

The only difference from example 8 is the `start` line: `preset_suit_ids` lists two presets.

```python
"""Several presets in one start_with_custom call: one export, all files in one folder.
The images are deleted from Evoto after the export has finished."""
import threading

import evoto
from export_watcher import ExportWatcher, delete_exported_images

PROJECT_ID = 1060200
IMAGE_IDS = [4401, 4402, 4403]
EXPORT_ROOT = "/Users/me/Exports"

done = threading.Event()


def on_finished(results):
    # Runs on the watcher's background thread after the export has finished.
    for export_dir_id, result in results.items():
        print(f"export {export_dir_id}: {result['state']}, {len(result['items'])} results")
    print(delete_exported_images(results))
    done.set()


evoto.connect()
watcher = ExportWatcher()
try:
    # One export: each image is exported once per preset, all into job-002.
    export_dir_id = watcher.start(PROJECT_ID, f"{EXPORT_ROOT}/job-002", ["7991119", "7947850"], IMAGE_IDS)
    watcher.when_finished([export_dir_id], on_finished)
    # A plugin would keep running and do other work here. This example just waits.
    if not done.wait(3600):
        print("the export has not finished after an hour")
finally:
    watcher.close()
    evoto.shutdown()
```

### Example 10: one call per preset, exported into different folders

```python
"""One start_with_custom call per preset: one export and one folder per preset.
The images are deleted from Evoto after all of these exports have finished."""
import threading

import evoto
from export_watcher import ExportWatcher, delete_exported_images

PROJECT_ID = 1060200
IMAGE_IDS = [4401, 4402, 4403]
EXPORT_ROOT = "/Users/me/Exports"

done = threading.Event()


def on_finished(results):
    # Runs on the watcher's background thread after all the exports have finished.
    for export_dir_id, result in results.items():
        print(f"export {export_dir_id}: {result['state']}, {len(result['items'])} results")
    print(delete_exported_images(results))
    done.set()


evoto.connect()
watcher = ExportWatcher()
try:
    folders = {"clean-minimal": "7991119", "silk": "7947850"}   # folder name -> preset
    export_dir_ids = [watcher.start(PROJECT_ID, f"{EXPORT_ROOT}/job-003/{name}", [preset], IMAGE_IDS)
                      for name, preset in folders.items()]
    watcher.when_finished(export_dir_ids, on_finished)
    # A plugin would keep running and do other work here. This example just waits.
    if not done.wait(3600):
        print("the exports have not finished after an hour")
finally:
    watcher.close()
    evoto.shutdown()
```

If the second `start` raises an error, `when_finished` is never called: the first export, already started, still finishes, but the images are not deleted.

### What to expect

- With 2 images per example and 2 presets in examples 9 and 10:
    - Example 8: 2 files in `job-001`; the 2 images are deleted once the export has finished.
    - Example 9: a single export, 4 files in `job-002` (`A03_30_0.jpg`, `A03_30_0_(2).jpg`, `A04_17_0.jpg`, `A04_17_0_(2).jpg`) and 4 export results; the 2 images are deleted once the export has finished.
    - Example 10: two exports, 2 files each in `job-003/clean-minimal` and `job-003/silk`, with the original file names; once both exports have finished, `on_finished` is called once and the 2 images are deleted.
- `start` returns once Evoto has accepted the export request. If presets need to be downloaded first this can take a while, and the calling thread waits until then.
- Problems with the parameters, such as an export folder that cannot be written to, are reported by `start` (`ApiError`) and all images are kept.
- Waiting and deleting run on `ExportWatcher`'s background thread. They do not block your main thread or the SDK's handling of other events, and your main thread can keep calling the SDK while images are being deleted.
- `on_finished` is called on the background thread. If your plugin has a user interface (for example PyQt), do not update widgets directly in `on_finished`; pass the result to the UI thread with a signal.
