"""Standalone local shot-framing detection helpers.

Classifies library images into shot-framing buckets - ``full_body``,
``partial_body``, ``close_up`` or ``unassigned`` (when no person is detected) -
using the host's local pose and face-box models without network calls.

Both halves of the workflow are asynchronous and mirror :mod:`evoto.face`.
Preparing the model is a separate step from detection, and the model stays
resident in the host process until :meth:`FramingAPI.unload_model` is called.
Detection itself is a task: :meth:`FramingAPI.detect` returns a ``task_id``
right away, progress and completion arrive as events, and the task can be
polled with :meth:`FramingAPI.detect_status` or stopped with
:meth:`FramingAPI.cancel_detect`. Only one framing detect task runs at a time.
"""

from __future__ import annotations

import threading
from typing import Callable, TypedDict

from .core.api_commands import FramingCmd
from .core.api_fields import (
    FramingField,
    FramingModelStatusValue,
    FramingTaskStateValue,
)


class FramingModelState(TypedDict, total=False):
    """Model state returned by load_model(), model_status() and unload_model()."""

    status: str
    """``unloaded``, ``loading``, ``ready`` or ``failed``; the constants live in
    ``evoto.core.api_fields.FramingModelStatusValue``."""

    ready: bool
    """True only while ``status`` is ``ready``, which is when ``detect()`` can
    run without an on-demand load."""

    model_folder: str
    """Resource path of the last load attempt. Empty while unloaded."""

    error_message: str
    """Load failure reason. Always present and empty when there is no error."""

    accepted: bool
    """Whether this specific call started a new load task or released an active
    model lease. Present in ``load_model()`` and ``unload_model()`` replies,
    absent from ``model_status()``."""


class FramingCounts(TypedDict, total=False):
    """Per-bucket image counts accumulated by a framing detect task."""

    full_body: int
    """Images where at least one person is framed from head to foot."""

    partial_body: int
    """Images framed wider than head-and-shoulders without showing the full
    body."""

    close_up: int
    """Tight portraits framed around the face or head-and-shoulders."""

    unassigned: int
    """Successfully analyzed images with no recognizable person in the frame."""


class FramingImageResult(TypedDict, total=False):
    """Framing outcome for a single image.

    ``status`` is ``success`` or ``failed``. A ``success`` row with
    ``framing == "unassigned"`` means the image was decoded and analyzed cleanly
    but contained no recognizable person (for example, a landscape or still-life
    shot).
    """

    image_id: int
    """Library image this row describes."""

    project_id: int
    """Project the image belongs to. Rows in one task may span several projects
    when ``detect()`` was called with an explicit ``image_ids`` list."""

    absolute_path: str
    """Path of the original file that was read."""

    status: str
    """``success`` or ``failed`` - the shared batch constants
    ``evoto.core.api_fields.BatchItemStatus.SUCCESS`` and ``.FAILED``."""

    reason: str
    """Why this image failed: ``file_not_found``, ``path_empty`` or
    ``detect_failed``. Present only when ``status`` is ``failed``; the constants
    live in ``evoto.core.api_fields.FramingFailReasonValue``."""

    error_message: str
    """Detector error detail. Present only when ``reason`` is
    ``detect_failed``."""

    framing: str
    """``full_body``, ``partial_body``, ``close_up`` or ``unassigned``. Present
    only when ``status`` is ``success``; the constants live in
    ``evoto.core.api_fields.FramingTypeValue``."""

    elapsed_ms: int
    """Milliseconds spent classifying this one image. Present only when
    ``status`` is ``success``."""


