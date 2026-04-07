#!/usr/bin/env python3
"""
healmon - Self-healing server monitoring & alerting system.

Monitors CPU, RAM, disk usage. Sends email alerts and auto-heals
common issues like full disks, zombie processes, and failed services.
"""

import os
import sys
import time
import signal
import socket
import smtplib
import subprocess
import logging
import logging.handlers
import urllib.request
import urllib.parse
import json
import uuid
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formatdate, make_msgid
from pathlib import Path

import psutil
import yaml
from jinja2 import Template

try:
    import dns.resolver
    HAS_DNSPYTHON = True
except ImportError:
    HAS_DNSPYTHON = False


# ---------------------------------------------------------------------------
# Load config
# ---------------------------------------------------------------------------

def load_config(path=None):
    if path is None:
        path = sys.argv[1] if len(sys.argv) > 1 else "config.yaml"
    config_path = Path(__file__).parent / path
    with open(config_path) as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# Logger setup
# ---------------------------------------------------------------------------

def setup_logger(config):
    log_cfg = config.get("logging", {})
    log_file = log_cfg.get("file", "/var/log/healmon.log")
    level = getattr(logging, log_cfg.get("level", "INFO").upper(), logging.INFO)
    max_bytes = log_cfg.get("max_size_mb", 50) * 1024 * 1024
    backup_count = log_cfg.get("backup_count", 3)

    logger = logging.getLogger("heal_bot")
    logger.setLevel(level)

    formatter = logging.Formatter(
        "[%(asctime)s] %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # File handler with rotation
    try:
        fh = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backup_count
        )
        fh.setFormatter(formatter)
        logger.addHandler(fh)
    except PermissionError:
        pass  # Will fall back to console only

    # Console handler
    ch = logging.StreamHandler()
    ch.setFormatter(formatter)
    logger.addHandler(ch)

    return logger


# ---------------------------------------------------------------------------
# System metrics collection
# ---------------------------------------------------------------------------

def get_metrics(config):
    """Collect current system metrics."""
    disk_paths = config["thresholds"].get("disk_paths", ["/"])

    disks = {}
    for path in disk_paths:
        try:
            usage = psutil.disk_usage(path)
            disks[path] = {
                "total_gb": round(usage.total / (1024**3), 2),
                "used_gb": round(usage.used / (1024**3), 2),
                "free_gb": round(usage.free / (1024**3), 2),
                "percent": usage.percent,
            }
        except FileNotFoundError:
            continue

    memory = psutil.virtual_memory()

    return {
        "timestamp": datetime.now().isoformat(),
        "hostname": os.uname().nodename,
        "cpu_percent": psutil.cpu_percent(interval=1),
        "memory": {
            "total_gb": round(memory.total / (1024**3), 2),
            "used_gb": round(memory.used / (1024**3), 2),
            "available_gb": round(memory.available / (1024**3), 2),
            "percent": memory.percent,
        },
        "disks": disks,
        "load_avg": os.getloadavg(),
        "top_cpu_procs": get_top_processes("cpu"),
        "top_mem_procs": get_top_processes("memory"),
    }


def get_top_processes(sort_by="cpu", limit=5):
    """Get top processes by CPU or memory usage."""
    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
            procs.append(info)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    key = "cpu_percent" if sort_by == "cpu" else "memory_percent"
    procs.sort(key=lambda x: x.get(key, 0) or 0, reverse=True)
    return procs[:limit]


# ---------------------------------------------------------------------------
# Alert detection
# ---------------------------------------------------------------------------

def check_alerts(metrics, config):
    """Check if any metric exceeds thresholds. Returns list of alerts."""
    thresholds = config["thresholds"]
    alerts = []

    # CPU
    if metrics["cpu_percent"] > thresholds["cpu_percent"]:
        alerts.append({
            "type": "CPU",
            "severity": "CRITICAL" if metrics["cpu_percent"] > 95 else "WARNING",
            "message": f"CPU usage at {metrics['cpu_percent']}% (threshold: {thresholds['cpu_percent']}%)",
            "value": metrics["cpu_percent"],
            "threshold": thresholds["cpu_percent"],
        })

    # Memory
    if metrics["memory"]["percent"] > thresholds["memory_percent"]:
        alerts.append({
            "type": "MEMORY",
            "severity": "CRITICAL" if metrics["memory"]["percent"] > 95 else "WARNING",
            "message": f"Memory usage at {metrics['memory']['percent']}% (threshold: {thresholds['memory_percent']}%)",
            "value": metrics["memory"]["percent"],
            "threshold": thresholds["memory_percent"],
        })

    # Disk
    for path, disk in metrics["disks"].items():
        if disk["percent"] > thresholds["disk_percent"]:
            alerts.append({
                "type": "DISK",
                "severity": "CRITICAL" if disk["percent"] > 95 else "WARNING",
                "message": f"Disk {path} at {disk['percent']}% (threshold: {thresholds['disk_percent']}%, free: {disk['free_gb']} GB)",
                "value": disk["percent"],
                "threshold": thresholds["disk_percent"],
                "path": path,
            })

    return alerts


