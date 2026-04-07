#!/usr/bin/env python3
"""
healmon — Interactive Setup Wizard
Guides the user through configuration with sensible defaults.
"""

import os
import sys
import subprocess
import yaml
import smtplib
from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

BOLD = "\033[1m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
CYAN = "\033[96m"
DIM = "\033[2m"
RESET = "\033[0m"


def banner():
    print(f"""
{CYAN}╔══════════════════════════════════════════════════╗
║         healmon — Setup Wizard           ║
╚══════════════════════════════════════════════════╝{RESET}
""")


def section(title):
    print(f"\n{BOLD}{CYAN}── {title} ──{RESET}\n")


def ask(prompt, default=None, required=True):
    """Ask user for input with optional default."""
    default_hint = f" {DIM}[{default}]{RESET}" if default is not None else ""
    while True:
        value = input(f"  {prompt}{default_hint}: ").strip()
        if not value and default is not None:
            return default
        if not value and required:
            print(f"  {RED}This field is required.{RESET}")
            continue
        return value


def ask_int(prompt, default=None, min_val=1, max_val=9999):
    while True:
        raw = ask(prompt, default=str(default) if default else None)
        try:
            val = int(raw)
            if min_val <= val <= max_val:
                return val
            print(f"  {RED}Enter a number between {min_val} and {max_val}.{RESET}")
        except ValueError:
            print(f"  {RED}Enter a valid number.{RESET}")


def ask_yes_no(prompt, default=True):
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"  {prompt} {DIM}[{hint}]{RESET}: ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print(f"  {RED}Enter y or n.{RESET}")


def ask_choice(prompt, options, default=None):
    """Ask user to pick from numbered options."""
    for i, (key, label) in enumerate(options, 1):
        marker = f" {GREEN}(default){RESET}" if key == default else ""
        print(f"    {BOLD}{i}{RESET}) {label}{marker}")
    print()
    while True:
        raw = ask(prompt, default=str([i for i, (k, _) in enumerate(options, 1) if k == default][0]) if default else None)
        try:
            idx = int(raw)
            if 1 <= idx <= len(options):
                return options[idx - 1][0]
        except ValueError:
            pass
        print(f"  {RED}Enter a number 1-{len(options)}.{RESET}")


def ask_list(prompt, default=None):
    """Ask for comma-separated list."""
    default_str = ", ".join(default) if default else None
    raw = ask(prompt, default=default_str)
    return [item.strip() for item in raw.split(",") if item.strip()]


def test_smtp(cfg):
    """Test SMTP connection."""
    print(f"\n  {YELLOW}Testing SMTP connection...{RESET}", end=" ", flush=True)
    try:
        with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=10) as server:
            if cfg.get("use_tls"):
                server.starttls()
            server.login(cfg["sender_email"], cfg["sender_password"])
        print(f"{GREEN}OK!{RESET}")
        return True
    except Exception as e:
        print(f"{RED}FAILED{RESET}")
        print(f"  {RED}Error: {e}{RESET}")
        return False


def test_direct_mx(recipient):
    """Test if we can resolve MX records for the recipient domain."""
    domain = recipient.split("@")[1]
    print(f"\n  {YELLOW}Testing MX lookup for {domain}...{RESET}", end=" ", flush=True)
    try:
        result = subprocess.run(
            ["nslookup", "-type=mx", domain],
            capture_output=True, text=True, timeout=10,
        )
        for line in result.stdout.splitlines():
            if "mail exchanger" in line:
                mx = line.strip().split()[-1].rstrip(".")
                print(f"{GREEN}OK! (MX: {mx}){RESET}")
                return True
        print(f"{RED}No MX records found{RESET}")
        return False
    except Exception as e:
        print(f"{RED}FAILED: {e}{RESET}")
        return False


# ---------------------------------------------------------------------------
# Wizard sections
# ---------------------------------------------------------------------------

