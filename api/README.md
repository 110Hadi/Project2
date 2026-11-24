# Pico and local API notes

The Pico W firmware is in `../main.py` and `../newMQ2.py`. MQ-2 readings upload continuously and load-cell readings upload every 15 seconds.

Wi-Fi SSID/password are directly in `main.py`. API URL, bearer token, and device ID are directly in `newMQ2.py`. The local API in this folder keeps its database URL and device token directly in `app.py`; `mq2-api/` is the deployed dashboard service.
