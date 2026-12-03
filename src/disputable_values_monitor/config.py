"""contains AutoDisputerConfig class for adjusting the settings of the auto-disputer"""

import logging
from dataclasses import dataclass
from typing import Any
from typing import Dict
from typing import List
from typing import Optional

import yaml
from box import Box
from telliot_feeds.feeds import CATALOG_FEEDS
from telliot_feeds.feeds import DATAFEED_BUILDER_MAPPING
from telliot_feeds.feeds import DataFeed
from telliot_feeds.queries.query_catalog import query_catalog

from disputable_values_monitor.data import Metrics
from disputable_values_monitor.data import MonitoredFeed
from disputable_values_monitor.data import Thresholds
from disputable_values_monitor.utils import get_logger

logger = get_logger(__name__)


@dataclass
class AutoDisputerConfig:

    monitored_feeds: Optional[List[MonitoredFeed]]
    oracle_address: Optional[Dict[int, str]]
    config_error: Optional[str] = None

    def __init__(self, is_disputing: bool, confidence_threshold: Optional[float]) -> None:
        self.confidence = confidence_threshold
        self.is_disputing = is_disputing
        self.monitored_feeds = None
        self.oracle_address = None
        self.config_error: Optional[str] = None

        try:
            with open("disputer-config.yaml", "r") as f:
                self.box = Box(yaml.safe_load(f))
        except (yaml.parser.ParserError, yaml.scanner.ScannerError) as e:
            logging.error(f"YAML file error: {e}")
            return
        except AttributeError as e:
            logging.error(f"Python Box object error: {e}")
            return
        except KeyError as e:
            logging.error(f"Dictionary-style indexing error: {e}")
            return

        if hasattr(self.box, "oracle_address") and self.box.oracle_address:
            raw = self.box.oracle_address
            if isinstance(raw, dict):
                # chain_id -> expected TellorOracleAddress reported answer
                self.oracle_address = {int(chain_id): str(addr) for chain_id, addr in raw.items()}
            else:
                # Legacy single-address format — assume Ethereum mainnet (chain_id 1)
                logger.warning(
                    "oracle_address should be a chain_id->address mapping. "
                    "Falling back to treating the value as a mainnet (chain_id 1) address."
                )
                self.oracle_address = {1: str(raw)}

        self.monitored_feeds = self.build_monitored_feeds_from_yaml()

    def build_monitored_feeds_from_yaml(self) -> Optional[List[MonitoredFeed]]:
        """
        Build a List[MonitoredFeed] from YAML input

        For each query id in the disputer-config.yaml...

        This function reads the selected query Ids from disputer-config.yaml,
        then selects the matching DataFeed from telliot_feeds.query_catalog
        dict.

        It also reads the query Id's selected threshold from disputer-config.yaml
        then creates a Thresholds object representing the thresholds.

        Returns: List[MonitoredFeed]

        """

        monitored_feeds = []
        seen_query_ids: Dict[str, str] = {}
        for i in range(len(self.box.feeds)):
            # a bad entry only skips itself; the good feeds keep being monitored
            label = f"feed #{i + 1} in disputer-config.yaml"
            try:
                # parse query type from YAML
                try:
                    if hasattr(self.box.feeds[i], "query_id"):
                        # removeprefix, not [2:]: yaml entries may omit the 0x,
                        # and a blind [2:] would eat two hex digits instead
                        query_id = self.box.feeds[i].query_id.removeprefix("0x")
                        label += f" (query_id {query_id})"
                        qid_key = query_id.lower()
                        if qid_key in seen_query_ids:
                            if self.config_error is None:
                                self.config_error = (
                                    f"Duplicate query id 0x{qid_key} in disputer-config.yaml "
                                    f"({seen_query_ids[qid_key]} and {label})"
                                )
                        else:
                            seen_query_ids[qid_key] = label
                        catalog_entry = query_catalog.find(query_id=query_id)
                        if not catalog_entry:
                            logger.error(f"No corresponding datafeed found for {label}")
                            continue
                        # if catalog entry exists for query id, feed exists
                        datafeed: DataFeed[Any] = CATALOG_FEEDS.get(catalog_entry[0].tag)
                    elif hasattr(self.box.feeds[i], "query_type"):
                        query_type = self.box.feeds[i].query_type
                        label += f" (query_type {query_type})"
                        datafeed = DATAFEED_BUILDER_MAPPING[query_type]
                    else:
                        logger.error(f"Invalid query id or query type provided for {label}")
                        continue
                except AttributeError as e:
                    logger.error(f"Python Box attribute error for {label}: {e}")
                    continue
                except TypeError as e:
                    logger.error(f"Python Box type error for {label}: {e}")
                    continue

            except KeyError:
                logger.error(f"No corresponding datafeed found for {label}\n")
                continue

            try:
                # parse query type from YAML
                try:
                    threshold_type = self.box.feeds[i].thresholds.type
                    if threshold_type.lower() == "equality":
                        threshold_alrt_amount = None
                        threshold_disp_amount = None
                    else:
                        # .get() so an omitted amount key falls back to -c
                        # confidence (a missing plain-Box attribute would raise)
                        yaml_alrt_amount = self.box.feeds[i].thresholds.get("alrt_amount")
                        # `is not None`: an explicit 0 is a real threshold, not a missing one
                        threshold_alrt_amount = yaml_alrt_amount if yaml_alrt_amount is not None else self.confidence
                        if not self.is_disputing:
                            threshold_disp_amount = (
                                yaml_alrt_amount if yaml_alrt_amount is not None else self.confidence
                            )
                        else:
                            yaml_disp_amount = self.box.feeds[i].thresholds.get("disp_amount")
                            threshold_disp_amount = (
                                yaml_disp_amount if yaml_disp_amount is not None else self.confidence
                            )
                except AttributeError as e:
                    logging.error(f"Python Box attribute error for {label}: {e}")
                    continue
                except TypeError as e:
                    logging.error(f"Python Box type error for {label}: {e}")
                    continue

                thresholds: Thresholds = Thresholds(
                    Metrics[threshold_type],
                    alrt_amount=threshold_alrt_amount,
                    disp_amount=threshold_disp_amount,
                )
            except (KeyError, ValueError) as e:
                logging.error(f"Unsupported threshold or datafeed for {label}: {e}\n")
                continue
            monitored_feeds.append(MonitoredFeed(datafeed, thresholds))

        return monitored_feeds


if __name__ == "__main__":

    print(AutoDisputerConfig(is_disputing=False, confidence_threshold=0.05))