def configure_thresholds():
    section("1. MONITORING THRESHOLDS")
    print(f"  {DIM}Set the percentage at which alerts trigger.{RESET}")
    print(f"  {DIM}Press Enter to accept the default values.{RESET}\n")

    cpu = ask_int("CPU alert threshold (%)", default=85, min_val=1, max_val=100)
    mem = ask_int("Memory (RAM) alert threshold (%)", default=85, min_val=1, max_val=100)
    disk = ask_int("Disk usage alert threshold (%)", default=90, min_val=1, max_val=100)
    disk_paths = ask_list("Disk paths to monitor", default=["/"])
    interval = ask_int("Check interval (seconds)", default=60, min_val=10, max_val=3600)

    return {
        "cpu_percent": cpu,
        "memory_percent": mem,
        "disk_percent": disk,
        "disk_paths": disk_paths,
        "check_interval": interval,
    }


def configure_email():
    section("2. EMAIL ALERTS")
    enabled = ask_yes_no("Enable email alerts?", default=True)

    if not enabled:
        return {"enabled": False}

    print(f"\n  {BOLD}Choose email delivery method:{RESET}\n")
    method = ask_choice("Pick a method", [
        ("direct", f"Direct delivery — {GREEN}No SMTP account needed!{RESET} Just add receiver emails."),
        ("smtp", f"SMTP account — Use Gmail/Outlook credentials. More reliable delivery."),
    ], default="direct")

    if method == "direct":
        return configure_email_direct()
    else:
        return configure_email_smtp()


def configure_email_direct():
    """Configure direct MX delivery — no credentials needed."""
    print(f"\n  {GREEN}Direct delivery selected — no SMTP credentials needed!{RESET}")
    print(f"  {DIM}The bot connects directly to the receiver's mail server.{RESET}")
    print(f"  {DIM}Just enter the email addresses that should receive alerts.{RESET}")
    print(f"\n  {YELLOW}Note: Emails may land in spam/junk folder since there's{RESET}")
    print(f"  {YELLOW}no SPF/DKIM. Add the sender to your contacts to fix this.{RESET}\n")

    sender = ask("Sender 'from' address (can be anything)", default=f"healmon@{os.uname().nodename}")
    recipients = ask_list("Recipient emails (comma-separated)")
    cooldown = ask_int("Alert cooldown (minutes) — avoid repeat emails", default=30, min_val=1, max_val=1440)

    # Test MX lookup
    if recipients and ask_yes_no("Test MX lookup for recipients?", default=True):
        test_direct_mx(recipients[0])

    return {
        "enabled": True,
        "method": "direct",
        "sender_email": sender,
        "recipients": recipients,
        "cooldown_minutes": cooldown,
    }


def configure_email_smtp():
    """Configure SMTP-authenticated email."""
    print(f"\n  {BOLD}SMTP setup:{RESET}")
    print(f"  {DIM}  Gmail:      smtp.gmail.com / 587  (needs App Password){RESET}")
    print(f"  {DIM}  Outlook:    smtp.office365.com / 587{RESET}")
    print(f"  {DIM}  SendGrid:   smtp.sendgrid.net / 587{RESET}\n")

    smtp_host = ask("SMTP host", default="smtp.gmail.com")
    smtp_port = ask_int("SMTP port", default=587, min_val=1, max_val=65535)
    use_tls = ask_yes_no("Use TLS?", default=True)
    sender = ask("Sender email address")

    print(f"\n  {YELLOW}For Gmail: use an App Password, NOT your real password!{RESET}")
    print(f"  {DIM}Get one at: myaccount.google.com → Security → App Passwords{RESET}\n")
    password = ask("Password / App password")

    recipients = ask_list("Recipient emails (comma-separated)")
    cooldown = ask_int("Alert cooldown (minutes)", default=30, min_val=1, max_val=1440)

    cfg = {
        "enabled": True,
        "method": "smtp",
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "use_tls": use_tls,
        "sender_email": sender,
        "sender_password": password,
        "recipients": recipients,
        "cooldown_minutes": cooldown,
    }

    if ask_yes_no("Test SMTP connection now?", default=True):
        if not test_smtp(cfg):
            print(f"\n  {YELLOW}Tip: For Gmail, use an App Password from:{RESET}")
            print(f"  {YELLOW}myaccount.google.com → Security → App Passwords{RESET}\n")
            if not ask_yes_no("Continue anyway?", default=True):
                return configure_email_smtp()

    return cfg


