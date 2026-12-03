"""Focused tests for the parse and threshold guards."""

from unittest import mock

import eth_abi
from hexbytes import HexBytes
from telliot_feeds.feeds import evm_call_feed
from telliot_feeds.feeds.eth_usd_feed import eth_usd_median_feed

from disputable_values_monitor.data import Metrics
from disputable_values_monitor.data import MonitoredFeed
from disputable_values_monitor.data import Thresholds
from disputable_values_monitor.data import _handle_missing_source
from disputable_values_monitor.data import get_query_from_data
from disputable_values_monitor.data import get_source_from_data
from disputable_values_monitor.data import parse_new_report_event
from disputable_values_monitor.utils import NewReport


def test_malformed_querydata_is_dropped():
    """undecodable queryData returns None instead of escaping the parser"""

    garbage = b"\xff\xff"
    assert get_query_from_data(garbage) is None
    assert get_source_from_data(garbage) is None


def test_missing_datafeed_builder_returns_none(caplog):
    """a registry type with no builder (the Snapshot/FileCID case) does not raise"""

    with mock.patch.dict("disputable_values_monitor.data.DATAFEED_BUILDER_MAPPING", {}, clear=True):
        assert get_source_from_data(eth_usd_median_feed.query.query_data) is None
    assert "No datafeed builder" in caplog.text


def test_missing_builder_alerts_with_report_details():
    report = NewReport(
        tx_hash="0xabc",
        chain_id=1,
        link="https://etherscan.io/tx/abc",
        query_type="Snapshot",
        value=b"\x01",
        query_id="0xabc",
    )
    with mock.patch("disputable_values_monitor.data.send_discord_msg") as send:
        _handle_missing_source(report)

    assert send.call_count == 1
    body = send.call_args[0][0]
    assert "Snapshot" in body
    assert "0xabc" in body
    assert "https://etherscan.io/tx/abc" in body


def test_source_failure_for_a_known_builder_does_not_alert():
    report = NewReport(query_type="SpotPrice", query_id="0xabc", link="https://etherscan.io/tx/abc")
    with mock.patch("disputable_values_monitor.data.send_discord_msg") as send:
        _handle_missing_source(report)

    assert send.call_count == 0


async def test_undecodable_evmcall_value_is_not_disputable():
    monitored = MonitoredFeed(evm_call_feed, Thresholds(Metrics.Equality, alrt_amount=None, disp_amount=None))
    assert await monitored.is_alertable(mock.Mock(), b"\x01") is None
    assert await monitored.is_disputable(mock.Mock(), b"\x01") is None


async def test_always_alert_type_outside_registry_is_kept():
    query_data = eth_abi.encode(["string", "bytes"], ["TellorOracleAddress", b""])
    event = mock.Mock()
    event.args._queryData = query_data
    event.args._queryId = HexBytes(b"\x11" * 32)
    event.args._value = b"\x00" * 32
    event.args._time = 123
    event.transactionHash = HexBytes(b"\xab" * 32)

    cfg = mock.Mock()
    cfg.main.chain_id = 1
    cfg.endpoints.find.return_value = [mock.Mock()]

    with mock.patch("disputable_values_monitor.data.get_event_data", return_value=event):
        with mock.patch(
            "disputable_values_monitor.data.get_tx_explorer_url",
            return_value="https://etherscan.io/tx/ab",
        ):
            report = await parse_new_report_event(
                cfg=cfg,
                log=mock.Mock(),
                confidence_threshold=0.1,
                monitored_feeds=[],
            )

    assert report is not None
    assert report.query_type == "TellorOracleAddress"
    assert "VERY IMPORTANT" in report.alertable_str
