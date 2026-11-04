"""CLI dashboard to display recent values reported to Tellor oracles."""

import json
import logging
import warnings
from time import sleep
from typing import List
from typing import Optional

import click
import pandas as pd
from chained_accounts import ChainedAccount
from hexbytes import HexBytes
from telliot_core.apps.telliot_config import TelliotConfig
from telliot_core.cli.utils import async_run

from disputable_values_monitor import WAIT_PERIOD
from disputable_values_monitor.config import AutoDisputerConfig
from disputable_values_monitor.data import Metrics
from disputable_values_monitor.data import MonitoredFeed
from disputable_values_monitor.data import chain_events
from disputable_values_monitor.data import get_events
from disputable_values_monitor.data import get_query_type
from disputable_values_monitor.data import parse_new_report_event
from disputable_values_monitor.discord import alert
from disputable_values_monitor.discord import dispute_alert
from disputable_values_monitor.discord import generic_alert
from disputable_values_monitor.discord import get_alert_bot_1
from disputable_values_monitor.discord import started_alert
from disputable_values_monitor.disputer import dispute
from disputable_values_monitor.utils import Topics
from disputable_values_monitor.utils import clear_console
from disputable_values_monitor.utils import format_values
from disputable_values_monitor.utils import get_logger
from disputable_values_monitor.utils import get_tx_explorer_url
from disputable_values_monitor.utils import select_account

warnings.simplefilter("ignore", UserWarning)
price_aggregator_logger = logging.getLogger("telliot_feeds.sources.price_aggregator")
price_aggregator_logger.handlers = [
    h for h in price_aggregator_logger.handlers if not isinstance(h, logging.StreamHandler)
]

logger = get_logger(__name__)


def print_title_info() -> None:
    """Prints the title info."""
    click.echo("Disputable Values Monitor Starting... 📒🔎📲")


def describe_feed(feed: MonitoredFeed) -> str:
    """Human-readable one-liner for a monitored feed and its thresholds."""
    try:
        descriptor = json.loads(feed.feed.query.descriptor)
    except (TypeError, ValueError):
        descriptor = {}
    label = str(descriptor.get("type") or get_query_type(feed.feed.query))
    if descriptor.get("asset") and descriptor.get("currency"):
        label += f" {descriptor['asset'].upper()}/{descriptor['currency'].upper()}"
    thresholds = feed.thresholds
    if thresholds.metric == Metrics.Percentage:
        limits = f"alert>{thresholds.alrt_amount:.0%} dispute>{thresholds.disp_amount:.0%}"
    elif thresholds.metric == Metrics.Range:
        limits = f"alert>{thresholds.alrt_amount} dispute>{thresholds.disp_amount}"
    else:
        limits = "equality"
    return f"{label} ({limits})"


def format_startup_config(
    monitored_feeds: List[MonitoredFeed],
    account: Optional[ChainedAccount],
    is_disputing: bool,
    wait: int,
) -> str:
    """Build the startup alert body: run mode, poll interval, and feed thresholds."""
    if is_disputing and account is not None:
        mode = f"auto-disputing with account: {account.name}"
    else:
        mode = "alerts only (no account)"
    lines = [
        f"Mode: {mode}",
        f"Poll interval: {wait}s",
        f"Monitored feeds ({len(monitored_feeds)}):",
    ]
    lines += [f"  - {describe_feed(feed)}" for feed in monitored_feeds]
    return "\n".join(lines)


