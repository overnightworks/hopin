"""A scheduler whose clock moves only when a test moves it."""

import threading

ARRIVAL_CAP_SECONDS = 5


class ManualScheduler:
    """Runs timers only when the test advances its clock; cancel leaves a started callback alone."""

    def __init__(self):
        self._now = 0.0
        self._timers = []
        self._timer_set = threading.Condition()

    def now(self):
        return self._now

    def call_later(self, delay_seconds, callback):
        timer = ManualTimer(self._now + delay_seconds, callback, delay_seconds)
        with self._timer_set:
            self._timers.append(timer)
            self._timer_set.notify_all()
        return timer

    def wait_for_timer(self, delay_seconds):
        """Waits, on the test's thread, until a timer of this delay is pending; the server sets its timers on its own
        loop, so a test that moves the clock after an effect it caused waits for that timer here first."""
        with self._timer_set:
            return self._timer_set.wait_for(
                lambda: any(timer.pending and timer.delay == delay_seconds for timer in self._timers),
                timeout=ARRIVAL_CAP_SECONDS,
            )

    def pending_timers(self):
        return [timer for timer in self._timers if timer.pending]

    def has_pending_timer(self):
        return bool(self.pending_timers())

    def skip(self, seconds):
        """Move the clock without running the timers that fall due."""
        self._now += seconds

    async def advance(self, seconds):
        target = self._now + seconds
        while due := [timer for timer in self._timers if timer.pending and timer.deadline <= target]:
            timer = min(due, key=lambda candidate: candidate.deadline)
            self._now = max(self._now, timer.deadline)
            timer.pending = False
            await timer.callback()
        self._now = target

    async def run_cancelled(self):
        """Run the callbacks cancelled after they had started, as a real loop does when a timer fires before its
        cancel."""
        for timer in [timer for timer in self._timers if timer.cancelled]:
            await timer.callback()


class ManualTimer:
    def __init__(self, deadline, callback, delay):
        self.deadline = deadline
        self.callback = callback
        self.delay = delay
        self.pending = True
        self.cancelled = False

    def cancel(self):
        self.pending = False
        self.cancelled = True