def configure_webhook():
    section("3. PUSH NOTIFICATIONS (optional)")
    print(f"  {DIM}Get instant push alerts on your phone — no email needed.{RESET}")
    print(f"  {DIM}Uses ntfy.sh — completely free, no signup required.{RESET}\n")

    enabled = ask_yes_no("Enable push notifications?", default=False)
    if not enabled:
        return {"enabled": False}

    wh_type = ask_choice("Notification type", [
        ("ntfy", f"ntfy.sh — {GREEN}Free, zero signup.{RESET} Install ntfy app on phone."),
        ("custom", "Custom webhook — Send JSON to any URL (Slack, Discord, etc.)"),
    ], default="ntfy")

    if wh_type == "ntfy":
        print(f"\n  {DIM}Steps to receive alerts on your phone:{RESET}")
        print(f"  {DIM}  1. Install 'ntfy' app (Android/iOS){RESET}")
        print(f"  {DIM}  2. Subscribe to your topic name below{RESET}")
        print(f"  {DIM}  3. Done! You'll get instant push alerts.{RESET}\n")
        topic = ask("Topic name (pick something unique)", default="my-server-alerts")
        server = ask("ntfy server", default="https://ntfy.sh")
        return {"enabled": True, "type": "ntfy", "topic": topic, "server": server}

    else:
        url = ask("Webhook URL")
        return {"enabled": True, "type": "custom", "url": url, "headers": {}}


def configure_healing():
    section("4. SELF-HEALING BEHAVIOUR")
    print(f"  {DIM}Configure automatic recovery actions.{RESET}\n")

    enabled = ask_yes_no("Enable self-healing?", default=True)
    if not enabled:
        return {"enabled": False}

    healing = {"enabled": True}

    # --- Temp files ---
    print(f"\n  {BOLD}a) Clear old temp files (when disk is full){RESET}")
    clear_temp = ask_yes_no("     Enable?", default=True)
    healing["clear_temp_files"] = {"enabled": clear_temp}
    if clear_temp:
        paths = ask_list("     Temp paths to clean", default=["/tmp", "/var/tmp"])
        max_age = ask_int("     Only delete files older than (days)", default=7, min_val=1, max_val=365)
        healing["clear_temp_files"]["paths"] = paths
        healing["clear_temp_files"]["max_age_days"] = max_age

    # --- Journal logs ---
    print(f"\n  {BOLD}b) Clear old systemd journal logs{RESET}")
    clear_journal = ask_yes_no("     Enable?", default=True)
    healing["clear_journal_logs"] = {"enabled": clear_journal}
    if clear_journal:
        keep_days = ask_int("     Keep logs for (days)", default=7, min_val=1, max_val=365)
        healing["clear_journal_logs"]["keep_days"] = keep_days

    # --- Zombies ---
    print(f"\n  {BOLD}c) Kill zombie processes{RESET}")
    kill_zombies = ask_yes_no("     Enable?", default=True)
    healing["kill_zombies"] = {"enabled": kill_zombies}

    # --- Restart services ---
    print(f"\n  {BOLD}d) Auto-restart failed systemd services{RESET}")
    restart_svc = ask_yes_no("     Enable?", default=True)
    healing["restart_failed_services"] = {"enabled": restart_svc}
    if restart_svc:
        services = ask_list("     Services to watch", default=["nginx", "postgresql", "redis"])
        healing["restart_failed_services"]["services"] = services

    # --- Memory hogs ---
    print(f"\n  {BOLD}e) Kill memory-hogging processes{RESET}")
    print(f"     {RED}WARNING: This will kill processes using too much RAM!{RESET}")
    kill_hogs = ask_yes_no("     Enable?", default=False)
    healing["kill_memory_hogs"] = {"enabled": kill_hogs}
    if kill_hogs:
        threshold = ask_int("     Kill if process uses more than (% RAM)", default=50, min_val=10, max_val=99)
        whitelist = ask_list("     Never kill these processes", default=["sshd", "systemd", "bash", "python3"])
        healing["kill_memory_hogs"]["threshold_percent"] = threshold
        healing["kill_memory_hogs"]["whitelist"] = whitelist

    return healing


