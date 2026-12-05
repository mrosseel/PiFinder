#!/usr/bin/python
# -*- coding:utf-8 -*-
"""
The data packs in the UI (ADR 0040): the Tools > Data packs screen, and the
text that the No image screen of an object shows.

The pack service owns the packs. The app only reads the pack list, the
selection and the status file, and asks for a new selection through
data_packs.request_selection. Both screens read the status file at most once
per second.
"""

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

from PiFinder import data_packs, utils
from PiFinder.data_packs import Pack
from PiFinder.ui.base import UIModule
from PiFinder.ui.ui_utils import TextLayouterScroll, wrap_to_width

if TYPE_CHECKING:
    # At runtime PiFinder.i18n gettext-installs _ into builtins.
    def _(message: str) -> str: ...


# Seconds between two reads of the status file.
READ_INTERVAL = 1.0
# The file systems to report the free space of, in order. /nix/store is the
# card on the device. The others are for a desktop without Nix.
FREE_SPACE_PATHS = (Path("/nix/store"), Path(utils.data_dir), Path("/"))

GIB = 1024 * 1024 * 1024
MIB = 1024 * 1024

# The states in which the service works on a pack.
IN_PROGRESS = (
    data_packs.QUEUED,
    data_packs.ADOPTING,
    data_packs.CHECKING,
    data_packs.DOWNLOADING,
    data_packs.INSTALLING,
)

# The actions on a pack. The UI shows them through action_label.
DOWNLOAD = "download"
DELETE = "delete"
RETRY = "retry"
CANCEL = "cancel"


def pack_title(name: str) -> str:
    """The name of a pack for the user."""
    titles = {data_packs.CATALOG_IMAGES.name: _("Catalog images")}
    return titles.get(name, name)


def action_label(action: str) -> str:
    labels = {
        DOWNLOAD: _("Download"),
        DELETE: _("Delete"),
        RETRY: _("Retry"),
        CANCEL: _("Cancel"),
    }
    return labels[action]


def error_text(error: str) -> str:
    """The text of an error from the pack service."""
    errors = {
        "offline": _("offline"),
        "not in the cache": _("not in the cache"),
        "download failed": _("download failed"),
        "cannot check the store": _("cannot check the store"),
        "cannot set the profile": _("cannot set the profile"),
    }
    return errors.get(error, error)


def format_size(nbytes: int) -> str:
    """A size in GB with one decimal, for example "4.0 GB". Below 0.1 GB the
    size is in MB."""
    if nbytes >= GIB // 10:
        return f"{nbytes / GIB:.1f} GB"
    return f"{max(0, round(nbytes / MIB))} MB"


