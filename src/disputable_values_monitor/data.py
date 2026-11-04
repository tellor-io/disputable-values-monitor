"""Get and parse NewReport events from Tellor oracles."""

import asyncio
import json
import math
from dataclasses import dataclass
from dataclasses import field
from enum import Enum
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import Tuple
from typing import Union

import eth_abi
from chained_accounts import ChainedAccount
from clamfig.base import Registry
from hexbytes import HexBytes
from telliot_core.apps.telliot_config import TelliotConfig
from telliot_core.contract.contract import Contract
from telliot_core.directory import contract_directory
from telliot_core.model.base import Base
from telliot_feeds.datafeed import DataFeed
from telliot_feeds.datasource import DataSource
from telliot_feeds.feeds import CATALOG_FEEDS
from telliot_feeds.feeds import DATAFEED_BUILDER_MAPPING
from telliot_feeds.queries.abi_query import AbiQuery
from telliot_feeds.queries.json_query import JsonQuery
from telliot_feeds.queries.query import OracleQuery
from telliot_feeds.queries.query_catalog import query_catalog
from web3 import Web3
from web3._utils.events import get_event_data
from web3.exceptions import ExtraDataLengthError
from web3.middleware import ExtraDataToPOAMiddleware
from web3.types import LogReceipt

from disputable_values_monitor import ALWAYS_ALERT_QUERY_TYPES
from disputable_values_monitor import NEW_REPORT_ABI
from disputable_values_monitor.discord import generate_alert_msg
from disputable_values_monitor.discord import send_discord_msg
from disputable_values_monitor.utils import NewReport
from disputable_values_monitor.utils import alertable_str
from disputable_values_monitor.utils import are_all_attributes_none
from disputable_values_monitor.utils import disputable_str
from disputable_values_monitor.utils import get_logger
from disputable_values_monitor.utils import get_tx_explorer_url

logger = get_logger(__name__)


class Metrics(Enum):
    Percentage = "percentage"
    Equality = "equality"
    Range = "range"


start_block: Dict[int, int] = {}

# The Equality advisory is re-triggered every time config is rebuilt (each poll),
# so log it once per process instead of spamming the dashboard.
_EQUALITY_WARNING_SHOWN = False


@dataclass
class Thresholds(Base):
    """
    Thresholds for sending alerts and disputes.

    amount (Optional[int]) -- amount of tolerated difference between
    submitted on-chain values and trusted values from telliot.

    metric (Metrics) -- type of threshold

    If self.metric == "percentage", amount is a percent with a minimum of 0
    If self.metric == "equality", amount is None
    If self.metric == "range", amount is the maximum distance an on-chain value can have from
    the trusted value from telliot
    """

    metric: Metrics
    alrt_amount: Union[int, float, None]
    disp_amount: Union[int, float, None]

    def __post_init__(self) -> None:

        global _EQUALITY_WARNING_SHOWN

        if self.metric == Metrics.Equality:
            if not _EQUALITY_WARNING_SHOWN:
                # Thresholds is constructed per parsed report and on every config
                # rebuild, so without this guard the message repeats endlessly.
                logger.warning("Equality threshold selected, ignoring amount")
                _EQUALITY_WARNING_SHOWN = True
            self.alrt_amount = None
            self.disp_amount = None

        if self.metric != Metrics.Equality:
            if self.alrt_amount is None:
                raise ValueError(f"{self.metric} threshold type selected, alrt_amount cannot be None")

            if self.alrt_amount < 0:
                raise ValueError(f"{self.metric} threshold type selected, alrt_amount cannot be negative")


Reportable = Union[str, bytes, float, int, tuple[Any], None]


