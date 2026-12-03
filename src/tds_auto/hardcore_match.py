"""Guarded normal-speed Wretched Front actions and natural-result observation."""
from dataclasses import replace

from PIL import Image

from .control import StopRun
from .hardcore_plan import PROFILE_ID
from .hardcore_plan_v2 import XP_PLAN_ID
from .hardcore_vision import (
    WRETCHED_TRAVEL_PITCH, WretchedCamera, WretchedRoute, wretched_hover, wretched_preview,
    wretched_match_ready, wretched_price, wretched_ready,
)
from .maps import vote_players
from .recording import append_jsonl
from .registry import OptionalTowerProfile
from .results import read_hardcore_result
from .resources import HudReader, read_hardcore_wave
from .time_scale import HARDCORE_SPEED_BOX, read_normal_speed
from .timing import ACTION_CONFIRM_SECONDS, READ_SECONDS, RESULT_CONFIRM_SECONDS, SELECTION_SECONDS

FARM_UPGRADE_PROOF = ((35, 197, 325, 620), (547, 33, 1417, 123),
                      (1270, 890, 1402, 975), (1795, 140, 1910, 180))

# The native trial leaked at wave 5 and lost at wave 19 with the formation
# unfinished. Begin reserving before each target and keep overdue defense active.
DEFENSE_DEADLINES = (
    (4, 1, (('B1', 0),)),
    # In a native wave-23 defeat, C1 urgency bought ahead of B1 L2; the
    # first Boomerang remained L1 until wave 9 and HP had fallen to 87/100.
    # The credited wave-30 run bought B1 L2 at wave 5 with full HP.
    (7, 2, (('B1', 2),)),
    # Keep wave 8 available to finish F5 L3 after the first Boomerang.
    # Both wave-23 losses left F5 L3 until wave 11; the credited run bought
    # it at wave 7 and still completed C1 L2 by wave 10, B1 L3 at wave 11.
    (11, 2, (('C1', 2), ('B1', 3))),
    (16, 2, (('C2', 2),)),
    (17, 2, (('B2', 0), ('B3', 0))),
    (18, 2, (('B2', 3), ('B3', 3), ('C3', 0), ('C4', 0), ('C5', 0))),
    # Phase 11 intentionally buys C1/C2 L3 before B1 L4. The old,
    # repeatedly missed wave-19 rule reversed that approved ordering.
)


def affordable_purchase(pending, levels, price_for, cash):
    """Respect dependencies and choose the first affordable eligible purchase."""
    unread_price = None
    required_pending = any(not action.optional for _, action in pending)
    for index, (_, action) in enumerate(pending):
        if action.optional and required_pending:
            continue
        current = levels.get(action.tower_id)
        if action.operation == 'place':
            if current is not None:
                continue
        elif current != action.level - 1:
            continue
        price = price_for(action, current)
        if price is not None and price <= cash:
            return index
        if price is None and unread_price is None:
            unread_price = index
    return unread_price


# XP mode protects every fully funded early-game defense and all ten L3
# Farms, plus wave-20 survival upgrades. Only the final five expensive
# wave-25..29 upgrades are allowed to slip when buying a $10k XP tower.
# Center-side ground beside the stationary player in the verified placement
# camera (~960,505). Aim across the central U-shaped strip instead of the
# far-right rock. Still requires native white footprint/Place, cash, price,
# terrain, and tower-count checks; this coordinate grants no exemption.
XP_NEAR_PATH_POINT = (976, 580)


XP_CRITICAL_LEVELS = (
    *((f'F{i}', 3) for i in range(1, 11)),
    ('B1', 4), ('B2', 3), ('B3', 3),
    ('C1', 3), ('C2', 3), ('C3', 2), ('C4', 2), ('C5', 2),
)


def optional_placement_budget(price, cash, reserve, wave):
    """Do not consume cash required for the next mandatory core upgrade."""
    return (all(type(v) is int for v in (price, cash, reserve, wave))
            and 200 <= price <= 10_000 and 20 <= wave < 30
            and reserve >= 0 and cash >= price + reserve)


class MatchEnded(Exception):
    def __init__(self, state, frame):
        self.state = state
        self.frame = frame


class TargetWaveReached(Exception):
    """A guarded purchase stopped before input at the target wave."""


class UpgradeDeferred(Exception):
    """A live quote or budget changed before mouse-down."""


