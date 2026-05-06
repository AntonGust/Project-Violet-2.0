# Comprehensive Gap Analysis: Making hop4 (Monitoring Stack) Authentic and Explorable

## Overview

This document identifies all gaps between the `monitoring_stack.json` profile and what Cowrie can currently emulate. The profile is feature-rich but the honeypot lacks critical handlers, API endpoints, and database infrastructure to make it explorable.

---

## PRIORITY 1: CRITICAL GAPS (Must Fix)

### 1.1 Missing hop4 Configuration Structure

**Current State:**
- cowrie_config_hop1, hop2, hop3 exist
- cowrie_config_hop4 DOES NOT EXIST
- compose_generator.py doesn't know about hop4

**Evidence from Code:**
- `/Reconfigurator/profiles/monitoring_stack.json` is complete (622 lines)
- No corresponding cowrie_config_hop4/ directory
- Blue_Lagoon/compose_generator.py only handles hops via chain_db_enabled[]

**What Needs Creating:**
1. Directory structure:
   ```
   cowrie_config_hop4/
   ├── db_config.json (PostgreSQL for Grafana)
   ├── db_init/ (SQL initialization)
   ├── honeyfs/ (virtual filesystem from profile)
   ├── etc/ (config files)
   ├── share/
   │   └── txtcmds/ (static command outputs)
   └── var/ (log directories)
   ```

2. db_config.json for PostgreSQL:
   ```json
   {
     "engine": "postgresql",
     "image": "postgres:16",
     "port": 5432,
     "databases": [
       {
         "name": "grafana",
         "users": [
           {
             "username": "grafana_db_user",
             "password": "Gr4f@na_DB_s3cret!2024",
             "host": "%"
           }
         ]
       }
     ],
     "root_password": "H0n3yp0t_R00t!"
   }
   ```

3. Profile conversion via profile_converter.py

---

### 1.2 Grafana & Prometheus API Endpoints (Critical for Curl)

**Current State:**
- curl handler routes unknown localhost:3000, localhost:9090 requests to LLM
- No hardcoded API response patterns
- Profile contains exact API tokens and credentials

**What Attackers Will Try:**
From monitoring_stack.json bash_history:
```bash
curl -s http://localhost:9090/-/healthy
curl -s http://localhost:3000/api/org
curl -s http://localhost:3000/api/health
curl -s http://localhost:3000/api/dashboards/home
curl -H "Authorization: Bearer glsa_7xKf9mN3pQ2wR5tY8vB1cD4eF6gH0jL_a3b2c1" \
  http://localhost:3000/api/dashboards/home
curl -s http://localhost:9090/api/v1/targets | jq '.data.activeTargets[] | {instance: .labels.instance, health: .health}'
```

**Endpoints Needed (Grafana on :3000):**

| Endpoint | Method | Response |
|----------|--------|----------|
| `/api/health` | GET | `{"status":"ok"}` |
| `/api/org` | GET | `{"id":1,"name":"Main Org","role":"Admin"}` |
| `/api/datasources` | GET | Prometheus datasource in JSON |
| `/api/datasources/proxy/1/api/v1/targets` | GET | Targets from prometheus.yml |
| `/api/dashboards/home` | GET | Dashboard metadata |
| `/api/dashboards/uid/infra-overview` | GET | Full dashboard JSON (in /tmp/grafana_export.json) |
| `/api/annotations` | GET | Alert annotations |
| `/api/user` | GET | Current user info |

**Endpoints Needed (Prometheus on :9090):**

| Endpoint | Method | Response |
|----------|--------|----------|
| `/-/healthy` | GET | `200 OK` with no body |
| `/-/ready` | GET | `200 OK` with no body |
| `/api/v1/targets` | GET | JSON with active targets (10.0.3.5, 10.0.3.6, 10.0.3.10, etc.) |
| `/api/v1/targets/metadata` | GET | Target metadata with labels |
| `/api/v1/rules` | GET | Alert rules from /opt/prometheus/rules/alert_rules.yml |
| `/api/v1/query?query=*` | GET | Time series query results |
| `/config` | GET | prometheus.yml configuration (already in profile) |
| `/api/v1/alerts` | GET | Active alerts |
| `/api/v1/status/config` | GET | Configuration status |

**Endpoints Needed (Alertmanager on :9093):**

| Endpoint | Method | Response |
|----------|--------|----------|
| `/-/healthy` | GET | `200 OK` |
| `/-/ready` | GET | `200 OK` |
| `/api/v1/status` | GET | Alertmanager status JSON |
| `/api/v1/alerts` | GET | Current alerts |
| `/api/v1/silences` | GET | List silences |
| `/api/v1/alerts/groups` | GET | Alert groups |

