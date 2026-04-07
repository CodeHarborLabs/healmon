#!/bin/bash
# ============================================
# healmon — Installer
# Works on both Linux (systemd) and macOS (launchd)
# ============================================

set -e

BOT_DIR="/opt/healmon"
SERVICE_NAME="healmon"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OS_TYPE="$(uname -s)"

echo "=========================================="
echo "  healmon — Installer"
echo "  Detected OS: ${OS_TYPE}"
echo "=========================================="

# Check root
if [ "$EUID" -ne 0 ]; then
    echo "ERROR: Please run as root (sudo ./install.sh)"
    exit 1
fi

# Install system dependencies
echo "[1/6] Installing dependencies..."
if [ "$OS_TYPE" = "Darwin" ]; then
    echo "  macOS detected — python3 should be pre-installed."
    if ! command -v python3 &>/dev/null; then
        echo "ERROR: python3 not found. Install via: xcode-select --install"
        exit 1
    fi
elif command -v apt-get &>/dev/null; then
    apt-get update -qq && apt-get install -y -qq python3 python3-pip python3-venv
elif command -v yum &>/dev/null; then
    yum install -y python3 python3-pip
elif command -v dnf &>/dev/null; then
    dnf install -y python3 python3-pip
else
    echo "WARNING: Could not detect package manager. Ensure python3 and pip are installed."
fi

# Copy files
echo "[2/6] Setting up bot directory..."
mkdir -p "$BOT_DIR"
cp "$SCRIPT_DIR/heal_bot.py" "$SCRIPT_DIR/config.yaml" "$SCRIPT_DIR/requirements.txt" "$SCRIPT_DIR/setup_wizard.py" "$BOT_DIR/"

# Create virtual environment and install Python packages
echo "[3/6] Installing Python packages..."
python3 -m venv "$BOT_DIR/venv"
"$BOT_DIR/venv/bin/pip" install --quiet -r "$BOT_DIR/requirements.txt"

# ── Interactive Setup Wizard ──
echo ""
echo "[4/6] Running configuration wizard..."
echo ""
echo "  The wizard will guide you through setting up:"
echo "    - What to monitor (CPU, RAM, disk thresholds)"
echo "    - Email alerts (SMTP, recipients)"
echo "    - Self-healing behaviour (what actions to take)"
echo "    - Logging preferences"
echo ""

read -p "  Run interactive setup wizard? [Y/n]: " RUN_WIZARD
RUN_WIZARD=${RUN_WIZARD:-Y}

if [[ "$RUN_WIZARD" =~ ^[Yy] ]]; then
    cd "$BOT_DIR"
    "$BOT_DIR/venv/bin/python3" "$BOT_DIR/setup_wizard.py"
else
    echo ""
    echo "  Skipping wizard. Using default config."
    echo "  You can run the wizard later:"
    echo "    cd $BOT_DIR && sudo ./venv/bin/python3 setup_wizard.py"
    echo ""
fi

# Create log directory & file
mkdir -p /var/log
touch /var/log/healmon.log

# ── Install as service (OS-specific) ──
if [ "$OS_TYPE" = "Darwin" ]; then
    # macOS — use launchd
    echo "[5/6] Creating launchd service (macOS)..."
    PLIST_PATH="/Library/LaunchDaemons/com.healmon.plist"

    cat > "$PLIST_PATH" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.healmon</string>
    <key>ProgramArguments</key>
    <array>
        <string>${BOT_DIR}/venv/bin/python3</string>
        <string>${BOT_DIR}/heal_bot.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${BOT_DIR}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/var/log/healmon.stdout.log</string>
    <key>StandardErrorPath</key>
    <string>/var/log/healmon.stderr.log</string>
</dict>
</plist>
PLIST

    echo "[6/6] Loading service..."
    launchctl unload "$PLIST_PATH" 2>/dev/null || true
    launchctl load -w "$PLIST_PATH"

    echo ""
    echo "=========================================="
    echo "  Installation complete! (macOS)"
    echo "=========================================="
    echo ""
    echo "  Config file:  ${BOT_DIR}/config.yaml"
    echo "  Log file:     /var/log/healmon.log"
    echo ""
    echo "  Commands:"
    echo "    sudo launchctl list | grep healmon     # Check status"
    echo "    sudo launchctl stop com.healmon  # Stop bot"
    echo "    sudo launchctl start com.healmon # Start bot"
    echo "    tail -f /var/log/healmon.log     # Live logs"
    echo ""
    echo "  Reconfigure anytime:"
    echo "    cd ${BOT_DIR} && sudo ./venv/bin/python3 setup_wizard.py"
    echo "    sudo launchctl stop com.healmon"
    echo "    sudo launchctl start com.healmon"
    echo "=========================================="

else
    # Linux — use systemd
    echo "[5/6] Creating systemd service..."
    cat > /etc/systemd/system/${SERVICE_NAME}.service <<EOF
[Unit]
Description=healmon - Self-healing server monitor
After=network.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=${BOT_DIR}
ExecStart=${BOT_DIR}/venv/bin/python3 ${BOT_DIR}/heal_bot.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

    echo "[6/6] Enabling and starting service..."
    systemctl daemon-reload
    systemctl enable ${SERVICE_NAME}
    systemctl start ${SERVICE_NAME}

    echo ""
    echo "=========================================="
    echo "  Installation complete! (Linux)"
    echo "=========================================="
    echo ""
    echo "  Config file:  ${BOT_DIR}/config.yaml"
    echo "  Log file:     /var/log/healmon.log"
    echo ""
    echo "  Commands:"
    echo "    sudo systemctl status ${SERVICE_NAME}    # Check status"
    echo "    sudo systemctl restart ${SERVICE_NAME}   # Restart bot"
    echo "    sudo systemctl stop ${SERVICE_NAME}      # Stop bot"
    echo "    sudo journalctl -u ${SERVICE_NAME} -f    # Live logs"
    echo ""
    echo "  Reconfigure anytime:"
    echo "    cd ${BOT_DIR} && sudo ./venv/bin/python3 setup_wizard.py"
    echo "    sudo systemctl restart ${SERVICE_NAME}"
    echo "=========================================="
fi
