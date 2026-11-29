"""On-demand system status for the Android phone running Ghosted Lite."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from datetime import datetime
from typing import Optional


def _battery_status() -> dict:
    executable = shutil.which('termux-battery-status')
    if not executable:
        return {}
    try:
        result = subprocess.run(
            [executable], capture_output=True, text=True, timeout=10, check=True,
        )
        data = json.loads(result.stdout)
        return data if isinstance(data, dict) else {}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return {}


def _temperature(value) -> Optional[float]:
    if value is None:
        return None
    try:
        if isinstance(value, str):
            value = value.strip().replace(',', '.')
        result = float(value)
    except (TypeError, ValueError):
        return None
    # Termux:API can expose Android's unavailable sentinel as a huge negative number.
    return round(result, 1) if -30 <= result <= 100 else None


def _read_meminfo() -> dict:
    values = {}
    try:
        with open('/proc/meminfo', encoding='ascii') as source:
            for line in source:
                key, separator, raw_value = line.partition(':')
                if separator and key in {'MemTotal', 'MemFree', 'MemAvailable'}:
                    fields = raw_value.split()
                    if fields:
                        values[key] = int(fields[0])  # Linux reports these values in KiB.
    except (OSError, ValueError):
        return {}
    return values


def _read_storage() -> dict:
    try:
        stats = os.statvfs(Path.home())
        block_size = stats.f_frsize or stats.f_bsize
        total = stats.f_blocks * block_size
        free = stats.f_bavail * block_size
        used = max(0, total - stats.f_bfree * block_size)
        if total <= 0:
            return {}
        return {'total': total, 'used': used, 'free': free}
    except (OSError, ValueError):
        return {}


def _read_cpu_counters() -> Optional[tuple[int, int]]:
    try:
        with open('/proc/stat', encoding='ascii') as source:
            fields = source.readline().split()
        if not fields or fields[0] != 'cpu' or len(fields) < 5:
            return None
        counters = [int(value) for value in fields[1:]]
        # The first eight counters are user, nice, system, idle, iowait, irq, softirq, steal.
        total = sum(counters[:8])
        idle = counters[3] + (counters[4] if len(counters) > 4 else 0)
        return total, idle
    except (OSError, ValueError):
        return None


def _cpu_percent() -> Optional[float]:
    first = _read_cpu_counters()
    if first is None:
        return None
    time.sleep(1)
    second = _read_cpu_counters()
    if second is None:
        return None
    total_delta = second[0] - first[0]
    idle_delta = second[1] - first[1]
    if total_delta <= 0 or idle_delta < 0:
        return None
    return round(max(0.0, min(100.0, 100.0 * (total_delta - idle_delta) / total_delta)), 1)


def _format_memory(kib: Optional[int]) -> str:
    if kib is None or kib < 0:
        return 'Недоступно'
    mib = kib / 1024
    if mib >= 1024:
        return f'{mib / 1024:.2f} ГБ'
    return f'{mib:.0f} МБ'


def _format_storage(byte_count: Optional[int]) -> str:
    if byte_count is None or byte_count < 0:
        return 'Недоступно'
    return f'{byte_count / (1024 ** 3):.2f} ГБ'


def _battery_lines(data: dict) -> list[str]:
    percentage = data.get('percentage')
    if isinstance(percentage, (int, float)) and not isinstance(percentage, bool) and 0 <= percentage <= 100:
        charge = f'{percentage:g}%'
    else:
        charge = 'Недоступно'

    plugged_values = {
        'UNPLUGGED': 'не подключена',
        'PLUGGED_AC': 'подключена к адаптеру',
        'PLUGGED_USB': 'подключена по USB',
        'PLUGGED_WIRELESS': 'подключена беспроводная зарядка',
        'PLUGGED_DOCK': 'подключена к док-станции',
    }
    plugged = data.get('plugged')
    charging = plugged_values.get(plugged, 'Недоступно')
    status = data.get('status')
    status_values = {
        'CHARGING': 'идёт зарядка',
        'DISCHARGING': 'разряжается',
        'FULL': 'полностью заряжен',
        'NOT_CHARGING': 'не заряжается',
        'UNKNOWN': 'неизвестно',
    }
    if status in status_values:
        charging += f' · {status_values[status]}'

    temperature = _temperature(data.get('temperature'))
    temperature_text = f'{temperature:.1f} °C' if temperature is not None else 'Недоступно'
    return [
        f'🔋 Заряд: {charge}',
        f'⚡ Питание: {charging}',
        f'🌡 Температура батареи: {temperature_text}',
    ]


def get_system_report() -> str:
    """Collect a one-time report; each source fails independently."""
    lines = ['🖥 <b>Мониторинг телефона-сервера</b>', '']
    lines.extend(_battery_lines(_battery_status()))

    memory = _read_meminfo()
    total = memory.get('MemTotal')
    free = memory.get('MemFree')
    available = memory.get('MemAvailable')
    used = total - available if total is not None and available is not None and available <= total else None
    lines.extend([
        '',
        '🧠 <b>Оперативная память</b>',
        f'Всего: {_format_memory(total)}',
        f'Занято (оценка): {_format_memory(used)}',
        f'Свободно: {_format_memory(free)}',
        f'Доступно приложениям: {_format_memory(available)}',
    ])

    storage = _read_storage()
    lines.extend([
        '',
        '💾 <b>Внутренняя память · раздел Termux</b>',
        f'Всего: {_format_storage(storage.get("total"))}',
        f'Занято: {_format_storage(storage.get("used"))}',
        f'Свободно приложению: {_format_storage(storage.get("free"))}',
    ])

    cpu = _cpu_percent()
    lines.extend(['', f'⚙️ CPU за 1 секунду: {f"{cpu:.1f}%" if cpu is not None else "Недоступно"}'])
    lines.extend(['', f'Обновлено: {datetime.now().strftime("%H:%M:%S")}'])
    return '\n'.join(lines)
