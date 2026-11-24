"""Connect the Pico W to Wi-Fi, sync its clock, then run the sensor loop."""

import network
import time
from machine import Pin

WIFI_SSID = 'TECNO SPARK'
WIFI_PASSWORD = '777777di'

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
            newMQ2.run(WIFI_SSID, WIFI_PASSWORD)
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
