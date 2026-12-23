import os
import signal

import pytest

from assistant.shutdown import SIGNALS, Shutdown


def send(signum: int) -> None:
    """Send this signal to the test's own process; Python runs its handler before the next line."""
    os.kill(os.getpid(), signum)


# --- main scenario ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("signum", SIGNALS, ids=lambda s: signal.Signals(s).name)
def test_a_signal_asks_for_a_stop_and_names_the_exit_code(signum: int) -> None:
    """Given the signals caught, when Ctrl+C, a closed terminal or `kill` comes, then the stop is set and the exit code
    is the one a shell reports for that signal: protects against a stop that kills the run in the middle of an event,
    and a script that cannot tell a stop from a clean end."""
    shutdown = Shutdown()

    with shutdown.on_signals():
        send(signum)

    assert shutdown.stop.is_set()
    assert shutdown.exit_code() == 128 + signum


def test_with_no_signal_the_exit_code_is_0() -> None:
    """Given no signal, when the run ends, then the exit code is 0: protects a clean end from being reported as a
    stop."""
    assert Shutdown().exit_code() == 0


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_second_signal_stops_at_once() -> None:
    """Given a stop asked for while an event is still being handled, when Ctrl+C comes again, then the run is ended at
    once: protects against a call that hangs and holds the stop forever."""
    shutdown = Shutdown()

    with shutdown.on_signals(), pytest.raises(SystemExit) as exit:
        send(signal.SIGINT)
        send(signal.SIGINT)

    assert exit.value.code == 128 + signal.SIGINT


def test_ctrl_c_says_the_run_stops_after_the_event_in_hand(capsys: pytest.CaptureFixture[str]) -> None:
    """Given the signals caught, when Ctrl+C comes, then stderr says the run stops after the event in hand and how to
    stop now, and stdout gets nothing: protects the user from thinking the first Ctrl+C was ignored, and the lines of
    stdout from a message that is not a decision."""
    with Shutdown().on_signals():
        send(signal.SIGINT)

    printed = capsys.readouterr()
    assert printed.err == "stopping after the event in hand; press Ctrl+C again to stop now\n"
    assert printed.out == ""


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP], ids=lambda s: signal.Signals(s).name)
def test_a_signal_with_no_one_at_the_terminal_writes_nothing(signum: int, capsys: pytest.CaptureFixture[str]) -> None:
    """Given the signals caught, when `kill` comes or the terminal is closed, then nothing is written: protects the
    stop from failing on a write to a terminal that is gone."""
    with Shutdown().on_signals():
        send(signum)

    assert capsys.readouterr().err == ""


def test_the_handlers_from_before_come_back_after_the_block() -> None:
    """Given the signals caught in a block, when it ends, then each signal has its handler from before: protects the
    rest of the process (here, pytest's own Ctrl+C) from a handler that outlives the run."""
    before = {signum: signal.getsignal(signum) for signum in SIGNALS}

    with Shutdown().on_signals():
        assert all(signal.getsignal(signum) != before[signum] for signum in SIGNALS)

    assert {signum: signal.getsignal(signum) for signum in SIGNALS} == before