class HardcoreMatch:
    def __init__(self, session):
        self.session = session
        self.driver = session.driver
        self.plan = session.hardcore_plan
        self.camera = WretchedCamera(self.plan)
        self.reader = HudReader(hardcore=True)
        self.ocr = self.reader.ocr
        self.towers = {tower.tower_id: tower for tower in self.plan.towers}
        self.levels = {}
        self.upgrade_costs = {}
        self.selected = None
        self.completed = 0
        self.last_wave = 0
        self.next_wave = None
        self.target_observations = 0
        self.min_target_observations = getattr(self.plan, 'min_target_observations', 2)
        self.opening = True
        self.recorded_wait = set()

    def frame(self, *, require_speed=True):
        deadline = self.session.now() + 1
        while True:
            frame = self.session.frame(record_latest=False)
            result = self.session.observer.result_banner(frame)
            if result:
                raise MatchEnded(result, frame)
            offset = self.camera.estimate(frame)
            if offset is not None and all(abs(a-b) <= 2 for a,b in zip(offset, self.camera.offset)):
                break
            # Roblox disconnects blur the entire playfield. Detect its exact
            # native dialog before misclassifying the missing terrain as drift.
            # No recovery input is sent from the gameplay action path.
            from .recovery import disconnect_prompt
            if disconnect_prompt(frame):
                self.session.save_frame(frame, 'hardcore_disconnect_confirmed.png')
                self.session.status('hardcore_disconnected', wave=self.last_wave)
                raise StopRun('Roblox disconnected during Hardcore gameplay.', kind='failure')
            # A short animation can obscure one landmark. A measured shift
            # still stops immediately, and no input occurs during rereads.
            if offset is not None or self.session.now() >= deadline:
                self.session.save_frame(frame, 'hardcore_camera_unverified.png')
                self.session.status('hardcore_camera_unverified',
                                    bound_offset=self.camera.offset, observed_offset=offset)
                raise StopRun('The Wretched Front back-path camera is unverified.')
            self.driver.wait(.15)
        if require_speed and not self.is_normal_speed(frame):
            self.session.save_frame(frame, 'hardcore_normal_speed_unverified.png')
            raise StopRun('The native Hardcore 1× speed marker is unverified.')
        return frame

    def is_normal_speed(self, frame):
        return read_normal_speed(frame, HARDCORE_SPEED_BOX)

    def click(self, point, guard):
        """Recheck the specific action after the guarded pointer move, before mouse-down."""
        self.session.pause()
        previous = self.driver.before_click
        self.driver.before_click = guard
        try:
            self.driver.click(*point)
        finally:
            self.driver.before_click = previous

    def ready(self):
        frame = self.frame(require_speed=False)
        return self.ready_frame(frame)

    def ready_frame(self, frame, *, require_speed=True):
        if require_speed and not self.is_normal_speed(frame):
            return False
        hud = self.reader.read(frame)
        return (wretched_ready(frame, self.ocr) and hud.tower_count == len(self.levels)
                and hud.wave is None and vote_players(frame) == self.plan.squad_size)

    def confirm_opening_ready(self):
        """Use one guarded frame per check; retry only transient read failures."""
        # UI text anti-aliasing sometimes makes exact Ready/Required OCR blank
        # for several frames. Only extend no-input rereads; never accept
        # uncertain captions or repeat the Ready click.
        for attempt in range(12):
            frame = self.frame(require_speed=False)
            if self.ready_frame(frame):
                self.session.save_frame(frame, 'hardcore_opening_farms_ready.png')
                return
            if attempt < 11:
                self.driver.wait(.2)
        self.session.save_frame(frame, 'hardcore_ready_preclick_unverified.png')
        raise StopRun('Wretched Front Ready changed before click.')

    def route_ready(self, frame):
        hud = self.reader.read(frame)
        return (wretched_match_ready(frame, self.session.observer, self.ocr)
                and hud.tower_count == 0 and hud.wave is None and vote_players(frame) == self.plan.squad_size)

    def settled_camera_view(self, route, checkpoints):
        """Read the same zero-tower terrain checkpoint or placement pose twice."""
        from .recovery import disconnect_prompt

        # Moving scenery may obscure a stationary route landmark for several
        # frames. Extend only passive observations; never move on uncertainty.
        # Native checkpoint 6 matched the pinned terrain in the final frame,
        # but animated scenery prevented two consecutive timely samples.
        # Wait longer without moving; require both fresh matches unchanged.
        deadline = self.session.now() + 16
        previous_ready, previous_pose, previous_index = False, None, None
        previous_disconnect = False
        while True:
            self.session.pause()
            frame = self.session.frame(record_latest=False)
            ready = self.route_ready(frame)
            disconnected = not ready and disconnect_prompt(frame)
            if disconnected and previous_disconnect:
                self.session.save_frame(frame, 'hardcore_camera_disconnected.png')
                raise StopRun('Roblox disconnected during Hardcore camera setup.', kind='failure')
            pose = self.camera.estimate(frame) if ready else None
            matches = route.matching_steps(frame, checkpoints) if ready and pose is None and checkpoints else []
            index = matches[0] if len(matches) == 1 else None
            if pose is not None and previous_pose is not None and all(
                    abs(a - b) <= 2 for a, b in zip(pose, previous_pose)):
                return frame, pose, None, True
            if index is not None and index == previous_index:
                return frame, None, index, True
            if self.session.now() >= deadline:
                return frame, None, None, ready and previous_ready
            previous_ready, previous_pose, previous_index = ready, pose, index
            previous_disconnect = disconnected
            self.driver.wait(.2)

    def align_camera(self):
        """Use one configured terrain route without automatic game-version OCR."""
        route = WretchedRoute(self.plan.profile_id)
        end = len(route.steps)
        checkpoints = range(end)
        minimum = 0
        reset_available = self.plan.profile_id == PROFILE_ID
        while True:
            frame, pose, index, ready = self.settled_camera_view(route, checkpoints)
            # Camera-only normalization is safe at spawn, not after walking.
            # Mid-route checkpoint failures must preserve the last known pose.
            if pose is None and index is None and ready and reset_available and minimum == 0:
                reset_available = False
                self.session.status('hardcore_camera_normalizing', checkpoint=minimum)
                self.session.save_frame(frame, 'hardcore_camera_before_normalizing.png')
                for method, *args in route.steps[0]:
                    getattr(self.driver, method)(*args)
                self.driver.wait(.35)
                remaining = range(minimum, end)
                frame, pose, index, ready = self.settled_camera_view(route, remaining)
                if pose is None and index is None and ready and remaining:
                    # The same position can have a verified oblique gate view.
                    self.driver.orbit(0, WRETCHED_TRAVEL_PITCH)
                    self.driver.wait(.35)
                    frame, pose, index, _ = self.settled_camera_view(route, remaining)
            if pose is not None:
                self.camera.offset = pose
                self.session.save_frame(frame, 'hardcore_camera_calibrated.png')
                return
            if index is None:
                self.session.save_frame(frame, f'hardcore_route_{minimum:02d}_unverified.png')
                raise StopRun(f'Wretched back-path terrain did not verify at checkpoint {minimum}.', kind='setup')
            self.session.status('hardcore_camera_route', checkpoint=index)
            self.session.save_frame(frame, f'hardcore_route_{index:02d}.png')
            for method, *args in route.steps[index]:
                getattr(self.driver, method)(*args)
            self.driver.wait(.35)
            minimum = index + 1
            checkpoints = (minimum,) if minimum < end else ()

    def start(self, opening_phase=None):
        self.align_camera()
        stable = 0
        deadline = self.session.now() + 8
        while self.session.now() < deadline:
            stable = stable + 1 if self.ready() else 0
            if stable == 2:
                break
            self.driver.wait(.2)
        else:
            raise StopRun('Wretched Front Solo Ready and zero towers did not verify twice.')

        stage = self.plan.stages[0] if opening_phase is None else None
        actions = opening_phase.actions if opening_phase is not None else stage.actions
        for action in actions:
            tower = self.towers[action.tower_id]
            if not self.place(tower, stage):
                raise StopRun(f'Starting cash or price is unverified for {tower.tower_id}; Ready was not clicked.')

        self.click((967, 177), self.confirm_opening_ready)
        self.opening = False
        stable = 0
        deadline = self.session.now() + 18
        while self.session.now() < deadline:
            frame = self.frame()
            stable = stable + 1 if read_hardcore_wave(frame, self.ocr) == 1 else 0
            if stable == 2:
                self.session.save_frame(frame, 'hardcore_wave_01.png')
                self.observe_wave(1, frame)
                return
            self.driver.wait(.25)
        raise StopRun('Wave 1 did not verify twice; no placement sent.')

    def observe_wave(self, wave, frame):
        # Crossfade can combine old and new digits into an apparent jump.
        # Such a frame cannot authorize input or invalidate an action deadline.
        if wave not in (self.last_wave, self.last_wave + 1):
            self.next_wave = None
            return False
        if wave != self.last_wave and self.last_wave and self.next_wave != wave:
            self.next_wave = wave
            return False
        confirmed_advance = wave != self.last_wave and self.next_wave == wave
        self.next_wave = None
        if wave != self.last_wave:
            self.last_wave = wave
            self.session.status('hardcore_wave', wave=wave, confirmed_actions=self.completed)
        if wave == self.plan.finish_wave:
            self.target_observations += 2 if confirmed_advance else 1
            if self.target_observations == self.min_target_observations:
                self.session.save_frame(frame, 'hardcore_target_wave.png')
                self.session.status('hardcore_wait_natural_result', wave=wave,
                                    confirmed_actions=self.completed)
        return True

    def read(self, counts, stage=None):
        # Two consecutive wave readings are mandatory after an animation.
        # A wave-12 native capture arrived at the previous 5-second boundary;
        # allow two extra seconds of passive observation, never extra input.
        deadline = self.session.now() + READ_SECONDS + 2
        while True:
            frame = self.frame()
            hud = self.reader.read(frame)
            if self.opening:
                stable_wave = hud.wave is None and wretched_ready(frame, self.ocr)
                if stable_wave:
                    hud = replace(hud, wave=0)
            else:
                stable_wave = self.observe_wave(hud.wave, frame)
            if stable_wave:
                if type(stage) is int:
                    # Only the final guarded XP-mode upgrade can pass the
                    # target wave itself as the purchase limit.
                    limit = self.plan.finish_wave + (stage == self.plan.finish_wave)
                    if hud.wave >= limit:
                        raise TargetWaveReached()
                if stage is not None and type(stage) is not int and hud.wave > stage.last_wave:
                    raise StopRun(f'Action deadline {stage.last_wave} passed at wave {hud.wave}.')
            if hud.tower_count is not None and hud.tower_count not in counts:
                self.session.save_frame(frame,'hardcore_unexpected_count.png')
                raise StopRun(f'Unexpected tower count {hud.tower_count}; expected {sorted(counts)}.')
            if hud.cash is not None and hud.tower_count is not None and stable_wave:
                return frame, hud
            if self.session.now() >= deadline:
                self.session.save_frame(frame, 'hardcore_hud_unreadable.png')
                raise StopRun('Hardcore cash, tower count or wave was unreadable.')
            self.driver.wait(.15)

    def confirm(self, tower, level, counts, *, timeout, evidence, stage=None):
        deadline = self.session.now() + timeout
        cursor_parked = False
        while True:
            frame, hud = self.read(counts, stage)
            if hud.tower_count == max(counts) and (hud.tower_name, hud.level) == (tower.tower_type, level):
                if evidence:
                    if tower.tower_type == 'Farm' and level > 0:
                        proof = Image.new('RGB', frame.size)
                        for box in FARM_UPGRADE_PROOF:
                            proof.paste(frame.crop(box), box[:2])
                        frame = proof
                    self.session.save_frame(frame, evidence)
                return hud
            if self.session.now() >= deadline:
                self.session.save_frame(frame, 'hardcore_action_unconfirmed.png')
                raise StopRun(f'Could not confirm {tower.tower_id} level {level}; no repeat click sent.')
            if len(counts) == 2 and hud.tower_count == max(counts) and not cursor_parked:
                # The placement is visible in the count. Clear its hover
                # without clicking or closing the auto-selected tower panel.
                self.driver.move(1450, 450)
                cursor_parked = True
            self.driver.wait(.15)

    def place(self, tower, stage, *, reserve=0):
        point = self.camera.point(tower.tower_id)
        count = len(self.levels)
        frame, hud = self.read({count}, stage)
        price = wretched_price(frame, tower.slot, self.ocr)
        profile = getattr(self.session, 'optional_tower_profile', None) if tower.tower_id == 'X1' else None
        if (isinstance(profile, OptionalTowerProfile)
                and (tower.tower_type, price) != (profile.name, profile.reference_price)
                or price is None or hud.cash < price + reserve):
            if tower.tower_id not in self.recorded_wait:
                self.recorded_wait.add(tower.tower_id)
                self.session.save_frame(frame, f'hardcore_{tower.tower_id}_waiting_to_place.png')
                self.session.status('hardcore_wait_placement', tower_id=tower.tower_id,
                                    wave=hud.wave, cash=hud.cash, price=price)
            return False

        # Selecting a hotbar slot cannot spend cash. The commit guard checks
        # a fresh cash/price and green footprint after the pointer moves, so
        # a second pre-slot OCR read only delays the placement.
        self.driver.key(str(tower.slot))
        if reserve:
            return self.commit_placement(tower, stage, point, count, price, reserve=reserve)
        return self.commit_placement(tower, stage, point, count, price)

    def commit_placement(self, tower, stage, point, count, price, *, reserve=0):
        """Complete one placement from the slot preview that is already armed."""
        round_footprint = tower.tower_type in {'Boomerang', 'Crook Boss'} or (
            getattr(tower, 'optional', False) and tower.tower_type != 'Military Base')
        try:
            def guard():
                deadline = self.session.now() + 2
                while True:
                    frame, hud = self.read({count}, stage)
                    # Hotbar labels can briefly animate during slot selection.
                    # Wait only for an exact fresh quote and sufficient cash;
                    # never click on a missing, changed, or unaffordable quote.
                    fresh_price = wretched_price(frame, tower.slot, self.ocr)
                    if hud.cash < price + reserve or fresh_price != price:
                        if self.session.now() >= deadline:
                            self.session.save_frame(frame, f'hardcore_{tower.tower_id}_price_unverified.png')
                            raise StopRun(f'Placement price or cash changed for {tower.tower_id}.')
                        self.driver.wait(.15)
                        continue
                    if wretched_preview(frame, point, self.ocr, round_footprint=round_footprint):
                        return
                    if self.session.now() >= deadline:
                        self.session.save_frame(frame, f'hardcore_{tower.tower_id}_preview_rejected.png')
                        raise StopRun(f'No valid placement preview for {tower.tower_id}.')
                    self.driver.wait(.15)

            self.click(point, guard)
        except TargetWaveReached:
            self.frame()
            self.driver.key('Q')
            raise
        except StopRun as exc:
            if exc.kind in {'failure', 'strategy'}:
                self.frame()
                self.driver.key('Q')
            raise
        hud = self.confirm(tower, 0, {count, count + 1}, timeout=ACTION_CONFIRM_SECONDS,
                           evidence=f'hardcore_{tower.tower_id}_place.jpg')
        self.levels[tower.tower_id] = 0
        self.selected = tower.tower_id
        self.record(tower, 'place', price, hud)
        return True

    def select(self, tower, stage):
        count = len(self.levels)
        level = self.levels[tower.tower_id]
        _, hud = self.read({count}, stage)
        if self.selected == tower.tower_id and (hud.tower_name, hud.level) == (tower.tower_type, level):
            return hud
        point = self.camera.point(tower.tower_id)

        def guard():
            deadline = self.session.now() + SELECTION_SECONDS
            while True:
                frame, _ = self.read({count}, stage)
                if wretched_hover(frame, point, tower.tower_type, self.ocr):
                    return
                if self.session.now() >= deadline:
                    self.session.save_frame(frame, f'hardcore_{tower.tower_id}_hover_rejected.png')
                    raise StopRun(f'Owned tower hover is unverified for {tower.tower_id}.')
                self.driver.wait(.15)

        self.click(point, guard)
        try:
            hud = self.confirm(tower, level, {count}, timeout=SELECTION_SECONDS,
                               evidence=None, stage=stage)
        except StopRun as exc:
            if str(exc) != f'Could not confirm {tower.tower_id} level {level}; no repeat click sent.':
                raise
            # A closed panel and exact owned hover can settle on different
            # frames. Allow more observation, with no extra selection clicks.
            stable = 0
            for _ in range(6):
                frame, live = self.read({count}, stage)
                if (live.tower_name is not None or live.level is not None
                        or live.upgrade_cost is not None):
                    raise
                visible = wretched_hover(frame, point, tower.tower_type, self.ocr)
                stable = stable + 1 if visible else 0
                if stable == 2:
                    break
                self.driver.wait(.15)
            else:
                raise StopRun(f'Could not verify stable owned-tower hover to reselect {tower.tower_id}; no upgrade sent.') from exc
            self.session.status('hardcore_selection_retry', tower_id=tower.tower_id)
            self.click(point, guard)
            hud = self.confirm(tower, level, {count}, timeout=SELECTION_SECONDS,
                               evidence=None, stage=stage)
        self.selected = tower.tower_id
        return hud

    def upgrade(self, tower, level, stage):
        hud = self.select(tower, stage)
        price = hud.upgrade_cost
        self.remember_upgrade_price(tower, hud)
        if price is None or hud.cash < price or not hud.upgrade_affordable:
            return False
        count = len(self.levels)

        def guard():
            # A selected tower's outlined level digit can be unreadable in
            # one frame. Recheck without input for at most two seconds;
            # never send E unless the exact tower and previous level verify.
            deadline = self.session.now() + 2
            while True:
                frame, live = self.read({count}, stage)
                if (live.tower_name, live.level) == (tower.tower_type, level - 1):
                    break
                if self.session.now() >= deadline:
                    self.session.save_frame(frame, f'hardcore_{tower.tower_id}_upgrade_selection_changed.png')
                    raise StopRun(f'Upgrade tower or level changed for {tower.tower_id}.')
                self.driver.wait(.15)
            if live.upgrade_cost != price or live.cash < price or not live.upgrade_affordable:
                key = (tower.tower_id, level)
                if key not in self.recorded_wait:
                    self.recorded_wait.add(key)
                    self.session.save_frame(frame, f'hardcore_{tower.tower_id}_level_{level}_quote_deferred.png')
                    self.session.status('hardcore_upgrade_quote_deferred', tower_id=tower.tower_id,
                                        wave=live.wave, cash=live.cash, price=live.upgrade_cost,
                                        original_cash=hud.cash, original_price=price)
                raise UpgradeDeferred()

        try:
            # E is the native upgrade shortcut. Keep the same fresh quote,
            # selected-tower and cash guard, then emit a focus/stop-checked key
            # instead of moving the pointer onto the upgrade button.
            self.session.pause()
            guard()
            self.driver.key('E', 0.10)
        except UpgradeDeferred:
            return False
        hud = self.confirm(tower, level, {count}, timeout=ACTION_CONFIRM_SECONDS,
                           evidence=f'hardcore_{tower.tower_id}_level_{level}.jpg')
        self.levels[tower.tower_id] = level
        self.record(tower, 'upgrade', price, hud)
        return True

    def record(self, tower, operation, price, hud):
        self.completed += 1
        self.remember_upgrade_price(tower, hud)
        action = dict(action=operation, tower_id=tower.tower_id, tower=tower.tower_type,
                      level=hud.level, wave=hud.wave, price=price, cash=hud.cash,
                      tower_count=hud.tower_count, confirmed_actions=self.completed)
        append_jsonl(self.session.output / 'hardcore_actions.jsonl', action)
        self.session.status('hardcore_action', **action)

    def remember_upgrade_price(self, tower, hud):
        if hud.tower_name == tower.tower_type and hud.level is not None and hud.upgrade_cost is not None:
            self.upgrade_costs[tower.tower_type, hud.level] = hud.upgrade_cost

    def next_purchase(self, pending, frame, cash):
        hotbar = {}

        def price(action, current):
            tower = self.towers[action.tower_id]
            if action.operation == 'upgrade':
                return self.upgrade_costs.get((tower.tower_type, current))
            if tower.slot not in hotbar:
                hotbar[tower.slot] = wretched_price(frame, tower.slot, self.ocr)
            return hotbar[tower.slot]

        return affordable_purchase(pending, self.levels, price, cash)

    def play(self):
        self.start()
        pending = [(stage, action) for stage in self.plan.stages[1:] for action in stage.actions
                   if not self.towers[action.tower_id].optional]
        checks = [(stage, check) for stage in self.plan.stages for check in stage.checks]
        deadline = self.session.now() + 45 * 60
        while self.session.now() < deadline:
            self.session.pause(self.frame)
            if self.last_wave >= self.plan.finish_wave:
                frame = self.frame()
                self.observe_wave(read_hardcore_wave(frame, self.ocr), frame)
                self.driver.wait(.35)
                continue
            frame, hud = self.read({len(self.levels)})
            wave = hud.wave
            if checks and wave >= checks[0][0].first_wave:
                stage, check = checks[0]
                if wave > stage.last_wave:
                    raise StopRun('Required confirmed Farm levels were missing in the wave 14–15 window.')
                if not pending or pending[0][0].first_wave > stage.last_wave:
                    if any(self.levels.get(tower_id) != check.level for tower_id in check.tower_ids):
                        raise StopRun('Required confirmed Farm levels were missing in the wave 14–15 window.')
                    checks.pop(0)
                    self.session.status('hardcore_tower_levels_verified', wave=wave,
                                        tower_ids=list(check.tower_ids), level=check.level)
            while pending and pending[0][1].optional and wave > pending[0][0].last_wave:
                pending.pop(0)
            if pending and wave > pending[0][0].last_wave:
                _, expired = pending[0]
                raise StopRun(f'Wave {wave} passed the deadline for {expired.operation} {expired.tower_id}.')
            index = self.next_purchase(pending, frame, hud.cash)
            if index is not None:
                stage, action = pending[index]
                tower = self.towers[action.tower_id]
                done = (self.place(tower, stage) if action.operation == 'place'
                        else self.upgrade(tower, action.level, stage))
                if done:
                    pending.pop(index)
                    continue
            self.driver.wait(.3)
        raise StopRun('Timed out waiting for the natural Hardcore result.')

    def run(self):
        try:
            self.play()
        except MatchEnded as result:
            self.session.save_frame(result.frame, 'hardcore_result.png')
            target = self.target_observations >= self.min_target_observations
            self.session.status('hardcore_result_observed', result=result.state, wave=self.last_wave,
                                target_wave_verified=target, confirmed_actions=self.completed)
            return {'status': 'unverified_reward' if target else 'early_result', 'outcome': result.state,
                    'wave': self.last_wave, 'target_wave_verified': target, 'levels': self.levels,
                    'confirmed_actions': self.completed}


