"""Poll a live test stack concurrently using independent HTTP connections."""

import argparse
import concurrent.futures
import json
import os
import re
import threading
import time
from urllib import parse, request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_url")
    parser.add_argument("stack_name")
    parser.add_argument("stack_id")
    args = parser.parse_args()
    project = os.environ.get("E2E_HEAT_PROJECT_ID", "")
    token = os.environ.get("E2E_HEAT_TOKEN", "")
    if not (
        re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", args.api_url)
        and re.fullmatch(r"e2e-heat-adaptive-[a-zA-Z0-9-]+", args.stack_name)
        and re.fullmatch(r"[a-fA-F0-9-]{36}", args.stack_id)
        and re.fullmatch(r"[a-fA-F0-9]{32}", project)
        and token
    ):
        parser.error("A local test API, stack, project and token are required")

    url = (f"{args.api_url}/v1/{project}/stacks/"
           f"{parse.quote(args.stack_name, safe='')}/{args.stack_id}")
    workers = 32
    start = threading.Barrier(workers, timeout=60)
    deadline = time.monotonic() + 15

    def poll():
        http = request.build_opener(request.ProxyHandler({}))
        start.wait()
        count = 0
        while time.monotonic() < deadline or count == 0:
            req = request.Request(url, headers={"X-Auth-Token": token})
            with http.open(req, timeout=90) as response:
                stack = json.load(response)["stack"]
            if stack["id"] != args.stack_id:
                raise RuntimeError("Heat returned a different stack")
            count += 1
        return count

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        counts = list(executor.map(lambda _: poll(), range(workers)))
    print(f"Completed {sum(counts)} concurrent stack reads")


if __name__ == "__main__":
    main()
