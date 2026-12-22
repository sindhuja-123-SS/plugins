#!/usr/bin/python3
import json
import time
import os
import sys
import logging
from logging.handlers import RotatingFileHandler
import socket
import ipaddress
import urllib3
import requests
import warnings
from requests.auth import HTTPBasicAuth

urllib3.disable_warnings()
warnings.filterwarnings("ignore")

PLUGIN_VERSION = 1
HEARTBEAT = True

ELASTICSEARCH_SLOW_LOG_LOG_TYPE_NAME = "Elasticsearch Slow Log"


def resolve_ip_address(host):
    if not host:
        return host
    if host == "localhost":
        return "localhost"
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        return socket.gethostbyname(host)
    except Exception:
        return host

METRICS_UNITS = {
    "JVM garbage collector old generation time": "ms",
    "Average JVM memory usage in garbage collector(%)": "%",
    "CPU used (%)": "%",
    "OS memory used(%)": "%",
    "OS memory free(%)": "%",
    "JVM heap memory used (%)": "%",
    "Time spent on fetches": "ms",
    "Time spent on queries": "ms",
    "Total time on GET requests where the document was missing": "ms",
    "JVM heap memory committed": "bytes",
    "Active shards percent": "%",
    "Primaries store size": "bytes",
    "Total store size": "bytes",
}

# ---- Windows packaged build (.exe) checkpoint ---------------------------------
# PyInstaller sets sys.frozen only inside the Windows elasticsearch.exe.
# On Linux, or when this .py is run with Python, FROZEN is False and
# script_directory is calculated exactly as before.
FROZEN = getattr(sys, "frozen", False)

if FROZEN:
    # The .exe runs from a temporary folder; keep counter.json and the log next to elasticsearch.exe.
    script_directory = os.path.dirname(os.path.abspath(sys.executable))
else:
    # Original behaviour (Linux / Python).
    script_directory = os.path.dirname(os.path.abspath(__file__))
# -------------------------------------------------------------------------------
counterFilePath = os.path.join(script_directory, "counter.json")

# --- plugin execution logging (separate from Elasticsearch's own slow log,
# which is the unrelated `applog`/logs_enabled block further down) ---
log_path = os.path.join(script_directory, "elasticsearch_plugin.log")
logger = logging.getLogger("elasticsearch_plugin")
logger.setLevel(logging.INFO)
if not logger.handlers:  # avoid duplicate handlers if run() is invoked more than once in-process
    try:
        _handler = RotatingFileHandler(log_path, maxBytes=2_000_000, backupCount=3)
        _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(_handler)
    except OSError:
         logger.addHandler(logging.NullHandler())

all_metrics = {
    "standard_metrics": {
        "Queries hit count": ("indices", "query_cache", "hit_count"),
        "Query cache memory size": ("indices", "query_cache", "memory_size_in_bytes"),
        "Query cache miss count": ("indices", "query_cache", "miss_count"),
        "Request cache hit count": ("indices", "request_cache", "hit_count"),
        "Number of evictions": ("indices", "request_cache", "evictions"),
        "Request cache memory size": (
            "indices",
            "request_cache",
            "memory_size_in_bytes",
        ),
    },
    "os_metrics": {
        "CPU used (%)": ("os", "cpu", "percent"),
        "OS memory free(%)": ("os", "mem", "free_percent"),
        "OS memory used(%)": ("os", "mem", "used_percent"),
    },
    "search_performance_metrics": {
        "Total queries": ("indices", "search", "query_total"),
        "Time spent on queries": ("indices", "search", "query_time_in_millis"),
        "Queries in progress": ("indices", "search", "query_current"),
        "Number of fetches": ("indices", "search", "fetch_total"),
        "Time spent on fetches": ("indices", "search", "fetch_time_in_millis"),
        "Fetches in progress": ("indices", "search", "fetch_current"),
    },
    "index_performance_metrics": {
        "Documents indexed": ("indices", "indexing", "index_total"),
        "Time of indexing documents": ("indices", "indexing", "index_time_in_millis"),
        "Documents currently indexed": ("indices", "indexing", "index_current"),
        "Index refreshes": ("indices", "refresh", "total"),
        "Time spent on refreshing indices": (
            "indices",
            "refresh",
            "total_time_in_millis",
        ),
        "Index flushes to disk": ("indices", "flush", "total"),
        "Time spent on flushing indices to disk": (
            "indices",
            "flush",
            "total_time_in_millis",
        ),
        "Indices docs count": ("indices", "docs", "count"),
        "Indices docs deleted": ("indices", "docs", "deleted"),
    },
    "http_connection_metrics": {
        "HTTP connections currently open": ("http", "current_open"),
        "HTTP connections opened over time": ("http", "total_opened"),
    },
    "unsuccessful_get_metrics": {
        "Number of GET requests where the document was missing": (
            "indices",
            "get",
            "missing_total",
        ),
        "Total time on GET requests where the document was missing": (
            "indices",
            "get",
            "missing_time_in_millis",
        ),
    },
    "jvm_metrics": {
        "JVM heap memory used (%)": ("jvm", "mem", "heap_used_percent"),
        "JVM heap memory committed": ("jvm", "mem", "heap_committed_in_bytes"),
    },
}

