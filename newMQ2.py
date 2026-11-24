"""Continuous MQ-2 upload and load-cell upload every 15 seconds."""

from machine import ADC, Pin, Timer, unique_id
import gc
import network
import os
import time
import ujson
import ubinascii
import urequests

# API settings stay here, as before.
API = 'https://hasnain-gdg7hmhdh7fyc9b4.eastasia-01.azurewebsites.net/api'
TOKEN = '8nmWa9S8z62d3Ts3RdDB68MNfjCIxWt8mTcBFCatjtw'
DEVICE_ID = 'pico-mq2-1'

MQ2 = ADC(Pin(26))
DT = Pin(16, Pin.IN, Pin.PULL_UP)
SCK = Pin(17, Pin.OUT)
LED = Pin("LED", Pin.OUT)
WLAN = network.WLAN(network.STA_IF)
SCK.value(0)

CALIBRATION_FACTOR = 201.75
POLARITY = -1
LOAD_CELL_INTERVAL_MS = 15 * 1000
QUEUE_FILE = "offline_readings.jsonl"
MAX_QUEUED_READINGS = 200

mq2_sequence = 0
weight_sequence = 0
weight_due = True

try:
    BOOT_ID = ubinascii.hexlify(unique_id()).decode() + "-" + ubinascii.hexlify(os.urandom(4)).decode()
except Exception:
    BOOT_ID = ubinascii.hexlify(unique_id()).decode() + "-" + str(time.ticks_ms())


def reading_time():
    # NTP is set by main.py. Server receive time is used if the clock is not ready.
    if time.localtime()[0] < 2024:
        return None
    return time.time() + 946684800  # RP2 MicroPython starts its epoch in 2000.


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
        return response.status_code in (200, 201)
    except Exception as error:
        print("Upload error:", error)
        return False
    finally:
        if response:
            response.close()
        gc.collect()


def count_saved():
    try:
        with open(QUEUE_FILE, "r") as file:
            return sum(1 for _ in file)
    except OSError:
        return 0


pending = count_saved()


def save_for_later(path, data):
    global pending
    if pending >= MAX_QUEUED_READINGS:
        print("Offline queue full; newest reading skipped")
        return
    with open(QUEUE_FILE, "a") as file:
        file.write(ujson.dumps({"path": path, "data": data}) + "\n")
    pending += 1


def upload(path, data):
    # Keep older saved readings ahead of new readings.
    if pending or not post(path, data):
        save_for_later(path, data)
        return False
    return True


def retry_saved_readings():
    global pending
    for _ in range(3):
        try:
            with open(QUEUE_FILE, "r") as file:
                lines = file.readlines()
        except OSError:
            pending = 0
            return
        if not lines:
            pending = 0
            return
        item = ujson.loads(lines[0])
        if not post(item["path"], item["data"]):
            return
        with open(QUEUE_FILE, "w") as file:
            file.write("".join(lines[1:]))
        pending = len(lines) - 1


def weight_timer_callback(_timer):
    # Interrupt callback only raises a flag. Sensor and network work stays in loop.
    global weight_due
    weight_due = True


def run(wifi_ssid, wifi_password):
    global mq2_sequence, weight_sequence, weight_due
    print("Keep the platform empty; zeroing the load cell...")
    time.sleep(2)
    zero = read_average(20)
    print("Ready: MQ-2 continuous, weight every 15 seconds")

    timer = Timer(-1)
    timer.init(period=LOAD_CELL_INTERVAL_MS, mode=Timer.PERIODIC,
               callback=weight_timer_callback)
    last_wifi_retry = time.ticks_ms()

    try:
        while True:
            now = time.ticks_ms()
            if not WLAN.isconnected() and time.ticks_diff(now, last_wifi_retry) >= 5000:
                last_wifi_retry = now
                try:
                    WLAN.active(True)
                    WLAN.connect(wifi_ssid, wifi_password)
                except Exception as error:
                    print("Wi-Fi reconnect error:", error)
            if WLAN.isconnected() and pending:
                retry_saved_readings()

            # One MQ-2 reading is sent on every pass through this loop.
            mq2_sequence += 1
            mq2_data = {
                "value": MQ2.read_u16(), "device_id": DEVICE_ID,
                "boot_id": BOOT_ID, "sequence": mq2_sequence,
                "device_time": reading_time(),
            }
            print("MQ-2:", mq2_data["value"])
            if upload("/readings", mq2_data):
                blink(1)

            if weight_due:
                weight_due = False
                try:
                    weight_sequence += 1
                    raw = read_average(5)
                    grams = max(0, (raw - zero) * POLARITY / CALIBRATION_FACTOR)
                    grams = round(grams / 10) * 10  # Ignore gram-level noise.
                    weight_data = {
                        "weight_grams": grams, "device_id": DEVICE_ID,
                        "boot_id": BOOT_ID, "sequence": weight_sequence,
                        "device_time": reading_time(),
                    }
                    print("Load cell:", round(grams / 1000, 2), "kg")
                    if upload("/load-cell", weight_data):
                        blink(2)
                except Exception as error:
                    print("Load-cell error:", error)

            time.sleep_ms(10)
    finally:
        timer.deinit()
        SCK.value(0)
        LED.off()
