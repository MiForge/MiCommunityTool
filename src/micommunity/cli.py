from migate import get_passtoken

from .config import SID


def _miapply():
    from .miapply import main

    return main(silent=True)


def _mibeta():
    from .mibeta.cli import main

    return main([], silent=True)


def main():
    tools = {"1": _miapply, "2": _mibeta}
    try:
        while True:
            print("\n1. miapply\n2. mibeta\n0. Exit")
            choice = input("\nChoose: ").strip()
            if choice == "0":
                return 0
            if choice in tools:
                if not get_passtoken({"sid": SID}):
                    print("Xiaomi login did not return a pass token")
                    return 1
                return tools[choice]()
            print("Please choose a number from 0 to 2.")
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        return 0