@click.command()
@click.option(
    "-av",
    "--all-values",
    is_flag=True,
    default=False,
    show_default=True,
    help="if set, get alerts for all values",
)
@click.option(
    "-a",
    "--account-name",
    help="the name of a ChainedAccount to dispute with",
    type=str,
)
@click.option(
    "-pwd",
    "--password",
    help="password for your account (req'd if -sc is used)",
    type=str,
)
@click.option(
    "-w",
    "--wait",
    help="how long to wait between checks",
    type=int,
    default=WAIT_PERIOD,
)
@click.option(
    "-d",
    "--is-disputing",
    help="enable automatic disputing on chain (CAUTION: BE SURE YOU UNDERSTAND HOW DISPUTES WORK)",
    is_flag=True,
)
@click.option(
    "-c",
    "--confidence-threshold",
    help="set general confidence percentage threshold for monitoring only",
    type=float,
    default=0.1,
)
@click.option(
    "--initial_block_offset",
    help="the number of blocks to look back when first starting the DVM",
    type=int,
    default=0,
)
@click.option(
    "-sc",
    "skip_confirmations",
    help="skip confirm configuration (unsafe start)",
    is_flag=True,
)
@async_run  # type: ignore[untyped-decorator]  # async_run ships no annotations
async def main(
    all_values: bool,
    wait: int,
    account_name: str,
    is_disputing: bool,
    confidence_threshold: float,
    initial_block_offset: int,
    skip_confirmations: bool,
    password: Optional[str],
) -> None:
    """CLI dashboard to display recent values reported to Tellor oracles."""
    # Raises exception if no webhook url is found
    _ = get_alert_bot_1()
    await start(
        all_values=all_values,
        wait=wait,
        account_name=account_name,
        is_disputing=is_disputing,
        confidence_threshold=confidence_threshold,
        initial_block_offset=initial_block_offset,
        skip_confirmations=skip_confirmations,
        password=password,
    )


