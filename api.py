"""OpenAI Responses and container files. Requests are synchronous and never retried."""

import http.client
import json
import os
from pathlib import Path
import ssl
from uuid import uuid4


class APIError(RuntimeError):
    def __init__(self, status, path, message):
        self.status = status
        super().__init__(f"HTTP {status} ({path}): {message}")


class API:
    def __init__(self):
        self.key = os.environ.get("SYSEN5300_PROJECT_1", "").strip()
        if not self.key:
            raise ValueError("Set SYSEN5300_PROJECT_1 before running the experiment.")
        self.tls = ssl.create_default_context()
        if not ssl.get_default_verify_paths().cafile and Path("/etc/ssl/cert.pem").is_file():
            self.tls.load_verify_locations("/etc/ssl/cert.pem")

    def request(self, path, body=None, content_type="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": content_type}
        conn = http.client.HTTPSConnection("api.openai.com", timeout=600, context=self.tls)
        try:
            conn.request("GET" if body is None else "POST", "/v1/" + path, body, headers)
            response = conn.getresponse()
            data = response.read()
            if not 200 <= response.status < 300:
                message = data.decode(errors="replace").replace(self.key, "[REDACTED]")
                raise APIError(response.status, path, message)
            return data, {k.lower(): v for k, v in response.getheaders()}
        finally:
            conn.close()

    def create_container(self):
        data, _ = self.request("containers", {"name": "teamk", "memory_limit": "1g"})
        return json.loads(data)["id"]

    def upload(self, container_id, csv_bytes):
        boundary = uuid4().hex
        prefix = (f"--{boundary}\r\n"
                  'Content-Disposition: form-data; name="file"; filename="mpg_frozen.csv"\r\n'
                  "Content-Type: text/csv\r\n\r\n")
        body = prefix.encode() + csv_bytes + f"\r\n--{boundary}--\r\n".encode()
        data, _ = self.request(f"containers/{container_id}/files", body,
                               f"multipart/form-data; boundary={boundary}")
        return json.loads(data)["path"]

    def respond(self, payload):
        data, headers = self.request("responses", payload)
        return json.loads(data), headers

    def download(self, container_id, stem, *, partial=False):
        base = f"containers/{container_id}/files"
        listing, _ = self.request(base + "?limit=100")
        files = {Path(f["path"]).name: f["id"] for f in json.loads(listing)["data"]}
        result = []
        for name in (stem + ".py", stem + ".png"):
            if name not in files:
                if partial:
                    result.append(b"")
                    continue
                raise FileNotFoundError(f"Missing {name} in container. Available files: {list(files)}")
            data, _ = self.request(f"{base}/{files[name]}/content")
            result.append(data)
        return result