class FramingTaskState(TypedDict, total=False):
    """Progress, distribution counts, and results of one framing detect task.

    Returned by :meth:`FramingAPI.detect_status` and carried by the terminal
    ``framing.detect.*`` events. ``results`` is only present when explicitly
    requested or in terminal ``completed`` / ``canceled`` events, since a large
    project produces thousands of rows.
    """

    task_id: str
    """Identifier returned by ``detect()``. Every ``framing.detect.*`` event
    carries the same value, so a listener can tell tasks apart."""

    project_id: int
    """Project the task was started for, or ``-1`` when it was started from an
    explicit ``image_ids`` list."""

    status: str
    """``running``, ``completed``, ``failed`` or ``canceled``; the constants
    live in ``evoto.core.api_fields.FramingTaskStateValue``. ``completed`` only
    means every image was processed - some of them may have failed."""

    success: bool
    """True when the task itself ran to the end, which is ``status ==
    "completed"``. Independent of whether individual images failed, so check
    ``failed_count`` as well."""

    total: int
    """Number of images the task will actually process."""

    requested_count: int
    """Number of images resolved from the request. Always equal to ``total``."""

    completed_count: int
    """Images processed so far, i.e. ``success_count + failed_count``."""

    success_count: int
    """Images that were classified successfully, counting ``unassigned``
    photos."""

    failed_count: int
    """Images that could not be classified. Non-zero is compatible with
    ``status == "completed"``, because one failed image never stops the task."""

    progress: int
    """Percent complete, ``0`` to ``100``, as an integer."""

    framing_counts: FramingCounts
    """Accumulated image counts per framing bucket."""

    cancel_requested: bool
    """True once ``cancel_detect()`` has been accepted. The task keeps running
    until the current image finishes, so this can be True while ``status`` is
    still ``running``."""

    elapsed_ms: int
    """Milliseconds since the task started, frozen once it reaches a terminal
    status."""

    error_message: str
    """Task-level failure reason. Omitted when the message is empty."""

    results: list[FramingImageResult]
    """One row per processed image, including partial results for a canceled
    task. Present only when explicitly requested with
    ``detect_status(include_results=True)`` or carried by a terminal event."""