def farm_action_eligible(action, level):
    return level is None if action.operation == 'place' else level == action.level - 1


def farm_investment_fits(cost, gain, cash, income, defense_price, payouts_left,
                         *, defense_slack_payouts=0):
    """Buy a paying-back Farm without moving critical defense beyond its deadline.

    Only verified Farm payouts count toward the conservative cost ETA. Spending
    may shift a defense by a payout if that payout still precedes its deadline.
    """
    if cost > cash or gain * payouts_left <= cost:
        return False
    if defense_price is None:
        return True
    if income <= 0:
        return False
    before = (max(0, defense_price - cash) + income - 1) // income
    income_after = income + gain
    after = (max(0, defense_price - cash + cost) + income_after - 1) // income_after
    return after <= before or (defense_slack_payouts > 0 and after <= defense_slack_payouts)


def v2_phase_purchase(actions, levels, tower_type, price_for, cash, *, highest_upgrade_first=()):
    """Preserve defense order and apply the appropriate Farm purchase priority."""
    if not actions:
        return None
    # The early Boomerang sequence includes F4's upgrade as a dependency. Keep
    # this mixed block and later combat phases in their specified order.
    if any(tower_type(action) != 'Farm' for action in actions):
        action = actions[0]
        cost = price_for(action, levels.get(action.tower_id))
        return 0 if cost is None or cost <= cash else None

    affordable = []
    unread = None
    for index, action in enumerate(actions):
        current = levels.get(action.tower_id)
        placing = action.operation == 'place'
        if not farm_action_eligible(action, current):
            continue
        cost = price_for(action, current)
        if cost is None:
            if unread is None:
                unread = index
        elif cost <= cash:
            prefer_upgrade = not placing and action.tower_id in highest_upgrade_first
            affordable.append((not prefer_upgrade, -cost if prefer_upgrade else cost, index))
    return min(affordable)[2] if affordable else unread


