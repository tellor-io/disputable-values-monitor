"""Tests for TellorOracleAddress auto-dispute logic."""

import eth_abi
import pytest
from hexbytes import HexBytes
from telliot_core.apps.telliot_config import TelliotConfig
from telliot_feeds.queries.tellor.tellor_oracle_address import TellorOracleAddress
from web3 import Web3
from web3.datastructures import AttributeDict

from disputable_values_monitor.config import AutoDisputerConfig
from disputable_values_monitor.data import parse_new_report_event
from disputable_values_monitor.disputer import dispute
from disputable_values_monitor.utils import NewReport
from disputable_values_monitor.utils import disputable_str

EXPECTED_ORACLE = "0xD9157453E2668B2fc45b7A803D3FEF3642430cC0"
WRONG_ORACLE = "0x000000000000000000000000000000000000dEaD"

ALERT_STR = "❗❗❗❗ VERY IMPORTANT DATA SUBMISSION ❗❗❗❗"

NEW_REPORT_TOPIC = HexBytes("0x48e9e2c732ba278de6ac88a3a57a5c5ba13d3d8370e709b3b98333a57876ca95")


def _build_oracle_address_log(reported_value: bytes) -> AttributeDict:
    """Build a NewReport log fixture for a TellorOracleAddress query."""
    query = TellorOracleAddress()
    query_data = query.query_data
    query_id = query.query_id
    data = eth_abi.encode(["bytes", "uint256", "bytes"], [reported_value, 0, query_data])

    return AttributeDict(
        {
            "address": "0x88dF592F8eb5D7Bd38bFeF7dEb0fBc02cf3778a0",
            "topics": [
                NEW_REPORT_TOPIC,
                HexBytes(query_id),
                HexBytes("0x000000000000000000000000000000000000000000000000000000006387ddcf"),
                HexBytes("0x0000000000000000000000000021053b73a20cb418d0458f543ac3e46d24137e"),
            ],
            "data": "0x" + data.hex(),
            "blockNumber": 16085880,
            "transactionHash": HexBytes("0x" + "ab" * 32),
            "transactionIndex": 0,
            "blockHash": HexBytes("0x" + "cd" * 32),
            "logIndex": 0,
            "removed": False,
        }
    )


def _oracle_address_log(reported_address: str) -> AttributeDict:
    return _build_oracle_address_log(eth_abi.encode(["address"], [reported_address]))


def _build_cfg() -> TelliotConfig:
    """Build a TelliotConfig with a pre-populated Web3 on the mainnet endpoint.

    parse_new_report_event only uses w3.codec for log decoding, and Web3()
    exposes a codec without contacting a node. Pre-setting `_web3` makes
    `endpoint.connect()` return early without any network calls.
    """
    cfg = TelliotConfig()
    cfg.main.chain_id = 1
    endpoint = cfg.endpoints.find(chain_id=1)[0]
    endpoint.url = "http://127.0.0.1:1"
    endpoint._web3 = Web3()
    return cfg


@pytest.mark.asyncio
async def test_tellor_oracle_address_disputable_when_mismatch():
    """A TellorOracleAddress report differing from the configured one is disputable."""
    log = _oracle_address_log(WRONG_ORACLE)
    cfg = _build_cfg()

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
        oracle_address={1: EXPECTED_ORACLE},
    )

    assert new_report is not None
    assert new_report.query_type == "TellorOracleAddress"
    assert new_report.alertable_str == ALERT_STR
    assert new_report.disputable is True
    assert new_report.disputable_str == "yes ❗📲"


@pytest.mark.asyncio
async def test_tellor_oracle_address_not_disputable_when_match():
    """A TellorOracleAddress report matching the configured one is not disputable."""
    log = _oracle_address_log(EXPECTED_ORACLE)
    cfg = _build_cfg()

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
        oracle_address={1: EXPECTED_ORACLE},
    )

    assert new_report is not None
    assert new_report.query_type == "TellorOracleAddress"
    assert new_report.alertable_str == ALERT_STR
    assert new_report.disputable is False
    assert new_report.disputable_str == "no ✔️"


@pytest.mark.asyncio
async def test_tellor_oracle_address_match_is_case_insensitive():
    """Address comparison is case-insensitive (handles checksum vs lowercase)."""
    log = _oracle_address_log(EXPECTED_ORACLE)
    cfg = _build_cfg()

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
        oracle_address={1: EXPECTED_ORACLE.lower()},
    )

    assert new_report is not None
    assert new_report.disputable is False


@pytest.mark.asyncio
async def test_tellor_oracle_address_no_config_returns_alert_only():
    """Without oracle_address configured, the report is alert-only (disputable=None)."""
    log = _oracle_address_log(WRONG_ORACLE)
    cfg = _build_cfg()

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
    )

    assert new_report is not None
    assert new_report.query_type == "TellorOracleAddress"
    assert new_report.alertable_str == ALERT_STR
    assert new_report.disputable is None


@pytest.mark.asyncio
async def test_tellor_oracle_address_no_entry_for_chain_returns_alert_only():
    """If oracle_address map has no entry for the report's chain, it is alert-only."""
    log = _oracle_address_log(WRONG_ORACLE)
    cfg = _build_cfg()  # chain_id = 1

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
        oracle_address={137: EXPECTED_ORACLE},  # Polygon address only, not mainnet
    )

    assert new_report is not None
    assert new_report.query_type == "TellorOracleAddress"
    assert new_report.alertable_str == ALERT_STR
    assert new_report.disputable is None