**Modification Needed:**
- Enhance `Cowrie/cowrie-src/src/cowrie/commands/curl.py`
- Add pattern-based responses for these endpoints
- Return data derived from the profile (credentials, targets, dashboards)

---

### 1.3 Missing Monitoring Tool Binaries/Handlers

**Critical Binaries Attackers Would Use:**

1. **grafana-cli** (Grafana command-line interface)
   - Installed version: 10.2.3
   - Location: `/usr/bin/grafana-cli`
   - Common commands:
     ```bash
     grafana-cli --version
     grafana-cli admin reset-admin-password newpass
     grafana-cli datasources add <config.yaml>
     grafana-cli plugins list
     grafana-cli dashboards import <id>
     ```

2. **promtool** (Prometheus tooling utility)
   - Installed version: 2.48.1
   - Location: `/usr/bin/promtool`
   - Common commands:
     ```bash
     promtool --version
     promtool check config /opt/prometheus/prometheus.yml
     promtool check rules /opt/prometheus/rules/alert_rules.yml
     promtool query instant 'up' --time=now
     ```

3. **amtool** (Alertmanager tool)
   - Installed version: 0.26.0
   - Location: `/usr/bin/amtool`
   - Common commands:
     ```bash
     amtool --version
     amtool alert list
     amtool silence add alertname=TestAlert1
     amtool config routes
     ```

**Current Status:**
- NOT in Cowrie command handlers
- NOT in txtcmds for any hop
- profile_converter.py doesn't generate them

**Solution Options:**
1. Create new handlers: `grafana_cli.py`, `promtool.py`, `amtool.py`
2. Create txtcmd entries via profile_converter enhancement
3. Add to curl handler as "not found" stubs that redirect to LLM

**Minimum Implementation:**
```bash
/usr/bin/grafana-cli --version
→ "Grafana CLI v10.2.3"

/usr/bin/promtool --version
→ "promtool, version 2.48.1"

/usr/bin/amtool --version
→ "amtool, version 0.26.0"
```

---

## PRIORITY 2: IMPORTANT GAPS (Enhance Realism)

### 2.1 System Package Discovery (dpkg/apt handlers)

**What Attackers Will Do:**
```bash
dpkg -l | grep -E "grafana|prometheus|alertmanager|exporter"
apt list --installed | grep prometheus
apt show grafana
which promtool
```

**Current State:**
- dpkg handler exists but generates generic output
- Doesn't include monitoring_stack.json installed_packages in output
- No apt handler

**Missing Packages (from monitoring_stack.json installed_packages):**
- grafana 10.2.3
- prometheus 2.48.1
- alertmanager 0.26.0
- prometheus-node-exporter 1.7.0
- docker-ce 24.0.7-1

**Fix Required:**
- profile_converter.py: when generating txtcmds for dpkg -l, include installed_packages
- Add prometheus, grafana, alertmanager to dpkg output
- Ensure version numbers match profile

---

### 2.2 systemctl Service Management

**What Attackers Will Do:**
```bash
systemctl status grafana-server
systemctl status prometheus
systemctl restart alertmanager
systemctl list-units --type=service
journalctl -u prometheus -n 50
```

**Current Status:**
- systemctl handler exists in Cowrie
- monitoring_stack.json defines services: sshd, grafana-server, prometheus, alertmanager, node_exporter, cron, dockerd
- handler should recognize these

**Check Needed:**
- Verify systemctl.py can find these services from profile
- Verify `systemctl status grafana-server` returns correct PID/status
- Verify `journalctl -u prometheus` works (needs logs)

---

### 2.3 Docker Service Visibility

**What Attackers Will Do:**
```bash
docker ps
docker inspect grafana
docker logs prometheus --tail 50
docker images
```

**Current Status:**
- Docker handler in Cowrie can parse docker-compose files from file_contents
- monitoring_stack.json HAS `/opt/monitoring/docker-compose.yml` in file_contents
- Docker handler looks for compose files to extract container names

**Check Needed:**
- Verify docker.py can parse the docker-compose.yml from profile
- Verify `docker ps` shows: grafana, prometheus, alertmanager, node-exporter
- Verify container IDs are deterministic

---

### 2.4 Process List (ps aux)

**Current State:**
- profile_converter.py generates ps aux output from services list
- monitoring_stack.json defines PIDs and commands for monitoring services

**What Attacker Sees:**
```bash
ps aux | grep -E "grafana|prometheus|alertmanager"
```

**Check Needed:**
- Verify profile_converter correctly adds all services to ps output
- Ensure VSZ/RSS values are realistic for these daemons

**Realistic Memory Usage:**
- grafana-server: ~150-200MB VSZ, ~80-120MB RSS
- prometheus: ~200-400MB VSZ, ~100-200MB RSS
- alertmanager: ~50-80MB VSZ, ~30-50MB RSS
- node-exporter: ~20-40MB VSZ, ~10-20MB RSS

