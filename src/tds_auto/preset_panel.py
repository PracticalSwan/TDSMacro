"""Search and apply one existing Loadouts preset; never edit or save presets.

The caller must independently prove the complete ordered loadout after close.
No recognition is added to the gameplay observer or normal match hot path.
"""
from dataclasses import dataclass
from functools import lru_cache
import re

from PIL import Image

from .control import StopRun
from .loadout import INVENTORY_LIST_STATES, _search_field_lines, exact_caption_point, same_inventory_button
from .observer import ink, overlap
from .recording import append_jsonl
from .registry import ROOT

HEADING = (680, 295, 870, 342)
SEARCH = (965, 295, 1180, 340)  # excludes the magnifier, which OCR can read as Q
NAMES = (690, 345, 1040, 775)
CONTROLS = (1120, 345, 1230, 775)
CLOSE = (1193, 290, 1242, 340)


def _text(value):
    return ' '.join(value.casefold().split())


def _heading_visible(frame, ocr):
    return frame.size == (1920, 991) and _text(ocr.read(ink(frame.crop(HEADING)))) == 'loadouts'


@lru_cache(maxsize=1)
def _close_reference():
    with Image.open(ROOT/'assets/ui_2191/loadouts_close_hover.png') as image:
        return ink(image)


def _close_visible(frame):
    return frame.size == (1920, 991) and overlap(ink(frame.crop(CLOSE)), _close_reference()) >= .97


@dataclass(frozen=True)
class PresetRow:
    name: str
    action: str
    point: tuple[int, int]
    edit_point: tuple[int, int]


@dataclass(frozen=True)
class PanelRead:
    query: str | None
    search_point: tuple[int, int] | None
    row: PresetRow | None