def download_percent(entry: Mapping[str, Any]) -> Optional[int]:
    """The percent done of a status entry. None when it has no total."""
    try:
        done = int(entry.get("done") or 0)
        total = int(entry.get("total") or 0)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    return max(0, min(100, done * 100 // total))


def needs_text(nbytes: int) -> str:
    return _("Needs {size}").format(size=format_size(nbytes))


def delete_question(nar_size: int) -> str:
    """The question before "Delete" deletes an installed pack."""
    # A no-break space keeps the number and the unit on one line.
    size = format_size(nar_size).replace(" ", "\u00a0")
    return _("Frees {size}. To use it again, download {size}.").format(size=size)


def stop_question() -> str:
    """The question before "Delete" stops a download."""
    return _("Stops the download.")


def no_image_lines(
    entry: Optional[Mapping[str, Any]], square: str, right: str
) -> List[str]:
    """The text of the image view of an object without an image. `entry` is
    the status of the catalog-images pack. `square` and `right` are the key
    glyphs."""
    if entry is not None and entry.get("state") in IN_PROGRESS:
        percent = download_percent(entry)
        if percent is None:
            return [_("Downloading")]
        return [_("Downloading {percent}%").format(percent=percent)]
    return [
        _("No image"),
        # TRANSLATORS: {square} and {right} are the key glyphs; the next
        # line is the name of the Data packs screen
        _("Hold {square} then {right}:").format(square=square, right=right),
        _("Data packs"),
    ]


@dataclass(frozen=True)
class PackView:
    """What the Data packs screen shows for one pack."""

    state: str
    # The actions that the user can choose. Empty: none.
    actions: Tuple[str, ...] = ()
    # The text above the actions when the user opens the pack.
    question: str = ""


def pack_view(
    pack: Pack,
    entry: Optional[Mapping[str, Any]],
    selected: bool,
    requested: Optional[bool],
    installed: bool,
    free: int,
) -> PackView:
    """The state text and the actions of a pack.

    entry: the status of the pack, or None.
    selected: the pack is on in the selection file.
    requested: the request that the service did not apply yet, or None.
    installed: the profile of the pack exists.
    free: the free bytes on the card.
    """
    state = entry.get("state") if entry is not None else None
    size = pack.nar_size
    if requested is False and (
        installed or state in IN_PROGRESS or state == data_packs.INSTALLED
    ):
        return PackView(_("Deleting"))
    if requested is True and not installed and state not in IN_PROGRESS:
        return PackView(_("Starting"), (DELETE, CANCEL), stop_question())
    if state == data_packs.REMOVING:
        return PackView(_("Deleting"))
    if entry is not None and state in IN_PROGRESS:
        percent = download_percent(entry)
        if percent is None:
            text = _("Starting")
        else:
            text = _("{percent}% of {size}").format(
                percent=percent, size=format_size(size)
            )
        question = delete_question(size) if installed else stop_question()
        return PackView(text, (DELETE, CANCEL), question)
    if entry is not None and state == data_packs.NEEDS_SPACE:
        try:
            needed = int(entry.get("total") or 0)
        except (TypeError, ValueError):
            needed = 0
        text = needs_text(needed or size)
        question = delete_question(size) if installed else text
        return PackView(text, (RETRY, DELETE, CANCEL), question)
    if entry is not None and state == data_packs.FAILED:
        error = str(entry.get("error") or "")
        if error:
            text = _("Failed: {error}").format(error=error_text(error))
        else:
            text = _("Failed")
        question = delete_question(size) if installed else text
        return PackView(text, (RETRY, DELETE, CANCEL), question)
    if state == data_packs.INSTALLED or installed:
        return PackView(_("Installed"), (DELETE, CANCEL), delete_question(size))
    if selected:
        return PackView(_("Starting"), (DELETE, CANCEL), stop_question())
    if free < size:
        return PackView(needs_text(size))
    return PackView(_("Not installed"), (DOWNLOAD,))


def free_space(paths: Sequence[Path] = FREE_SPACE_PATHS) -> int:
    """The free bytes for an unprivileged process on the first of `paths`
    that exists. 0 when none can be read."""
    for path in paths:
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        return st.f_bavail * st.f_frsize
    return 0


class StatusReader:
    """The status file of the pack service, read at most once per
    `interval` seconds."""

    def __init__(
        self,
        interval: float = READ_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.interval = interval
        self._clock = clock
        self._read_at: Optional[float] = None
        self._status: Dict[str, Dict[str, Any]] = {}

    def status(self) -> Dict[str, Dict[str, Any]]:
        now = self._clock()
        if self._read_at is None or now - self._read_at >= self.interval:
            self._status = data_packs.load_status(data_packs.STATUS_FILE)
            self._read_at = now
        return self._status

    def refresh(self) -> None:
        """Read the file again at the next call."""
        self._read_at = None


# The status for the No image screen. All object screens share it.
_image_status = StatusReader()


def catalog_images_status() -> Optional[Dict[str, Any]]:
    """The status entry of the catalog-images pack, or None."""
    return _image_status.status().get(data_packs.CATALOG_IMAGES.name)


@dataclass
class PackState:
    """The files of the pack service, as the Data packs screen read them."""

    packs: List[Pack] = field(default_factory=list)
    status: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    selection: Dict[str, bool] = field(default_factory=dict)
    requests: Dict[str, bool] = field(default_factory=dict)
    installed: Dict[str, bool] = field(default_factory=dict)
    free: int = 0

    def view(self, pack: Pack) -> PackView:
        return pack_view(
            pack,
            self.status.get(pack.name),
            bool(self.selection.get(pack.name)),
            self.requests.get(pack.name),
            self.installed.get(pack.name, False),
            self.free,
        )


def read_pack_state() -> PackState:
    pack_list = data_packs.load_pack_list(data_packs.PACK_LIST_FILE)
    return PackState(
        packs=list(pack_list.values()),
        status=data_packs.load_status(data_packs.STATUS_FILE),
        selection=data_packs.load_selection(data_packs.SELECTION_FILE),
        requests=data_packs.load_selection(data_packs.SELECTION_REQUEST_FILE),
        installed={
            name: data_packs.pack_root(name, pack_list, data_packs.PROFILE_DIR)
            is not None
            for name in pack_list
        },
        free=free_space(),
    )


def request_pack(name: str, on: bool) -> bool:
    """Ask the pack service to download or delete a pack."""
    return data_packs.request_selection(
        name,
        on,
        data_packs.SELECTION_REQUEST_FILE,
        data_packs.SELECTION_FILE,
    )


class UIDataPacks(UIModule):
    """
    Tools > Data packs: each pack with its size, the free space and its
    state. RIGHT on a pack downloads it, or opens its actions. Nothing
    downloads before the user chooses "Download". "Delete" first asks.

    Phases:
      list    - the packs
      actions - the question and the actions of one pack
    """

    __title__ = "DATA PACKS"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._state = PackState()
        self._read_at: Optional[float] = None
        self._index = 0
        self._phase = "list"
        self._action_pack: Optional[str] = None
        self._action_index = 0
        self._scrollers: Dict[Tuple[str, str], TextLayouterScroll] = {}

    def active(self):
        self._read_at = None

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------

    def _refresh(self) -> None:
        now = time.monotonic()
        if self._read_at is None or now - self._read_at >= READ_INTERVAL:
            self._state = read_pack_state()
            self._read_at = now
            if self._index >= len(self._state.packs):
                self._index = max(0, len(self._state.packs) - 1)

    def _pack(self, name: Optional[str]) -> Optional[Pack]:
        for pack in self._state.packs:
            if pack.name == name:
                return pack
        return None

    def _focused(self) -> Optional[Pack]:
        if not self._state.packs:
            return None
        return self._state.packs[self._index]

    def _request(self, name: str, on: bool) -> None:
        if not request_pack(name, on):
            self.message(_("Request failed"), 2)
        self._read_at = None

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------

    def _scroller(self, key: str, text: str, font, color) -> TextLayouterScroll:
        width = self.fonts.base.line_length - 2
        scroller = self._scrollers.get((key, text))
        if scroller is None:
            scroller = TextLayouterScroll(
                text, draw=self.draw, color=color, font=font, width=width
            )
            self._scrollers = {(key, text): scroller}
        return scroller

    def _draw_separator(self, y: int) -> None:
        self.draw.line(
            [(0, y), (self.display_class.resX - 1, y)], fill=self.colors.get(64)
        )

    def _draw_list(self) -> None:
        row_h = self.fonts.base.height + 1
        y = self.display_class.titlebar_height + 2
        self.draw.text(
            (0, y),
            _("Free: {size}").format(size=format_size(self._state.free)),
            font=self.fonts.base.font,
            fill=self.colors.get(128),
        )
        y += row_h + 2
        self._draw_separator(y)
        y += 4

        if not self._state.packs:
            self.draw.text(
                (10, y + 10),
                _("No data packs"),
                font=self.fonts.base.font,
                fill=self.colors.get(128),
            )
            return

        hint_y = self.display_class.resY - row_h
        pack_h = 3 * row_h + 2
        visible = max(1, (hint_y - y) // pack_h)
        first = max(0, self._index - visible + 1)
        for index in range(first, min(len(self._state.packs), first + visible)):
            pack = self._state.packs[index]
            view = self._state.view(pack)
            focused = index == self._index
            if focused:
                self.draw.text(
                    (0, y),
                    self._RIGHT_ARROW,
                    font=self.fonts.bold.font,
                    fill=self.colors.get(255),
                )
            self.draw.text(
                (10, y),
                pack_title(pack.name),
                font=self.fonts.bold.font if focused else self.fonts.base.font,
                fill=self.colors.get(255 if focused else 192),
            )
            self.draw.text(
                (10, y + row_h),
                format_size(pack.nar_size),
                font=self.fonts.base.font,
                fill=self.colors.get(128),
            )
            state_color = self.colors.get(255 if focused else 160)
            if focused:
                self._scroller("state", view.state, self.fonts.base, state_color).draw(
                    (10, y + 2 * row_h)
                )
            else:
                self.draw.text(
                    (10, y + 2 * row_h),
                    view.state,
                    font=self.fonts.base.font,
                    fill=state_color,
                )
            y += pack_h

        focused_pack = self._focused()
        if focused_pack is not None:
            actions = [
                action_label(a)
                for a in self._state.view(focused_pack).actions
                if a != CANCEL
            ]
            if actions:
                self.draw.text(
                    (0, hint_y),
                    f"{self._RIGHT_ARROW} " + "/".join(actions),
                    font=self.fonts.base.font,
                    fill=self.colors.get(192),
                )

    def _draw_actions(self) -> None:
        pack = self._pack(self._action_pack)
        if pack is None:
            self._phase = "list"
            self._draw_list()
            return
        view = self._state.view(pack)
        if not view.actions:
            self._phase = "list"
            self._draw_list()
            return
        self._action_index = min(self._action_index, len(view.actions) - 1)

        y = self.display_class.titlebar_height + 2
        self.draw.text(
            (0, y),
            pack_title(pack.name),
            font=self.fonts.bold.font,
            fill=self.colors.get(255),
        )
        y += self.fonts.bold.height + 3
        width = self.display_class.resX - 2
        for line in wrap_to_width(view.question, self.fonts.base.font.getlength, width):
            self.draw.text(
                (0, y),
                line,
                font=self.fonts.base.font,
                fill=self.colors.get(192),
            )
            y += self.fonts.base.height + 1
        y += 2
        self._draw_separator(y)
        y += 4
        for index, action in enumerate(view.actions):
            focused = index == self._action_index
            if focused:
                self.draw.text(
                    (0, y),
                    self._RIGHT_ARROW,
                    font=self.fonts.bold.font,
                    fill=self.colors.get(255),
                )
            self.draw.text(
                (10, y),
                action_label(action),
                font=self.fonts.bold.font if focused else self.fonts.base.font,
                fill=self.colors.get(255 if focused else 192),
            )
            y += self.fonts.bold.height

    def update(self, force=False):
        self._refresh()
        self.clear_screen()
        if self._phase == "actions":
            self._draw_actions()
        else:
            self._draw_list()
        return self.screen_update()

    # ------------------------------------------------------------------
    # Keys
    # ------------------------------------------------------------------

    def _action_count(self) -> int:
        pack = self._pack(self._action_pack)
        return len(self._state.view(pack).actions) if pack is not None else 0

    def key_up(self):
        if self._phase == "actions":
            self._action_index = max(0, self._action_index - 1)
        elif self._index > 0:
            self._index -= 1

    def key_down(self):
        if self._phase == "actions":
            last = max(0, self._action_count() - 1)
            self._action_index = min(last, self._action_index + 1)
        elif self._index < len(self._state.packs) - 1:
            self._index += 1

    def key_right(self):
        if self._phase == "actions":
            self._choose_action()
            return
        pack = self._focused()
        if pack is None:
            return
        actions = self._state.view(pack).actions
        if actions == (DOWNLOAD,):
            self._request(pack.name, True)
        elif actions:
            self._phase = "actions"
            self._action_pack = pack.name
            # "Delete" deletes data: the focus starts on "Cancel", so two
            # presses of RIGHT do not delete a pack.
            self._action_index = (
                actions.index(CANCEL)
                if actions[0] == DELETE and CANCEL in actions
                else 0
            )

    def _choose_action(self) -> None:
        pack = self._pack(self._action_pack)
        self._phase = "list"
        if pack is None:
            return
        actions = self._state.view(pack).actions
        if not 0 <= self._action_index < len(actions):
            return
        action = actions[self._action_index]
        if action == DELETE:
            self._request(pack.name, False)
        elif action in (DOWNLOAD, RETRY):
            self._request(pack.name, True)

    def key_left(self):
        if self._phase == "actions":
            self._phase = "list"
            return False
        return True
