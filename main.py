"""Connect the Pico W to Wi-Fi, sync its clock, then run the sensor loop."""

import network
import time
from machine import Pin

try:
    from device_secrets import WIFI_SSID, WIFI_PASSWORD
except ImportError:
    raise RuntimeError("Create device_secrets.py from device_secrets.example.py first")

LED = Pin("LED", Pin.OUT)
LED.off()
WLAN = network.WLAN(network.STA_IF)


def blink(times):
    for _ in range(times):
        LED.on()
        time.sleep_ms(100)
        LED.off()
        time.sleep_ms(100)


def connect_wifi():
    WLAN.active(True)
    WLAN.connect(WIFI_SSID, WIFI_PASSWORD)
    print("Connecting to Wi-Fi...")
    for _ in range(300):
        if WLAN.isconnected():
            print("Wi-Fi connected")
            blink(4)
            return True
        time.sleep_ms(100)
    print("Wi-Fi connection timed out")
    return False


try:
    while True:
        if connect_wifi():
            try:
                import ntptime
                ntptime.settime()
                print("Clock synchronized")
            except Exception as error:
                print("Clock sync unavailable; server receive time will be used:", error)
            import newMQ2
        else:
            try:
                WLAN.disconnect()
            except Exception:
                pass
            WLAN.active(False)
            time.sleep_ms(1000)
finally:
    LED.off()
    try:
        WLAN.disconnect()
        WLAN.active(False)
    except Exception:
        pass