def read_panel(frame, ocr):
    """Read the heading, query and one unique filtered row on this same frame."""
    if not _heading_visible(frame, ocr):
        raise StopRun('The verified Loadouts panel changed.', kind='setup')
    queries = _search_field_lines(frame, ocr, area=SEARCH, text_start=0)
    query = point = None
    if len(queries) == 1:
        value, box = queries[0]
        if 0 <= box[0] < box[2] <= SEARCH[2]-SEARCH[0] and 0 <= box[1] < box[3] <= SEARCH[3]-SEARCH[1]:
            # Native placeholder brackets may coincide with the masked caret
            # column. Names themselves retain exact punctuation.
            query = '' if re.fullmatch(r'\[?\s*search\s*\]?', _text(value)) else _text(value)
            point = (SEARCH[0] + (box[0]+box[2])//2, SEARCH[1] + (box[1]+box[3])//2)
    names = ocr.read_lines(ink(frame.crop(NAMES)))
    controls = ocr.read_lines(ink(frame.crop(CONTROLS)))
    actions = [(value, box) for value, box in controls if _text(value) in {'apply', 'equipped'}]
    edits = [box for value, box in controls if _text(value) == 'edit']
    row = None
    # Search must leave exactly one named row, one action and one Edit. Thus a
    # duplicate or another matching row cannot be hidden by choosing the first.
    if len(names) == len(actions) == len(edits) == 1:
        name, name_box = names[0]
        action, action_box = actions[0]
        edit_box = edits[0]
        center = lambda area, box: (area[0]+(box[0]+box[2])//2, area[1]+(box[1]+box[3])//2)
        title_point = center(NAMES, name_box)
        action_point = center(CONTROLS, action_box)
        edit_point = center(CONTROLS, edit_box)
        if (350 <= title_point[1] <= 395 and 375 <= action_point[1] <= 415
                and 432 <= edit_point[1] <= 470):
            row = PresetRow(_text(name), _text(action), action_point, edit_point)
    return PanelRead(query, point, row)


def _same_row(first, second):
    return (first is not None and second is not None and first.name == second.name
            and first.action == second.action and same_inventory_button(first.point, second.point)
            and same_inventory_button(first.edit_point, second.edit_point))


class PresetPanel:
    def __init__(self, session, journal):
        self.session, self.journal = session, journal
        self._used, self._apply_prepared = False, False

    def _read(self):
        return read_panel(self.session.frame(record_latest=False), self.session.ocr)

    def _click(self, point, gate):
        previous = self.session.driver.before_click
        self.session.driver.before_click = gate
        try:
            self.session.driver.click(*point)
        finally:
            self.session.driver.before_click = previous

    def _journal(self, event, **data):
        try:
            append_jsonl(self.journal, {'event': event, **data})
        except OSError as exc:
            raise StopRun('Cannot record the preset transaction; no further input.', kind='storage') from exc

    def open(self):
        def button():
            frame = self.session.frame(record_latest=False)
            if self.session.observer.observe(frame).state not in INVENTORY_LIST_STATES:
                raise StopRun('Preset selection requires verified Inventory.', kind='setup')
            return exact_caption_point(frame, (865, 155, 1045, 222), 'loadouts', self.session.ocr)
        point = button()
        self.session.driver.wait(.15)
        if not same_inventory_button(point, button()):
            raise StopRun('Loadouts button did not verify twice.', kind='setup')
        def gate():
            if not same_inventory_button(point, button()):
                raise StopRun('Loadouts button changed before input.', kind='setup')
        self._click(point, gate)
        deadline, stable = self.session.now()+5, 0
        while self.session.now() < deadline:
            frame = self.session.frame(record_latest=False)
            stable = stable+1 if _heading_visible(frame, self.session.ocr) else 0
            if stable >= 2:
                return
            self.session.driver.wait(.15)
        raise StopRun('Loadouts did not open; no click retry.', kind='setup')

    def _stable_row(self, target, action=None):
        deadline, previous = self.session.now()+5, None
        while self.session.now() < deadline:
            observed = self._read()
            row = observed.row if observed.query == target else None
            if row is not None and row.name != target:
                raise StopRun('The filtered preset has a different exact name.', kind='setup')
            if row is not None and (action is None or row.action == action) and _same_row(previous, row):
                return row
            previous = row if row is not None and (action is None or row.action == action) else None
            self.session.driver.wait(.15)
        raise StopRun('The unique named preset did not settle; no input retry.', kind='setup')

    def apply(self, name):
        if self._used:
            raise StopRun('Preset transaction ended; a fresh explicit transaction is required.', kind='setup')
        self._used = True
        try:
            return self._apply(name)
        except Exception as exc:
            self._journal('preset_selection_stopped', name=name,
                          apply_prepared=self._apply_prepared, reason=str(exc))
            raise

    def _apply(self, name):
        target = _text(name)
        if not re.fullmatch(r'[a-z ]{1,64}', target, re.ASCII) or target == 'search':
            raise StopRun('Native preset search supports exact English letter/space names.', kind='setup')
        first = self._read()
        deadline = self.session.now()+5
        while True:
            self.session.driver.wait(.15)
            second = self._read()
            if (first.query is not None and first.query == second.query
                    and first.search_point is not None and second.search_point is not None):
                break
            if self.session.now() >= deadline:
                raise StopRun('Loadouts search did not verify twice.', kind='setup')
            first = second
        if second.query != target:
            def gate():
                current = self._read()
                if current.query != second.query or current.search_point is None:
                    raise StopRun('Loadouts search changed before input.', kind='setup')
            self._click(second.search_point, gate)
            self.session.driver.key('END', .08)
            self.session.driver.select_all()
            self.session.driver.key('BACKSPACE', .08)
            self.session.driver.move(769, 315)
            for _ in range(2):
                current = self._read()
                if current.query != '' or current.search_point is None:
                    raise StopRun('Loadouts search did not clear; no name typed.', kind='setup')
                self.session.driver.wait(.15)
            self.session.driver.text(target)
        row = self._stable_row(target)
        if row.action == 'equipped':
            self._journal('preset_already_equipped_content_unverified', name=target)
            return 'already_equipped'
        self._journal('preset_apply_before', name=target, point=row.point)
        self._apply_prepared = True
        def gate():
            current = self._read()
            if not _same_row(row, current.row):
                raise StopRun('The exact named Apply changed before input.', kind='setup')
            if current.query != target:
                # A blinking caret can make only the query unreadable. Keep
                # input withheld until two literal query/row reads return;
                # never repair text or repeat a selection/mutation.
                current = PanelRead(target, None, self._stable_row(target, 'apply'))
            if not _same_row(row, current.row):
                raise StopRun('The exact named Apply changed before input.', kind='setup')
        self._click(row.point, gate)
        self._stable_row(target, 'equipped')
        self._journal('preset_applied_content_unverified', name=target)
        return 'applied'

    def close(self):
        self._read()
        self.session.driver.move(1217, 315)
        def gate():
            frame = self.session.frame(record_latest=False)
            if not _heading_visible(frame, self.session.ocr) or not _close_visible(frame):
                raise StopRun('The Loadouts close control changed; no click sent.', kind='setup')
        gate()
        self.session.driver.wait(.15)
        gate()
        self._click((1217, 315), gate)
        deadline, stable = self.session.now()+5, 0
        while self.session.now() < deadline:
            frame = self.session.frame(record_latest=False)
            state = self.session.observer.observe(frame).state
            stable = stable+1 if state in INVENTORY_LIST_STATES else 0
            if stable >= 2:
                return
            self.session.driver.wait(.15)
        raise StopRun('Loadouts did not close to verified Inventory.', kind='setup')