# ---------------------------------------------------------------------------
# Email alerting
# ---------------------------------------------------------------------------

EMAIL_TEMPLATE = """\
<html>
<body style="font-family: monospace; background: #1a1a2e; color: #e0e0e0; padding: 20px;">
  <div style="max-width: 700px; margin: auto; background: #16213e; border-radius: 10px; padding: 20px; border: 1px solid #0f3460;">
    <h2 style="color: #e94560;">⚠ Server Alert — {{ hostname }}</h2>
    <p style="color: #aaa;">{{ timestamp }}</p>

    <h3 style="color: #e94560;">Alerts</h3>
    <table style="width:100%; border-collapse: collapse;">
      <tr style="background: #0f3460;">
        <th style="padding:8px; text-align:left; color:#e94560;">Type</th>
        <th style="padding:8px; text-align:left; color:#e94560;">Severity</th>
        <th style="padding:8px; text-align:left; color:#e94560;">Details</th>
      </tr>
      {% for alert in alerts %}
      <tr style="border-bottom: 1px solid #0f3460;">
        <td style="padding:8px;">{{ alert.type }}</td>
        <td style="padding:8px; color:{{ 'red' if alert.severity == 'CRITICAL' else 'orange' }};">{{ alert.severity }}</td>
        <td style="padding:8px;">{{ alert.message }}</td>
      </tr>
      {% endfor %}
    </table>

    <h3 style="color: #0f3460; margin-top:20px;">System Overview</h3>
    <table style="width:100%; border-collapse: collapse;">
      <tr><td style="padding:4px;">CPU</td><td>{{ metrics.cpu_percent }}%</td></tr>
      <tr><td style="padding:4px;">Memory</td><td>{{ metrics.memory.percent }}% ({{ metrics.memory.used_gb }} / {{ metrics.memory.total_gb }} GB)</td></tr>
      {% for path, disk in metrics.disks.items() %}
      <tr><td style="padding:4px;">Disk {{ path }}</td><td>{{ disk.percent }}% (Free: {{ disk.free_gb }} GB)</td></tr>
      {% endfor %}
      <tr><td style="padding:4px;">Load Avg</td><td>{{ metrics.load_avg[0] }}, {{ metrics.load_avg[1] }}, {{ metrics.load_avg[2] }}</td></tr>
    </table>

    <h3 style="color: #0f3460; margin-top:20px;">Top CPU Processes</h3>
    <table style="width:100%; border-collapse: collapse;">
      {% for p in metrics.top_cpu_procs %}
      <tr><td style="padding:2px;">{{ p.name }} ({{ p.pid }})</td><td>{{ p.cpu_percent }}%</td></tr>
      {% endfor %}
    </table>

    {% if healing_actions %}
    <h3 style="color: #00b894; margin-top:20px;">🔧 Self-Healing Actions Taken</h3>
    <ul>
      {% for action in healing_actions %}
      <li style="color: #00b894;">{{ action }}</li>
      {% endfor %}
    </ul>
    {% endif %}

    <hr style="border-color: #0f3460; margin-top: 20px;">
    <p style="color: #555; font-size: 12px;">healmon — Automated monitoring & self-healing</p>
  </div>
</body>
</html>
"""


def build_email_message(alerts, metrics, healing_actions, config):
    """Build the email MIME message."""
    email_cfg = config["email"]
    template = Template(EMAIL_TEMPLATE)
    html = template.render(
        hostname=metrics["hostname"],
        timestamp=metrics["timestamp"],
        alerts=alerts,
        metrics=metrics,
        healing_actions=healing_actions,
    )

    severity = "CRITICAL" if any(a["severity"] == "CRITICAL" for a in alerts) else "WARNING"
    subject = f"[{severity}] Server Alert - {metrics['hostname']} - {', '.join(a['type'] for a in alerts)}"

    sender = email_cfg.get("sender_email", f"healmon@{os.uname().nodename}")
    recipients = email_cfg["recipients"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else "healmon.local")
    msg.attach(MIMEText(html, "html"))

    return msg, sender, recipients