cluster_health_node_availability_metrics = {
    "Cluster Name": ("cluster_name"),
    "Cluster status": ("status"),
    "Number of Nodes": ("number_of_nodes"),
    "Number of data nodes": ("number_of_data_nodes"),
    "Initializing shards": ("initializing_shards"),
    "Unassigned shards": ("unassigned_shards"),
    "Active primary shards": ("active_primary_shards"),
    "Relocating shards": ("relocating_shards"),
    "Delayed unassigned shards": ("delayed_unassigned_shards"),
    "Active shards": ("active_shards"),
    "Active shards percent": ("active_shards_percent_as_number"),
}

# Columns of the per-node "Nodes" table, with their units (None = plain number).
# "name" and "status" are added to every row, so this makes 15 columns in total,
# which is the Site24x7 limit for one table.
NODE_COLUMNS = {
    "time_spent_on_queries": "ms",
    "queries_in_progress": None,
    "number_of_fetches": None,
    "documents_indexed": None,
    "cpu_used": "%",
    "os_memory_used": "%",
    "jvm_heap_used": "%",
    "jvm_gc_old_time": "ms",
    "disk_used": "%",
    "disk_read": "KB",
    "disk_write": "KB",
    "network_received": "bytes",
    "network_sent": "bytes",
}
# Column names shown on the Site24x7 dashboard (the table number is added at the end).
NODE_LABELS = {
    "time_spent_on_queries": "Query Time",
    "queries_in_progress": "Active Queries",
    "number_of_fetches": "Total Fetches",
    "documents_indexed": "Docs Indexed",
    "cpu_used": "CPU Used",
    "os_memory_used": "Memory Used",
    "jvm_heap_used": "JVM Heap Used",
    "jvm_gc_old_time": "GC Time",
    "disk_used": "Disk Used",
    "disk_read": "Disk Read",
    "disk_write": "Disk Written",
    "network_received": "Network Received",
    "network_sent": "Network Sent",
}

# Elasticsearch only gives running totals (since the node started) for these.
# The plugin reports how much they grew since the previous run.
NODE_COUNTERS = {
    "jvm_gc_old_time": ("jvm", "gc", "collectors", "old", "collection_time_in_millis"),
    "disk_read": ("fs", "io_stats", "total", "read_kilobytes"),  # Linux nodes only
    "disk_write": ("fs", "io_stats", "total", "write_kilobytes"),  # Linux nodes only
    "network_received": ("transport", "rx_size_in_bytes"),
    "network_sent": ("transport", "tx_size_in_bytes"),
}


def get_path(data, path):
    """Return data[path[0]][path[1]]... or None when any part is missing."""
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