def configure_logging():
    section("5. LOGGING")

    log_file = ask("Log file path", default="/var/log/healmon.log")
    level = ask("Log level (DEBUG/INFO/WARNING/ERROR)", default="INFO").upper()
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        print(f"  {YELLOW}Invalid level, defaulting to INFO.{RESET}")
        level = "INFO"
    max_size = ask_int("Max log file size (MB)", default=50, min_val=1, max_val=1000)

    return {
        "file": log_file,
        "level": level,
        "max_size_mb": max_size,
        "backup_count": 3,
    }


# ---------------------------------------------------------------------------
# Summary & save
# ---------------------------------------------------------------------------

def print_summary(config):
    section("CONFIGURATION SUMMARY")

    t = config["thresholds"]
    print(f"  {BOLD}Monitoring:{RESET}")
    print(f"    CPU threshold:    {t['cpu_percent']}%")
    print(f"    Memory threshold: {t['memory_percent']}%")
    print(f"    Disk threshold:   {t['disk_percent']}%")
    print(f"    Disk paths:       {', '.join(t['disk_paths'])}")
    print(f"    Check every:      {t['check_interval']}s")

    e = config["email"]
    print(f"\n  {BOLD}Email:{RESET}")
    if e.get("enabled"):
        method = e.get("method", "direct")
        if method == "direct":
            print(f"    Method:     {GREEN}Direct MX (no credentials){RESET}")
        else:
            print(f"    Method:     SMTP ({e.get('smtp_host', '')}:{e.get('smtp_port', '')})")
        print(f"    From:       {e['sender_email']}")
        print(f"    To:         {', '.join(e['recipients'])}")
        print(f"    Cooldown:   {e['cooldown_minutes']} min")
    else:
        print(f"    {DIM}Disabled{RESET}")

    w = config.get("webhook", {})
    print(f"\n  {BOLD}Push Notifications:{RESET}")
    if w.get("enabled"):
        if w.get("type") == "ntfy":
            print(f"    Type:   ntfy.sh")
            print(f"    Topic:  {w.get('topic')}")
        else:
            print(f"    Type:   Custom webhook")
            print(f"    URL:    {w.get('url')}")
    else:
        print(f"    {DIM}Disabled{RESET}")

    h = config["healing"]
    print(f"\n  {BOLD}Self-Healing:{RESET}")
    if h.get("enabled"):
        for key, label in [
            ("clear_temp_files", "Clear temp files"),
            ("clear_journal_logs", "Clear journal logs"),
            ("kill_zombies", "Kill zombies"),
            ("restart_failed_services", "Restart services"),
            ("kill_memory_hogs", "Kill memory hogs"),
        ]:
            sub = h.get(key, {})
            status = f"{GREEN}ON{RESET}" if sub.get("enabled") else f"{DIM}OFF{RESET}"
            extra = ""
            if sub.get("enabled") and key == "restart_failed_services":
                extra = f" ({', '.join(sub.get('services', []))})"
            print(f"    {label}: {status}{extra}")
    else:
        print(f"    {DIM}Disabled{RESET}")

    lg = config["logging"]
    print(f"\n  {BOLD}Logging:{RESET}")
    print(f"    File:  {lg['file']}")
    print(f"    Level: {lg['level']}")


def save_config(config, path):
    """Save config to YAML file."""
    with open(path, "w") as f:
        f.write("# ============================================\n")
        f.write("# healmon - Configuration\n")
        f.write("# Generated by setup wizard\n")
        f.write("# ============================================\n\n")
        yaml.dump(config, f, default_flow_style=False, sort_keys=False)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    banner()

    config = {}
    config["thresholds"] = configure_thresholds()
    config["email"] = configure_email()
    config["webhook"] = configure_webhook()
    config["healing"] = configure_healing()
    config["logging"] = configure_logging()

    print_summary(config)

    print()
    if ask_yes_no("Save this configuration?", default=True):
        config_path = Path(__file__).parent / "config.yaml"
        save_config(config, config_path)
        print(f"\n  {GREEN}Configuration saved to {config_path}{RESET}")
        print(f"  {DIM}You can re-run this wizard anytime: python3 setup_wizard.py{RESET}")
        print(f"  {DIM}Or edit config.yaml directly.{RESET}\n")
    else:
        print(f"\n  {YELLOW}Configuration not saved. Run the wizard again when ready.{RESET}\n")


if __name__ == "__main__":
    main()