# ---------------------------------------------------------------------------
# Email delivery methods
# ---------------------------------------------------------------------------

def get_mx_host(domain):
    """Look up MX record for a domain using dnspython."""
    if HAS_DNSPYTHON:
        try:
            answers = dns.resolver.resolve(domain, "MX")
            # Pick the MX with lowest priority (highest preference)
            mx_records = sorted(answers, key=lambda r: r.preference)
            return str(mx_records[0].exchange).rstrip(".")
        except Exception:
            pass

    # Fallback: use nslookup via subprocess
    try:
        result = subprocess.run(
            ["nslookup", "-type=mx", domain],
            capture_output=True, text=True, timeout=10,
        )
        for line in result.stdout.splitlines():
            if "mail exchanger" in line:
                # Format: "domain MX preference = 10 mail exchanger = mx.google.com"
                mx = line.strip().split()[-1].rstrip(".")
                return mx
    except Exception:
        pass

    return None


def send_direct_mx(msg, sender, recipients, logger):
    """Send email by connecting directly to the recipient's MX server.
    No SMTP account needed — works like a real mail server."""
    # Group recipients by domain
    by_domain = {}
    for addr in recipients:
        domain = addr.split("@")[1]
        by_domain.setdefault(domain, []).append(addr)

    success_count = 0
    for domain, addrs in by_domain.items():
        mx_host = get_mx_host(domain)
        if not mx_host:
            logger.error(f"Could not find MX record for {domain}")
            continue

        try:
            with smtplib.SMTP(mx_host, 25, timeout=30) as server:
                server.ehlo(os.uname().nodename)
                # Try STARTTLS if available, but don't fail if not
                try:
                    server.starttls()
                    server.ehlo(os.uname().nodename)
                except smtplib.SMTPException:
                    pass
                server.sendmail(sender, addrs, msg.as_string())
            logger.info(f"Direct MX delivery to {addrs} via {mx_host} succeeded")
            success_count += len(addrs)
        except Exception as e:
            logger.error(f"Direct MX delivery to {domain} via {mx_host} failed: {e}")

    return success_count > 0


def send_smtp_auth(msg, sender, recipients, config, logger):
    """Send email via authenticated SMTP (Gmail, Outlook, etc.)."""
    email_cfg = config["email"]
    try:
        with smtplib.SMTP(email_cfg["smtp_host"], email_cfg["smtp_port"]) as server:
            if email_cfg.get("use_tls"):
                server.starttls()
            server.login(email_cfg["sender_email"], email_cfg["sender_password"])
            server.sendmail(sender, recipients, msg.as_string())
        logger.info(f"SMTP auth email sent to {recipients}")
        return True
    except Exception as e:
        logger.error(f"SMTP auth failed: {e}")
        return False


def send_email(alerts, metrics, healing_actions, config, logger):
    """Send alert email using the configured method."""
    email_cfg = config["email"]
    if not email_cfg.get("enabled"):
        return

    msg, sender, recipients = build_email_message(alerts, metrics, healing_actions, config)

    method = email_cfg.get("method", "direct")

    if method == "smtp":
        send_smtp_auth(msg, sender, recipients, config, logger)
    elif method == "direct":
        send_direct_mx(msg, sender, recipients, logger)
    else:
        logger.error(f"Unknown email method: {method}")


# ---------------------------------------------------------------------------
# Webhook notifications (ntfy.sh — free, zero signup)
# ---------------------------------------------------------------------------

