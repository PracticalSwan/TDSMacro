"""Small runtime proof transaction for the authorized v1 loadout profiles.

Sparse targets are temporarily filled to a positively mapped full five, then
only sentinels are removed in reverse.  Emptiness is never read.  This module
is not an auto-equip, preset selector, or additional recognition subsystem.
"""
from dataclasses import asdict, dataclass

from .control import StopRun
from .loadout import (
    INVENTORY_LIST_STATES,
    SELECTED_INVENTORY_SLOTS,
    SELECTED_INVENTORY_SLOTS_HIGH,
    crook_golden_disabled,
    read_selected_tower,
    same_inventory_button,
    scout_golden_enabled,
)
from .loadout import named_inventory_action_point
from .recording import append_jsonl
from .registry import OPTIONAL_TOWERS


AUTHORIZED_SCOPE = "owner_authorized_loadout_proof"
CORE_LOADOUT = ((1, "boomerang"), (2, "crook boss"), (3, "farm"))
PROOF_OPTIONAL_KEYS = frozenset({"golden_scout", "operator", "juggernaut", "enforcer", "kingpin", "military_base", "mecha_base"})
XP_TOWERS = frozenset(OPTIONAL_TOWERS[key].name.casefold() for key in PROOF_OPTIONAL_KEYS)


@dataclass(frozen=True)
class LoadoutProofPlan:
    required: tuple[tuple[int, str], ...]
    sentinels: tuple[str, ...]
    perks: tuple[tuple[int, str], ...]

    @classmethod
    def for_strategy(cls, strategy, optional=None):
        key = str(strategy).casefold().replace(" ", "_")
        if key == "golden_scout_nine":
            raise StopRun("Golden Scout 9 is retired and cannot be selected.", kind="setup")
        if key == "golden_scout_ten":
            return cls(((1, "scout"),), ("boomerang", "crook boss", "farm", "operator"), ((1, "golden"),))
        if key == "hardcore_gems_three":
            return cls(CORE_LOADOUT, ("operator", "scout"), ((2, "regular"),))
        if key != "hardcore_gems_xp" or optional not in PROOF_OPTIONAL_KEYS:
            raise StopRun("Only the three known v1 loadout profiles are supported.", kind="setup")
        name = OPTIONAL_TOWERS[optional].name.casefold()
        sentinels = ("operator",) if name == "scout" else ("scout",)
        perks = ((2, "regular"),) + (((4, "golden"),) if name == "scout" else ())
        return cls(CORE_LOADOUT + ((4, name),), sentinels, perks)

    def __post_init__(self):
        required = tuple((slot, str(name).casefold()) for slot, name in self.required)
        sentinels = tuple(str(name).casefold() for name in self.sentinels)
        perks = tuple((slot, str(kind).casefold()) for slot, kind in self.perks)
        object.__setattr__(self, "required", required)
        object.__setattr__(self, "sentinels", sentinels)
        object.__setattr__(self, "perks", perks)
        if required == ((1, "scout"),):
            exact = (("boomerang", "crook boss", "farm", "operator"), ((1, "golden"),))
        elif required == CORE_LOADOUT:
            exact = (("operator", "scout"), ((2, "regular"),))
        elif (len(required) == 4 and required[:3] == CORE_LOADOUT
              and required[3][0] == 4 and required[3][1] in XP_TOWERS):
            optional = required[3][1]
            exact = (("operator",) if optional == "scout" else ("scout",),
                     ((2, "regular"),) + (((4, "golden"),) if optional == "scout" else ()))
        else:
            raise StopRun("Only an exact authorized v1 loadout profile is supported.", kind="setup")
        if sentinels != exact[0] or perks != exact[1]:
            raise StopRun("Sentinels and perk guards must match the exact v1 profile.", kind="setup")

    def perk_for(self, slot):
        return dict(self.perks).get(slot)


