# Pico and local API notes

The Pico W firmware is in `../main.py` and `../newMQ2.py`. It uploads MQ-2 samples continuously and sends a filtered load-cell value every 15 seconds.

Before copying firmware to the Pico, create `../device_secrets.py` from `../device_secrets.example.py`. Keep that file private and use the rotated Wi-Fi password and device token.

The local API in this folder reads `DATABASE_URL` and `DEVICE_TOKEN` from environment variables; never paste credentials into source files. `mq2-api/` is the deployed dashboard API.
