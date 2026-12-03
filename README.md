# Auto-disputer
A CLI dashboard & alerts app for monitoring and disputing bad values reported to Tellor oracles.

![](demo.gif)

## Introduction

The Disputable Values Monitor is a tool that anyone can use to:
- Monitor / view data submitted to Tellor oracle contracts
- Send Discord alerts for unusual data submissions
- Automatically dispute wildly inaccurate values

## Setup

### Prerequisites:
- A discord server where you can create a channel and a bot for recieving alerts sent by the Disputable Values Monitor via webhook. See the "Making a Webhook" section of the Discord documentation [here](https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks/).
- Install Python 3.12 and/or verify that it is the current version:
```bash
python -V
```
The output should be:
```bash
Python 3.12.XX
```
**Note:**
*Other versions (e.g. Python 3.9 or 3.13) are not compatible with the Disputable Values Monitor.*

- Install [uv](https://docs.astral.sh/uv/) (e.g. `pip install uv`, `pacman -S uv`, or the standalone installer; uv 0.7+ reads the committed `uv.lock`). Python 3.12 is pinned in `.python-version`; uv downloads a suitable interpreter automatically if you don't have one.
- Clone the repo and change directory:
```bash
git clone https://github.com/tellor-io/disputable-values-monitor
cd disputable-values-monitor
```
- Install (creates `.venv/` on Python 3.12 and installs all dependencies):
```bash
uv sync
```

### Update environment variables:
```bash
cp vars.example.sh vars.sh
```
- Edit `vars.sh` with your favorite text editor replacing the dummy url with the url for your Discord bot's webhook.
- Set `MONITOR_NAME` with a memorable name for your DVM process.
- `vars.sh` is loaded automatically when the monitor starts (and when the package is
  imported), so you do **not** need to run `source vars.sh` in every shell. Variables
  you have exported in your shell still take precedence; set `DVM_VARS=/path/to/vars.sh`
  if your vars file lives somewhere other than the current directory.

### Set the chains you want to monitor

- Edit `monitored-chains.json` with the desired set of networks that you wish to monitor with the disputable values monitor. Chains in `endpoints.yaml` that are not listed in this file are skipped. The file is required; the DVM will exit if it is missing.

example, if you would like to monitor values only on mainnet Ethereum, sepolia, Amoy and localhost:
```
{
  "monitored_chains": [1, 11155111, 80002, 1337]
}
```
*Note: Ethereum, sepolia, Amoy and localhost are required for testing.*

### Set RPC Endpoints
- Initialize telliot configuration:
```bash
uv run telliot config init
```
You should now have a `telliot` folder in your home directory.

**Note:** `telliot` CLI 0.4.2 has a broken `config init` (undeclared `nest_asyncio` dependency in telliot-core). Until that is fixed upstream, create `~/telliot/endpoints.yaml` by hand following the example below.

- Open `~/telliot/endpoints.yaml` with your favorite text editor. Provide a reliable endpoint url for network 1 (mainnet ethereum) for fundamental feed contract reads. Configure an endpoint that you trust for each chain that you would like to monitor.

```
type: EndpointList
endpoints:
- type: RPCEndpoint
  chain_id: 1
  network: mainnet
  provider: Infura
  url: https://YOUR_MAINNET_ENDPOINT
  explorer: https://etherscan.io
- type: RPCEndpoint
  chain_id: 11155111
  network: sepolia
  provider: Infura
  url: https://YOUR_SEPOLIA_ENDPOINT
  explorer: https://sepolia.etherscan.io/
- type: RPCEndpoint
  chain_id: 80002
  network: polygon-amoy
  provider: Matic
  url: https://YOUR_AMOY_ENDPOINT
  explorer: https://amoy.polygonscan.com/
  monitored: True
```

### Run the DVM for Alerts Only

- Start the Disputable-Values-Monitor for Alerts only:
```bash
uv run cli
```
Enter `y` to confirm alerts only.

### Options / Flags

`-c` or `--confidence-threshold`: to specify a global percentage fallback threshold. When `-d` is also used, `-c` is still applied as the fallback for any configured feed that does not set its own `alrt_amount` / `disp_amount`. The default is 10% or `-c 0.1`

`-w` or `--wait`: The wait time (in seconds) between event checks to reduce calls to the RPC endpoint. The default is seven seconds or `-w 7`

`-av`: to get an alert for all `NewReport` events (regardless of whether they are disputable or not).

`--initial_block_offset` : The number of blocks to look back when first starting the DVM. (CAUTION: stale data can cause false positives if this value is set too large, or if prices moved drastically in the recent past)

`-pwd` or `--password` : password for your account (required if `-sc` is used).

`-sc` : Use "skip confirmations" when running the DVM as a system service to skip config checks (unsafe start).

### Run the DVM for Automatic Disputes

**Disclaimer:**
*Disputing Tellor values requires staking TRB tokens that can be lost if the community votes in favor of the reporter. There is no guarantee that this software will correctly identify bad values. Use this auto-disputing functionality at your own risk. Experimenting on a testnet before using any real funds is HIGHLY recommended.

1) Create a telliot account using the private key for the address that holds your TRB to be used for dispute fees and gas (ETH, or other) for network fees:
```bash
telliot account add AccountName 0xYOUR_PRIVATE_KEY 1 10 137 11155111
```
Where `1 10 137 11155111` are the network IDs for the networks you want to be able to use with this account.