class esk:
    def __init__(self, args):
        self.maindata = {}
        self.maindata["plugin_version"] = PLUGIN_VERSION
        self.maindata["heartbeat_required"] = HEARTBEAT
        self.maindata["units"] = dict(METRICS_UNITS)
        self.hostname = args.host
        self.port = args.port
        self.username = args.username
        self.password = args.password
        self.ssl_option = args.ssl_option
        self.cafile = args.cafile
        self.url_time_out = args.url_time_out
        self.read_time_out = args.read_time_out
        self.logsenabled = args.elasticsearch_slow_log_enabled
        self.logfilepath = args.elasticsearch_slow_log_file_path
        self.node_metrics = {}
        self.index_metrics = {}
        self.node_counters = {}

        # reuse one TCP (and TLS, if applicable) connection across the
        # get_all / find_master / cluster-health calls instead of opening
        # a fresh connection for each
        self.session = requests.Session()
        logger.info("Session opened")

        self.maindata["tabs"] = {
            "Search and Query Performance": {
                "order": 1,
                "tablist": [
                    "Total queries",
                    "Time spent on queries",
                    "Queries in progress",
                    "Number of fetches",
                    "Time spent on fetches",
                    "Fetches in progress",
                    "Queries hit count",
                    "Query cache memory size",
                    "Query cache miss count",
                    "Request cache hit count",
                    "Number of evictions",
                    "Request cache memory size",
                    "Number of GET requests where the document was missing",
                    "Total time on GET requests where the document was missing",
                ],
            },
            "Index Performance": {
                "order": 2,
                "tablist": [
                    "Documents indexed",
                    "Time of indexing documents",
                    "Documents currently indexed",
                    "Index refreshes",
                    "Time spent on refreshing indices",
                    "Index flushes to disk",
                    "Time spent on flushing indices to disk",
                    "Indices docs count",
                    "Indices docs deleted",
                    "Primaries store size",
                    "Total store size",
                ],
            },
            "System Performance": {
                "order": 3,
                "tablist": [
                    "CPU used (%)",
                    "OS memory free(%)",
                    "OS memory used(%)",
                    "HTTP connections currently open",
                    "HTTP connections opened over time",
                    "JVM heap memory used (%)",
                    "JVM heap memory committed",
                ],
            },
        }

        if self.username == "None":
            self.username = None
        if self.password == "None":
            self.password = None
        if self.ssl_option.lower() == "false":
            self.ssl_option = False
            self.url = "http://" + self.hostname + ":" + str(self.port)
        else:
            self.url = "https://" + self.hostname + ":" + str(self.port)
            self.ssl_option = True
        self.dictCounterValues = {}
        self.loadCounterValues()

    def loadCounterValues(self):
        if not os.path.exists(counterFilePath):
            with open(counterFilePath, "w") as f:
                json.dump({"counter": {}, "node_metrics": {}, "index_metrics": {}}, f)
        else:
            with open(counterFilePath, "r") as f:
                str_counterValues = f.read()
            if str_counterValues:
                full_data = json.loads(str_counterValues)
                self.dictCounterValues = full_data.get("counter", {})
                self.node_metrics = full_data.get("node_metrics", {})
                self.index_metrics = full_data.get("index_metrics", {})
                self.node_counters = full_data.get("node_counters", {})

    def updateCounterValues(self, dict_valuesToUpdate):
        full_data = {
            "counter": dict_valuesToUpdate,
            "node_metrics": self.node_metrics,
            "index_metrics": self.index_metrics,
            "node_counters": self.node_counters,
        }
        with open(counterFilePath, "w") as f:
            json.dump(full_data, f, indent=4)

    def overall_metrics(self, searchdata):
        num_disk_reads = 0
        num_disk_writes = 0
        jvm_gc_old_coll_count = 0
        jvm_gc_old_coll_time = 0
        query_time = 0
        query_total = 0
        fetch_time = 0
        mem_used_perc_list = []
        if "nodes" in searchdata:
            dictNodes = searchdata["nodes"]
            for each_node in dictNodes.keys():
                if "disk_reads" in dictNodes[each_node]["fs"]["total"]:
                    try:
                        num_disk_reads += int(
                            dictNodes[each_node]["fs"]["total"]["disk_reads"]
                        )
                    except Exception as e:
                        pass
                if "disk_writes" in dictNodes[each_node]["fs"]["total"]:
                    try:
                        num_disk_writes += int(
                            dictNodes[each_node]["fs"]["total"]["disk_writes"]
                        )
                    except Exception as e:
                        pass
                if ("old" in dictNodes[each_node]["jvm"]["mem"]["pools"]) and (
                    ("used_in_bytes" and "max_in_bytes")
                    in dictNodes[each_node]["jvm"]["mem"]["pools"]["old"]
                ):
                    try:
                        mem_perc = (
                            round(
                                (
                                    float(
                                        dictNodes[each_node]["jvm"]["mem"]["pools"][
                                            "old"
                                        ]["used_in_bytes"]
                                    )
                                    / float(
                                        dictNodes[each_node]["jvm"]["mem"]["pools"][
                                            "old"
                                        ]["max_in_bytes"]
                                    )
                                ),
                                2,
                            )
                            * 100
                        )
                        mem_used_perc_list.append(mem_perc)
                    except Exception as e:
                        pass
                if ("old" in dictNodes[each_node]["jvm"]["gc"]["collectors"]) and (
                    ("collection_count" and "collection_time_in_millis")
                    in dictNodes[each_node]["jvm"]["gc"]["collectors"]["old"]
                ):
                    try:
                        jvm_gc_old_coll_count += int(
                            dictNodes[each_node]["jvm"]["gc"]["collectors"]["old"][
                                "collection_count"
                            ]
                        )
                        jvm_gc_old_coll_time += int(
                            dictNodes[each_node]["jvm"]["gc"]["collectors"]["old"][
                                "collection_time_in_millis"
                            ]
                        )
                    except Exception as e:
                        pass
                if (
                    "query_time_in_millis" and "query_total" and "fetch_time_in_millis"
                ) in dictNodes[each_node]["indices"]["search"]:
                    try:
                        query_time += int(
                            dictNodes[each_node]["indices"]["search"][
                                "query_time_in_millis"
                            ]
                        )
                        query_total += int(
                            dictNodes[each_node]["indices"]["search"]["query_total"]
                        )
                        fetch_time += int(
                            dictNodes[each_node]["indices"]["search"][
                                "fetch_time_in_millis"
                            ]
                        )
                    except Exception as e:
                        pass
        try:
            self.maindata["disk_write_read_ratio"] = float(
                num_disk_writes / num_disk_reads
            )
        except Exception as e:
            pass
        try:
            self.maindata["Fetch to query ratio"] = float(fetch_time / query_time)
        except Exception as e:
            pass
        try:
            self.maindata["Latency of the query"] = float(query_time / query_total)
        except Exception as e:
            pass
        dcTime = time.time()
        if ("jvm_gc_old_coll_count" and "ct") in self.dictCounterValues:
            try:
                self.maindata["JVM garbage collector old generation count"] = (
                    jvm_gc_old_coll_count
                    - int(self.dictCounterValues["jvm_gc_old_coll_count"])
                )
            except Exception as e:
                pass
        else:
            self.maindata["JVM garbage collector old generation count"] = 0
        if ("jvm_gc_old_coll_time" and "ct") in self.dictCounterValues:
            try:
                self.maindata["JVM garbage collector old generation time"] = (
                    jvm_gc_old_coll_time
                    - int(self.dictCounterValues["jvm_gc_old_coll_time"])
                )
            except Exception as e:
                pass
        else:
            self.maindata["JVM garbage collector old generation time"] = 0
        self.dictCounterValues["jvm_gc_old_coll_count"] = jvm_gc_old_coll_count
        self.dictCounterValues["jvm_gc_old_coll_time"] = jvm_gc_old_coll_time
        self.dictCounterValues["ct"] = dcTime
        self.updateCounterValues(self.dictCounterValues)
        try:
            self.maindata["Average JVM memory usage in garbage collector(%)"] = float(
                sum(mem_used_perc_list) / len(mem_used_perc_list)
            )
        except Exception as e:
            pass

    def response_data(self, url):
        start = time.time()
        try:
            r = self.session.get(
                url,
                timeout=(self.url_time_out, self.read_time_out),
                auth=HTTPBasicAuth(self.username, self.password),
                verify=False,
            )
            r.raise_for_status()
        except requests.exceptions.HTTPError as herror:
            logger.warning(
                "%s HTTP error after %.2fs: %s", url, time.time() - start, herror
            )
            self.maindata["msg"] = str(herror)
            self.maindata["status"] = 0
            return False
        except Exception as e:
            logger.warning("%s failed after %.2fs: %s", url, time.time() - start, e)
            self.maindata["msg"] = str(e)
            self.maindata["status"] = 0
            return False
        logger.info("%s succeeded in %.2fs", url, time.time() - start)
        return r.content

    def get_all(self):
        endpoint = "/_nodes/stats"
        url = self.url + endpoint
        response = self.response_data(url)
        if not response:
            return False
        return response

    def find_master(self):
        url = self.url + "/_cat/master"
        response = self.response_data(url)
        if not response:
            return False
        node_id = response.decode().split()[0]
        return node_id

    def node_check(self, complete_data, node_id):
        node = complete_data.get("nodes").get(node_id)
        return node

    def parseMetrics(self, datapath, nodedata):
        try:
            resultback = {}
            self.maindata["Status of the node"] = 1
            self.maindata["Node Availability"] = "Available"
            for key1 in datapath:
                resultback = nodedata
                for key2 in datapath[key1]:
                    try:
                        resultback = resultback[key2]
                    except KeyError:
                        pass
                    except Exception as e:
                        self.maindata["msg"] = str(e)
                        self.maindata["status"] = 0
                self.maindata[key1] = resultback
            return True
        except Exception as e:
            self.maindata["msg"] = str(e)
            self.maindata["status"] = 0
            return False

    def node_row(self, node_name, node_data):
        """Build one row of the Nodes table for a node that is up."""
        row = {
            "name": node_name,
            "time_spent_on_queries": node_data["indices"]["search"][
                "query_time_in_millis"
            ],
            "queries_in_progress": node_data["indices"]["search"]["query_current"],
            "number_of_fetches": node_data["indices"]["search"]["fetch_total"],
            "documents_indexed": node_data["indices"]["indexing"]["index_total"],
            "cpu_used": node_data["os"]["cpu"]["percent"],
            "status": 1,
        }

        # Values that can be reported as they are. A missing value is left out.
        gauges = {
            "os_memory_used": get_path(node_data, ("os", "mem", "used_percent")),
            "jvm_heap_used": get_path(node_data, ("jvm", "mem", "heap_used_percent")),
        }
        total = get_path(node_data, ("fs", "total", "total_in_bytes"))
        available = get_path(node_data, ("fs", "total", "available_in_bytes"))
        if total and available is not None:
            gauges["disk_used"] = round((total - available) * 100.0 / total, 2)
        row.update({k: v for k, v in gauges.items() if v is not None})

        # Running totals: report the growth since the previous run (0 on the first run).
        previous = self.node_counters.get(node_name, {})
        current = {}
        for column, path in NODE_COUNTERS.items():
            value = get_path(node_data, path)
            if value is None:
                continue
            current[column] = value
            before = previous.get(column, value)
            # A smaller value means the node restarted and began counting from 0.
            row[column] = value - before if value >= before else value
        self.node_counters[node_name] = current
        return row

    def all_node_metrics(self, nodesdata):
        try:
            chunk_size = 25
            known_nodes = []
            for chunk in sorted(
                self.node_metrics.keys(), key=lambda x: int(x.split("_")[-1])
            ):
                known_nodes.extend(self.node_metrics[chunk])

            live_rows = {
                v["name"]: self.node_row(v["name"], v) for v in nodesdata.values()
            }
            # Only columns that at least one live node reports
            columns = [
                c for c in NODE_COLUMNS if any(c in r for r in live_rows.values())
            ]

            # Known nodes keep their position; new nodes are added at the end.
            # A known node missing from the API response is reported as down.
            all_rows = []
            for node_name in known_nodes + sorted(set(live_rows) - set(known_nodes)):
                row = live_rows.get(node_name)
                if row is None:
                    row = {"name": node_name, "status": 0}
                    row.update({c: 0 for c in columns})
                all_rows.append(row)

            tablist_keys = []
            self.node_metrics = {}
            for start in range(0, len(all_rows), chunk_size):
                chunk_data = all_rows[start : start + chunk_size]
                chunk_num = start // chunk_size + 1
                key = f"node_metrics_{chunk_num}"
                self.maindata[key] = []
                for row in chunk_data:
                    renamed_node = {"name": row["name"]}
                    for column in columns:
                        if column in row:
                            renamed_node[f"{NODE_LABELS[column]}_{chunk_num}"] = row[column]
                    renamed_node["status"] = row["status"]
                    self.maindata[key].append(renamed_node)
                self.maindata["units"][key] = {
                    f"{NODE_LABELS[c]}_{chunk_num}": NODE_COLUMNS[c]
                    for c in columns
                    if NODE_COLUMNS[c] and any(c in row for row in chunk_data)
                }
                self.node_metrics[key] = [row["name"] for row in chunk_data]
                tablist_keys.append(key)

            self.updateCounterValues(self.dictCounterValues)

            if "tabs" not in self.maindata:
                self.maindata["tabs"] = {}
            self.maindata["tabs"]["Nodes"] = {"order": 4, "tablist": tablist_keys}
            self.maindata["s247config"] = {"childdiscovery": tablist_keys}
            return True
        except Exception as e:
            self.maindata["msg"] = str(e)
            self.maindata["status"] = 0
            return False

    def ClusterHealthMetrics(self, cluster_data, datapath):
        try:
            for key1 in datapath:
                data_key = datapath[key1]
                if data_key in cluster_data:
                    self.maindata[key1] = cluster_data[data_key]
                else:
                    self.maindata[key1] = -1
            return True
        except Exception as e:
            self.maindata["msg"] = str(e)
            self.maindata["status"] = 0
            return False

    def index_size_metrics(self, stats_data):
        try:
            all_stats = stats_data.get("_all", {})
            self.maindata["Primaries store size"] = (
                all_stats.get("primaries", {}).get("store", {}).get("size_in_bytes", -1)
            )
            self.maindata["Total store size"] = (
                all_stats.get("total", {}).get("store", {}).get("size_in_bytes", -1)
            )
            return True
        except Exception as e:
            self.maindata["msg"] = str(e)
            self.maindata["status"] = 0
            return False

    def all_index_metrics(self, indices_data):
        try:
            chunk_size = 25
            existing_chunks = self.index_metrics.copy()
            current_indices_flat = []
            for chunk in sorted(
                existing_chunks.keys(), key=lambda x: int(x.split("_")[-1])
            ):
                current_indices_flat.extend(existing_chunks[chunk])

            current_api_indices = indices_data

            new_chunks = []
            buffer = []
            for index_name in current_indices_flat:
                if index_name in current_api_indices:
                    idx_data = current_api_indices[index_name]
                    buffer.append(
                        {
                            "name": index_name,
                            "primaries_store_size": idx_data["primaries"]["store"][
                                "size_in_bytes"
                            ],
                            "total_store_size": idx_data["total"]["store"][
                                "size_in_bytes"
                            ],
                            "docs_count": idx_data["primaries"]["docs"]["count"],
                            "docs_deleted": idx_data["primaries"]["docs"]["deleted"],
                            "status": 1,
                        }
                    )
                else:
                    buffer.append(
                        {
                            "name": index_name,
                            "primaries_store_size": 0,
                            "total_store_size": 0,
                            "docs_count": 0,
                            "docs_deleted": 0,
                            "status": 0,
                        }
                    )
                if len(buffer) == chunk_size:
                    new_chunks.append(buffer)
                    buffer = []
            if buffer:
                new_chunks.append(buffer)

            new_index_names = set(current_api_indices.keys()) - set(
                current_indices_flat
            )
            for new_index_name in sorted(new_index_names):
                idx_data = current_api_indices[new_index_name]
                index_info = {
                    "name": new_index_name,
                    "primaries_store_size": idx_data["primaries"]["store"][
                        "size_in_bytes"
                    ],
                    "total_store_size": idx_data["total"]["store"]["size_in_bytes"],
                    "docs_count": idx_data["primaries"]["docs"]["count"],
                    "docs_deleted": idx_data["primaries"]["docs"]["deleted"],
                    "status": 1,
                }
                if new_chunks and len(new_chunks[-1]) < chunk_size:
                    new_chunks[-1].append(index_info)
                else:
                    new_chunks.append([index_info])

            tablist_keys = []
            self.index_metrics = {}
            for idx, chunk_data in enumerate(new_chunks):
                chunk_num = idx + 1
                key = f"index_metrics_{chunk_num}"
                self.maindata[key] = []
                for index_entry in chunk_data:
                    renamed_index = {
                        "name": index_entry["name"],
                        f"primaries_store_size_{chunk_num}": index_entry[
                            "primaries_store_size"
                        ],
                        f"total_store_size_{chunk_num}": index_entry[
                            "total_store_size"
                        ],
                        f"docs_count_{chunk_num}": index_entry["docs_count"],
                        f"docs_deleted_{chunk_num}": index_entry["docs_deleted"],
                        f"status": index_entry["status"],
                    }
                    self.maindata[key].append(renamed_index)
                # units are keyed per-chunk since the number of index_metrics_N
                # tables is only known once the indices are actually chunked
                self.maindata["units"][key] = {
                    f"primaries_store_size_{chunk_num}": "bytes",
                    f"total_store_size_{chunk_num}": "bytes",
                }
                self.index_metrics[key] = [n["name"] for n in chunk_data]
                tablist_keys.append(key)

            self.updateCounterValues(self.dictCounterValues)

            if "tabs" not in self.maindata:
                self.maindata["tabs"] = {}
            self.maindata["tabs"]["Indices"] = {"order": 5, "tablist": tablist_keys}
            if "s247config" not in self.maindata:
                self.maindata["s247config"] = {"childdiscovery": []}
            self.maindata["s247config"]["childdiscovery"].extend(tablist_keys)
            return True
        except Exception as e:
            self.maindata["msg"] = str(e)
            self.maindata["status"] = 0
            return False

    def metriccollector(self):
        try:
            all_data = self.get_all()
            if not all_data:
                return self.maindata
            all_data = json.loads(all_data)
            self.overall_metrics(all_data)
            node_id = self.find_master()
            node_data = self.node_check(all_data, node_id)
            if not node_data:
                self.maindata["msg"] = "Master Node not found"
                self.maindata["status"] = 0
                return self.maindata
            for metric in all_metrics:
                if not self.parseMetrics(all_metrics[metric], node_data):
                    return self.maindata

            url = self.url + "/_cluster/health"
            cluster_data = self.response_data(url)
            if not cluster_data:
                return self.maindata
            cluster_data = json.loads(cluster_data)
            cluster_status = cluster_data.get("status", "").lower()
            status_map = {"green": 0, "yellow": 1, "red": 2}
            self.maindata["Cluster State"] = status_map.get(cluster_status, -1)
            if not self.ClusterHealthMetrics(
                cluster_data, cluster_health_node_availability_metrics
            ):
                return self.maindata

            nodesdata = all_data["nodes"]
            self.all_node_metrics(nodesdata)

            store_url = self.url + "/_stats/store,docs"
            store_data = self.response_data(store_url)
            if store_data:
                store_data = json.loads(store_data)
                self.index_size_metrics(store_data)
                self.all_index_metrics(store_data.get("indices", {}))

            applog = {}
            if self.logsenabled in ["True", "true", "1"]:
                applog["logs_enabled"] = True
                applog["log_type_name"] = ELASTICSEARCH_SLOW_LOG_LOG_TYPE_NAME
                applog["log_file_path"] = self.logfilepath
            else:
                applog["logs_enabled"] = False
            self.maindata["applog"] = applog

            if "s247config" not in self.maindata:
                self.maindata["s247config"] = {}
            self.maindata["s247config"]["ip_address"] = resolve_ip_address(self.hostname)

            return self.maindata
        finally:
            self.session.close()
            logger.info("Session closed")