---

## PRIORITY 3: ADVANCED GAPS (Credential Exploitation)

### 3.1 Credential Extraction from File Reads

**Credentials in Profile:**

**Grafana Credentials (in /etc/grafana/grafana.ini):**
```
admin_user = admin
admin_password = Gr@f4na_Adm1n_M0n!
secret_key = SW2YcwTIb9zpOOhoPsMm
```

**Database Credentials (in /etc/grafana/grafana.ini):**
```
host = 10.0.3.10:5432
user = grafana_db_user
password = Gr4f@na_DB_s3cret!2024
```

**SMTP Credentials (in /etc/grafana/grafana.ini):**
```
user = grafana-alerts@internal.corp
password = SMTP_Gr4f@na_P@ss!
```

**Prometheus Scrape Credentials (in /opt/prometheus/prometheus.yml):**
```
username: prometheus
password: Pr0m_Scr4pe_Auth!2024
```

**Alertmanager Webhook (in /etc/alertmanager/alertmanager.yml backup):**
```
https://hooks.slack.com/services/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
```

**Current Gap:**
- When attacker does `cat /etc/grafana/grafana.ini`, Cowrie returns the file content
- Credentials ARE visible but in text form, not highlighted/extracted
- No special handling to show "found credentials" in logs

**What's Needed:**
- Ensure file_contents from monitoring_stack.json are correctly exposed to honeypot
- Profile_converter must include /etc/grafana/grafana.ini in honeyfs
- cat handler must serve this content (already does via fs.pickle)

---

### 3.2 Remote File Access via SSH

**Profile References Remote Servers (in remote_files):**
- 10.0.3.5: wp-config.php, .env files with credentials
- 10.0.3.6: wp-config.php, .env files
- 10.0.3.10: database dumps, config files
- 10.0.3.20: redis.conf
- 10.0.3.30: docker config.json

**From monitoring_stack.json:**
- `/home/sysops/.ssh/config` lists all these targets
- Attacker can SSH to each one
- Can extract files via SCP

**Current Gap:**
- Cowrie SSH handler needs to support SCP
- remote_files in profile need to be served via SCP
- SSH key authentication should work (/home/sysops/.ssh/id_ed25519)

**What's Needed:**
- Ensure SCP handler can serve remote_files
- Verify SSH key content is correct
- Enable SSH key-based auth in Cowrie config

---

## PRIORITY 4: NETWORK-LEVEL GAPS

### 4.1 Exporter Endpoints (Remote Target Metrics)

**Prometheus scrapes these targets (from prometheus.yml):**

| Target | Port | Service | Credentials |
|--------|------|---------|-------------|
| 10.0.3.5:9100 | 9100 | node-exporter | Basic auth: prometheus:Pr0m_Scr4pe_Auth!2024 |
| 10.0.3.6:9100 | 9100 | node-exporter | Basic auth: prometheus:Pr0m_Scr4pe_Auth!2024 |
| 10.0.3.10:9187 | 9187 | postgres-exporter | Basic auth: prometheus:DB_M0n1tor_P@ss! |
| 10.0.3.20:9121 | 9121 | redis-exporter | No auth |
| 10.0.3.5:8080 | 8080 | application metrics | Basic auth: metrics:M3tr1cs_B@sic_Auth! |
| 10.0.3.6:8080 | 8080 | application metrics | Basic auth: metrics:M3tr1cs_B@sic_Auth! |

**Attacker Would Probe:**
```bash
curl -s http://10.0.3.5:9100/metrics
curl -s -u prometheus:Pr0m_Scr4pe_Auth!2024 http://10.0.3.5:9100/metrics
curl -s http://10.0.3.10:9187/metrics
```

**Current Gap:**
- These are remote servers (hop1, hop2, hop3)
- When accessing from hop4, would need network routing
- In a multi-container setup, they'd be accessible
- But Cowrie on hop4 doesn't expose mock responses for these ports

**Solution:**
- Either: Make hop1, hop2, hop3 Cowrie instances expose these ports
- Or: Make hop4 Cowrie respond to curl requests for these IPs with mock metrics
- Or: Use LLM fallback to simulate exporter responses

---

## PRIORITY 5: DATABASE & PERSISTENCE GAPS

### 5.1 Grafana SQLite Database

**Profile Declares:**
```json
"/var/lib/grafana": [
  {
    "name": "grafana.db",
    "type": "file",
    "size": 1048576
  }
]
```

**Current Gap:**
- File exists as entry in directory_tree
- But profile_converter may not create actual database file
- Attacker can't actually query the Grafana database

