"""Start the private deployment and print only the verified health response."""

import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile


REPOSITORY = "https://api.github.com/repos/CHERVIICHOK/miniapp-lab3-deploy"
EXPECTED_HEALTH = {"status": "ok", "database": "postgresql", "mode": "compose"}


class ArtifactRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        if urllib.parse.urlsplit(new_url).scheme != "https":
            raise ValueError("Unexpected deployment artifact redirect")
        return urllib.request.Request(new_url)


def read_api(path, token, payload=None, *, limit=1048576, allow_not_found=False):
    request = urllib.request.Request(
        REPOSITORY + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2026-03-10",
        },
        data=json.dumps(payload).encode() if payload is not None else None,
    )
    opener = urllib.request.build_opener(ArtifactRedirect())
    try:
        with opener.open(request, timeout=30) as response:
            value = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        if allow_not_found and error.code == 404:
            return None
        raise RuntimeError(f"GitHub deployment API returned HTTP {error.code} for {path}") from None
    if len(value) > limit:
        raise ValueError(f"Response from {path} exceeded {limit} bytes")
    return value


def wait_for_deploy(run_id, token):
    started = time.monotonic()
    deadline = started + 16 * 60
    # The dispatch endpoint can return an ID before the run is visible to GET.
    visibility_deadline = started + 2 * 60
    path = f"/actions/runs/{run_id}"
    while time.monotonic() < deadline:
        response = read_api(path, token, allow_not_found=time.monotonic() < visibility_deadline)
        if response is not None:
            run = json.loads(response)
            if run["status"] == "completed":
                if run["conclusion"] != "success":
                    raise RuntimeError(f"Private deployment run {run_id} concluded {run['conclusion']}")
                return
        time.sleep(10)
    raise RuntimeError(f"Private deployment run {run_id} did not complete in 16 minutes")


def read_health(run_id, token):
    response = json.loads(read_api(f"/actions/runs/{run_id}/artifacts?name=lab3-health", token))
    artifacts = response["artifacts"]
    if len(artifacts) != 1 or artifacts[0]["expired"]:
        raise RuntimeError(f"No unique health artifact for private deployment run {run_id}")
    artifact_id = int(artifacts[0]["id"])
    archive = read_api(f"/actions/artifacts/{artifact_id}/zip", token, limit=65536)
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle, bundle.open("health.json") as response:
        health = response.read(4097).decode("utf-8")
    if len(health) > 4096 or json.loads(health) != EXPECTED_HEALTH:
        raise ValueError("Unexpected /api/health response")
    return health


def main():
    token = os.environ.get("LAB3_DEPLOY_TOKEN")
    digest = os.environ.get("LAB3_IMAGE_DIGEST", "")
    if not token:
        raise ValueError("Set the LAB3_DEPLOY_TOKEN environment secret before deployment")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("The publish stage did not provide a valid image digest")
    payload = {"ref": "main", "inputs": {"image_digest": digest}}
    dispatch = json.loads(read_api("/actions/workflows/deploy.yml/dispatches", token, payload))
    run_id = int(dispatch["workflow_run_id"])
    print(f"Waiting for private deployment run {run_id} for {digest}", flush=True)
    wait_for_deploy(run_id, token)
    print("curl http://127.0.0.1:8093/api/health")
    print(read_health(run_id, token))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as error:
        sys.exit(str(error))
