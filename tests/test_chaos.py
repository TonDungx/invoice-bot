"""The promise of the simulated faults: three tries per step are always enough."""
import itertools
import random

from portals.common import Chaos

TRIES = 3


class Script:
    """Stands in for random.Random: returns the wanted faults in order, then none."""
    def __init__(self, faults):
        self.faults = iter(faults)

    def uniform(self, low, high):
        return 0

    def choices(self, options, weights):
        return [next(self.faults, None)]


def bot_step_succeeds(chaos, signed_in_first):
    """The requests of bot/runner.py. Sign-in is three requests, a page or a download is one."""
    session = not signed_in_first  # otherwise still signed in from the step before

    def request():
        nonlocal session
        fault = chaos.next_fault("bot")
        session = session and fault != "expire"
        return fault != "500"

    def sign_in():
        nonlocal session
        for _ in range(TRIES):
            if not request() or not request():  # form, submit
                continue
            session = True
            if request() and session:  # landing page
                return True
        return False

    if signed_in_first and not sign_in():
        return False
    for _ in range(TRIES):
        answered = request()
        if answered and session:
            return True
        if answered and not sign_in():
            return False
    return False


def test_every_possible_start_can_be_passed():
    """All 3^10 ways the first ten requests can go wrong."""
    for faults in itertools.product([None, "500", "expire"], repeat=10):
        chaos = Chaos(True)
        chaos.rng = Script(faults)
        assert bot_step_succeeds(chaos, signed_in_first=True), faults


def test_long_runs_with_many_faults():
    rng = random.Random(1)
    for _ in range(300):
        chaos = Chaos(True)
        chaos.rng = Script([rng.choice([None, "500", "500", "expire"]) for _ in range(2000)])
        assert bot_step_succeeds(chaos, signed_in_first=True)
        assert all(bot_step_succeeds(chaos, signed_in_first=False) for _ in range(40))


def test_other_visitors_do_not_use_up_the_clean_requests():
    chaos = Chaos(True)
    chaos.rng = Script(["500", "500", "500", *[None] * 20, "500"])
    assert [chaos.next_fault("bot") for _ in range(3)] == ["500", "500", None]
    for _ in range(20):
        chaos.next_fault("visitor")
    assert chaos.next_fault("bot") is None