def send_webhook(alerts, metrics, healing_actions, config, logger):
    """Send push notification via webhook (ntfy.sh or custom)."""
    webhook_cfg = config.get("webhook")
    if not webhook_cfg or not webhook_cfg.get("enabled"):
        return

    severity = "CRITICAL" if any(a["severity"] == "CRITICAL" for a in alerts) else "WARNING"
    hostname = metrics["hostname"]

    title = f"[{severity}] {hostname} - {', '.join(a['type'] for a in alerts)}"
    body_lines = [a["message"] for a in alerts]
    if healing_actions:
        body_lines.append("")
        body_lines.append("Healing actions:")
        body_lines.extend(f"  - {a}" for a in healing_actions)
    body = "\n".join(body_lines)

    webhook_type = webhook_cfg.get("type", "ntfy")

    if webhook_type == "ntfy":
        topic = webhook_cfg.get("topic", "healmon")
        ntfy_server = webhook_cfg.get("server", "https://ntfy.sh")
        url = f"{ntfy_server}/{topic}"

        req = urllib.request.Request(url, data=body.encode("utf-8"), method="POST")
        req.add_header("Content-Type", "text/plain; charset=utf-8")
        # ntfy headers must be ASCII-safe — encode unicode as ASCII-compatible
        safe_title = title.encode("ascii", errors="replace").decode("ascii")
        req.add_header("Title", safe_title)
        req.add_header("Priority", "5" if severity == "CRITICAL" else "3")
        req.add_header("Tags", "warning" if severity == "WARNING" else "rotating_light")

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    logger.info(f"ntfy notification sent to topic '{topic}'")
                else:
                    logger.warning(f"ntfy returned status {resp.status}")
        except Exception as e:
            logger.error(f"ntfy notification failed: {e}")

    elif webhook_type == "custom":
        url = webhook_cfg.get("url")
        if not url:
            logger.error("Custom webhook URL not configured")
            return

        payload = json.dumps({
            "severity": severity,
            "hostname": hostname,
            "title": title,
            "alerts": [{"type": a["type"], "message": a["message"]} for a in alerts],
            "healing_actions": healing_actions,
            "metrics": {
                "cpu": metrics["cpu_percent"],
                "memory": metrics["memory"]["percent"],
                "disks": {k: v["percent"] for k, v in metrics["disks"].items()},
            },
        }).encode("utf-8")

        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        for key, val in webhook_cfg.get("headers", {}).items():
            req.add_header(key, val)

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                logger.info(f"Custom webhook sent, status {resp.status}")
        except Exception as e:
            logger.error(f"Custom webhook failed: {e}")


# ---------------------------------------------------------------------------
# Self-healing actions
# ---------------------------------------------------------------------------

def run_cmd(cmd, logger):
    """Run a shell command and return (success, output)."""
    try:
        result = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0:
            logger.info(f"Command succeeded: {cmd}")
            return True, result.stdout.strip()
        else:
            logger.warning(f"Command failed: {cmd} — {result.stderr.strip()}")
            return False, result.stderr.strip()
    except subprocess.TimeoutExpired:
        logger.error(f"Command timed out: {cmd}")
        return False, "timeout"


def heal_clear_temp(config, logger):
    """Delete old temp files to free disk space."""
    healing_cfg = config["healing"].get("clear_temp_files", {})
    if not healing_cfg.get("enabled"):
        return []

    actions = []
    max_age = healing_cfg.get("max_age_days", 7)

    for tmp_path in healing_cfg.get("paths", ["/tmp"]):
        cmd = f"find {tmp_path} -type f -mtime +{max_age} -delete 2>/dev/null"
        ok, _ = run_cmd(cmd, logger)
        if ok:
            actions.append(f"Cleared temp files older than {max_age} days in {tmp_path}")

    return actions


def heal_clear_journal(config, logger):
    """Clear old systemd journal logs."""
    healing_cfg = config["healing"].get("clear_journal_logs", {})
    if not healing_cfg.get("enabled"):
        return []

    keep_days = healing_cfg.get("keep_days", 7)
    cmd = f"journalctl --vacuum-time={keep_days}d 2>/dev/null"
    ok, output = run_cmd(cmd, logger)
    if ok:
        return [f"Cleared journal logs older than {keep_days} days"]
    return []


def heal_kill_zombies(config, logger):
    """Kill zombie processes."""
    healing_cfg = config["healing"].get("kill_zombies", {})
    if not healing_cfg.get("enabled"):
        return []

    actions = []
    for proc in psutil.process_iter(["pid", "name", "status"]):
        try:
            if proc.info["status"] == psutil.STATUS_ZOMBIE:
                parent = proc.parent()
                if parent:
                    os.kill(parent.pid, signal.SIGCHLD)
                    actions.append(f"Sent SIGCHLD to parent of zombie process {proc.info['name']} (PID {proc.info['pid']})")
                    logger.info(f"Handled zombie: {proc.info['name']} (PID {proc.info['pid']})")
        except (psutil.NoSuchProcess, psutil.AccessDenied, ProcessLookupError):
            continue

    return actions


def heal_restart_services(config, logger):
    """Restart failed systemd services."""
    healing_cfg = config["healing"].get("restart_failed_services", {})
    if not healing_cfg.get("enabled"):
        return []

    actions = []
    for service in healing_cfg.get("services", []):
        ok, output = run_cmd(f"systemctl is-failed {service} 2>/dev/null", logger)
        if ok and output == "failed":
            restart_ok, _ = run_cmd(f"systemctl restart {service}", logger)
            if restart_ok:
                actions.append(f"Restarted failed service: {service}")
                logger.info(f"Restarted service: {service}")
            else:
                logger.error(f"Failed to restart service: {service}")

    return actions


