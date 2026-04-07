#!/usr/bin/env python3
"""
Send a test alert — triggers email + ntfy notification immediately.
Usage: python3 test_alert.py [config.yaml]
"""

import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from heal_bot import (
    load_config, setup_logger, get_metrics,
    send_email, send_webhook,
)

def main():
    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.yaml"
    config = load_config(config_path)
    logger = setup_logger(config)

    print("Collecting system metrics...")
    metrics = get_metrics(config)

    # Create fake test alerts
    alerts = [
        {
            "type": "CPU",
            "severity": "WARNING",
            "message": f"TEST ALERT — CPU at {metrics['cpu_percent']}% (this is a test)",
            "value": metrics["cpu_percent"],
            "threshold": 0,
        },
        {
            "type": "MEMORY",
            "severity": "WARNING",
            "message": f"TEST ALERT — Memory at {metrics['memory']['percent']}% (this is a test)",
            "value": metrics["memory"]["percent"],
            "threshold": 0,
        },
    ]
    healing_actions = ["This is a test — no healing actions were performed."]

    print(f"\nHostname:  {metrics['hostname']}")
    print(f"CPU:       {metrics['cpu_percent']}%")
    print(f"Memory:    {metrics['memory']['percent']}%")
    for path, disk in metrics['disks'].items():
        print(f"Disk {path}:  {disk['percent']}%")

    # Send email
    email_cfg = config.get("email", {})
    if email_cfg.get("enabled"):
        method = email_cfg.get("method", "direct")
        print(f"\nSending test email ({method})...")
        print(f"  To: {', '.join(email_cfg['recipients'])}")
        send_email(alerts, metrics, healing_actions, config, logger)
    else:
        print("\nEmail: disabled")

    # Send webhook
    webhook_cfg = config.get("webhook", {})
    if webhook_cfg.get("enabled"):
        wh_type = webhook_cfg.get("type", "ntfy")
        print(f"\nSending test notification ({wh_type})...")
        if wh_type == "ntfy":
            print(f"  Topic: {webhook_cfg.get('topic')}")
        send_webhook(alerts, metrics, healing_actions, config, logger)
    else:
        print("\nWebhook: disabled")

    print("\nDone! Check your email and phone for the test alert.")


if __name__ == "__main__":
    main()
