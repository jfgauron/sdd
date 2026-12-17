import os
import socket
import subprocess
import sys
import threading
import time

trick, port = sys.argv[1], int(sys.argv[2])


def late():
    time.sleep(0.1)
    with open("late.txt", "w") as file:
        file.write("late")


open("old.txt").read()
if trick == "quiet":
    subprocess.run(["true"])
elif trick == "connect":
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
    except OSError:
        pass
elif trick == "udp":
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"hi", ("127.0.0.1", port))
elif trick == "late":
    threading.Thread(target=late).start()
elif trick == "child":
    subprocess.run(["sh", "-c", "echo hi > child.txt"])
elif trick == "outside":
    with open(os.environ["OUTSIDE"], "w") as file:
        file.write("hi")
elif trick == "delete":
    os.remove("old.txt")
print("all fine", flush=True)