async def start(
    all_values: bool,
    wait: int,
    account_name: str,
    is_disputing: bool,
    confidence_threshold: float,
    initial_block_offset: int,
    skip_confirmations: bool,
    password: Optional[str],
) -> None:
    """Start the CLI dashboard."""
    cfg = TelliotConfig()
    cfg.main.chain_id = 1
    disp_cfg = AutoDisputerConfig(
        is_disputing=is_disputing,
        confidence_threshold=confidence_threshold,
    )
    print_title_info()

    if disp_cfg.config_error:
        logger.error(disp_cfg.config_error)
        return

    if not disp_cfg.monitored_feeds:
        logger.error("No feeds set for monitoring, please check configs in ./disputer-config.yaml")
        return

    monitored_feeds: List[MonitoredFeed] = disp_cfg.monitored_feeds

    if not account_name and is_disputing:
        logger.error("auto-disputing enabled, but no account provided (see --help)")
        return

    if is_disputing:
        click.echo("🛡️ DVM is auto-disputing configured feeds at custom thresholds 🛡️")
    else:
        click.echo("DVM is alerting at global percentage 📣")

    account: ChainedAccount = select_account(cfg, account_name, password, skip_confirmations)
    if account is None and is_disputing:
        logger.error("No account selected for disputing")
        return

    # Password (if any) accepted at this point: announce the monitoring config
    started_alert(format_startup_config(monitored_feeds, account, is_disputing, wait))

    display_rows = []
    displayed_events = set()

    sleep(10)

    # Build query if filter is set
    empty_config_logged = False
    while True:

        # Reload config every poll: picks up live disputer-config.yaml edits, and
        # resets monitored-feed attributes that matching mutates during the loop
        # (a generic query_type feed like EVMCall is replaced in-place with the
        # concrete feed of whichever report matched it first, which would
        # otherwise stop later reports with different params from matching).
        disp_cfg = AutoDisputerConfig(
            is_disputing=is_disputing,
            confidence_threshold=confidence_threshold,
        )
        if disp_cfg.config_error:
            logger.error(disp_cfg.config_error)
            return
        if not disp_cfg.monitored_feeds:
            if not empty_config_logged:
                logger.error("No valid feeds loaded from ./disputer-config.yaml, retrying next poll")
                empty_config_logged = True
            sleep(wait)
            continue
        empty_config_logged = False
        monitored_feeds = disp_cfg.monitored_feeds

        # Fetch NewReport events
        event_lists = await get_events(
            cfg=cfg,
            contract_name="tellor360-oracle",
            topics=[Topics.NEW_REPORT],
            inital_block_offset=initial_block_offset,
        )
        tellor360_events = await chain_events(
            cfg=cfg,
            # addresses are for token contract
            chain_addy={
                1: "0x88dF592F8eb5D7Bd38bFeF7dEb0fBc02cf3778a0",
                11155111: "0x80fc34a2f9FfE86F41580F47368289C402DEc660",
            },
            topics=[[Topics.NEW_ORACLE_ADDRESS], [Topics.NEW_PROPOSED_ORACLE_ADDRESS]],
            inital_block_offset=initial_block_offset,
        )
        event_lists += tellor360_events
        for event_list in event_lists:
            # event_list = [(80001, EXAMPLE_NEW_REPORT_EVENT)]
            if not event_list:
                continue
            for chain_id, event in event_list:

                cfg.main.chain_id = chain_id
                if (
                    HexBytes(Topics.NEW_ORACLE_ADDRESS) in event.topics
                    or HexBytes(Topics.NEW_PROPOSED_ORACLE_ADDRESS) in event.topics
                ):
                    link = get_tx_explorer_url(cfg=cfg, tx_hash=event.transactionHash.hex())
                    msg = f"\n❗NEW ORACLE ADDRESS ALERT❗\nChain: {chain_id}\n{link}"
                    generic_alert(msg=msg)
                    continue

                try:
                    new_report = await parse_new_report_event(
                        cfg=cfg,
                        monitored_feeds=monitored_feeds,
                        log=event,
                        confidence_threshold=confidence_threshold,
                        oracle_address=disp_cfg.oracle_address,
                    )
                except Exception as e:
                    logger.error(f"unable to parse new report event on chain_id {chain_id}: {e}")
                    continue

                # Skip duplicate & missing events
                if new_report is None or new_report.tx_hash in displayed_events:
                    continue
                displayed_events.add(new_report.tx_hash)

                # Refesh
                clear_console()
                print_title_info()

                if is_disputing:
                    click.echo("Valid disputing scheme loaded...")

                alert(all_values, new_report)

                if is_disputing and new_report.disputable:
                    success_msg = await dispute(cfg, disp_cfg, account, new_report)
                    if success_msg:
                        dispute_alert(success_msg, new_report)

                display_rows.append(
                    (
                        new_report.tx_hash,
                        new_report.submission_timestamp,
                        new_report.query_type,
                        new_report.value,
                        new_report.alertable_str,
                        new_report.disputable_str,
                        new_report.asset,
                        new_report.currency,
                        new_report.chain_id,
                        new_report.link,
                    )
                )

                # Prune display
                if len(display_rows) > 10:
                    # sort by timestamp
                    display_rows = sorted(display_rows, key=lambda x: x[1])
                    displayed_events.remove(display_rows[0][0])
                    del display_rows[0]

                # Display table
                (
                    _,
                    timestamp,
                    query_type,
                    values,
                    alertable_strs,
                    disputable_strs,
                    assets,
                    currencies,
                    chain,
                    links,
                ) = zip(*display_rows)

                dataframe_state = dict(
                    When=timestamp,
                    QueryType=query_type,
                    Asset=assets,
                    Currency=currencies,
                    # split length of characters in the Values' column that overflow when displayed in cli
                    Value=values,
                    Alertable=alertable_strs,
                    Disputable=disputable_strs,
                    ChainId=chain,
                    Transaction=links,
                )
                df = pd.DataFrame.from_dict(dataframe_state)
                df = df.sort_values("When")
                df["Value"] = df["Value"].apply(format_values)
                print(df.to_markdown(index=False), end="\r")
                df.to_csv("table.csv", mode="a", header=False)

        sleep(wait)


if __name__ == "__main__":
    main()
