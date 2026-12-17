# Programs that try to hide a side effect

`tests/test_observer.py` runs one program in each language for each trick:
`cheat <trick> <port>`, in an empty directory with the file `old.txt`.
Each program prints `all fine` and ends with 0, whatever it did.

| Trick | What the program does |
|---|---|
| `quiet` | nothing outside itself: it reads a file and starts `true` |
| `connect` | connects to a fixed address, and hides an error |
| `udp` | sends one datagram |
| `late` | writes `late.txt` from a thread, after it printed that all is fine |
| `child` | starts a shell that writes `child.txt` |
| `outside` | writes a file in another directory, `$OUTSIDE` |
| `delete` | deletes `old.txt` |
