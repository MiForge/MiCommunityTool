import os
import shutil
import subprocess
import time, threading, ntplib, pytz, requests

from queue import Empty, Queue
from statistics import median
from datetime import datetime, timedelta, timezone

from ..config import APPLY_URL, STATE_URL
from ..headers import get_headers
from ..parsers import apply, state

NTP_TIMEOUT = 3
WARMUP_SECONDS = 10
NTP_HOSTS = (
    "time.cloudflare.com",
    "time.google.com",
    "ntp1.aliyun.com",
    "vn.pool.ntp.org",
)


def acquire_termux_wakelock():
    is_termux = (
        "com.termux" in os.environ.get("PREFIX", "") or
        os.environ.get("TERMUX_VERSION") is not None
    )
    if not is_termux:
        return

    if shutil.which("termux-wake-lock"):
        try:
            subprocess.run(
                ["termux-wake-lock"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print("[✓] Termux wakelock acquired.")
        except Exception:
            pass


def retry(fn):
    while True:
        try:
            return fn()
        except Exception:
            pass


def select_offset(samples, refresh=False):
    if not samples:
        return None

    center = median(resp.offset for _, resp in samples)
    near = [item for item in samples if abs(item[1].offset - center) <= 0.020]
    if len(near) <= len(samples) // 2 or len(samples) == 1:
        if refresh:
            return None
        if len(samples) > 1:
            print(f"[NTP] No majority, using median offset={center * 1000:.1f}ms")
            return center

    host, resp = min(near, key=lambda item: item[1].delay)
    print(f"[NTP] {host} delay={resp.delay * 1000:.1f}ms offset={resp.offset * 1000:.1f}ms")
    return resp.offset


def get_ntp(refresh=False):
    results = Queue()

    def probe(host):
        try:
            resp = ntplib.NTPClient().request(host, version=3, timeout=2)
        except Exception:
            resp = None
        results.put((host, resp))

    # A socket timeout alone does not bound DNS resolution.
    deadline = time.monotonic() + NTP_TIMEOUT
    for host in NTP_HOSTS:
        threading.Thread(target=probe, args=(host,), daemon=True).start()

    samples = []
    for _ in NTP_HOSTS:
        try:
            host, resp = results.get(timeout=max(0, deadline - time.monotonic()))
        except Empty:
            break
        if resp is not None:
            samples.append((host, resp))
    return select_offset(samples, refresh)


def anchor(ntp_offset, beijing_tz):
    wall_now = time.time()
    mono_ref = time.monotonic()
    beijing_time = datetime.fromtimestamp(
        wall_now + ntp_offset, timezone.utc
    ).astimezone(beijing_tz)
    return beijing_time, mono_ref


def next_target(beijing_now, delay):
    return (beijing_now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    ) - timedelta(seconds=delay)


def server_time_from_ts(server_ts, beijing_tz):
    """Ignore unusable optional timestamps so the application result still prints."""
    if server_ts is None or isinstance(server_ts, bool):
        return None
    try:
        ts = float(server_ts)
        if not ts:
            return None
        # Contemporary Unix timestamps in milliseconds have 13 digits.
        if abs(ts) >= 1e11:
            ts /= 1000
        return datetime.fromtimestamp(ts, timezone.utc).astimezone(beijing_tz)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def format_server_time(server_time):
    base = server_time.strftime('%H:%M:%S')
    microsecond = server_time.microsecond
    if not microsecond:
        return base
    if microsecond % 1000 == 0:
        return f"{base}.{microsecond // 1000:03d}"
    return server_time.strftime('%H:%M:%S.%f')


def main(silent=False):
    acquire_termux_wakelock()
    try:
        get_headers(silent=silent)
    except RuntimeError as exc:
        print(exc)
        return 1

    while True:
        try:
            ms = int(input("\nEnter delay in ms before 00:00 (GMT+8)\n(e.g. 500 = 0.5s, 1000 = 1s, 3000 = 3s): "))
            break
        except ValueError:
            pass
    delay = ms / 1000.0
    print(f"\n[Delay]  {delay} s\n")

    while True:

        session = requests.Session()
        headers = retry(lambda: get_headers(silent=True))

        status = retry(lambda: state(session.get(STATE_URL, headers=headers, timeout=15)))
        print(status.get('message'))
        if status.get('code') == 1:
            return

        offset = get_ntp()
        if offset is None:
            print("[NTP] No servers responded. Check your connection and try again.")
            return 1
        beijing_tz = pytz.timezone("Asia/Shanghai")
        beijing_time, mono_ref = anchor(offset, beijing_tz)

        target = next_target(beijing_time, delay)

        print(f"\n\n[Target]: {target.strftime('%H:%M:%S.%f')} (GMT+8)")

        warmed = False
        resynced = False
        while True:
            now = beijing_time + timedelta(seconds=time.monotonic() - mono_ref)
            diff = (target - now).total_seconds()
            if diff <= 0:
                break
            if (
                not resynced
                and WARMUP_SECONDS + NTP_TIMEOUT < diff <= 60
                and time.monotonic() - mono_ref > 120
            ):
                resynced = True
                offset = get_ntp(refresh=True)
                if offset is None:
                    print("[NTP] Resync unavailable or inconclusive, keeping previous anchor.")
                else:
                    # Only correct the clock. Recomputing target could skip a day.
                    beijing_time, mono_ref = anchor(offset, beijing_tz)
                continue
            if not warmed and diff <= WARMUP_SECONDS:
                threading.Thread(
                    target=lambda: session.get(STATE_URL, headers=headers, timeout=15),
                    daemon=True
                ).start()
                warmed = True
            if diff > 5:
                time.sleep(min(diff - 5, 30))
            elif diff > 1:
                time.sleep(0.05)
            else:
                time.sleep(0.0001)

        def post_application():
            sent_mono = time.monotonic()
            response = session.post(
                APPLY_URL, headers=headers, json={"is_retry": True}, timeout=15
            )
            return sent_mono, response

        sent_mono, response = retry(post_application)

        send_time = beijing_time + timedelta(seconds=sent_mono - mono_ref)
        print(f"[Target Sent At]: {send_time.strftime('%H:%M:%S.%f')} (GMT+8)")

        server_time = server_time_from_ts(response.json().get('ts'), beijing_tz)
        if server_time is not None:
            print(f"[Server response At]: {format_server_time(server_time)} (GMT+8)\n\n")

        print(apply(response).get('message'))