class FramingAPI:
    """Load the framing detect model and run shot-framing classification on library images."""

    def __init__(self, client):
        self._client = client

    # ------------------------------------------------------------------
    # Model lifecycle
    # ------------------------------------------------------------------

    def load_model(
        self,
        *,
        model_folder: str | None = None,
        timeout: float = 30.0,
    ) -> FramingModelState:
        """Request an asynchronous framing model preparation.

        Returns as soon as the host accepts the request - it does not wait for
        preparation to finish. Track the outcome through the
        ``framing.model.loaded`` / ``framing.model.failed`` events, by polling
        :meth:`model_status`, or by calling :meth:`wait_for_model`.

        Calling this while the model is already ready from the same folder is a
        no-op and returns ``accepted=False`` with ``status="ready"``. Calling it
        while another load is in flight also returns ``accepted=False``.

        Args:
            model_folder: Resource path holding the detection model. Omit to
                use the host's own resource path, which is what production
                plugins want.
            timeout: RPC timeout in seconds for the acceptance reply only.

        Returns:
            A :class:`FramingModelState` with ``status``, ``ready`` and
            ``model_folder`` at reply time. ``accepted`` indicates whether
            this call started a load task. ``error_message`` is always
            present and is empty when there is no error.
        """
        payload: dict = {}
        if model_folder is not None:
            payload[FramingField.MODEL_FOLDER] = model_folder
        return self._client.call(FramingCmd.LOAD_MODEL, payload, timeout)

    def model_status(self, *, timeout: float = 10.0) -> FramingModelState:
        """Return the current framing model state.

        Never blocks on the host side, so it stays responsive even while a
        detect task is running.

        Args:
            timeout: RPC timeout in seconds.

        Returns:
            Payload with ``status`` (one of
            :class:`evoto.core.api_fields.FramingModelStatusValue`), ``ready``,
            ``model_folder`` and ``error_message``. The folder is empty while
            unloaded. The error message is empty when there is no error.
        """
        return self._client.call(FramingCmd.MODEL_STATUS, {}, timeout)

    def is_model_ready(self, *, timeout: float = 10.0) -> bool:
        """Return True when the framing model is ready to serve :meth:`detect`.

        Args:
            timeout: RPC timeout in seconds.

        Returns:
            The ``ready`` flag of :meth:`model_status`, so False covers
            ``unloaded``, ``loading`` and ``failed`` alike.
        """
        return bool(self.model_status(timeout=timeout).get(FramingField.READY, False))

    def unload_model(self, *, timeout: float = 30.0) -> FramingModelState:
        """Release the local framing model and free its memory.

        The host rejects this with a 409 error while a load or detect task is
        running.

        Args:
            timeout: RPC timeout in seconds.

        Returns:
            A :class:`FramingModelState` with ``status`` back to ``unloaded``,
            ``ready`` False and ``accepted`` True when an active model lease
            was released. Both ``model_folder`` and ``error_message`` are
            empty strings, including on repeated unloads.
        """
        return self._client.call(FramingCmd.UNLOAD_MODEL, {}, timeout)

    def wait_for_model(
        self,
        *,
        model_folder: str | None = None,
        timeout: float = 300.0,
    ) -> FramingModelState:
        """Prepare the framing model if needed and block until it is ready.

        Subscribes to ``framing.model.loaded`` / ``framing.model.failed`` before
        issuing the load request, so a fast completion cannot slip through
        between the request and the subscription.

        Args:
            model_folder: Model resource path. Omit to use the host default.
            timeout: Maximum seconds to wait for the model to become ready.

        Returns:
            A :class:`FramingModelState` with ``status`` ``ready`` and ``ready``
            True, since any other outcome raises instead of returning.

        Raises:
            RuntimeError: If the host reports that preparing the model failed.
            TimeoutError: If *timeout* is exceeded.
        """
        done = threading.Event()
        result_box: list[dict] = []
        error_box: list[dict] = []

        def _on_loaded(data: dict) -> None:
            result_box.append(data)
            done.set()

        def _on_failed(data: dict) -> None:
            error_box.append(data)
            done.set()

        self._client.on(FramingCmd.MODEL_LOADED, _on_loaded)
        self._client.on(FramingCmd.MODEL_FAILED, _on_failed)
        try:
            accepted = self.load_model(model_folder=model_folder)
            if accepted.get(FramingField.READY, False):
                return accepted
            if accepted.get(FramingField.STATUS) == FramingModelStatusValue.FAILED:
                raise RuntimeError(
                    "Framing model load failed: "
                    f"{accepted.get(FramingField.ERROR_MESSAGE, 'unknown error')}"
                )
            if not done.wait(timeout):
                raise TimeoutError(f"Framing model load timed out after {timeout}s")
        finally:
            self._client.off(FramingCmd.MODEL_LOADED, _on_loaded)
            self._client.off(FramingCmd.MODEL_FAILED, _on_failed)

        if error_box:
            payload = error_box[0]
            raise RuntimeError(
                "Framing model load failed: "
                f"{payload.get(FramingField.ERROR_MESSAGE, 'unknown error')}"
            )
        return result_box[0]

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def detect(
        self,
        *,
        image_ids: list[int] | None = None,
        project_id: int | None = None,
        use_current_project: bool = False,
        auto_load_model: bool = True,
        timeout: float = 30.0,
    ) -> FramingTaskState:
        """Start a framing detect task and return immediately with its ``task_id``.

        The host prioritizes explicit image IDs, then the current project
        if requested, then ``project_id``. Image IDs may span multiple projects.

        This does **not** wait for detection to finish. Track the task in any
        of three ways: subscribe to ``framing.detect.progress`` and
        ``framing.detect.completed`` via :meth:`on_detect_progress` /
        :meth:`on_detect_completed`, poll :meth:`detect_status` with the
        returned ``task_id``, or call :meth:`wait_for_detect` to block until
        the task ends. :meth:`cancel_detect` stops it early.

        Only one framing detect task runs at a time, no matter whether it was
        started from an ID list or from a project. A second call while one is
        running is rejected with a 409 error that names the running ``task_id``.

        Args:
            image_ids: Image IDs to classify. Takes priority over the project
                arguments.
            project_id: Classify every non-deleted image of this project.
                Also serves as the fallback when no project is active.
            use_current_project: Prefer the active project over ``project_id``.
                If none is active and no image IDs or fallback are supplied,
                the host returns a 400 error.
            auto_load_model: Prepare the model on demand when it is not ready.
                Pass False to fail fast with a 412 error instead. Note the
                on-demand load happens inside the task, so any preparation cost
                counts towards the task, not towards this call.
            timeout: RPC timeout in seconds for the acceptance reply only.

        Returns:
            Payload with ``task_id``, ``accepted``, ``project_id``, ``status``
            and ``requested_count``. ``accepted`` is False when the request
            resolved to zero images, in which case ``status`` is already
            ``completed`` and no events will follow.

        Raises:
            evoto.core._internal.exceptions.ApiError: If the host rejects the
                request, for example when the model is not ready and
                ``auto_load_model`` is False, or when another framing detect
                task is already running.
        """
        payload: dict = {
            FramingField.AUTO_LOAD_MODEL: auto_load_model,
        }
        if image_ids is not None:
            payload[FramingField.IMAGE_IDS] = image_ids
        if use_current_project:
            payload[FramingField.USE_CURRENT_PROJECT] = True
        if project_id is not None:
            payload[FramingField.PROJECT_ID] = project_id
        return self._client.call(FramingCmd.DETECT, payload, timeout)

    def detect_status(
        self,
        task_id: str | None = None,
        *,
        include_results: bool = False,
        timeout: float = 10.0,
    ) -> FramingTaskState:
        """Return the overall state and bucket counts of a framing detect task.

        Answers "is it done, how far along, and how many images landed in each
        framing bucket" without waiting. Stays responsive while detection is
        running.

        Args:
            task_id: Task to query. Omit to query the task the host is running
                right now, or the most recent one if none is running.
            include_results: Also return the per-image rows classified so far.
                Off by default because a large project yields thousands of rows.
            timeout: RPC timeout in seconds.

        Returns:
            A :class:`FramingTaskState` with ``task_id``, ``project_id`` (-1 for
            explicit image IDs), ``status`` and ``success``. Only ``completed``
            sets ``success`` to True, even if some images failed.
            ``requested_count`` equals ``total``. Progress fields include
            ``completed_count``, ``success_count``, ``failed_count``, ``progress``,
            ``framing_counts``, ``cancel_requested`` and ``elapsed_ms``.
            ``error_message`` appears only for a non-empty task error.
            ``results`` appears only when ``include_results=True``.

        Raises:
            evoto.core._internal.exceptions.ApiError: 404 when ``task_id`` is
                unknown, or when no framing detect task has ever been started.
        """
        payload: dict = {FramingField.INCLUDE_RESULTS: include_results}
        if task_id is not None:
            payload[FramingField.TASK_ID] = task_id
        return self._client.call(FramingCmd.DETECT_STATUS, payload, timeout)

    def cancel_detect(
        self,
        task_id: str | None = None,
        *,
        timeout: float = 10.0,
    ) -> FramingTaskState:
        """Ask the running framing detect task to stop.

        The image currently being classified finishes or exits on the next wait
        slice, so the task stops cleanly without losing partial work. Results
        for images already classified are kept and remain readable through
        :meth:`detect_status`. The task ends with a ``framing.detect.canceled``
        event and final status ``canceled``.

        Args:
            task_id: Task to cancel. Omit to cancel whatever is running.
            timeout: RPC timeout in seconds.

        Returns:
            Payload with ``task_id``, ``accepted`` and ``status``. ``accepted``
            is False when the task had already finished, which is not an error.

        Raises:
            evoto.core._internal.exceptions.ApiError: 404 when ``task_id`` is
                unknown, or when no framing detect task has ever been started.
        """
        payload: dict = {}
        if task_id is not None:
            payload[FramingField.TASK_ID] = task_id
        return self._client.call(FramingCmd.CANCEL_DETECT, payload, timeout)

    def wait_for_detect(
        self,
        task_id: str,
        *,
        include_results: bool = True,
        on_image: Callable[[FramingImageResult], None] | None = None,
        on_progress: Callable[[dict], None] | None = None,
        timeout: float = 3600.0,
    ) -> FramingTaskState:
        """Block until the given framing task ends, then return its final state.

        Waits for the task's terminal event - ``completed``, ``failed`` or
        ``canceled``. A cancelled task is *not* an error here: it returns
        normally with ``status="canceled"`` and whatever results it managed to
        produce, so partial work is never lost.

        Subscribes before checking the current status, so a task that finishes
        while this method is starting up cannot be missed.

        Args:
            task_id: Task returned by :meth:`detect`.
            include_results: Fetch the per-image rows for the returned state.
            on_image: Optional callback invoked with each image's
                :class:`FramingImageResult` the moment that image is classified,
                so results can be consumed while the task is still running. Only
                rows of *this* task are delivered. Runs on the SDK event thread,
                so keep it cheap.
            on_progress: Optional callback invoked with the raw
                ``framing.detect.progress`` payload, which also carries the
                running counters and ``framing_counts``.
            timeout: Maximum seconds to wait. Detection cost scales with image
                count, so raise this for large projects.

        Returns:
            The :class:`FramingTaskState` in its terminal form, so ``status`` is
            ``completed`` or ``canceled`` - a whole-task failure raises instead.
            A ``canceled`` task still carries everything classified before the
            stop.

        Raises:
            RuntimeError: If the task failed as a whole, for example because
                the host image engine was unavailable. Per-image failures do not
                raise; they are reported as failed rows inside ``results``.
            TimeoutError: If *timeout* is exceeded. The task keeps running on
                the host; use :meth:`cancel_detect` to stop it.
        """
        done = threading.Event()

        def _on_terminal(data: dict) -> None:
            if data.get(FramingField.TASK_ID) == task_id:
                done.set()

        def _on_image_progress(data: dict) -> None:
            if data.get(FramingField.TASK_ID) != task_id:
                return
            row = data.get(FramingField.RESULT)
            if row is not None and on_image is not None:
                on_image(row)

        self._client.on(FramingCmd.DETECT_COMPLETED, _on_terminal)
        self._client.on(FramingCmd.DETECT_FAILED, _on_terminal)
        self._client.on(FramingCmd.DETECT_CANCELED, _on_terminal)
        if on_image is not None:
            self._client.on(FramingCmd.DETECT_PROGRESS, _on_image_progress)
        if on_progress is not None:
            self._client.on(FramingCmd.DETECT_PROGRESS, on_progress)
        try:
            current = self.detect_status(task_id, include_results=False)
            if current.get(FramingField.STATUS) != FramingTaskStateValue.RUNNING:
                done.set()
            if not done.wait(timeout):
                raise TimeoutError(
                    f"Framing detect task {task_id} did not finish within {timeout}s"
                )
        finally:
            self._client.off(FramingCmd.DETECT_COMPLETED, _on_terminal)
            self._client.off(FramingCmd.DETECT_FAILED, _on_terminal)
            self._client.off(FramingCmd.DETECT_CANCELED, _on_terminal)
            if on_image is not None:
                self._client.off(FramingCmd.DETECT_PROGRESS, _on_image_progress)
            if on_progress is not None:
                self._client.off(FramingCmd.DETECT_PROGRESS, on_progress)

        final = self.detect_status(task_id, include_results=include_results)
        if final.get(FramingField.STATUS) == FramingTaskStateValue.FAILED:
            raise RuntimeError(
                "Framing detect task failed: "
                f"{final.get(FramingField.ERROR_MESSAGE, 'unknown error')}"
            )
        return final

    def detect_and_wait(
        self,
        *,
        image_ids: list[int] | None = None,
        project_id: int | None = None,
        use_current_project: bool = False,
        auto_load_model: bool = True,
        include_results: bool = True,
        on_image: Callable[[FramingImageResult], None] | None = None,
        on_progress: Callable[[dict], None] | None = None,
        timeout: float = 3600.0,
    ) -> FramingTaskState:
        """Start a framing detect task and block until it ends.

        Convenience wrapper over :meth:`detect` plus :meth:`wait_for_detect`
        for scripts that have nothing else to do while classifying. Prefer the
        two-step form in a UI plugin, where blocking the calling thread is not
        acceptable.

        Args:
            image_ids: Image IDs to classify. Takes priority over the project
                arguments.
            project_id: Classify every non-deleted image of this project.
                Also serves as the fallback when no project is active.
            use_current_project: Prefer the active project over ``project_id``.
            auto_load_model: Prepare the model on demand when it is not ready.
            include_results: Fetch the per-image rows for the returned state.
            on_image: Optional per-image :class:`FramingImageResult` callback,
                invoked as each image is classified.
            on_progress: Optional ``framing.detect.progress`` callback.
            timeout: Maximum seconds to wait for the task to finish.

        Returns:
            The final :class:`FramingTaskState`.

        Raises:
            RuntimeError: If the task failed as a whole.
            TimeoutError: If *timeout* is exceeded.
        """
        started = self.detect(
            image_ids=image_ids,
            project_id=project_id,
            use_current_project=use_current_project,
            auto_load_model=auto_load_model,
        )
        task_id = started.get(FramingField.TASK_ID, "")
        if not started.get(FramingField.ACCEPTED, False):
            return self.detect_status(task_id, include_results=include_results)
        return self.wait_for_detect(
            task_id,
            include_results=include_results,
            on_image=on_image,
            on_progress=on_progress,
            timeout=timeout,
        )

    # ------------------------------------------------------------------
    # Event helpers
    # ------------------------------------------------------------------

    def on_model_loaded(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.model.loaded``."""
        self._client.on(FramingCmd.MODEL_LOADED, callback)

    def on_model_failed(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.model.failed``."""
        self._client.on(FramingCmd.MODEL_FAILED, callback)

    def on_detect_started(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.detect.started``."""
        self._client.on(FramingCmd.DETECT_STARTED, callback)

    def on_detect_progress(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.detect.progress``.

        Fires once per image as soon as that image is classified. The payload's
        ``result`` field holds that image's :class:`FramingImageResult` - the
        exact row that will also appear in the task's final ``results`` - and
        ``framing_counts`` carries the running bucket totals.
        """
        self._client.on(FramingCmd.DETECT_PROGRESS, callback)

    def on_detect_completed(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.detect.completed``."""
        self._client.on(FramingCmd.DETECT_COMPLETED, callback)

    def on_detect_failed(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.detect.failed``."""
        self._client.on(FramingCmd.DETECT_FAILED, callback)

    def on_detect_canceled(self, callback: Callable[[dict], None]) -> None:
        """Subscribe to ``framing.detect.canceled``."""
        self._client.on(FramingCmd.DETECT_CANCELED, callback)
