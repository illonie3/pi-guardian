# 🛡️ pi-guardian

![Status](https://img.shields.io/badge/status-in%20development-orange)
![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%20OS%20Lite-C51A4A)
![Stack](https://img.shields.io/badge/stack-Bash%20%7C%20Python%20%7C%20SQLite%20%7C%20Tailscale-blue)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

**Independent, low-power Linux node providing off-machine hot backups, external monitoring (*watchdog*), and backup network access for the personal server `martinserver`.**

---

## 📑 Table of Contents

- [Problem Statement & Objectives](#-problem-statement--objectives)
- [Network Architecture](#-network-architecture)
- [Required Hardware](#-required-hardware)
- [Roadmap](#-roadmap)
- [Repository Structure](#-repository-structure)
- [Installation & Deployment](#-installation--deployment)
- [Progress Log](#-progress-log)
- [License](#-license)

---

## 🎯 Problem Statement & Objectives

My home server (`martinserver`, Dell OptiPlex 9020 running Ubuntu Server, 3.2 GB RAM) hosts several active services (Nextcloud, ARGOS Trainer simulator, local AI agents). In the event of a system freeze, local network outage, or disk failure, internal monitoring goes down at the same time as the server.

`pi-guardian` offloads three critical functions to a separate, energy-efficient physical machine:

1. **Off-machine hot backups:** nightly, integrity-checked copy of live SQLite databases (`argos.db`, `nestor_memoire.db`) and critical scripts/configurations with a rolling retention policy (without risk of corrupting a database currently being written to).
2. **Independent external watchdog:** periodic checks (every 5 minutes) of network reachability and HTTP/SSH health of `martinserver`. In case of failure, the Raspberry Pi directly triggers a WhatsApp alert without relying on the main server.
3. **Backup entry point (Out-of-Band):** encrypted remote SSH access via **Tailscale** to diagnose the local network from outside and, if necessary, wake up the main server (Wake-on-LAN).

> **Related project:** this same Raspberry Pi also hosts the radio receiver for my standalone weather station (see the [`lora-weather-station`](https://github.com/illonie3/lora-weather-station) repository). Both services are strictly isolated.

---

## 🏗️ Network Architecture

```text
                                 [REMOTE ACCESS — 4G/5G / External]
                                                 │
                                           Tailscale VPN
                                                 ▼
┌──────────────────────────────────────┐   LAN / SSH / rsync   ┌──────────────────────────────────────┐
│ Raspberry Pi Zero 2 WH (Guardian)    │◄─────────────────────►│ martinserver (Dell OptiPlex 9020)    │
│ • SQLite hot backups (cron)          │                       │ • Ubuntu Server (3.2 GB RAM)         │
│ • Local retention (Endur. microSD)   │                       │ • Nextcloud · ARGOS Trainer          │
│ • HTTP / Ping watchdog (5 min)       │                       │ • Nestor & Sentinelle (WhatsApp)     │
│ • Independent WhatsApp alerts        │                       └──────────────────────────────────────┘
│ • Backup SSH relay & Wake-on-LAN     │
└──────────────────────────────────────┘
```

---

## 🔧 Required Hardware

| Component | Selected Part | Role |
| :--- | :--- | :--- |
| **Linux Node** | Raspberry Pi Zero 2 WH (pre-soldered GPIO) | 24/7 execution in *headless* mode (Raspberry Pi OS Lite) |
| **Storage** | 32 GB *High Endurance* microSD | OS + local storage for backup archives |
| **Power Supply** | 5 V / 2.5 A micro-USB power adapter | Stabilized continuous power |
| **Network** | Wi-Fi / micro-USB to Ethernet adapter | Direct LAN connection to the Freebox |

---

## 🗺️ Roadmap

### Phase 0 — Software Preparation
- [x] Architecture definition and hardware order
- [ ] SQLite hot backup script (`sqlite3 .backup` + `PRAGMA integrity_check` integrity verification)
- [ ] Backup rotation policy and secure `rsync` transfer over SSH (dedicated key)
- [ ] Python *watchdog* script (ping/HTTP, anti-false-positive logic, and WhatsApp alert)

### Phase 1 — Deployment on Raspberry Pi
- [ ] *Headless* flashing of Raspberry Pi OS Lite + SSH hardening (keys only, UFW)
- [ ] Tailscale deployment and remote recovery test over 4G/5G
- [ ] Enabling `cron` jobs / `systemd` timers and real backup restoration test
- [ ] Simulated incident test (controlled service shutdown to validate the *watchdog* alert)

---

## 📂 Repository Structure

> *Target structure updated throughout development.*

```text
pi-guardian/
├── backup/                # SQLite hot dump, rsync, and rotation scripts
├── watchdog/              # martinserver monitoring and alert dispatching
├── systemd/               # systemd units / timers and crontab examples
├── docs/                  # SSH hardening and restoration procedures
├── .gitignore
└── README.md
```

---

## 🚀 Installation & Deployment

*Exact deployment commands (creating the dedicated SSH key, installing dependencies, and configuring timers) will be added as each module is tested.*

---

## 📝 Progress Log

- **v0.1 — Initialization:** split into a dedicated repository for `martinserver` resilience, architecture validation, and order of the Raspberry Pi Zero 2 WH.

---

## 📄 License

Project distributed under the **MIT** license.