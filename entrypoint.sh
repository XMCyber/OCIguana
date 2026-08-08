#!/bin/bash
set -e

# Use persistent config volume if available
if [ -d /app/config ] && [ ! -f /app/.ociguana.json ] && [ -f /app/config/.ociguana.json ]; then
    cp /app/config/.ociguana.json /app/.ociguana.json
fi

# Run setup wizard if not configured
if [ ! -f /app/.ociguana.json ]; then
    /app/setup.sh
    # Persist config to volume
    if [ -d /app/config ]; then
        cp /app/.ociguana.json /app/config/.ociguana.json
    fi
fi

# Start workshop server as a background service (logs to file, not terminal)
python3 -m workshop > /var/log/workshop.log 2>&1 &

exec bash