2) Edit `disputer-config.yaml`. Each spot price query must be configured here for auto-disputing. ETH/USD Spot price and EVM call query type are included by default. Different spot price feeds can be added  by providing the `query_id`, `thresholds` `type`, `alrt_amount` and `disp_amount`.

Two thresholds can be configured per feed: `alrt_amount` controls when a value is flagged as deviant (alertable), and `disp_amount` controls when a value is considered disputable. In alerts-only mode (no `-d`), `disp_amount` mirrors `alrt_amount`. Any amount omitted in the yaml falls back to the `-c` confidence threshold.

The provided configuation alerts on any ETH/USD value that is 25% different from the value calculated by the DVM, and auto-disputes values 75% off:
```yaml
# AutoDisputer configuration file
feeds: # please reference https://github.com/tellor-io/dataSpecs/tree/main/types for examples of QueryTypes w/ Query Parameters
  - query_id: "0x83a7f3d48786ac2667503a61e8c415438ed2922eb86a2906e4ee66d9a2ce4992"
    thresholds:
      type: Percentage
      alrt_amount: 0.25 # 25%
      disp_amount: 0.75 # 75%
```

### Auto-disputing `TellorOracleAddress` reports

The `TellorOracleAddress` query type is used to report the address of the canonical Tellor bridge/oracle contract on a given chain. Any report that differs from the known correct address is **immediately disputable** — no threshold comparison is needed. Every `TellorOracleAddress` report always triggers the "VERY IMPORTANT DATA SUBMISSION" alert; auto-disputing additionally requires configuration.

To enable auto-disputing for this query type, add an `oracle_address` map to `disputer-config.yaml` that lists the **expected** reported answer for each chain you monitor:

```yaml
oracle_address:
  1: "0x6ec401744008f4B018Ed9A36f76e6629799Ee50E"        # Ethereum mainnet (palmito bridge)
  11155111: "0x55355157703A44f7516FBB831333317E98944e32"  # Sepolia testnet (palmito bridge)
```

- If a `TellorOracleAddress` report on a monitored chain contains **any address other than the one configured for that chain** (compared case-insensitively), the DVM will automatically dispute it.
- The configured value is the address that should be **reported**, not the oracle pointer stored inside the bridge contract.
- If the chain is **not** in the `oracle_address` map, the report is flagged for manual review but **not** auto-disputed.
- Auto-disputing `TellorOracleAddress` is only supported on **Ethereum mainnet (chain_id 1)** and **Sepolia (chain_id 11155111)**. Reports detected on other chains are always skipped, even if configured.
- Only fresh `NewReport` events are checked; stale values already stored on-chain never alert or dispute by themselves.

> **Note:** Your disputer account must hold enough TRB to cover the dispute fee (retrieved live from the governance contract). If the balance is insufficient the dispute is skipped and a warning is written to `log.txt`. Check your TRB balance and top up if needed before relying on auto-disputing.

3) Start the Disputable-Values-Monitor with the Auto-Disputer enabled:
```bash
cli -d -a AccountName
```
*Note: When `-c` and `-d` are used together, `-c` acts as the fallback threshold for feeds that don't define their own `alrt_amount` / `disp_amount`. Alternate configuations may require a seperate instance of the DVM.*

### Options / Flags

`-w` or `--wait`: The wait time (in seconds) between event checks to reduce calls to the RPC endpoint. The default is seven seconds or `-w 7`

`-av`: to get an alert for all `NewReport` events (regardless of whether they are disputable or not).

