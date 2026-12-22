"""Small WSGI application used only by the isolated uWSGI test."""

import time


def application(environ, start_response):
    if environ.get("PATH_INFO") == "/slow":
        time.sleep(0.8)
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"ok"]