class CausalLoadoutProver:
    """One explicit, non-resumable transaction for one live Session."""

    def __init__(self, session, navigator, journal, *, scope):
        if scope != AUTHORIZED_SCOPE:
            raise StopRun("Causal loadout proof requires its explicit owner scope.", kind="setup")
        if getattr(session, "auto_equip", True) is not False:
            raise StopRun("AutoEquip cannot authorize causal loadout proof.", kind="setup")
        self.session, self.navigator, self.journal, self._plan = session, navigator, journal, None
        self._invalid, self._last_identity = False, None

    def invalidate(self, reason):
        if not self._invalid:
            self._invalid = True
            self._journal("proof_invalidated", reason=reason)

    def _journal(self, event, **data):
        try:
            append_jsonl(self.journal, {"event": event, "scope": AUTHORIZED_SCOPE, **data})
        except OSError as exc:
            raise StopRun("Cannot record the loadout transaction; no further input.", kind="storage") from exc

    def _fail(self, message, kind="setup"):
        self.invalidate(message)
        raise StopRun(message, kind=kind)

    def _frame(self):
        self._ensure_live()
        frame = self.session.frame(record_latest=False)
        if self.session.observer.observe(frame).state not in INVENTORY_LIST_STATES:
            self._fail("Loadout proof requires a verified inventory state.")
        return frame

    def _ensure_live(self):
        if self._invalid:
            raise StopRun("Proof invalidated; start a fresh explicit transaction.", kind="setup")
        self.session.driver.check()

    def _stable(self, expected=None, perk_slot=None, *, transition_from=None):
        deadline, last, identities, perks = self.session.now() + 5, None, 0, 0
        while self.session.now() < deadline:
            frame = self._frame()
            observed = read_selected_tower(frame, self.session.ocr)
            if transition_from is not None and observed == transition_from:
                # Inventory may still render the exact pre-click details.
                # Observe within this deadline; never repeat any input.
                identities = perks = 0
                last = None
                self.session.driver.wait(.15)
                continue
            if observed == expected:
                transition_from = None
            if expected is not None and observed is not None and observed != expected:
                self._fail(f"Readable selected identity mismatch: expected {expected}, read {observed}.", kind="failure")
            matched = observed is not None and (expected is None or observed == expected)
            identities = identities + 1 if matched and observed == last else 1 if matched else 0
            positive = matched and (perk_slot is None or self._perk_positive(observed[0], frame, perk_slot))
            perks = perks + 1 if positive else 0
            last = observed
            if identities >= 2 and perks >= 2:
                self._last_identity = observed
                return observed
            self.session.driver.wait(.15)
        self._fail(f"Selected details did not verify twice in five seconds: {expected}.")

    def _perk_positive(self, name, frame, slot):
        kind = self._plan.perk_for(slot)
        if kind == "golden":
            return name == "scout" and scout_golden_enabled(frame)
        if kind == "regular":
            return name == "crook boss" and crook_golden_disabled(frame)
        return True

    def _guarded_click(self, point, required, expected, perk_slot, label, action=False):
        self._journal(f"{label}_before", required=required, point=point, expected=expected)
        previous = self.session.driver.before_click
        try:
            def gate():
                if previous:
                    previous()
                frame = self._frame()
                if action:
                    fresh = named_inventory_action_point(frame, required[0], required[1], self.session.ocr)
                else:
                    fresh = read_selected_tower(frame, self.session.ocr)
                if action and (fresh is None or not same_inventory_button(fresh, point)):
                    raise StopRun(f"The {label} name/action point changed; no input sent.", kind="setup")
                if not action and fresh != required:
                    raise StopRun(f"The {label} precondition changed; no input sent.", kind="setup")

            self.session.driver.before_click = gate
            self.session.driver.click(*point)
            observed = self._stable(expected, perk_slot, transition_from=required)
        except Exception as exc:
            self.invalidate(f"{label}_error:{type(exc).__name__}")
            raise
        finally:
            self.session.driver.before_click = previous
        self._journal(f"{label}_after", before=required, after=observed)
        return observed

    def _indexed(self, slot, expected_name, perk_slot=None):
        if self._last_identity is None:
            self._last_identity = read_selected_tower(self._frame(), self.session.ocr)
        current = self._last_identity
        if current is None or current[0] == expected_name:
            base = "farm" if expected_name == "boomerang" else "boomerang"
            current = self.navigator.search_tower(base)
            if current is None or current[0] != base:
                self._fail("The different-base indexed identity was not verified by Navigator.")
            self._last_identity = current
        return self._guarded_click(_slot_point(slot), current, (expected_name, "unequip"), perk_slot, f"slot_{slot}")

    def _button_point(self, name, action):
        deadline, point, matches = self.session.now() + 5, None, 0
        while self.session.now() < deadline:
            observed = named_inventory_action_point(self._frame(), name, action, self.session.ocr)
            if observed is not None and point is not None and same_inventory_button(observed, point):
                matches += 1
            elif observed is not None:
                point, matches = observed, 1
            else:
                point, matches = None, 0
            if matches >= 2:
                self._last_identity = (name, action)
                return point
            self.session.driver.wait(.15)
        self._fail(f"The exact named {action} point did not verify twice in five seconds.")

    def _action(self, name, action):
        expected = (name, "unequip" if action == "equip" else "equip")
        return self._guarded_click(self._button_point(name, action), (name, action), expected, None, "action", action=True)

    def _equip(self, sentinel):
        found = self.navigator.search_tower(sentinel)
        if found != (sentinel, "equip"):
            self._fail(f"Sentinel {sentinel} is already equipped or its exact details changed.")
        self._last_identity = found
        self._action(sentinel, "equip")

    def _verify_slots(self, mapped):
        return {slot: self._indexed(slot, name, slot) for slot, name in sorted(mapped.items())}

    def _remove(self, mapped, slot, sentinel):
        # The preceding prefix verification already bound this last sentinel
        # to its index. Fresh named button checks guard the removal itself.
        if slot != max(mapped) or mapped[slot] != sentinel:
            self._fail("Only the positively known trailing sentinel can be removed.")
        self._action(sentinel, "unequip")
        del mapped[slot]
        self._journal("sentinel_removed", slot=slot, sentinel=sentinel, remaining=mapped)
        self._verify_slots(mapped)

    def prove(self, plan):
        self._plan = plan
        self._ensure_live()
        try:
            self._journal("proof_started", plan=asdict(plan))
            mapped = dict(plan.required)
            self._verify_slots(mapped)
            for index, sentinel in enumerate(plan.sentinels):
                self._equip(sentinel)
                mapped[len(plan.required) + index + 1] = sentinel
                self._verify_slots(mapped)
            for slot, sentinel in sorted(((slot, name) for slot, name in mapped.items() if name in plan.sentinels), reverse=True):
                self._remove(mapped, slot, sentinel)
            result = tuple(mapped.get(slot, "") for slot in range(1, 6))
            self._journal("proof_completed_runtime_only", result=result)
            self.invalidate("proof_completed_runtime_only")
            return result
        except Exception as exc:
            self.invalidate(f"proof_error:{type(exc).__name__}")
            raise


def _slot_point(slot):
    normal, high = SELECTED_INVENTORY_SLOTS[slot - 1], SELECTED_INVENTORY_SLOTS_HIGH[slot - 1]
    top, bottom = max(normal[1], high[1]), min(normal[3], high[3])
    return ((normal[0] + normal[2]) // 2, top + (bottom - top) // 2)