## How it works / Advanced Configuration

The Auto-disputer is a complex event listener for any EVM chain, but specifically it listens for NewReport events on the Tellor network(s) the user wants to monitor.

When the Auto-disputer receives new NewReport events, it parses the reported value from the log, then compares the reported value to the trusted value from the Tellor reporter reference implementation, telliot.

In order to auto-dispute, users need to define what a "disputable value" is. To do this, users can set "thresholds" for feeds they want to monitor. Thresholds in the auto-disputer serve to set cutoffs between a healthy value and a disputable value. Users can pick from three types of thresholds: **range, percentage, and equality**.

### Range
**Range** -- if the difference between the reported value and the telliot value is greater than or equal to a set amount, dispute!

Ex. If the reported value is 250, and the telliot value is 1000, and the monitoring threshold is a range of 500, then the difference is 750 (it is >= to the range amount of 500), and the value is disputable! Therefore, a reported value of 501, in this case, would **not** be disputable. The smaller the range, the more strict the threshold.

### Percentage
**Percentage** -- if the difference between the telliot value and the reported value is greater than or equal to a set percentage of the telliot value, dispute! The smaller the percentage, the more strict the threshold.

Ex. If the reported value is 250, and the telliot value is 1000, and the percentage threshold is 0.50 (50%), then the percent difference is 75% of the telliot value (1000), and the value is disputable! Therefore, a reported value of 750, in this case, would **not** be disputable.

### Equality
**Equality** -- if there is any difference between the reported value and the telliot value, send a dispute!

Ex. If the reported value is "abc123", and the telliot value is "abc1234", then the value is disputable! However, to prevent false disputes due to checksummed addresses, the equality threshold sees "0xABC" and "0xabc" as equal.

## Considerations

**Range** thresholds best monitor high variance price feeds where the percent difference in price between sources is an unreliable indicator of a bad value. They are incompatibale, however, with non-numeric data feeds.

**Percentage** thresholds best monitor standard price feeds. The percentage is measured relative to the telliot value, not the reported value. In other words, if the telliot value is 1000, a 25% difference is 25% of 1000. Like range thresholds, percentage thresholds are incompatibable with non-numeric data feeds.

**Equality** thresholds best monitor data feeds where there is only one right answer. For example, `EVMCall` requests should be exactly equal to their expected telliot response. They aren't very useful for price feeds, though.

## Contributing:

- Install Python 3.12
- Install [uv](https://docs.astral.sh/uv/)

Clone repo:
```bash
git clone https://github.com/tellor-io/disputable-values-monitor.git
```
Change directory:
```bash
cd disputable-values-monitor
```
Install dependencies with [uv](https://docs.astral.sh/uv/):

```
uv sync
```

Run tests:
```
uv run pytest
```
Format/lint code:
```
uv run pre-commit run --all-files
```
Check type hinting:
```
uv run mypy --strict src --implicit-reexport --ignore-missing-imports --disable-error-code misc
```
Generate requirements.txt in case you have installed new dependencies:
```
uv export --no-hashes --no-dev --no-editable -o requirements.txt
```

### Publishing a release
1. Ensure all tests are passing on `main` branch.
2. Remove "dev" from version in the `pyproject.toml` file. Example: version = "0.0.5dev" --> version = "0.0.5".
3. On github, go to "Releases" -> "Draft a new release" -> "Choose a tag".
4. Write in a new tag that corresponds with the version in `pyproject.toml` file. Example: v0.0.5
5. If the tag is v.0.0.5, the release title should be Release 0.0.5.
6. Click Auto-generate release notes.
7. Check the box for This is a pre-release.
8. Click Publish release.
9. Navigate to the Actions tab from the main page of the package on github and make sure the release workflow completes successfully.
10. Check to make sure the new version was released to test PyPI [here](https://test.pypi.org/project/disputable-values-monitor/).
11. Test downloading and using the new version of the package from test PyPI ([example](https://stackoverflow.com/questions/34514703/pip-install-from-pypi-works-but-from-testpypi-fails-cannot-find-requirements)).
12. Navigate back to the pre-release you just made and click edit (the pencil icon).
13. Uncheck the This is a pre-release box.
14. Publish the release.
15. Make sure the release github action goes through.
16. Download and test the new release on PyPI official [here](https://pypi.org/project/disputable-values-monitor/).
17. Change the package version in **pyproject.toml** to be the next development version. For example, if you just released version 0.0.5, change **version** to be "0.0.6dev0".
