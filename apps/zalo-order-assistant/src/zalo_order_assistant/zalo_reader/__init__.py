"""ZaloReader colleague: Zalo Web through playwright-cli. Only this package knows the browser and the selectors."""

from zalo_order_assistant.ports import Mediator
from zalo_order_assistant.zalo_reader.adapter import SeenKeys, ZaloWebAdapter
from zalo_order_assistant.zalo_reader.browser import BrowserDriver
from zalo_order_assistant.zalo_reader.chat import ChatOpener, TargetedPoller
from zalo_order_assistant.zalo_reader.config import ReaderConfig
from zalo_order_assistant.zalo_reader.reader import build_reader_script, build_scroll_script, load_selectors
from zalo_order_assistant.zalo_reader.source import ZaloReader


def create_reader(mediator: Mediator, config: ReaderConfig, seen: SeenKeys) -> ZaloReader:
    selectors = load_selectors(config.selectors_path)
    driver = BrowserDriver(config)
    adapter = ZaloWebAdapter(
        driver,
        seen,
        build_reader_script(selectors),
        scroll_script=lambda dy: build_scroll_script(selectors, dy),
        backfill_max_steps=config.backfill_max_steps,
        backfill_days=config.backfill_days,
        settle_seconds=config.backfill_settle_seconds,
    )
    poller = TargetedPoller(adapter, ChatOpener(driver, selectors), config.zalo_chat)
    return ZaloReader(mediator, poller, driver, poll_interval_seconds=config.poll_interval_seconds)


__all__ = ["ReaderConfig", "SeenKeys", "ZaloReader", "create_reader"]
