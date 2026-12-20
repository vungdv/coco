"""The Zalo reader (ADR-0027): reads the shop's Zalo group in Zalo Web through playwright-cli and publishes each
message to the event queue, the only thing it talks to. Only this package knows the browser and the selectors."""

from zalo_reader.adapter import ZaloWebAdapter
from zalo_reader.browser import BrowserDriver
from zalo_reader.chat import ChatOpener, TargetedPoller
from zalo_reader.config import Config, ReaderConfig
from zalo_reader.ports import EventQueue
from zalo_reader.reader import build_reader_script, build_scroll_script, load_selectors
from zalo_reader.source import ZaloReader


def create_reader(queue: EventQueue, config: ReaderConfig) -> ZaloReader:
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
    poller = TargetedPoller(adapter, ChatOpener(driver, selectors), config.zalo_chat)
    return ZaloReader(queue, poller, driver, poll_interval_seconds=config.poll_interval_seconds)


__all__ = ["Config", "ReaderConfig", "ZaloReader", "create_reader"]
