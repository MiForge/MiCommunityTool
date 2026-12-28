import os
import shutil
import subprocess
import time, threading, ntplib, pytz, requests

from datetime import datetime, timedelta, timezone

from ..config import APPLY_URL, STATE_URL
from ..headers import get_headers
from ..parsers import apply, state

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


def get_ntp():
    while True:
        samples = []
        for host in NTP_HOSTS:
            try:
                resp = ntplib.NTPClient().request(host, version=3, timeout=2)
                samples.append((host, resp))
            except Exception:
                pass
        if not samples:
            time.sleep(1)
            continue

        offsets = sorted(resp.offset for _, resp in samples)
        mid = len(offsets) // 2
        median = offsets[mid] if len(offsets) % 2 else (
            offsets[mid - 1] + offsets[mid]
        ) / 2

        # Prefer the lowest-RTT sample among servers that agree with the
        # median offset, so a single server with a skewed clock is ignored.
        near = [item for item in samples if abs(item[1].offset - median) <= 0.02]
        return min(near or samples, key=lambda item: item[1].delay)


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

        ntp_host, ntp_resp = get_ntp()
        print(f"[NTP] {ntp_host} delay={ntp_resp.delay * 1000:.1f}ms offset={ntp_resp.offset * 1000:.1f}ms")
        beijing_tz = pytz.timezone("Asia/Shanghai")
        beijing_time, mono_ref = anchor(ntp_resp.offset, beijing_tz)
        ntp_anchor_mono = mono_ref

        target = next_target(beijing_time, delay)

        print(f"\n\n[Target]: {target.strftime('%H:%M:%S.%f')} (GMT+8)")

        warmed = False
        resynced = False
        while True:
            now  = beijing_time + timedelta(seconds=time.monotonic() - mono_ref)
            diff = (target - now).total_seconds()
            if diff <= 0:
                break
            if not resynced and diff <= 60 and time.monotonic() - ntp_anchor_mono > 120:
                ntp_host, ntp_resp = get_ntp()
                print(f"[NTP resync] {ntp_host} delay={ntp_resp.delay * 1000:.1f}ms offset={ntp_resp.offset * 1000:.1f}ms")
                beijing_time, mono_ref = anchor(ntp_resp.offset, beijing_tz)
                ntp_anchor_mono = mono_ref
                target = next_target(beijing_time, delay)
                resynced = True
                continue
            if not warmed and diff <= 10:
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

        send_time = beijing_time + timedelta(seconds=time.monotonic() - mono_ref)

        print(f"[Target Sent At]: {send_time.strftime('%H:%M:%S.%f')} (GMT+8)")

        response = retry(lambda: session.post(APPLY_URL, headers=headers, json={"is_retry": True}, timeout=15))

        server_ts = response.json().get('ts', 0)
        if server_ts:
            server_time = datetime.fromtimestamp(server_ts, timezone.utc).astimezone(beijing_tz)
            print(f"[Server response At]: {server_time.strftime('%H:%M:%S')} (GMT+8)\n\n")

        print(apply(response).get('message'))
