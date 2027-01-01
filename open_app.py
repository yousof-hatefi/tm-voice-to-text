"""Shortcut target for the web app: run the Rust server, forwarding dropped files.

Windows shortcuts cannot point at an executable whose path contains Persian
characters, so they run pythonw with this script instead.
"""
import subprocess
import sys

import rust_bins

server = rust_bins.binary("tmvoice-server")
if server:
    subprocess.Popen([server, *sys.argv[1:]], close_fds=True)
else:
    import server as fallback

    fallback.main()
