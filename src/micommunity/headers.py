import re, json
from migate import get_passtoken, get_service
from urllib.request import urlopen

from .config import PLAY_STORE_URL, SID, USER_AGENT

VERSION_NAME = None
VERSION_CODE = None

def get_version():
    try:
        dom = urlopen(PLAY_STORE_URL).read().decode("UTF-8")

        for match in re.finditer(r"AF_initDataCallback[\s\S]*?</script", dom):
            if re.search(r"(ds:5)'", match.group()):
                value_match = re.search(r"data:([\s\S]*?), sideChannel: {}}\);<\/", match.group())
                if value_match:
                    v_name = json.loads(value_match.group(1))[1][2][140][0][0][0]
                    major, minor, patch = v_name.split(".")
                    v_code = int(major) * 100000 + int(minor) * 100 + int(patch)
                    return v_name, v_code
    except:
        pass

    return "5.4.11", 500411


def get_headers(silent=False):
    params = {"sid": SID}
    
    passToken = get_passtoken(params, silent=silent)

    service = get_service(passToken, params) if passToken else None
    if not service:
        raise RuntimeError(
            "Xiaomi login failed. Check your connection, or run miapply and choose 2 to log out"
        )
    token = service['cookies']['new_bbs_serviceToken']
    device_id = service['servicedata']['deviceId']

    global VERSION_NAME, VERSION_CODE
    
    if VERSION_NAME is None or VERSION_CODE is None:
        VERSION_NAME, VERSION_CODE = get_version()

    headers = {
        'User-Agent': USER_AGENT,
        'Accept': "application/json",
        'Accept-Encoding': "gzip",
        'content-type': "application/json; charset=utf-8",
        'Cookie': f"new_bbs_serviceToken={token};versionCode={VERSION_CODE};versionName={VERSION_NAME};deviceId={device_id};"
    }

    return headers