@dataclass
class MonitoredFeed(Base):
    feed: DataFeed[Any]
    thresholds: Thresholds
    # Not part of config identity. Each check records the trusted value it
    # fetched so the alert can show it; the next check overwrites this.
    last_trusted_value: Any = field(default=None, init=False, compare=False, repr=False)

    async def is_alertable(
        self,
        cfg: TelliotConfig,
        reported_val: Reportable,
    ) -> Optional[bool]:
        """Check if the reported value is alertable."""
        self.last_trusted_value = None
        if reported_val is None:
            logger.error("Need reported value to check alertability")
            return None

        if get_query_type(self.feed.query) == "EVMCall":

            if not isinstance(reported_val, tuple):
                logger.warning(f"EVMCall reported value is not decodable: {reported_val!r}")
                return None

            block_timestamp = reported_val[1]
            reported_val = HexBytes(reported_val[0])
            cfg.main.chain_id = self.feed.query.chainId

            block_number = get_block_number_at_timestamp(cfg, block_timestamp)

            trusted_val, _ = await general_fetch_new_datapoint(self.feed, block_number)
            if not isinstance(trusted_val, tuple):
                logger.warning(f"Bad value response for EVMCall: {trusted_val}")
                return None

            if trusted_val[0] is None:
                logger.warning(f"Unable to fetch trusted value for EVMCall: {trusted_val}")
                return None
            trusted_val = HexBytes(trusted_val[0])

        else:
            trusted_val, _ = await general_fetch_new_datapoint(self.feed)

        if trusted_val is None:
            logger.warning(f"trusted val was {trusted_val}")
            return None
        self.last_trusted_value = trusted_val

        if isinstance(reported_val, (str, bytes, float, int, tuple)) and isinstance(
            trusted_val, (str, bytes, float, int, tuple)
        ):

            if self.thresholds.metric == Metrics.Percentage:

                if not trusted_val:
                    logger.warning(
                        f"Telliot val for {self.feed.query} found to be 0. Reported value was {reported_val!r}"
                        "Please double check telliot value before disputing."
                    )
                    return None

                if isinstance(trusted_val, (str, bytes, tuple)) or isinstance(reported_val, (str, bytes, tuple)):
                    logger.error("Cannot evaluate percent difference on text/addresses/bytes")
                    return None
                if self.thresholds.alrt_amount is None:
                    logger.error("Please set an alrt_amount to measure percent difference")
                    return None
                percent_diff: float = (reported_val - trusted_val) / trusted_val

                return bool(float(abs(percent_diff)) >= self.thresholds.alrt_amount)

            elif self.thresholds.metric == Metrics.Range:

                if isinstance(trusted_val, (str, bytes, tuple)) or isinstance(reported_val, (str, bytes, tuple)):
                    logger.error("Cannot evaluate range on text/addresses/bytes")

                if self.thresholds.alrt_amount is None:
                    logger.error("Please set a threshold amount to measure range")
                    return None
                # text/bytes values log an error above and raise TypeError here; the
                # caller catches it, matching the pre-typing behavior exactly.
                range_: float = abs(reported_val - trusted_val)  # type: ignore[operator]
                return range_ >= self.thresholds.alrt_amount

            elif self.thresholds.metric == Metrics.Equality:

                # if we have two bytes strings (not raw bytes)
                if (
                    (isinstance(reported_val, str))
                    and (isinstance(trusted_val, str))
                    and reported_val.startswith("0x")
                    and trusted_val.startswith("0x")
                ):
                    return trusted_val.lower() != reported_val.lower()
                return bool(trusted_val != reported_val)

            else:
                logger.error("Attemping comparison with unknown threshold metric")
                return None
        else:
            logger.error(
                f"Unable to compare telliot val {trusted_val!r} of type {type(trusted_val)}"
                f"with reported val {reported_val!r} of type {type(reported_val)} on chain_id {cfg.main.chain_id}"
            )
            return None

    async def is_disputable(
        self,
        cfg: TelliotConfig,
        reported_val: Reportable,
    ) -> Optional[bool]:
        """Check if the reported value is disputable."""
        self.last_trusted_value = None
        if reported_val is None:
            logger.error("Need reported value to check disputability")
            return None

        if get_query_type(self.feed.query) == "EVMCall":

            if not isinstance(reported_val, tuple):
                logger.warning(f"EVMCall reported value is not decodable: {reported_val!r}")
                return None

            block_timestamp = reported_val[1]
            reported_val = HexBytes(reported_val[0])
            cfg.main.chain_id = self.feed.query.chainId

            block_number = get_block_number_at_timestamp(cfg, block_timestamp)

            trusted_val, _ = await general_fetch_new_datapoint(self.feed, block_number)
            if not isinstance(trusted_val, tuple):
                logger.warning(f"Bad value response for EVMCall: {trusted_val}")
                return None

            if trusted_val[0] is None:
                logger.warning(f"Unable to fetch trusted value for EVMCall: {trusted_val}")
                return None
            trusted_val = HexBytes(trusted_val[0])

        else:
            trusted_val, _ = await general_fetch_new_datapoint(self.feed)

            if trusted_val is None:
                logger.warning(f"trusted val was {trusted_val}")
                return None

        self.last_trusted_value = trusted_val

        if isinstance(reported_val, (str, bytes, float, int, tuple)) and isinstance(
            trusted_val, (str, bytes, float, int, tuple)
        ):

            if self.thresholds.metric == Metrics.Percentage:

                if not trusted_val:
                    logger.warning(
                        f"Telliot val for {self.feed.query} found to be 0. Reported value was {reported_val!r}"
                        "Please double check telliot value before disputing."
                    )
                    return None

                if isinstance(trusted_val, (str, bytes, tuple)) or isinstance(reported_val, (str, bytes, tuple)):
                    logger.error("Cannot evaluate percent difference on text/addresses/bytes")
                    return None
                if self.thresholds.disp_amount is None:
                    logger.error("Please set a threshold amount to measure percent difference")
                    return None
                percent_diff: float = (reported_val - trusted_val) / trusted_val
                return float(abs(percent_diff)) >= self.thresholds.disp_amount

            elif self.thresholds.metric == Metrics.Range:

                if isinstance(trusted_val, (str, bytes, tuple)) or isinstance(reported_val, (str, bytes, tuple)):
                    logger.error("Cannot evaluate range on text/addresses/bytes")

                if self.thresholds.disp_amount is None:
                    logger.error("Please set a threshold amount to measure range")
                    return None
                # text/bytes values log an error above and raise TypeError here; the
                # caller catches it, matching the pre-typing behavior exactly.
                range_: float = abs(reported_val - trusted_val)  # type: ignore[operator]
                return range_ >= self.thresholds.disp_amount

            elif self.thresholds.metric == Metrics.Equality:

                # if we have two bytes strings (not raw bytes)
                if (
                    (isinstance(reported_val, str))
                    and (isinstance(trusted_val, str))
                    and reported_val.startswith("0x")
                    and trusted_val.startswith("0x")
                ):
                    return trusted_val.lower() != reported_val.lower()
                return bool(trusted_val != reported_val)

            else:
                logger.error("Attemping comparison with unknown threshold metric")
                return None
        else:
            logger.error(
                f"Unable to compare telliot val {trusted_val!r} of type {type(trusted_val)}"
                f"with reported val {reported_val!r} of type {type(reported_val)} on chain_id {cfg.main.chain_id}"
            )
            return None


