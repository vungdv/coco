"""ZaloReader colleague: Zalo Web through playwright-cli. Only this package knows the browser and the selectors."""

from assistant.ports import Mediator
from assistant.zalo_reader.adapter import ZaloWebAdapter
from assistant.zalo_reader.browser import BrowserDriver
from assistant.zalo_reader.chat import ChatOpener, TargetedPoller
from assistant.zalo_reader.config import ReaderConfig
from assistant.zalo_reader.reader import build_reader_script, build_scroll_script, load_selectors
from assistant.zalo_reader.source import ZaloReader


def create_reader(mediator: Mediator, config: ReaderConfig) -> ZaloReader:
    selectors = load_selectors(config.selectors_path)
    driver = BrowserDriver(config)
    adapter = ZaloWebAdapter(
        driver,
        build_reader_script(selectors),
        scroll_script=lambda dy: build_scroll_script(selectors, dy),
        backfill_max_steps=config.backfill_max_steps,
        backfill_hours=config.backfill_hours,
        settle_seconds=config.backfill_settle_seconds,
    )
    poller = TargetedPoller(adapter, ChatOpener(driver, selectors), config.zalo_chat)
    return ZaloReader(mediator, poller, driver, poll_interval_seconds=config.poll_interval_seconds)


__all__ = ["ReaderConfig", "ZaloReader", "create_reader"]
