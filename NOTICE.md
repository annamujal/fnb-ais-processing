# Third-party code

The decoder **pyAISm** (https://github.com/pirpyn/pyAISm, MIT licence, Copyright (c) 2016
Pierre Payen) is not included in this repository. `python -m fnb_ais.fetch_pyaism` downloads
commit `b4c727c` into `external/pyAISm/` and checks its SHA-256; its licence is saved next to it.
`fnb_ais/ais_backend.py` loads it and applies three changes at run time (checksum tolerance,
the destination field of message 5 and the rejection of truncated message 24 part B); the downloaded file is never modified.
