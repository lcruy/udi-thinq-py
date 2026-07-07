#!/bin/sh
# install.sh - called by PG3x after extracting the node server
set -e
echo "Installing LG ThinQ node server (Python) dependencies..."
pip3 install --user -r requirements.txt
mkdir -p keys
# Amazon Root CA 1 for AWS IoT Core MQTT (push). The system trust store
# already includes it, so this is belt-and-suspenders and non-fatal if offline.
if [ ! -f keys/AmazonRootCA1.pem ]; then
  (curl -fsSL https://www.amazontrust.com/repository/AmazonRootCA1.pem -o keys/AmazonRootCA1.pem \
    || wget -q https://www.amazontrust.com/repository/AmazonRootCA1.pem -O keys/AmazonRootCA1.pem) || \
    echo "Note: could not fetch AmazonRootCA1.pem (will use system trust store)"
fi
echo "Install complete."