async def general_fetch_new_datapoint(feed: DataFeed, *args: Any) -> Optional[Any]:
    """Fetch a new datapoint from a datafeed."""
    return await feed.source.fetch_new_datapoint(*args)


def get_contract_info(chain_id: int, name: str) -> Tuple[Optional[str], Optional[str]]:
    """Get the contract address and ABI for the given chain ID."""

    contracts = contract_directory.find(chain_id=chain_id, name=name)

    if len(contracts) > 0:
        contract_info = contracts[0]
        addr = contract_info.address[chain_id]
        abi = contract_info.get_abi(chain_id=chain_id)
        return addr, abi

    else:
        logger.debug(f"Could not find contract info for contract {name} chain_id {chain_id}")
        return None, None


def get_contract(cfg: TelliotConfig, account: ChainedAccount, name: str) -> Optional[Contract]:
    """Build Contract object from abi and address"""

    chain_id = cfg.main.chain_id
    addr, abi = get_contract_info(chain_id, name)

    if (addr is None) or (abi is None):
        logger.error(f"Could not find contract {name} on chain_id {chain_id}")
        return None

    c = Contract(addr, abi, cfg.get_endpoint(), account)

    try:
        connected_to_node = cfg.get_endpoint().connect()
    except (ValueError, ConnectionError) as e:
        logger.error(f"Could not connect to endpoint {cfg.get_endpoint()} for chain_id {chain_id}: " + str(e))
        return None

    if not connected_to_node:
        logger.error(f"Could not connect to endpoint {cfg.get_endpoint()} for chain_id {chain_id}")
        return None

    status = c.connect()

    if not status.ok:
        logger.error(f"Could not connect to contract {name} on chain_id {chain_id}: " + status.error)
        return None

    return c