@pytest.mark.asyncio
async def test_tellor_oracle_address_decoded_via_raw_query_data_fallback():
    """TellorOracleAddress is not registered in the telliot query factory, so the
    report must still parse via the raw eth_abi decode of queryData."""
    log = _oracle_address_log(EXPECTED_ORACLE)
    cfg = _build_cfg()

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
        oracle_address={1: EXPECTED_ORACLE},
    )

    assert new_report is not None
    assert new_report.query_id == "0x" + TellorOracleAddress().query_id.hex()
    assert str(new_report.value).lower() == EXPECTED_ORACLE.lower()


@pytest.mark.asyncio
async def test_tellor_oracle_address_undecodable_value_alerts_and_disputes():
    """A raw 32-byte value (not address-decodable) still alerts and counts as disputable."""
    log = _build_oracle_address_log(b"\x12" * 32)
    cfg = _build_cfg()

    new_report = await parse_new_report_event(
        cfg=cfg,
        log=log,
        confidence_threshold=0.0,
        monitored_feeds=[],
        oracle_address={1: EXPECTED_ORACLE},
    )

    assert new_report is not None
    assert new_report.query_type == "TellorOracleAddress"
    assert new_report.alertable_str == ALERT_STR
    assert new_report.disputable is True


def _oracle_report(chain_id: int, disputable: bool = True, query_id: str = "0x" + "ff" * 32) -> NewReport:
    return NewReport(
        tx_hash="0x" + "ab" * 32,
        submission_timestamp=1679425719,
        chain_id=chain_id,
        link="https://etherscan.io/tx/0x" + "ab" * 32,
        query_type="TellorOracleAddress",
        value="0x000000000000000000000000000000000000dEaD",
        asset="N/A",
        currency="N/A",
        query_id=query_id,
        alertable_str=ALERT_STR,
        disputable=disputable,
        disputable_str=disputable_str(disputable, query_id),
    )


@pytest.mark.asyncio
async def test_dispute_skipped_on_non_allowed_chain(caplog):
    """TellorOracleAddress reports on chains outside the allowlist are never auto-disputed."""
    cfg = TelliotConfig()
    disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)
    disp_cfg.oracle_address = {1: EXPECTED_ORACLE, 11155111: EXPECTED_ORACLE, 137: EXPECTED_ORACLE}

    report = _oracle_report(chain_id=137)  # configured but not in the allowlist

    # account=None is fine: the chain-allowlist guard fires before any on-chain work
    result = await dispute(cfg, disp_cfg, account=None, new_report=report)

    assert result == ""
    assert "not in allowed chains" in caplog.text


@pytest.mark.asyncio
async def test_dispute_skipped_when_chain_not_configured(caplog):
    """An allowed chain without a configured oracle_address stays alert-only."""
    cfg = TelliotConfig()
    disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)
    disp_cfg.oracle_address = {11155111: EXPECTED_ORACLE}  # no mainnet entry

    report = _oracle_report(chain_id=1)

    result = await dispute(cfg, disp_cfg, account=None, new_report=report)

    assert result == ""
    assert "outside selected Monitored Feeds" in caplog.text


@pytest.mark.asyncio
async def test_dispute_proceeds_for_configured_allowed_chain(caplog):
    """Mainnet + configured address passes the gate (reaches the account check)."""
    cfg = TelliotConfig()
    disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)
    disp_cfg.oracle_address = {1: EXPECTED_ORACLE}

    report = _oracle_report(chain_id=1)

    # account=None: getting past the gate means we hit the account guard instead
    result = await dispute(cfg, disp_cfg, account=None, new_report=report)

    assert result == ""
    assert "No account provided, skipping eligible dispute" in caplog.text
    assert "outside selected Monitored Feeds" not in caplog.text


@pytest.mark.asyncio
async def test_get_dispute_fee_unchanged_for_oracle_address_query():
    """The fee machinery is query-type agnostic: an oracle-address report with
    one open dispute pays 2x base fee, using the standard governance reads."""
    from unittest import mock

    from telliot_core.utils.response import ResponseStatus

    from disputable_values_monitor.disputer import get_dispute_fee

    base_fee = 10_000_000_000_000_000_000
    stake = 100_000_000_000_000_000_000
    ok = ResponseStatus(ok=True)

    seen: dict = {}

    async def governance_read(*args, **kwargs):
        func_name = kwargs.get("func_name", args[0] if args else "")
        seen[func_name] = True
        if func_name == "getDisputeFee":
            return base_fee, ok
        if func_name == "getVoteRounds":
            return [], ok
        if func_name == "getOpenDisputesOnId":
            return 1, ok
        raise AssertionError(f"unexpected read: {func_name}")

    governance = mock.MagicMock()
    governance.read = mock.AsyncMock(side_effect=governance_read)
    oracle = mock.MagicMock()
    oracle.read = mock.AsyncMock(return_value=(stake, ok))

    def fake_get_contract(cfg, name, account):
        return governance if name == "tellor-governance" else oracle

    report = _oracle_report(chain_id=11155111, disputable=True)

    with mock.patch("disputable_values_monitor.disputer.get_contract", side_effect=fake_get_contract):
        dispute_fee = await get_dispute_fee(TelliotConfig(), report)

    assert dispute_fee == 2 * base_fee
    assert set(seen) == {"getDisputeFee", "getVoteRounds", "getOpenDisputesOnId"}
