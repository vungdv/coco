"""The Zalo reader (ADR-0027): reads every chat of the restaurant's Zalo account in Zalo Web through playwright-cli
and publishes each message to the event queue, the only thing it
talks to. Only this package knows the browser and the selectors."""

from zalo_reader.adapter import ZaloWebAdapter
from zalo_reader.browser import BrowserDriver
from zalo_reader.channel_numbers import NO_NUMBERS, ChannelNumbers
from zalo_reader.config import Config, ReaderConfig
from zalo_reader.inbox import AllChatsPoller, ChatSwitcher
from zalo_reader.login import LoginWatcher
from zalo_reader.ports import EventQueue, LoginQrStore
from zalo_reader.reader import build_login_qr_script, build_reader_script, build_scroll_script, load_selectors
from zalo_reader.source import ZaloReader
from zalo_reader.telemetry import NOOP, Telemetry


def create_reader(
    queue: EventQueue,
    config: ReaderConfig,
    login_qr: LoginQrStore | None = None,
    telemetry: Telemetry = NOOP,
    numbers: ChannelNumbers = NO_NUMBERS,
) -> ZaloReader:
    selectors = load_selectors(config.selectors_path)
    driver = BrowserDriver(config)
    adapter = ZaloWebAdapter(
        driver,
        build_reader_script(selectors),
        scroll_script=lambda dy: build_scroll_script(selectors, dy),
        backfill_max_steps=config.backfill_max_steps,
        backfill_time=config.backfill_time,
        settle_seconds=config.backfill_settle_seconds,
    )
    poller = AllChatsPoller(adapter, ChatSwitcher(driver, selectors))
    login = (
        LoginWatcher(
            driver,
            login_qr,
            build_login_qr_script(selectors),
            refresh_selector=selectors.get("login_qr_refresh", ""),
            ttl_seconds=config.qr_ttl_seconds,
            refresh_seconds=config.qr_refresh_seconds,
        )
        if login_qr is not None
        else None
    )
    return ZaloReader(
        queue,
        poller,
        driver,
        poll_interval_seconds=config.poll_interval_seconds,
        login=login,
        telemetry=telemetry,
        numbers=numbers,
    )


__all__ = ["Config", "ReaderConfig", "ZaloReader", "create_reader"]