def get_query_type(q: OracleQuery) -> str:
    """Get query type from class name"""
    return type(q).__name__


def mk_filter(
    from_block: int, to_block: Union[str, int], addr: str, topics: list[str]
) -> dict[str, Union[int, str, list[str]]]:
    """Create a dict with the given parameters."""
    return {
        "fromBlock": from_block,
        "toBlock": to_block,
        "address": addr,
        "topics": topics,
    }


async def log_loop(
    web3: Web3, chain_id: int, addr: str, topics: list[str], inital_block_offset: int
) -> list[tuple[int, Any]]:
    """Generate a list of recent events from a contract."""
    try:
        block_number = web3.eth.get_block_number()
    except Exception as e:
        if "server rejected" in str(e):
            logger.info(f"Attempted to connect to deprecated infura network. Please check configs! {e}")
        else:
            logger.warning(f"unable to retrieve latest block number from chain_id {chain_id}: {e}")
        return []
    from_block = start_block.get(chain_id, block_number - inital_block_offset)
    from_block -= 10  # go back 10 more blocks to account for reorgs
    event_filter = mk_filter(from_block, block_number, addr, topics)

    try:
        events = web3.eth.get_logs(event_filter)  # type: ignore
    except Exception as e:
        msg = str(e)
        if "unknown block" in msg:
            logger.error(f"waiting for new blocks on chain_id {chain_id}")
        elif "request failed or timed out" in msg:
            logger.error(f"request for eth event logs failed on chain_id {chain_id}")
        elif "Too Many Requests" in msg:
            logger.info(f"Too many requests to node on chain_id {chain_id}")
        else:
            logger.error(f"unknown RPC error gathering eth event logs on chain_id {chain_id}\n {msg}")
        return []

    unique_events_list = []
    for event in events:
        if (chain_id, event) not in unique_events_list:
            unique_events_list.append((chain_id, event))
    start_block[chain_id] = block_number
    return unique_events_list


async def chain_events(
    cfg: TelliotConfig,
    chain_addy: dict[int, str],
    topics: list[list[str]],
    inital_block_offset: int,
) -> List[List[tuple[int, Any]]]:
    """"""
    events_loop = []
    for topic in topics:
        for chain_id, address in chain_addy.items():
            try:
                endpoint = cfg.endpoints.find(chain_id=chain_id)[0]
                if endpoint.url.endswith("{INFURA_API_KEY}"):
                    continue
                endpoint.connect()
                w3 = endpoint.web3
            except (IndexError, ValueError) as e:
                logger.error(f"Unable to connect to endpoint on chain_id {chain_id}: {e}")
                continue
            events_loop.append(log_loop(w3, chain_id, address, topic, inital_block_offset))
    events: List[List[tuple[int, Any]]] = await asyncio.gather(*events_loop)

    return events


async def get_events(
    cfg: TelliotConfig, contract_name: str, topics: list[str], inital_block_offset: int
) -> List[List[tuple[int, Any]]]:
    """Get all events from monitored chains listed in monitored-chains.json"""

    monitored_list = get_monitored_chains_json()

    log_loops = []

    for endpoint in cfg.endpoints.endpoints:
        if endpoint.url.endswith("{INFURA_API_KEY}"):
            continue
        chain_id = endpoint.chain_id
        if chain_id not in monitored_list:
            continue
        try:
            endpoint.connect()
        except Exception as e:
            logger.warning(f"unable to connect to endpoint for chain_id {chain_id}: {e}")
            continue

        w3 = endpoint.web3

        if not w3:
            continue

        addr, _ = get_contract_info(chain_id, contract_name)

        if not addr:
            continue

        log_loops.append(log_loop(w3, chain_id, addr, topics, inital_block_offset))

    events_lists: List[List[tuple[int, Any]]] = await asyncio.gather(*log_loops)

    return events_lists


def _peek_query_type(query_data: bytes) -> Optional[str]:
    """Read the query-type string without requiring the type to be in the registry."""
    try:
        query_type, _ = eth_abi.decode(["string", "bytes"], query_data)
    except (OverflowError, eth_abi.exceptions.DecodingError):
        return None
    if isinstance(query_type, str):
        return query_type
    return None


