"""test AutoDisputerConfig"""

from unittest import mock

from telliot_feeds.feeds import evm_call_feed

from disputable_values_monitor.config import AutoDisputerConfig
from disputable_values_monitor.data import Metrics
from disputable_values_monitor.data import MonitoredFeed
from disputable_values_monitor.data import Thresholds


def test_build_single_feed_from_yaml():
    """test building an AutoDisputerConfig from a yaml file describing a single MonitoredFeed"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.15
        disp_amount: 0.95
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)
    assert isinstance(auto_disp_cfg, AutoDisputerConfig)
    assert len(auto_disp_cfg.monitored_feeds) == 1
    assert auto_disp_cfg.box.feeds
    assert auto_disp_cfg.monitored_feeds[0].thresholds.alrt_amount == 0.15
    assert auto_disp_cfg.monitored_feeds[0].thresholds.disp_amount == 0.95
    assert auto_disp_cfg.monitored_feeds[0].thresholds.metric == Metrics.Percentage


def test_build_multiple_feeds_from_yaml():
    """test building an AutoDisputerConfig from a yaml file describing multiple MonitoredFeeds"""

    yaml_content = """
    feeds: # please reference https://github.com/tellor-io/dataSpecs/tree/main/types
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.15 # 95%
        disp_amount: 0.95 # 95%
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Range
        alrt_amount: 20
        disp_amount: 200
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert isinstance(auto_disp_cfg, AutoDisputerConfig)
    assert len(auto_disp_cfg.monitored_feeds) == 2
    assert auto_disp_cfg.box.feeds
    assert auto_disp_cfg.monitored_feeds[0].thresholds.alrt_amount == 0.15
    assert auto_disp_cfg.monitored_feeds[0].thresholds.disp_amount == 0.95
    assert auto_disp_cfg.monitored_feeds[0].thresholds.metric == Metrics.Percentage
    assert auto_disp_cfg.monitored_feeds[1].thresholds.alrt_amount == 20
    assert auto_disp_cfg.monitored_feeds[1].thresholds.disp_amount == 200
    assert auto_disp_cfg.monitored_feeds[1].thresholds.metric == Metrics.Range


def test_invalid_yaml_config():
    """test that a bad feeds entry is skipped while the valid entry is kept
    (fail-soft: only a file-level YAML parse error aborts the whole load)"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.15
        disp_amount: 0.95
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      threshold:
        type____: Range
        alrt_amount: 20
        disp_amount&: 200
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert len(auto_disp_cfg.monitored_feeds) == 1


def test_unsupported_threshold_metric_logs_keyerror_branch():
    """test that an unknown metric name is reported gracefully (the except-KeyError
    branch must not itself raise on unbound locals)"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: BogusMetric
        alrt_amount: 0.5
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=0.05)

    assert not auto_disp_cfg.monitored_feeds


def test_form_evm_call_feed_from_yaml():
    """test building EVMCall source without parameters from config"""

    yaml_content = """
    feeds: # please reference https://github.com/tellor-io/dataSpecs/tree/main/types
    - query_type: "EVMCall"
      thresholds:
        type: Equality
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert auto_disp_cfg.monitored_feeds

    thresholds = Thresholds(Metrics.Equality, alrt_amount=None, disp_amount=None)
    assert auto_disp_cfg.monitored_feeds[0] == MonitoredFeed(evm_call_feed, thresholds)


def test_confidence_threshold_fallback_both_amounts():
    """test that the -c confidence threshold is used as fallback for both
    alrt_amount and disp_amount when the yaml omits them, and that
    is_disputing=True still keeps self.confidence"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=0.05)

    assert auto_disp_cfg.confidence == 0.05
    assert auto_disp_cfg.is_disputing is True
    thresholds = auto_disp_cfg.monitored_feeds[0].thresholds
    assert thresholds.alrt_amount == 0.05
    assert thresholds.disp_amount == 0.05


def test_alert_only_mode_disp_amount_follows_alrt_amount():
    """test that in alerts-only mode (not disputing) disp_amount mirrors alrt_amount"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.2
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=False, confidence_threshold=0.05)

    thresholds = auto_disp_cfg.monitored_feeds[0].thresholds
    assert thresholds.alrt_amount == 0.2
    assert thresholds.disp_amount == 0.2


def test_unknown_query_id_skips_only_that_entry():
    """one unresolvable query_id must not discard the resolvable feeds"""

    yaml_content = """
feeds:
  - query_id: "0x5c13cd9c97dbb98f2429c101a2a8150e6c7a0ddaff6124ee176a3a411067ded0"
    thresholds:
      type: Percentage
      alrt_amount: 0.25
      disp_amount: 0.75
  - query_id: "0x69842752cdcd5ef930168353982bd7a3a62a76dde34ff8aef106d1abf10b9472"
    thresholds:
      type: Percentage
      alrt_amount: 0.25
      disp_amount: 0.75
