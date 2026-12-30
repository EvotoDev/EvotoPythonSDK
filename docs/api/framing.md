# `evoto.framing`

Use `evoto.framing` to run the host's standalone local shot-framing detector
over library images. Every analyzed image is classified into one of four
buckets: `full_body`, `partial_body`, `close_up` or `unassigned`.

This detector runs locally without network requests or credits, does not need
an AI culling run, does not write to the culling tables, and returns results
directly to the plugin rather than persisting them.

```python
import evoto
from evoto.core.api_fields import FramingField, FramingTypeValue

evoto.connect()

# 1. Prepare the framing model. Asynchronous, mirrors evoto.face.
evoto.framing.wait_for_model()

# 2. Start a detect task. Returns immediately with a task ID.
started = evoto.framing.detect(image_ids=[101, 202, 303])
task_id = started[FramingField.TASK_ID]

# 3. Follow it, then read the final state.
final = evoto.framing.wait_for_detect(
    task_id,
    on_progress=lambda d: print(d[FramingField.COMPLETED_COUNT], "/", d[FramingField.TOTAL]),
)
print(final[FramingField.STATUS], final[FramingField.FRAMING_COUNTS])

# 4. Read per-image outcomes.
for row in final[FramingField.RESULTS]:
    print(row[FramingField.IMAGE_ID], row[FramingField.STATUS], row.get(FramingField.FRAMING))

full_body_ids = [
    row[FramingField.IMAGE_ID]
    for row in final[FramingField.RESULTS]
    if row.get(FramingField.FRAMING) == FramingTypeValue.FULL_BODY
]
```

Steps 2 and 3 collapse into `detect_and_wait()` when the calling thread has
nothing else to do, but a UI plugin should keep them apart and drive the UI
from the events instead of blocking.

To handle images one by one as they come in, rather than in a batch at the end,
pass `on_image`:

```python
def show(row):
    print(row[FramingField.IMAGE_ID], row[FramingField.STATUS], row.get(FramingField.FRAMING))

evoto.framing.wait_for_detect(task_id, on_image=show)
```

`on_image` receives one `FramingImageResult` per image the moment that image is
classified - the same row that later shows up in the task's `results`.

## Model lifecycle

Preparing the model is separate from detection, and the local pose and face-box
models stay resident in the host process until `unload_model()` is called.

`load_model()` returns as soon as the host accepts the request; it does not
wait for preparation to finish. Track the outcome in one of three ways:

- listen to `framing.model.loaded` / `framing.model.failed`
- poll `model_status()` or `is_model_ready()`
- call `wait_for_model()`, which triggers preparation and blocks until ready

`wait_for_model()` is the convenient choice for scripts. It subscribes before
issuing the request, so a fast completion cannot be missed, and it returns
immediately when the model is already ready.

`load_model()` is idempotent. Calling it when the same folder is already
prepared returns `accepted=False` with `status="ready"`. Calling it while
another load is in flight also returns `accepted=False`.

`unload_model()` releases the model lease and frees the local detector memory
when no framing session is active. The host rejects it with a 409 error while a
load or detect task is running.

`load_model()`, `model_status()` and `unload_model()` return the same four
state fields. The two calls that change the model also return `accepted`.

| Field | Python type | Meaning |
| --- | --- | --- |
| `status` | `str` | Model state at reply time, one of `unloaded`, `loading`, `ready` or `failed`. |
| `ready` | `bool` | True when `status == "ready"`. |
| `model_folder` | `str` | Resource path of the last load attempt. Empty while unloaded. |
| `error_message` | `str` | Load failure reason. Always present and empty when there is no error. |
| `accepted` | `bool` | True if this call started a load or released a lease. Absent from `model_status()`. |

After `unload_model()`, both `model_folder` and `error_message` are empty
strings, even if the model was already unloaded.

Omit `model_folder` in production - the host falls back to its own model
resource path, and it knows whether those resources are a plain directory or a
packed bundle. Pass it explicitly only to point at custom resources during
development.

## Detecting shot framing

Choose the images either by `image_ids` or by project:

```python
# Explicit IDs, may span multiple projects.
evoto.framing.detect(image_ids=[101, 202])

# Every non-deleted image of a project.
evoto.framing.detect(project_id=7)

# The project currently open in the host UI.
evoto.framing.detect(use_current_project=True)

# Prefer the active project and fall back to project 7 when none is open.
evoto.framing.detect(use_current_project=True, project_id=7)
```

For both `detect()` and `detect_and_wait()`, the host first uses explicit
image IDs. If `image_ids` is omitted or empty, `use_current_project=True`
selects the active project when available. Otherwise the host uses
`project_id`. If none of these identifies a target, the host returns
`ApiError` 400. An active project with zero images is still an active project.

`detect()` does not wait. It returns `task_id`, `project_id`, `accepted`, `status` and
`requested_count` as soon as the host queues the task, and the actual work
happens in the background. When the request resolves to zero images you get
`accepted=False` and `status="completed"` right away, and no events follow.

By default the model is prepared on demand when it is not ready yet. Pass
`auto_load_model=False` to fail fast with a 412 error instead, which is useful
when you want to control load timing yourself. Note that an on-demand load
happens *inside* the task, so its cost counts towards the task rather than
towards the `detect()` call.

### One task at a time

Only one framing detect task exists at any moment - it makes no difference
whether it was started from an ID list or from a project. A second `detect()`
while one is running is rejected with a 409 error whose message names the
running `task_id`, so you can decide whether to wait for it or cancel it:

```python
from evoto.core._internal.exceptions import ApiError

try:
    started = evoto.framing.detect(project_id=7)
except ApiError as exc:
    print("busy:", exc)                    # message contains the running task_id
    running = evoto.framing.detect_status()  # omit task_id to get the running one
    print(running[FramingField.PROGRESS], "% done")
```

### Tracking a task

Three ways, all keyed by `task_id`:

- **Events** - `framing.detect.progress` per image, then exactly one of
  `framing.detect.completed`, `framing.detect.failed` or
  `framing.detect.canceled`. The terminal event is how you know the whole batch
  is done. Each progress payload carries that image's full result under
  `result` alongside running `framing_counts`, so you can consume outcomes as
  they are produced rather than waiting for the end.
- **Polling** - `detect_status(task_id)` returns a snapshot without waiting.
  Omit `task_id` to query the running task or the most recent task if idle.
- **Blocking** - `wait_for_detect(task_id)` returns the final state. It
  subscribes before checking status, so a task that ends during startup is not
  missed, and it raises `RuntimeError` only on a task-level failure.

Task snapshots outlive the task, so you can query one after it finished. The
host keeps the 16 most recent.

### Task status fields

`detect_status()` always returns the first 13 fields below. Only
`error_message` and `results` are conditional.

| Field | Python type | Meaning |
| --- | --- | --- |
| `task_id` | `str` | ID returned by `detect()`. |
| `project_id` | `int` | Project ID, or `-1` for an explicit list of image IDs. |
| `status` | `str` | `running`, `completed`, `failed` or `canceled`. |
| `success` | `bool` | True only when `status == "completed"`. Check `failed_count` for individual image failures. |
| `requested_count` | `int` | Number of images resolved from the request. Equal to `total`. |
| `total` | `int` | Number of images the task will process. |
| `completed_count` | `int` | Images processed so far, equal to `success_count + failed_count`. |
| `success_count` | `int` | Images classified successfully, including `unassigned`. |
| `failed_count` | `int` | Images that could not be classified. |
| `progress` | `int` | Percentage complete from 0 to 100. |
| `framing_counts` | `FramingCounts` | Image counts by framing bucket. |
| `cancel_requested` | `bool` | Whether the host accepted a cancellation request. |
| `elapsed_ms` | `int` | Elapsed time in milliseconds. |
| `error_message` | `str` | Included only when the task has a non-empty failure message. |
| `results` | `list[FramingImageResult]` | Included only with `include_results=True`. Contains rows processed so far. |

### Cancelling

`cancel_detect()` stops the running task cleanly on the next wait slice or
image boundary. Everything already classified is kept and stays readable
through `detect_status(task_id, include_results=True)`.