def heal_kill_memory_hogs(config, logger):
    """Kill processes using excessive memory."""
    healing_cfg = config["healing"].get("kill_memory_hogs", {})
    if not healing_cfg.get("enabled"):
        return []

    threshold = healing_cfg.get("threshold_percent", 50)
    whitelist = set(healing_cfg.get("whitelist", []))
    actions = []

    for proc in psutil.process_iter(["pid", "name", "memory_percent"]):
        try:
            info = proc.info
            mem_pct = info.get("memory_percent", 0) or 0
            name = info.get("name", "")

            if mem_pct > threshold and name not in whitelist:
                proc.kill()
                actions.append(f"Killed memory hog: {name} (PID {info['pid']}, {mem_pct:.1f}% RAM)")
                logger.warning(f"Killed memory hog: {name} (PID {info['pid']})")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return actions


def perform_healing(alerts, config, logger):
    """Run all applicable healing actions based on active alerts."""
    if not config["healing"].get("enabled"):
        return []

    actions = []
    alert_types = {a["type"] for a in alerts}

    if "DISK" in alert_types:
        actions.extend(heal_clear_temp(config, logger))
        actions.extend(heal_clear_journal(config, logger))

    if "CPU" in alert_types:
        actions.extend(heal_kill_zombies(config, logger))

    if "MEMORY" in alert_types:
        actions.extend(heal_kill_zombies(config, logger))
        actions.extend(heal_kill_memory_hogs(config, logger))

    # Always check for failed services
    actions.extend(heal_restart_services(config, logger))

    return actions


# ---------------------------------------------------------------------------
# Alert cooldown tracking
# ---------------------------------------------------------------------------

class AlertCooldown:
    """Prevent spamming the same alert repeatedly."""

    def __init__(self, cooldown_minutes):
        self.cooldown = timedelta(minutes=cooldown_minutes)
        self.last_sent = {}

    def should_send(self, alert_key):
        now = datetime.now()
        if alert_key in self.last_sent:
            if now - self.last_sent[alert_key] < self.cooldown:
                return False
        self.last_sent[alert_key] = now
        return True


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main():
    config = load_config()
    logger = setup_logger(config)
    cooldown = AlertCooldown(config.get("email", {}).get("cooldown_minutes", 30))

    logger.info("=" * 60)
    logger.info("healmon started")
    logger.info(f"Check interval: {config['thresholds']['check_interval']}s")
    logger.info(f"Thresholds — CPU: {config['thresholds']['cpu_percent']}%, "
                f"MEM: {config['thresholds']['memory_percent']}%, "
                f"DISK: {config['thresholds']['disk_percent']}%")
    logger.info(f"Self-healing: {'ENABLED' if config['healing']['enabled'] else 'DISABLED'}")

    email_cfg = config.get("email", {})
    if email_cfg.get("enabled"):
        method = email_cfg.get("method", "direct")
        logger.info(f"Email: ENABLED (method: {method})")
        if method == "direct":
            logger.info("Email: Direct MX delivery — no SMTP account needed")
    else:
        logger.info("Email: DISABLED")

    webhook_cfg = config.get("webhook", {})
    if webhook_cfg.get("enabled"):
        logger.info(f"Webhook: ENABLED (type: {webhook_cfg.get('type', 'ntfy')})")
    else:
        logger.info("Webhook: DISABLED")

    logger.info("=" * 60)

    interval = config["thresholds"]["check_interval"]

    while True:
        try:
            metrics = get_metrics(config)
            alerts = check_alerts(metrics, config)

            if alerts:
                alert_key = "|".join(sorted(a["type"] for a in alerts))
                logger.warning(f"ALERTS TRIGGERED: {alert_key}")

                # Perform self-healing
                healing_actions = perform_healing(alerts, config, logger)
                if healing_actions:
                    logger.info(f"Healing actions performed: {healing_actions}")

                # Send notifications (respecting cooldown)
                if cooldown.should_send(alert_key):
                    send_email(alerts, metrics, healing_actions, config, logger)
                    send_webhook(alerts, metrics, healing_actions, config, logger)
                else:
                    logger.info(f"Notifications skipped (cooldown active for: {alert_key})")
            else:
                logger.debug(f"All OK — CPU: {metrics['cpu_percent']}%, "
                             f"MEM: {metrics['memory']['percent']}%, "
                             f"DISK: {list(metrics['disks'].values())[0]['percent'] if metrics['disks'] else 'N/A'}%")

        except Exception as e:
            logger.error(f"Error in monitoring loop: {e}", exc_info=True)

        time.sleep(interval)


if __name__ == "__main__":
    main()