def clean_quotes(value):
    if not value:
        return value
    value_str = str(value)
    if value_str.startswith('"') and value_str.endswith('"'):
        return value_str[1:-1]
    elif value_str.startswith("'") and value_str.endswith("'"):
        return value_str[1:-1]
    return value_str


def run(param):
    host = (
        clean_quotes(param.get("host")) if param and param.get("host") else "localhost"
    )
    port = clean_quotes(param.get("port")) if param and param.get("port") else "9200"
    username = (
        clean_quotes(param.get("username"))
        if param and param.get("username")
        else "None"
    )
    password = (
        clean_quotes(param.get("password"))
        if param and param.get("password")
        else "None"
    )
    ssl_option = (
        clean_quotes(param.get("ssl_option"))
        if param and param.get("ssl_option")
        else "false"
    )
    cafile = (
        clean_quotes(param.get("cafile")) if param and param.get("cafile") else "None"
    )
    url_time_out = (
        clean_quotes(param.get("url_time_out"))
        if param and param.get("url_time_out")
        else "10"
    )
    read_time_out = (
        clean_quotes(param.get("read_time_out"))
        if param and param.get("read_time_out")
        else "60"
    )
    logs_enabled = (
        clean_quotes(param.get("elasticsearch_slow_log_enabled"))
        if param and param.get("elasticsearch_slow_log_enabled")
        else "True"
    )
    log_file_path = (
        clean_quotes(param.get("elasticsearch_slow_log_file_path"))
        if param and param.get("elasticsearch_slow_log_file_path")
        else "/var/log/elasticsearch/*_index_indexing_slowlog*.log,/var/log/elasticsearch/*_index_search_slowlog*.log"
    )

    class Args:
        def __init__(
            self,
            host,
            port,
            username,
            password,
            ssl_option,
            cafile,
            url_time_out,
            read_time_out,
            logs_enabled,
            log_file_path,
        ):
            self.host = host
            self.port = int(port)
            self.username = username
            self.password = password
            self.ssl_option = ssl_option
            self.cafile = cafile
            self.url_time_out = int(url_time_out)
            self.read_time_out = int(read_time_out)
            self.elasticsearch_slow_log_enabled = logs_enabled
            self.elasticsearch_slow_log_file_path = log_file_path

    args = Args(
        host,
        port,
        username,
        password,
        ssl_option,
        cafile,
        url_time_out,
        read_time_out,
        logs_enabled,
        log_file_path,
    )
    elasticsearch_instance = esk(args)
    result = elasticsearch_instance.metriccollector()

    return result