```python
evoto.framing.cancel_detect()            # or cancel_detect(task_id)
final = evoto.framing.wait_for_detect(task_id)
assert final[FramingField.STATUS] == "canceled"
print("kept", final[FramingField.COMPLETED_COUNT], "of", final[FramingField.TOTAL])
```

A cancelled task is not an error: `wait_for_detect()` returns normally with
`status="canceled"` and the partial results. `cancel_detect()` on an
already-finished task returns `accepted=False`, which is also not an error.

## Reading the results

Each row in `results` describes one image and carries `image_id`,
`project_id`, `absolute_path` and `status`. There are only two outcomes:

| `status` | Meaning |
| --- | --- |
| `success` | Classification ran. `framing` and `elapsed_ms` are present. |
| `failed` | The image was not classified. `reason` says why. |

`failed` covers every way one image can go wrong, and `reason` distinguishes
them: `file_not_found` when the original is gone, `path_empty` when the library
row has no path, and `detect_failed` when the detector itself failed or timed
out, in which case `error_message` carries the detail. **A failed image never
stops the task** - it is recorded, skipped, and the task moves to the next
image. That is why a task can finish with `status="completed"` while
`failed_count` is non-zero.

The two status values are the shared batch constants
`evoto.core.api_fields.BatchItemStatus.SUCCESS` and `.FAILED`; the reasons are
in `evoto.core.api_fields.FramingFailReasonValue`.

### Framing buckets

Every `success` row reports one `framing` value from
`evoto.core.api_fields.FramingTypeValue`:

| `framing` | Meaning |
| --- | --- |
| `full_body` | At least one person is framed from head to foot (including seated full-body poses). |
| `partial_body` | Framed wider than head-and-shoulders without showing the complete body. |
| `close_up` | Tight portrait framed around the face or head-and-shoulders. |
| `unassigned` | Cleanly analyzed, but no recognizable person was found (for example landscapes or still-life shots). |

An image with `status="success"` and `framing="unassigned"` is a **successful**
classification that simply found nobody. Do not treat it as a failure.

In group photos with multiple people, the widest framing among the subjects
wins (`full_body` > `partial_body` > `close_up`).

The task snapshot and every `framing.detect.progress` event also include
`framing_counts` (`{"full_body": n, "partial_body": n, "close_up": n, "unassigned": n}`),
giving you live distribution totals without scanning `results`.

## Events

| Event | Fires when |
| --- | --- |
| `framing.model.loading` | A model preparation task has started |
| `framing.model.loaded` | The framing model became ready |
| `framing.model.failed` | Model preparation failed; payload has `error_message` |
| `framing.detect.started` | A detect task started; payload has `total` |
| `framing.detect.progress` | One image finished; payload has that image's `result` plus `image_id`, `framing_counts`, `progress`, `completed_count`, `success_count`, `failed_count`, `total` |
| `framing.detect.completed` | Every image was processed; payload is the full task state including `results` and `framing_counts` |
| `framing.detect.failed` | The task failed as a whole, e.g. the host image engine was unavailable |
| `framing.detect.canceled` | The task was stopped by `cancel_detect()`; payload holds the partial `results` |

`framing.detect.completed`, `framing.detect.failed` and
`framing.detect.canceled` are terminal and mutually exclusive: exactly one
fires per task. Waiting for one of the three is how you learn that detection is
really over.

Every `framing.detect.*` payload carries the same `task_id` that `detect()`
returns, so a listener can tell tasks apart.

Subscribe with `evoto.on("framing.detect.progress", handler)` or with the
convenience helpers below.

::: evoto.framing.FramingAPI
    options:
      heading_level: 2
      show_root_heading: true
      show_root_toc_entry: true

## Payload Shapes

::: evoto.framing.FramingModelState
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.framing.FramingTaskState
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.framing.FramingImageResult
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.framing.FramingCounts
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

## Field Constants

::: evoto.core.api_fields.FramingField
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.core.api_fields.FramingModelStatusValue
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.core.api_fields.FramingTypeValue
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.core.api_fields.FramingFailReasonValue
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true

::: evoto.core.api_fields.FramingTaskStateValue
    options:
      heading_level: 3
      show_root_heading: true
      show_root_toc_entry: true