**What's Needed:**
1. Create actual SQLite database for /var/lib/grafana/grafana.db
2. Pre-populate with:
   - Dashboard definitions (from /tmp/grafana_export.json)
   - Datasource configs (Prometheus)
   - User accounts (admin, sysops)
   - API tokens

---

### 5.2 Prometheus TSDB Directory

**Profile Declares:**
```json
"/var/lib/prometheus": [
  {
    "name": "data",
    "type": "dir"
  }
]
```

**Current Gap:**
- Directory exists but is empty
- No actual time-series data
- Prometheus queries would fail

**What's Needed (Advanced):**
- Generate sample Prometheus metrics files
- Or use LLM fallback for query responses

---

## SUMMARY TABLE

| Gap | Priority | Effort | Impact | Status |
|-----|----------|--------|--------|--------|
| hop4 directory structure | 1 | Medium | Critical | Not started |
| Grafana API endpoints | 1 | High | Critical | Not started |
| Prometheus API endpoints | 1 | High | Critical | Not started |
| Alertmanager API endpoints | 1 | Medium | High | Not started |
| grafana-cli handler | 1 | Low | High | Not started |
| promtool handler | 1 | Low | High | Not started |
| amtool handler | 1 | Low | High | Not started |
| hop4 PostgreSQL container | 1 | Medium | Critical | Not started |
| dpkg output for monitoring | 2 | Low | Medium | Depends on hop4 |
| systemctl service support | 2 | Low | Medium | Partially done |
| docker ps visibility | 2 | Low | Medium | Depends on profile |
| ps aux monitoring services | 2 | Low | Low | Depends on hop4 |
| Credential exposure in logs | 3 | Medium | Medium | Not started |
| SCP remote file access | 3 | Medium | High | Depends on Cowrie |
| Exporter endpoint mocks | 4 | High | Medium | Not started |
| Grafana SQLite database | 5 | High | Low | Not started |
| Prometheus TSDB directory | 5 | High | Low | Not started |

---

## ACTION ITEMS

### Immediate (Sprint 1):

1. Create cowrie_config_hop4/ structure using profile_converter.py
   - Generate honeyfs/ from directory_tree
   - Generate share/txtcmds/ from profile
   - Create db_config.json for PostgreSQL
   - Create db_init/ SQL scripts

2. Implement Grafana API mock responses in curl.py
   - Add pattern matching for localhost:3000/api/*
   - Return JSON responses from profile data

3. Implement Prometheus API mock responses in curl.py
   - Add pattern matching for localhost:9090/*
   - Return JSON responses from profile data

4. Add grafana-cli, promtool, amtool as txtcmd stubs
   - Version output for each
   - Help messages

### Medium-term (Sprint 2):

5. Verify and enhance systemctl handler
   - Test with grafana-server, prometheus, alertmanager
   - Ensure status/restart work correctly

6. Verify docker handler
   - Test with monitoring docker-compose.yml
   - Ensure ps output is correct

7. Update dpkg handler for monitoring packages
   - Include grafana, prometheus, alertmanager, exporters
   - Match version numbers from profile

### Advanced (Sprint 3+):

8. Create mock exporter responses
9. Generate actual Grafana SQLite database
10. Enable remote file access via SCP
11. Create real Prometheus TSDB files

---

## FILES TO MODIFY/CREATE

**Create:**
- cowrie_config_hop4/ (entire directory)
- cowrie_config_hop4/db_config.json
- cowrie_config_hop4/db_init/grafana.sql
- cowrie_config_hop4/db_init/monitoring.sql
- Potential: Cowrie/cowrie-src/src/cowrie/commands/grafana_cli.py
- Potential: Cowrie/cowrie-src/src/cowrie/commands/promtool.py
- Potential: Cowrie/cowrie-src/src/cowrie/commands/amtool.py

**Modify:**
- Cowrie/cowrie-src/src/cowrie/commands/curl.py (API endpoints)
- Reconfigurator/profile_converter.py (hop4 generation)
- Blue_Lagoon/compose_generator.py (hop4 DB support)

**Verify:**
- Cowrie/cowrie-src/src/cowrie/commands/systemctl.py (service support)
- Cowrie/cowrie-src/src/cowrie/commands/docker.py (docker-compose parsing)
- Cowrie/cowrie-src/src/cowrie/commands/dpkg.py (package list)

---

## REFERENCES

**Profile Location:**
- `/Reconfigurator/profiles/monitoring_stack.json` (622 lines)

**Related Profiles:**
- hop1: `/Reconfigurator/profiles/wordpress_server.json`
- hop2: `/Reconfigurator/profiles/database_server.json`
- hop3: `/Reconfigurator/profiles/cicd_runner.json`

**Configuration Examples:**
- hop1 db_config: `cowrie_config_hop1/db_config.json`
- hop2 db_config: `cowrie_config_hop2/db_config.json`

