"""A scheduler whose clock moves only when a test moves it, and with it, where the test gives one, the Redis clock."""

import threading

ARRIVAL_CAP_SECONDS = 5


class ManualScheduler:
    """Runs timers only when the test advances its clock; cancel leaves a started callback alone. An advance moves the
    `redis_clock` with it and ends the host graces that fall due, in turn with the timers."""

    def __init__(self, redis_clock=None):
        self._redis_clock = redis_clock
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
        """Move this process's clock alone, without running the timers that fall due."""
        self._now += seconds

    async def advance(self, seconds):
        target = self._now + seconds
        while True:
            due = [timer for timer in self._timers if timer.pending and timer.deadline <= target]
            timer = min(due, key=lambda candidate: candidate.deadline, default=None)
            until = target if timer is None else max(self._now, timer.deadline)
            await self._pass_until(until)
            if timer is not None and timer.pending and timer.deadline <= self._now:
                timer.pending = False
                await timer.callback()
            elif timer is None and self._now >= target:
                return

    async def _pass_until(self, until):
        """Move the clocks to `until`, or to the next host grace that falls due before, and end what is due."""
        if self._redis_clock is None:
            self._now = until
            return
        grace_in = self._redis_clock.seconds_to_next_grace()
        if grace_in is not None:
            until = min(until, self._now + grace_in)
        passed, self._now = until - self._now, until
        await self._redis_clock.pass_seconds(passed)
        await self._redis_clock.end_due_graces()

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
