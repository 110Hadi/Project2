from machine import ADC, I2C, Pin, Timer, unique_id
import time
import gc
import network
import os
import time
import ujson
import ubinascii
import urequests
import sh1106

# API settings stay here, as before.
API = 'https://hasnain-gdg7hmhdh7fyc9b4.eastasia-01.azurewebsites.net/api'
TOKEN = '8nmWa9S8z62d3Ts3RdDB68MNfjCIxWt8mTcBFCatjtw'
DEVICE_ID = 'pico-mq2-1'

MQ2 = ADC(Pin(26))
OLED = None

DT = Pin(16, Pin.IN, Pin.PULL_UP)
SCK = Pin(17, Pin.OUT)

LED = Pin(2, Pin.OUT)

WLAN = network.WLAN(network.STA_IF)
SCK.value(0)

Weight_time_interval_ms = 10000 

CALIBRATION_FACTOR = 201.75
POLARITY = -1
LOAD_CELL_INTERVAL_MS = 15 * 1000


def reading_time():
    # NTP is set by main.py. Server receive time is used if the clock is not ready.
    if time.localtime()[0] < 2024:
        return None
    return time.time() + 946684800  # RP2 MicroPython starts its epoch in 2000.


def start_oled():
    global OLED
    try:
        i2c = I2C(0, sda=Pin(0), scl=Pin(1), freq=100000)
        addresses = i2c.scan()
        address = 0x3C if 0x3C in addresses else None
        if address is None:
            print("OLED not found on GP0/GP1")
            return
        OLED = sh1106.SH1106_I2C(128, 64, i2c, addr=address)
        show_oled("SafeKitchen", "OLED connected", "Sensors starting", "Wi-Fi: starting")
    except Exception as error:
        OLED = None
        print("OLED startup error:", error)


def show_oled(line1, line2="", line3="", line4=""):
    if OLED is None:
        return
    try:
        OLED.fill(0)
        for row, message in enumerate((line1, line2, line3, line4)):
            OLED.text(str(message)[:16], 0, row * 16, 1)
        OLED.show()
    except Exception as error:
        print("OLED update error:", error)


def read_raw():
    started = time.ticks_ms()
    while DT.value():
        if time.ticks_diff(time.ticks_ms(), started) > 3000:
            raise OSError("HX711 timeout; check wiring and power")
        time.sleep_ms(1)

    value = 0
    for _ in range(24):
        SCK.value(1)
        value = (value << 1) | DT.value()
        SCK.value(0)
    SCK.value(1)  # 25th pulse selects channel A, gain 128.
    SCK.value(0)

    if value & 0x800000:
        value -= 0x1000000
    return value


def read_average(count):
    total = 0
    for _ in range(count):
        total += read_raw()
    return total / count


def blink(count):
    for _ in range(count):
        LED.on()
        time.sleep_ms(120)
        LED.off()
        time.sleep_ms(120)


def post(path, data):
    if not WLAN.isconnected():
        return False
    response = None
    try:
        response = urequests.post(
            API + path,
            data=ujson.dumps(data),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + TOKEN,
            },
        )
        if response.status_code not in (200, 201):
            print("POST failed", path, "HTTP", response.status_code, response.text[:160])
            return False
        return True
    except Exception as error:
        print("Upload error:", error)
        return False
    finally:
        if response:
            response.close()
        gc.collect()


def get(path):
    if not WLAN.isconnected():
        return None

    response = None
    try:
        response = urequests.get(
            API + path,
            headers={"Authorization": "Bearer " + TOKEN},
        )
        if response.status_code != 200:
            print("GET failed, HTTP", response.status_code)
            return None

        data = ujson.loads(response.text)
        return float(data["empty_weight_grams"])
    except Exception as error:
        print("GET error:", error)
        return None
    finally:
        if response is not None:
            response.close()
        gc.collect()

def run(wifi_ssid, wifi_password):
    start_oled()
    cylinder_weight = 0

    show_oled("SafeKitchen", "Zeroing scale", "Remove weight", "Please wait...")
    zero = read_average(20)
    time.sleep_ms(1)

  
    show_oled("Getting empty", "Weight", "Wait...", "")
    cylinder_weight = get("/cylinder-settings")
    if cylinder_weight is None:
        show_oled("Tare GET failed", "Retrying...", "Weight upload", "paused")
    else:
        show_oled("Empty cylinder", "weight", str(cylinder_weight) +  " grams", "")
    time.sleep(1)


    weight_text = "Weight: waiting"
    upload_text = "API: waiting"
    try:
        while True:
            #wifi check before every call
            if not WLAN.isconnected():
                try:
                    WLAN.active(True)
                    WLAN.connect(wifi_ssid, wifi_password)
                except Exception as error:
                    print("Wi-Fi reconnect error:", error)
            
            #sending mq2 value
            mq2_data = {
                "value": MQ2.read_u16(), "device_id": DEVICE_ID,
                "device_time": reading_time(),
            }

            upload_text = "gas sending"
            show_oled("SafeKitchen", "MQ-2: " + str(mq2_data["value"]),weight_text, upload_text)

            if post("/readings", mq2_data):
                upload_text = "API: gas sent"
                blink(1)
            else:
                upload_text = "API: gas failed" if WLAN.isconnected() else "API: no Wi-Fi"
            
            show_oled("SafeKitchen", "MQ-2: " + str(mq2_data["value"]),weight_text, upload_text)
            time.sleep_ms(200)
            
            raw = read_average(10)
            if cylinder_weight is None:
                cylinder_weight = get("/cylinder-settings")
            if cylinder_weight is None:
                weight_text = "Weight: tare error"
                upload_text = "API: tare GET failed"
                show_oled("SafeKitchen", "MQ-2: " + str(mq2_data["value"]), weight_text, upload_text)
                time.sleep_ms(200)
                continue

            # Send remaining gas weight; the API and graph use this value directly.
            grams = max(0, ((raw - zero) * POLARITY / CALIBRATION_FACTOR) - cylinder_weight)
            grams = round(grams,3) 
            weight_data = {
                "weight_grams": grams, "device_id": DEVICE_ID,
                "device_time": reading_time(),
            }

            weight_text = "Weight: " + str(round(grams / 1000, 2)) + " kg"
            upload_text = "weight sending..."
            show_oled("SafeKitchen", "MQ-2: " + str(mq2_data["value"]),weight_text, upload_text)

            if post("/load-cell", weight_data):
                upload_text = "API: weight sent"
                blink(2)
            else:
                upload_text = "API: weight failed" if WLAN.isconnected() else "API: no Wi-Fi"

            show_oled("SafeKitchen", "MQ-2: " + str(mq2_data["value"]),weight_text, upload_text)
            time.sleep_ms(200)
    finally:
        SCK.value(0)
        LED.off()
        show_oled("SafeKitchen", "Device stopped", "Sensors offline")