def get_query_from_data(query_data: bytes) -> Optional[Union[AbiQuery, JsonQuery]]:
    for q_type in (JsonQuery, AbiQuery):
        try:
            return q_type.get_query_from_data(query_data)
        except (ValueError, eth_abi.exceptions.DecodingError):
            pass
    return None


def get_source_from_data(query_data: bytes) -> Optional[DataSource]:
    """Recreate data source using query type thats decoded from query data field"""
    try:
        query_type, encoded_param_values = eth_abi.decode(["string", "bytes"], query_data)
    except (OverflowError, eth_abi.exceptions.DecodingError) as e:
        logger.error(f"Error decoding query data: {e}")
        return None
    try:
        cls = Registry.registry[query_type]
    except KeyError:
        logger.error(f"Unsupported query type: {query_type}")
        return None
    params_abi = cls.abi
    param_names = [p["name"] for p in params_abi]
    param_types = [p["type"] for p in params_abi]
    try:
        param_values = eth_abi.decode(param_types, encoded_param_values)
    except eth_abi.exceptions.DecodingError as e:
        logger.error(f"Error decoding query parameters for {query_type}: {e}")
        return None

    try:
        source = DATAFEED_BUILDER_MAPPING[query_type].source
    except KeyError:
        logger.error(f"No datafeed builder for query type: {query_type}")
        return None
    for key, value in zip(param_names, param_values):
        setattr(source, key, value)
    return source


def _descriptor_text(query: Any) -> str:
    """JSON descriptor of a decoded query: type and parameters."""
    try:
        descriptor = query.descriptor
    except Exception:
        return ""
    if isinstance(descriptor, str):
        return descriptor
    return str(descriptor)


def _handle_missing_source(new_report: NewReport) -> None:
    """Drop a report whose source could not be built.

    A type with no datafeed builder (Snapshot, FileCIDQuery) cannot be compared.
    Log that, alert with the report details, and let the caller skip it. Other
    source failures keep the previous log-and-drop behavior.
    """
    logger.error(f"Unable to form source from queryData of query type {new_report.query_type}")
    if new_report.query_type in DATAFEED_BUILDER_MAPPING:
        return
    send_discord_msg(
        generate_alert_msg(
            False,
            False,
            new_report.link,
            new_report,
            why="no source",
        )
    )


