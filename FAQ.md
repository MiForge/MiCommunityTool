# MiCommunityTool FAQ & Troubleshooting

## `miapply` or `mibeta`?

- `miapply` submits the bootloader unlock permission request on the global Xiaomi Community.
- `mibeta` applies for Xiaomi Community Beta testing programs for global ROM devices.
- `micommunity` opens a menu to choose between them.

Both tools are for the global Xiaomi Community and global ROMs. China ROM unlock and Beta testing use separate systems and are not handled here.

---

## When does `miapply` send the request?

Xiaomi opens a limited daily quota at **00:00 Beijing Time (GMT+8)**. `miapply` waits and submits automatically at that moment.

The delay it asks for, in milliseconds, has no universal best value. It depends on your network and the server response time, and success also depends on luck: the daily quota is very limited and thousands of users compete at the same moment.

---

## "Account Error Please try again after MM/DD"

The account is temporarily restricted. To avoid it, keep one stable connection for the whole run:

- Do not switch between Wi-Fi and mobile data near the quota reset time.
- Turn off VPNs and proxies completely.
- Disable private or custom DNS.

---

## `miapply` stopped while waiting

On Termux, set Battery & Data usage to **Unrestricted** and acquire a wakelock before running:

```bash
termux-wake-lock
```

On a PC, make sure the device does not enter Sleep or Hibernate while waiting.

---

## How to apply for a Beta program with `mibeta`

Run `mibeta`, log in, and enter the phone's `mod_device` value (`ro.product.mod_device`, for example `spinel_global`). Open **Recruiting programs**, select the Beta program for the phone, complete the questionnaire when requested (score higher than 60), and submit.

A Stable Tester program is not a Beta program. If no Beta program is listed for the phone, no application can be submitted for that device.

---

## The Beta application is pending or accepted

Check the status under **My beta programs** in `mibeta`. A pending application can be cancelled there, and an accepted Beta can be exited there.

Beta ROMs can be flashed only after the application is **Accepted**, using the same Xiaomi account.