class HardcoreMatchV2(HardcoreMatch):
    """The v2 phase order has prerequisites and budgets, without purchase-unlock waves."""
    def __init__(self, session):
        super().__init__(session)
        self.plan_actions = {(action.tower_id, action.level or 0): action
                             for phase in self.plan.phases for action in phase.actions}
        self.later_farm_actions = tuple(
            (phase.step, action) for phase in self.plan.phases for action in phase.actions
            if action.tower_id in self.plan.highest_upgrade_first)
        self.missed_defense_deadlines = set()
        self.optional_tower = getattr(session, 'hardcore_optional_tower', None)
        if self.optional_tower:
            self.towers['X1'] = replace(self.towers['X1'], tower_type=self.optional_tower)
            self.reader.tower_names.add(self.optional_tower)
            # The explicit slot-4 path has a native whole-fraction reference
            # for 18 core towers plus X1. Other readers retain their limits.
            self.reader.pixel_count_limit=19
            # Slot-4 only: central path-side point beside the player; the
            # existing safe native placement/camera guards remain mandatory.
            self.camera.points['X1'] = XP_NEAR_PATH_POINT

    def v2_price_for(self, frame):
        placements = {}

        def price(action, level):
            tower = self.towers[action.tower_id]
            if action.operation == 'upgrade':
                return self.upgrade_costs.get((tower.tower_type, level))
            if tower.slot not in placements:
                placements[tower.slot] = wretched_price(frame, tower.slot, self.ocr)
            return placements[tower.slot]

        return price

    def next_core_price(self, price_for):
        """Read the next uncompleted mandatory late-phase upgrade quote."""
        for phase in self.plan.phases:
            if phase.step < 13:
                continue
            for action in phase.actions:
                if not action.optional and not self.completed_action(action):
                    return price_for(action, self.levels.get(action.tower_id))
        return 0

    def xp_critical_defense_verified(self):
        return all(self.levels.get(tower_id, -1) >= level
                   for tower_id, level in XP_CRITICAL_LEVELS)

    def try_optional_placement(self, frame, hud, price_for):
        """XP variant buys after all core milestones; Gem mode is unchanged."""
        if not self.optional_tower or 'X1' in self.levels or self.completed < 70:
            return False
        xp_mode = getattr(getattr(self,'session',None),'strategy_id',None) == XP_PLAN_ID
        if xp_mode and not self.xp_critical_defense_verified():
            return False
        profile = getattr(getattr(self, 'session', None), 'optional_tower_profile', None)
        price = (profile.reference_price if isinstance(profile, OptionalTowerProfile) else
                 price_for(self.plan_actions['X1', 0], None))
        # The next verified core quote is protected even in XP mode.
        # Both native wave-29 losses spent $10,000 on X1 and finished wave 28
        # with less than $5,000 available for the $14,000 Crook upgrade.
        reserve = self.next_core_price(price_for)
        affordable = optional_placement_budget(price, hud.cash, reserve, hud.wave)
        if xp_mode:
            # Record one passive cash/quote decision per wave and affordability
            # transition. This does not send input or loosen the buy gate.
            key = ('xp_budget', hud.wave, affordable)
            if key not in self.recorded_wait:
                self.recorded_wait.add(key)
                self.session.status('hardcore_optional_budget', wave=hud.wave,
                                    cash=hud.cash, price=price, reserve=reserve,
                                    affordable=affordable, confirmed_actions=self.completed)
        if not affordable:
            return False
        if self.place(self.towers['X1'], self.plan.finish_wave - 1, reserve=reserve):
            self.session.status('hardcore_optional_placed', tower=self.optional_tower,
                                cost=price, reserved_core_cash=reserve,
                                wave=self.last_wave, confirmed_actions=self.completed)
            return True
        return False

    def execution_phases(self):
        # Phase 12 is the single optional window: after 70 core purchases,
        # before the five late upgrades. Three native baseline results reached
        # action 70 at wave 24 and action 75 at wave 29. No extra scheduler.
        return tuple(phase for phase in self.plan.phases[1:]
                     if self.optional_tower or not all(action.optional for action in phase.actions))

    def play(self):
        self.start(self.plan.phases[0])
        deadline = self.session.now() + 45 * 60
        try:
            for phase in self.execution_phases():
                self.play_phase(phase, deadline)
        except TargetWaveReached:
            self.session.status('hardcore_finish_before_all_actions', wave=self.last_wave,
                                confirmed_actions=self.completed)
        while self.session.now() < deadline:
            self.session.pause(self.frame)
            frame = self.frame()
            self.observe_wave(read_hardcore_wave(frame, self.ocr), frame)
            if self.optional_tower and 'X1' not in self.levels and self.completed >= 75:
                try:
                    fresh, hud = self.read({len(self.levels)}, self.plan.finish_wave - 1)
                except TargetWaveReached:
                    pass
                else:
                    self.try_optional_placement(fresh, hud, self.v2_price_for(fresh))
            self.driver.wait(.35)
        raise StopRun('Timed out waiting for the natural Hardcore result.')

    def completed_action(self, action):
        level = self.levels.get(action.tower_id)
        return level is not None and level >= (action.level or 0)

    def urgent_defense(self, wave, price_for, cash):
        for due, lead, milestones in DEFENSE_DEADLINES:
            missing = [(tower_id, level) for tower_id, level in milestones
                       if self.levels.get(tower_id, -1) < level]
            if not missing:
                continue
            if wave >= due - lead:
                candidates = [(due, self.plan_actions[tower_id, self.levels.get(tower_id, -1) + 1])
                              for tower_id, _ in missing]
                choice = affordable_purchase(candidates, self.levels, price_for, cash)
                if choice is None:
                    quote = min(price_for(purchase, self.levels.get(purchase.tower_id))
                                for _, purchase in candidates)
                    return due, None, quote
                action = candidates[choice][1]
                return due, action, price_for(action, self.levels.get(action.tower_id))
        return None, None, None

    def crook_upgrade_priority(self, price_for, cash):
        for tower_id, level in self.levels.items():
            if (not self.towers[tower_id].optional
                    and self.towers[tower_id].tower_type == 'Crook Boss'
                    and level < self.plan.crook_level_before_next_purchase):
                action = self.plan_actions[tower_id, level + 1]
                price = price_for(action, level)
                return True, action if price is None or price <= cash else None
        return False, None

    def farm_economy_purchase(self, wave, cash, price_for, defense_price, phase_step,
                              *, defense_slack_payouts=0):
        # Only Farm actions in reached phases may be purchased; never jump from
        # phase 6 to F9/F10 before C2's required preceding phase.
        if self.levels.get('B1', -1) < 3 or self.levels.get('C1', -1) < 2:
            return None
        payouts = self.plan.farm_payout_by_level
        income = sum(payouts[level] for tower_id, level in self.levels.items()
                     if self.towers[tower_id].tower_type == 'Farm')
        payouts_left = self.plan.finish_wave - wave - 1
        choices = []
        for index, (available_phase, action) in enumerate(self.later_farm_actions):
            if available_phase > phase_step:
                continue
            current = self.levels.get(action.tower_id)
            if not farm_action_eligible(action, current):
                continue
            price = price_for(action, current)
            gain = payouts[0] if current is None else payouts[action.level] - payouts[current]
            if price is not None and farm_investment_fits(
                    price, gain, cash, income, defense_price, payouts_left,
                    defense_slack_payouts=defense_slack_payouts):
                choices.append((action.operation == 'place', -price, index))
        return self.later_farm_actions[min(choices)[2]][1] if choices else None

    def play_phase(self, phase, deadline):
        actions = list(phase.actions)
        self.session.status('hardcore_purchase_phase', step=phase.step)
        if actions and actions[0].optional:
            if not self.optional_tower or 'X1' not in self.camera.points:
                raise StopRun('XP tower or placement point was not verified.',kind='setup')
            frame, hud = self.read({len(self.levels)}, self.plan.finish_wave - 1)
            if self.try_optional_placement(frame, hud, self.v2_price_for(frame)):
                self.session.status('hardcore_phase_complete', step=phase.step,
                                    wave=self.last_wave, confirmed_actions=self.completed)
            else:
                self.session.status('hardcore_optional_deferred', step=phase.step,
                                    wave=hud.wave, cash=hud.cash)
            return
        while actions and self.session.now() < deadline:
            actions = [action for action in actions if not self.completed_action(action)]
            if not actions:
                break
            # Native XP runs had enough cash at wave 30 to finish C5 after
            # Juggernaut. Carry only that final upgrade through the boundary.
            finish_xp_defense = (phase.step == 14 and len(actions) == 1
                                 and actions[0].tower_id == 'C5' and actions[0].level == 3
                                 and 'X1' in self.levels and self.session.strategy_id == XP_PLAN_ID
                                 and all(self.levels.get(tower_id) == level
                                         for tower_id, level in self.plan.final_required_levels
                                         if tower_id != 'C5'))
            latest = self.plan.finish_wave if finish_xp_defense else self.plan.finish_wave - 1
            self.session.pause(self.frame)
            frame, hud = self.read({len(self.levels)}, latest)
            if actions[0].optional and hud.wave > 26:
                self.session.status('hardcore_optional_skipped',step=phase.step,
                                    reason='wave24_to_26_window_missed',wave=hud.wave)
                return
            price_for = self.v2_price_for(frame)
            if finish_xp_defense and hud.wave == self.plan.finish_wave:
                action = actions[0]
                price = price_for(action, self.levels[action.tower_id])
                if (price is None or hud.cash < price
                        or not self.upgrade(self.towers[action.tower_id], action.level, latest)):
                    # A deferral has sent no upgrade. Wait for a fresh quote
                    # until the result or the existing last-wave guard wins.
                    self.driver.wait(.3)
                continue
            if (phase.step >= 13 and getattr(self,'optional_tower',None) and 'X1' not in self.levels
                    and self.try_optional_placement(frame, hud, price_for)):
                continue
            due, action, defense_price = self.urgent_defense(hud.wave, price_for, hud.cash)
            if due is not None and hud.wave > due and due not in self.missed_defense_deadlines:
                self.missed_defense_deadlines.add(due)
                event = dict(step=phase.step, wave=hud.wave, deadline_wave=due, cash=hud.cash)
                append_jsonl(self.session.output / 'hardcore_defense.jsonl', event)
                self.session.status('hardcore_defense_overdue', **event)
            crook_first, crook_action = self.crook_upgrade_priority(price_for, hud.cash)
            economy = None
            # Reevaluate Farm return after every confirmed action. A future
            # deadline can permit a one-payout investment only if the new
            # defense ETA remains strictly ahead of that deadline. Never
            # postpone an already affordable overdue defense or an unknown
            # critical quote; placed Crooks still take both L2 upgrades first.
            if (not crook_first and phase.step >= 6 and
                    (due is None or defense_price is not None) and
                    not (action is not None and due is not None and hud.wave >= due)):
                slack = max(0, due - hud.wave - 1) if due is not None else 0
                economy = self.farm_economy_purchase(
                    hud.wave, hud.cash, price_for, defense_price, phase.step,
                    defense_slack_payouts=slack)
            if crook_first:
                action = crook_action
                if action is not None:
                    self.session.status('hardcore_crook_priority', step=phase.step,
                                        tower_id=action.tower_id, wave=hud.wave, level=action.level)
            elif economy is not None:
                action = economy
                self.session.status('hardcore_farm_budget', step=phase.step, wave=hud.wave,
                                    tower_id=action.tower_id, protected_defense_price=defense_price)
            elif due is None:
                index = v2_phase_purchase(actions, self.levels,
                                          lambda action: self.towers[action.tower_id].tower_type,
                                          price_for, hud.cash,
                                          highest_upgrade_first=self.plan.highest_upgrade_first)
                action = actions[index] if index is not None else None
            elif action is not None:
                self.session.status('hardcore_defense_priority', step=phase.step,
                                    tower_id=action.tower_id, wave=hud.wave, deadline_wave=due)
            if action is not None:
                tower = self.towers[action.tower_id]
                finished = (self.place(tower, latest) if action.operation == 'place'
                            else self.upgrade(tower, action.level, latest))
                if finished:
                    continue
            if actions[0].optional and not crook_first:
                self.session.status('hardcore_optional_skipped', step=phase.step, reason='price_or_cash_unverified')
                return
            self.driver.wait(.3)
        if actions:
            raise StopRun(f'Timed out waiting for required actions in Hardcore phase {phase.step}.')
        self.session.status('hardcore_phase_complete', step=phase.step, wave=self.last_wave,
                            confirmed_actions=self.completed)

    def run(self):
        result = super().run()
        result['missed_defense_deadlines'] = sorted(self.missed_defense_deadlines)
        result['required_levels_verified'] = all(
            self.levels.get(tower_id) == level for tower_id, level in dict(self.plan.final_required_levels).items()
        )
        xp_mode = getattr(self.session,'strategy_id',None) == XP_PLAN_ID
        result['xp_critical_defense_verified'] = (self.xp_critical_defense_verified()
                                                   if xp_mode else None)
        result['optional_xp_tower'] = self.optional_tower
        result['optional_tower_placed'] = (self.levels.get('X1') == 0) if self.optional_tower else None
        # X1 is included in the existing total action counter. Rotation must
        # distinguish that optional placement from the 75 mandatory actions.
        total_actions = result.get('confirmed_actions')
        optional_actions = int(result['optional_tower_placed'] is True)
        result['core_confirmed_actions'] = (
            total_actions - optional_actions
            if (type(total_actions) is int and total_actions >= optional_actions
                and ('X1' not in self.levels or optional_actions == 1)) else None
        )
        deadline = self.session.now() + RESULT_CONFIRM_SECONDS
        previous = None
        cursor_parked = False
        while self.session.now() < deadline:
            before_pause = self.session.now()
            self.session.pause()
            # A result can appear while the operator is paused. Give both
            # fresh receipt reads the remaining active confirmation time.
            deadline += self.session.now() - before_pause
            if not cursor_parked:
                # A selected tower tooltip can cover the result's mode fields.
                # Clear it once; retain two fresh complete receipt reads below.
                self.driver.move(1450,500)
                cursor_parked = True
            frame = self.session.frame(record_latest=False)
            receipt = read_hardcore_result(frame, self.session.observer, self.ocr)
            if receipt is not None and receipt == previous:
                self.session.save_frame(frame, 'hardcore_result_confirmed.png')
                result.update(outcome=receipt.status, result_wave=receipt.wave,
                              displayed_gems=receipt.displayed_gems, match_seconds=receipt.duration_seconds)
                if receipt.wave != self.plan.finish_wave:
                    result['status'] = ('early_result' if receipt.wave < self.plan.finish_wave
                                        else 'late_result')
                elif (result['target_wave_verified']
                      and (result['required_levels_verified']
                           or (xp_mode and result['xp_critical_defense_verified']))
                      and receipt.displayed_gems == 137 and receipt.status == 'defeat'):
                    result['status'] = 'result_verified'
                else:
                    result['status'] = 'unverified_reward'
                return result
            previous = receipt
            self.driver.wait(.4)
        return result