async def parse_new_report_event(
    cfg: TelliotConfig,
    log: LogReceipt,
    confidence_threshold: float,
    monitored_feeds: List[MonitoredFeed],
    see_all_values: bool = False,
    oracle_address: Optional[Dict[int, str]] = None,
) -> Optional[NewReport]:
    """Parse a NewReport event."""

    chain_id = cfg.main.chain_id
    endpoint = cfg.endpoints.find(chain_id=chain_id)[0]

    new_report = NewReport()

    if not endpoint:
        logger.error(f"Unable to find a suitable endpoint for chain_id {chain_id}")
        return None
    else:

        try:
            endpoint.connect()
            w3 = endpoint.web3
        except ValueError as e:
            logger.error(f"Unable to connect to endpoint on chain_id {chain_id}: {e}")
            return None

        codec = w3.codec
        event_data = get_event_data(codec, NEW_REPORT_ABI, log)

    new_report.tx_hash = event_data.transactionHash.hex()
    new_report.chain_id = chain_id
    new_report.query_id = "0x" + event_data.args._queryId.hex()
    new_report.link = get_tx_explorer_url(tx_hash=new_report.tx_hash, cfg=cfg)
    new_report.submission_timestamp = event_data.args._time  # in unix time

    q = get_query_from_data(event_data.args._queryData)

    if q is None:
        # AutopayAddresses / TellorOracleAddress are not in the telliot-feeds
        # registry, so query construction fails before the short-circuit below.
        peeked = _peek_query_type(event_data.args._queryData)
        if peeked in ALWAYS_ALERT_QUERY_TYPES:
            new_report.query_type = peeked
            new_report.asset = "N/A"
            new_report.currency = "N/A"
            new_report.alertable_str = "❗❗❗❗ VERY IMPORTANT DATA SUBMISSION ❗❗❗❗"
            if peeked == "TellorOracleAddress":
                # the reported value is an address; decode it so it can be
                # compared against the configured expected address, falling
                # back to the raw hex (e.g. a non-32-byte payload) so the
                # report still alerts and compares as disputable
                try:
                    new_report.value = eth_abi.decode(["address"], event_data.args._value)[0]
                except (eth_abi.exceptions.DecodingError, ValueError):
                    new_report.value = "0x" + bytes(event_data.args._value).hex()
                if oracle_address and chain_id in oracle_address:
                    # auto-dispute any reported address differing from the configured one
                    expected = oracle_address[chain_id]
                    reported = str(new_report.value)
                    new_report.disputable = expected.lower() != reported.lower()
                    new_report.disputable_str = disputable_str(new_report.disputable, new_report.query_id)
            else:
                new_report.value = event_data.args._value
            return new_report
        logger.error(f"Unable to form query from queryData of query type {peeked}")
        return None

    new_report.query_type = get_query_type(q)
    new_report.query_descriptor = _descriptor_text(q)
    new_report.asset = getattr(q, "asset", "N/A")
    new_report.currency = getattr(q, "currency", "N/A")

    try:
        new_report.value = q.value_type.decode(event_data.args._value)
    except eth_abi.exceptions.DecodingError:
        new_report.value = event_data.args._value

    if new_report.query_type == "SpotPrice":
        if len(event_data.args._value) != 32:
            send_discord_msg(
                generate_alert_msg(
                    False,
                    False,
                    new_report.link,
                    new_report,
                    why="value not 32 bytes",
                )
            )

    # if query of event matches a query type of the monitored feeds, fill the query parameters

    monitored_feed = None

    for mf in monitored_feeds:
        if are_all_attributes_none(mf.feed.query):
            # generic query_type feed (e.g. EVMCall with no params yet): a query id
            # is not computable until a report matches it below. Attempting the
            # encode just to catch-and-log was ERROR spam on every parsed report.
            feed_qid = None
        else:
            try:
                feed_qid = HexBytes(mf.feed.query.query_id).hex()
            except Exception as e:
                logger.error(f"Error while assembling query id for {mf.feed.query.descriptor}: {e}")
                feed_qid = None

        if feed_qid is None:
            if get_query_type(mf.feed.query) == new_report.query_type:
                # for generic queries the query params are None
                if are_all_attributes_none(mf.feed.query):
                    source = get_source_from_data(event_data.args._queryData)
                    if source is None:
                        _handle_missing_source(new_report)
                        return None
                    # build a feed for this report without modifying the shared
                    # config entry, so it stays generic for the next EVMCall report
                    monitored_feed = MonitoredFeed(feed=DataFeed(query=q, source=source), thresholds=mf.thresholds)

        # new_report.query_id carries a manual "0x" prefix (see line above the loop)
        # while HexBytes(...).hex() has no prefix in hexbytes>=1.2; compare [2:].
        # Comparing with the prefix silently dropped every configured feed match
        # and re-evaluated reports at the default confidence_threshold instead.
        if feed_qid == new_report.query_id[2:]:
            if new_report.query_type == "SpotPrice":
                catalog_entry = query_catalog.find(query_id=new_report.query_id)
                mf.feed = get_feed_from_catalog(catalog_entry[0].tag)

            else:

                source = get_source_from_data(event_data.args._queryData)

                if source is None:
                    _handle_missing_source(new_report)
                    return None

                mf.feed = DataFeed(query=q, source=source)

            monitored_feed = mf

    if new_report.query_type in ALWAYS_ALERT_QUERY_TYPES:
        new_report.alertable_str = "❗❗❗❗ VERY IMPORTANT DATA SUBMISSION ❗❗❗❗"
        if new_report.query_type == "TellorOracleAddress" and oracle_address and chain_id in oracle_address:
            # auto-dispute any reported address differing from the configured one
            expected = oracle_address[chain_id]
            reported = str(new_report.value)
            new_report.disputable = expected.lower() != reported.lower()
            new_report.disputable_str = disputable_str(new_report.disputable, new_report.query_id)
        return new_report

    if monitored_feed is not None:
        monitored_query_id = monitored_feed.feed.query.query_id.hex()
    else:
        monitored_query_id = None

    if (new_report.query_id[2:] != monitored_query_id) or (not monitored_feed):
        # build a monitored feed for all feeds not configured
        thresholds = Thresholds(
            metric=Metrics.Percentage,
            alrt_amount=confidence_threshold,
            disp_amount=confidence_threshold,
        )
        catalog = query_catalog.find(query_id=new_report.query_id)
        if catalog:
            tag = catalog[0].tag
            feed = get_feed_from_catalog(tag)
            if feed is None:
                logger.error(f"Unable to find feed for tag {tag}")
                return None
        else:
            # have to check if feed's source supports generic queries and isn't a manual source
            # where a manual input is required
            auto_types = [
                "GasPriceOracle",
                "AmpleforthCustomSpotPrice",
                "AmpleforthUSPCE",
                "MimicryCollectionStat",
                "MimicryNFTMarketIndex",
                "MimicryMacroMarketMashup",
            ]

            if new_report.query_type not in auto_types:
                logger.debug(f"Query type {new_report.query_type} doesn't have an auto source to compare value")
                # no auto source: keep the report so it still gets displayed and
                # alerted as an unevaluated NEW VALUE
                new_report.alertable_str = alertable_str(None, new_report.query_id)
                new_report.disputable_str = disputable_str(None, new_report.query_id)
                return new_report
            source = get_source_from_data(event_data.args._queryData)
            if source is None:
                _handle_missing_source(new_report)
                return None
            feed = DataFeed(query=q, source=source)

        monitored_feed = MonitoredFeed(feed, thresholds)

    alertable = await monitored_feed.is_alertable(cfg, new_report.value)
    new_report.alert_trusted_value = monitored_feed.last_trusted_value
    disputable = await monitored_feed.is_disputable(cfg, new_report.value)
    new_report.dispute_trusted_value = monitored_feed.last_trusted_value
    if alertable is None:
        # unable to check disputability: keep the report with an unevaluated
        # verdict so it still gets displayed and alerted as a NEW VALUE
        logger.info("unable to check disputability")
        new_report.alertable_str = alertable_str(alertable, new_report.query_id)
        new_report.alertable = alertable
        new_report.disputable_str = disputable_str(disputable, new_report.query_id)
        new_report.disputable = disputable
        return new_report
    else:
        new_report.alertable_str = alertable_str(alertable, new_report.query_id)
        new_report.alertable = alertable
        new_report.disputable_str = disputable_str(disputable, new_report.query_id)
        new_report.disputable = disputable

        return new_report


