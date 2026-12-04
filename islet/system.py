"""CPU, memory, SSD, battery and thermal readings from the kernel via psutil."""
import glob
import os
import time

import psutil

ROOT = os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"
CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")


class System:
    def __init__(self):
        psutil.cpu_percent(None)
        self.throttle = None
        self.throttled_at = 0

    def read(self):
        mem, disk = psutil.virtual_memory(), psutil.disk_usage(ROOT)
        return {
            "cpu": {"percent": round(psutil.cpu_percent(None)), "cores": psutil.cpu_count()},
            "memory": {"percent": round(mem.percent), "used": mem.total - mem.available, "total": mem.total},
            # Same percentage `df` reports: root-reserved blocks are not usable space.
            "disk": {"percent": round(disk.percent), "free": disk.free, "total": disk.total},
            "battery": self._battery(),
            "thermal": self._thermal(),
        }

    @staticmethod
    def _battery():
        b = psutil.sensors_battery()
        if b is None:
            return None
        left = b.secsleft if isinstance(b.secsleft, int) and b.secsleft > 0 else None
        return {"percent": round(b.percent), "plugged": bool(b.power_plugged), "secondsLeft": left}

    def _throttle_count(self):
        total = 0
        for path in glob.glob("/sys/devices/system/cpu/cpu*/thermal_throttle/core_throttle_count"):
            try:
                with open(path) as f:
                    total += int(f.read())
            except (OSError, ValueError):
                pass
        return total

    def _thermal(self):
        """Linux has no single 'thermal state', so derive one from the CPU package
        temperature, its critical limit, and whether the kernel is throttling."""
        if not hasattr(psutil, "sensors_temperatures"):
            return None  # Windows shows temperatures to administrators only
        sensors = psutil.sensors_temperatures()
        for name in CPU_SENSORS:
            if sensors.get(name):
                readings = sensors[name]
                break
        else:
            return None
        hot = next((r for r in readings if r.label.startswith(("Package", "Tctl"))), max(readings, key=lambda r: r.current))
        limit = hot.critical if hot.critical and 60 <= hot.critical <= 125 else 100
        count = self._throttle_count()
        if self.throttle is not None and count > self.throttle:
            self.throttled_at = time.time()
        self.throttle = count
        throttling = time.time() - self.throttled_at < 15
        return {"celsius": round(hot.current), "state": thermal_state(hot.current, limit, throttling), "throttling": throttling}


def thermal_state(celsius, limit, throttling):
    ratio = celsius / limit
    if ratio >= 0.97:
        return "critical"
    if ratio >= 0.9 or throttling:
        return "serious"
    if ratio >= 0.78:
        return "fair"
    return "nominal"