"""

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=False, confidence_threshold=0.10)

    assert auto_disp_cfg.monitored_feeds is not None
    assert len(auto_disp_cfg.monitored_feeds) == 1


def test_all_feeds_bad_yields_empty_list():
    """when every entry is bad the list is empty, so the CLI guard still fires"""

    yaml_content = """
feeds:
  - query_id: "0x69842752cdcd5ef930168353982bd7a3a62a76dde34ff8aef106d1abf10b9472"
    thresholds:
      type: Percentage
      alrt_amount: 0.25
      disp_amount: 0.75
"""

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=False, confidence_threshold=0.10)

    assert auto_disp_cfg.monitored_feeds == []


def test_query_id_accepted_with_and_without_0x_prefix():
    """The loader must resolve catalog feeds whether or not the yaml entry carries 0x;
    a blind [2:] previously ate two hex digits from un-prefixed ids."""
    unprefixed = "83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
    yaml_content = f"""
    feeds:
    - query_id: "{unprefixed}"
      thresholds:
        type: Percentage
        alrt_amount: 0.15
        disp_amount: 0.95
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert len(auto_disp_cfg.monitored_feeds) == 1
    assert auto_disp_cfg.monitored_feeds[0].feed.query.query_id.hex() == unprefixed


def test_negative_alrt_amount_skips_only_that_feed():
    """a negative amount is invalid for that feed and must not abort the rest of the config"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: -0.1
        disp_amount: 0.5
    - query_id: "0xa6f013ee236804827b77696d350e9f0ac3e879328f2a3021d473a0b778ad78ac"
      thresholds:
        type: Percentage
        alrt_amount: 0.2
        disp_amount: 0.5
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=0.05)

    assert auto_disp_cfg.config_error is None
    assert len(auto_disp_cfg.monitored_feeds) == 1
    assert auto_disp_cfg.monitored_feeds[0].thresholds.alrt_amount == 0.2


def test_explicit_zero_amount_is_kept():
    """alrt_amount: 0 is a real threshold and must not be replaced by -c"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0
        disp_amount: 0
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=0.1)

    thresholds = auto_disp_cfg.monitored_feeds[0].thresholds
    assert thresholds.alrt_amount == 0
    assert thresholds.disp_amount == 0


def test_duplicate_query_id_sets_config_error():
    """the same query id twice is a config error; the monitor must not start on it"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.25
        disp_amount: 0.75
    - query_id: "83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.5
        disp_amount: 0.9
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=0.1)

    assert auto_disp_cfg.config_error is not None
    assert "Duplicate query id" in auto_disp_cfg.config_error


def test_oracle_address_map_parsed_from_yaml():
    """test that an oracle_address chain_id->address map is read from the YAML config"""

    yaml_content = """
    oracle_address:
      1: "0x6ec401744008f4B018Ed9A36f76e6629799Ee50E"
      11155111: "0x55355157703A44f7516FBB831333317E98944e32"

    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.95
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert auto_disp_cfg.oracle_address == {
        1: "0x6ec401744008f4B018Ed9A36f76e6629799Ee50E",
        11155111: "0x55355157703A44f7516FBB831333317E98944e32",
    }


def test_oracle_address_map_keys_coerced_to_int():
    """test that YAML string chain-id keys are coerced to int"""

    yaml_content = """
    oracle_address:
      "1": "0x6ec401744008f4B018Ed9A36f76e6629799Ee50E"

    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.95
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert auto_disp_cfg.oracle_address == {1: "0x6ec401744008f4B018Ed9A36f76e6629799Ee50E"}
    assert all(isinstance(k, int) for k in auto_disp_cfg.oracle_address)


def test_oracle_address_scalar_falls_back_to_mainnet():
    """test that a legacy scalar oracle_address is treated as a mainnet (chain_id 1) entry"""

    yaml_content = """
    oracle_address: "0xD9157453E2668B2fc45b7A803D3FEF3642430cC0"

    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.95
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert auto_disp_cfg.oracle_address == {1: "0xD9157453E2668B2fc45b7A803D3FEF3642430cC0"}


def test_oracle_address_absent_from_yaml():
    """test that oracle_address defaults to None when absent"""

    yaml_content = """
    feeds:
    - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
      thresholds:
        type: Percentage
        alrt_amount: 0.95
    """

    with mock.patch("builtins.open", mock.mock_open(read_data=yaml_content)):
        auto_disp_cfg = AutoDisputerConfig(is_disputing=True, confidence_threshold=None)

    assert auto_disp_cfg.oracle_address is None