def get_block_number_at_timestamp(cfg: TelliotConfig, timestamp: int) -> Any:

    try:
        endpoint = cfg.get_endpoint()
        endpoint.connect()
    except ValueError as e:
        logger.error(f"Unable to connect to endpoint on chain_id {cfg.main.chain_id}: {e}")
        return None

    w3 = endpoint.web3

    current_block = w3.eth.block_number
    start_block = 0
    end_block = current_block

    while start_block <= end_block:
        midpoint = math.floor((start_block + end_block) / 2)
        # for poa chains get_block method throws an error if poa middleware is not injected
        try:
            block = w3.eth.get_block(midpoint)
        except ExtraDataLengthError:
            w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
            block = w3.eth.get_block(midpoint)

        if block.timestamp == timestamp:
            return midpoint
        elif block.timestamp < timestamp:
            start_block = midpoint + 1
        else:
            end_block = midpoint - 1

    # If we haven't found an exact match, interpolate between adjacent blocks
    block_a = w3.eth.get_block(end_block)
    block_b = w3.eth.get_block(start_block)

    block_delta = block_b.number - block_a.number
    timestamp_delta = block_b.timestamp - block_a.timestamp
    target_delta = timestamp - block_a.timestamp

    estimated_block_delta = target_delta * block_delta / timestamp_delta
    estimated_block_number = block_a.number + estimated_block_delta

    return int(estimated_block_number)


def get_feed_from_catalog(tag: str) -> Optional[DataFeed]:
    return CATALOG_FEEDS.get(tag)


def get_monitored_chains_json() -> Any:
    """gets the list of chains to monitor from monitored-chains.json"""
    with open("monitored-chains.json", "r") as f:
        config = json.load(f)
        return config.get("monitored_chains", [])
