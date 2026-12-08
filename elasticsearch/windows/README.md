# Elasticsearch Monitoring – Windows (no Python required)

This is the Windows package of the Site24x7 Elasticsearch plugin. It monitors the same Elasticsearch metrics as the
[main plugin](../README.md), but it runs **without installing Python**: the plugin is shipped as `elasticsearch.exe`,
which already contains Python and every library it needs.

**How it works**

```
Site24x7 Windows agent ──► elasticsearch.bat ──► elasticsearch.exe ──► Elasticsearch (port 9200)
          ▲                                              │
          └──────────────── metrics (JSON) ◄─────────────┘
          │
          └──► Site24x7 web client → Plugin Integrations
```

Every 5 minutes the agent reads `elasticsearch.cfg`, runs `elasticsearch.bat`, and sends the collected metrics to Site24x7.

---

## Prerequisites

- Download and install the latest version of the [Site24x7 Windows agent](https://www.site24x7.com/help/admin/adding-a-monitor/windows-server-monitoring.html) on the server where you plan to run the plugin.
- Elasticsearch must be running and reachable from that server (default port `9200`).
- **Python is not required.**

### The connecting Elasticsearch user must have the following privileges

#### Cluster-Level Privileges
- `monitor`

#### Index-Level Privileges
- `monitor`
- `view_index_metadata`

To create such a user, run the following in PowerShell (replace `<ELASTIC_PASSWORD>` and `<MONITOR_PASSWORD>`):

```powershell
'{"cluster":["monitor"],"indices":[{"names":["*"],"privileges":["monitor","view_index_metadata"]}]}' | Set-Content role.json
'{"password":"<MONITOR_PASSWORD>","roles":["site24x7_monitor_role"]}' | Set-Content user.json
curl.exe -k -u elastic:<ELASTIC_PASSWORD> -X PUT "https://localhost:9200/_security/role/site24x7_monitor_role" -H "Content-Type: application/json" --data-binary "@role.json"
curl.exe -k -u elastic:<ELASTIC_PASSWORD> -X PUT "https://localhost:9200/_security/user/site24x7_monitor" -H "Content-Type: application/json" --data-binary "@user.json"
Remove-Item role.json, user.json
```

---

## Plugin files

```
elasticsearch\
├── elasticsearch.bat   – started by the Site24x7 agent
├── elasticsearch.exe   – the plugin (Python included)
└── elasticsearch.cfg   – your Elasticsearch connection settings
```

> Do not rename the folder or the files. The agent requires the folder name and the plugin file name to be `elasticsearch`.

---

## Plugin Installation

1. **Create a folder named `elasticsearch`** and download the three plugin files into it (PowerShell):

   ```powershell
   mkdir elasticsearch
   cd elasticsearch
   $base = "https://raw.githubusercontent.com/site24x7/plugins/master/elasticsearch/windows"
   Invoke-WebRequest "$base/elasticsearch.exe" -OutFile elasticsearch.exe
   Invoke-WebRequest "$base/elasticsearch.bat" -OutFile elasticsearch.bat
   Invoke-WebRequest "$base/elasticsearch.cfg" -OutFile elasticsearch.cfg
   cd ..
   ```

2. **Unblock the files** so Windows allows them to run:

   ```powershell
   Get-ChildItem .\elasticsearch | Unblock-File
   ```
3. **Edit `elasticsearch.cfg`** with your Elasticsearch details (see [Configurations](#configurations)).

4. **Test the plugin manually** – it must print JSON with `"Cluster Name"` and `"Cluster status"`:

   ```powershell
   .\elasticsearch\elasticsearch.bat "host=localhost" "port=9200" "username=site24x7_monitor" "password=<MONITOR_PASSWORD>" "ssl_option=true" "elasticsearch_slow_log_enabled=False" "cafile=None"
   ```

   If the output contains `"status": 0`, read the `"msg"` value and see [Troubleshooting](#troubleshooting).

5. **Move the `elasticsearch` folder into the agent's plugin directory** (PowerShell as Administrator):

   ```powershell
   Copy-Item .\elasticsearch "C:\Program Files (x86)\Site24x7\WinAgent\monitoring\Plugins\" -Recurse -Force
   Restart-Service -DisplayName "Site24x7 Plugin Agent"
   ```

6. **Wait 5–10 minutes.** The monitor `elasticsearch-<server name>` appears under **Plugin Integrations** in the Site24x7 web client.

---

## Configurations

Edit `elasticsearch.cfg`:

```ini
[elasticsearch]
host = "localhost"
port = "9200"
username = "elasticsearch_username"
password = "elasticsearch_password"
ssl_option = "true"
cafile = "None"
elasticsearch_slow_log_enabled = "False"
elasticsearch_slow_log_file_path = "C:\elasticsearch\logs\*_index_indexing_slowlog*,C:\elasticsearch\logs\*_index_search_slowlog*"
```

| Key | What to enter |
|---|---|
| `host` | Elasticsearch host name or IP |
| `port` | Elasticsearch HTTP port (default `9200`) |
| `username` / `password` | The monitoring user created in [Prerequisites](#prerequisites) |
| `ssl_option` | `"true"` for HTTPS (default since Elasticsearch 8), `"false"` for HTTP |
| `cafile` | Path to a CA certificate, or `"None"` |
| `elasticsearch_slow_log_enabled` | `"True"` to collect slow logs, otherwise `"False"` |
| `elasticsearch_slow_log_file_path` | Slow log file patterns inside your Elasticsearch `logs` folder |

---

## Verify the plugin

Check the plugin log (each poll shows four `succeeded` lines):

```powershell
Get-Content "C:\Program Files (x86)\Site24x7\WinAgent\monitoring\Plugins\elasticsearch\elasticsearch_plugin.log" -Tail 10
```

Files created automatically in the plugin folder:

| File | Purpose |
|---|---|
| `counter.json` | Values from the previous poll, used for rate metrics – do not delete |
| `elasticsearch_plugin.log` | Plugin log – check here first when troubleshooting |

---

## Upgrade

```powershell
$P = "C:\Program Files (x86)\Site24x7\WinAgent\monitoring\Plugins\elasticsearch"
$base = "https://raw.githubusercontent.com/site24x7/plugins/master/elasticsearch/windows"
Stop-Service -DisplayName "Site24x7 Plugin Agent"
Invoke-WebRequest "$base/elasticsearch.exe" -OutFile "$P\elasticsearch.exe"
Invoke-WebRequest "$base/elasticsearch.bat" -OutFile "$P\elasticsearch.bat"
Get-ChildItem $P | Unblock-File
Start-Service -DisplayName "Site24x7 Plugin Agent"
```

Your `elasticsearch.cfg` and `counter.json` are kept.

---

## Troubleshooting

| Message in the log / output | Fix |
|---|---|
| `401 Client Error: Unauthorized` | Wrong `username` or `password` in `elasticsearch.cfg` |
| `actively refused it` (WinError 10061) | Elasticsearch is not running, or `host` / `port` is wrong |
| `Remote end closed connection without response` | Elasticsearch uses HTTPS – set `ssl_option = "true"` |
| Store size metrics show `-1` | The user is missing the index-level `monitor` privilege |
| Monitor does not appear | Check the folder path in step 6 and run `Get-Service *site24x7*` – all services must be `Running` |
| `elasticsearch.exe` is blocked or quarantined | Run `Unblock-File` (step 2); allow the file in your antivirus |
| Monitor goes down after a reboot | Set Elasticsearch and the Site24x7 services to start automatically |

---

## Elasticsearch Monitoring Plugin Metrics

The Windows package reports exactly the same metrics as the Linux plugin – Summary, Search and Query Performance,
Index Performance, System Performance and Node Availability. See the
[metrics list in the main README](../README.md#elasticsearch-monitoring-plugin-metrics).

---

## For developers – how the package is built

The package is built automatically by GitHub Actions (`.github/workflows/elasticsearch-windows.yml`) from the same
`elasticsearch.py` used on Linux. After a change is merged into `master`, the workflow commits the new
`elasticsearch.exe` into this folder. To build it locally on Windows with Python 3.13:

```powershell
cd elasticsearch\windows
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
pip install requests==2.34.2 urllib3==2.8.0 pyinstaller==6.22.3  # same versions as the workflow
pyinstaller elasticsearch.spec --clean --noconfirm
```

The result is `dist\elasticsearch.exe`. Together with `elasticsearch.bat` and `elasticsearch.cfg` from this folder it forms the package.