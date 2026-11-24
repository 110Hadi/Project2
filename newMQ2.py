"""Pico W sensor loop: continuous MQ-2 uploads and load-cell uploads every 15 s."""

from machine import ADC, Pin, Timer, unique_id
import gc
import network
import os
import time
import ujson
import ubinascii
import urequests

try:
    from device_secrets import API_URL, DEVICE_TOKEN, DEVICE_ID, WIFI_SSID, WIFI_PASSWORD
except ImportError:
    raise RuntimeError("Create device_secrets.py from device_secrets.example.py first")

MQ2 = ADC(Pin(26))
DT = Pin(16, Pin.IN, Pin.PULL_UP)
SCK = Pin(17, Pin.OUT)
LED = Pin("LED", Pin.OUT)
SCK.value(0)
WLAN = network.WLAN(network.STA_IF)

CALIBRATION_FACTOR = 201.75
POLARITY = -1
LOAD_CELL_INTERVAL_MS = 15 * 1000
OFFLINE_QUEUE_FILE = "offline_readings.jsonl"
MAX_QUEUED_READINGS = 200

# A fresh boot ID plus a sequence number makes server retries safe to deduplicate.
try:
    BOOT_ID = ubinascii.hexlify(unique_id()).decode() + "-" + ubinascii.hexlify(os.urandom(4)).decode()
except Exception:
    BOOT_ID = ubinascii.hexlify(unique_id()).decode() + "-" + str(time.ticks_ms())
mq2_sequence = 0
weight_sequence = 0
weight_pending = True
last_wifi_retry = time.ticks_ms()


def count_queued_readings():
    try:
        with open(OFFLINE_QUEUE_FILE, "r") as queue_file:
            return sum(1 for _ in queue_file)
    except OSError:
        return 0


queued_readings = count_queued_readings()


def current_utc_time():
    # RP2 MicroPython counts from 2000-01-01; convert to Unix seconds for the API.
    try:
        if time.localtime()[0] < 2024:
            return None
        return time.time() + 946684800
    except Exception:
        return None


def read_raw():
    started = time.ticks_ms()
    while DT.value():
        if time.ticks_diff(time.ticks_ms(), started) > 3000:
            raise OSError("HX711 timeout: check DT, SCK, power, and GND")
        time.sleep_ms(1)

    value = 0
    for _ in range(24):
        SCK.value(1)
        value = (value << 1) | DT.value()
        SCK.value(0)

    # The extra clock selects HX711 channel A with gain 128.
    SCK.value(1)
    SCK.value(0)
    if value & 0x800000:
        value -= 0x1000000
    return value


def read_average(samples):
    total = 0
    for _ in range(samples):
        total += read_raw()
    return total / samples


def tare_load_cell():
    total = 0
    for _ in range(20):
        total += read_raw()
    return total / 20


def blink(times):
    for _ in range(times):
        LED.on()
        time.sleep_ms(120)
        LED.off()
        time.sleep_ms(120)


def post_now(path, data):
    if not WLAN.isconnected():
        return False
    response = None
    try:
        gc.collect()
        response = urequests.post(
            API_URL + path,
            data=ujson.dumps(data),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + DEVICE_TOKEN,
            },
        )
        if response.status_code in (200, 201):
            return True
        print("Upload failed. HTTP:", response.status_code)
        return False
    except Exception as error:
        print("Upload error:", error)
        return False
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        gc.collect()


def add_to_offline_queue(path, data):
    # Append to a bounded FIFO; avoid rewriting Pico flash on every offline sample.
    global queued_readings
    if queued_readings >= MAX_QUEUED_READINGS:
        print("Offline queue full; waiting to reconnect before saving more")
        return
    with open(OFFLINE_QUEUE_FILE, "a") as queue_file:
        queue_file.write(ujson.dumps({"path": path, "data": data}) + "\n")
    queued_readings += 1


def queue_or_send(path, data):
    if queued_readings:
        add_to_offline_queue(path, data)
        return False
    if not post_now(path, data):
        try:
            add_to_offline_queue(path, data)
            print("Saved locally; will retry when connection returns")
        except Exception as error:
            print("Could not save offline reading:", error)
        return False
    return True


def retry_one_queued_reading():
    global queued_readings
    try:
        with open(OFFLINE_QUEUE_FILE, "r") as queue_file:
            lines = queue_file.readlines()
    except OSError:
        return False
    if not lines:
        queued_readings = 0
        return False

    try:
        item = ujson.loads(lines[0])
        if not post_now(item["path"], item["data"]):
            return False
        with open(OFFLINE_QUEUE_FILE, "w") as queue_file:
            queue_file.write("".join(lines[1:]))
        queued_readings = max(0, len(lines) - 1)
        print("Sent one saved reading")
        return True
    except Exception as error:
        print("Offline retry error:", error)
        return False


def weight_timer_callback(_timer):
    # Timer callback only sets a flag. HX711 and Wi-Fi/API work stay in the main loop.
    global weight_pending
    weight_pending = True


print("Keep the cylinder empty; setting load-cell zero...")
time.sleep(2)
zero_value = tare_load_cell()
print("Load cell ready. MQ-2 uploads continuously; weight uploads every 15 seconds.")

weight_timer = Timer(-1)
weight_timer.init(
    period=LOAD_CELL_INTERVAL_MS,
    mode=Timer.PERIODIC,
    callback=weight_timer_callback,
)

try:
    while True:
        now = time.ticks_ms()
        if not WLAN.isconnected() and time.ticks_diff(now, last_wifi_retry) >= 5000:
            last_wifi_retry = now
            try:
                WLAN.active(True)
                WLAN.connect(WIFI_SSID, WIFI_PASSWORD)
            except Exception as error:
                print("Wi-Fi reconnect error:", error)
        if WLAN.isconnected() and queued_readings:
            # Drain old samples faster than new ones are queued, preserving FIFO order.
            for _ in range(3):
                if not retry_one_queued_reading():
                    break

        # No sleep interval between MQ-2 samples: send every pass through the loop.
        mq2_sequence += 1
        mq2_payload = {
            "value": MQ2.read_u16(),
            "device_id": DEVICE_ID,
            "boot_id": BOOT_ID,
            "sequence": mq2_sequence,
            "device_time": current_utc_time(),
        }
        print("MQ-2:", mq2_payload["value"])
        if queue_or_send("/readings", mq2_payload):
            blink(1)

        if weight_pending:
            weight_pending = False
            try:
                weight_sequence += 1
                raw_value = read_average(5)
                grams = max(0, (raw_value - zero_value) * POLARITY / CALIBRATION_FACTOR)
                # Ignore gram-level display noise while keeping grams as the API/DB unit.
                weight_grams = round(grams / 10) * 10
                weight_payload = {
                    "weight_grams": weight_grams,
                    "device_id": DEVICE_ID,
                    "boot_id": BOOT_ID,
                    "sequence": weight_sequence,
                    "device_time": current_utc_time(),
                }
                print("Load cell:", round(weight_grams / 1000, 2), "kg")
                if queue_or_send("/load-cell", weight_payload):
                    blink(2)
            except Exception as error:
                print("Load-cell error:", error)
finally:
    weight_timer.deinit()
    SCK.value(0)
    LED.off()