if __name__ == "__main__":

    hostname = "localhost"
    port = "9200"
    username = None
    password = None
    ssl_option = "false"
    cafile = None
    url_time_out = 10
    read_time_out = 60
    logs_enabled = "True"
    log_file_path = "/var/log/elasticsearch/*_index_indexing_slowlog*.log,/var/log/elasticsearch/*_index_search_slowlog*.log"

    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--host", help="Host to be monitored", nargs="?", default=hostname
    )
    parser.add_argument("--port", help="Port number", type=int, nargs="?", default=port)
    parser.add_argument(
        "--username", help="Username of the Elasticsearch", nargs="?", default=username
    )
    parser.add_argument(
        "--password", help="Password of the Elasticsearch", nargs="?", default=password
    )
    parser.add_argument(
        "--ssl_option",
        help="Option for Elasticsearch ssl",
        nargs="?",
        default=ssl_option,
    )
    parser.add_argument(
        "--url_time_out",
        help="Url connection timeout",
        type=int,
        nargs="?",
        default=url_time_out,
    )
    parser.add_argument(
        "--read_time_out",
        help="Read timeout for the api/url",
        type=int,
        nargs="?",
        default=read_time_out,
    )
    parser.add_argument(
        "--cafile", help="cafile for the Elasticsearch", nargs="?", default=cafile
    )
    parser.add_argument(
        "--elasticsearch_slow_log_enabled",
        help="enable log collection for Elasticsearch slow logs",
        default=logs_enabled,
    )
    parser.add_argument(
        "--elasticsearch_slow_log_file_path",
        help="list of comma separated log file paths",
        nargs="?",
        default=log_file_path,
    )
    args = parser.parse_args()
    obj = esk(args)
    result = obj.metriccollector()
    print(json.dumps(result))
