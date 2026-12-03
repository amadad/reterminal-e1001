"""Exercise the installed executable and its real stdio transport without external requests."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from mcp import Client, StdioServerParameters


class ProtocolTests(IsolatedAsyncioTestCase):
    async def test_current_and_legacy_clients(self):
        executable = Path(sys.executable).with_name("madad-mcp")
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / "edition.json"
            snapshot.write_text('{"generation": 1}')
            calendar = Path(folder) / "calendar.json"
            calendar.write_text(
                json.dumps(
                    {
                        "timezone": "America/New_York",
                        "checked_at": "2026-01-01T12:00:00Z",
                        "start_date": "2030-01-01",
                        "end_date": "2030-01-01",
                        "events": [],
                    }
                )
            )
            root = Path(folder)
            (root / "topics.json").write_text('{"activities":["family-kids-training-playbook"]}')
            (root / "family-kids-training-playbook.md").write_text(
                "# Household\n## Thinking And Making\nWe enjoy building.\n## Other\nOutside this section."
            )
            (root / "school.json").write_text('{"students":{"Student":{}}}')
            reader = root / "school-reader"
            reader.write_text(
                "#!/bin/sh\nprintf '%s' '"
                + json.dumps(
                    {"as_of": "2030-01-01", "grades": {}, "assignments": {}, "classroom": {}}
                )
                + "'\n"
            )
            reader.chmod(0o700)
            params = StdioServerParameters(
                command=str(executable),
                args=[],
                env={
                    **os.environ,
                    "MADAD_COMPARISON": str(snapshot),
                    "MADAD_FAMILY_WIKI": folder,
                    "MADAD_WIKI_TOPICS": str(root / "topics.json"),
                    "MADAD_SCHOOL_CONFIG": str(root / "school.json"),
                    "MADAD_SCHOOL_READER": str(reader),
                    "MADAD_PLEX_URL": "http://127.0.0.1:32400",
                    "MADAD_PLEX_TOKEN_FILE": str(root / "missing.json"),
                    "FAMILY_CALENDAR": str(calendar),
                },
            )
            for mode, revision in [("auto", "2026-07-28"), ("legacy", "2025-11-25")]:
                with self.subTest(mode=mode):
                    async with Client(params, mode=mode) as client:
                        self.assertEqual(client.protocol_version, revision)
                        self.assertEqual(client.server_info.name, "madad-mcp")
                        tools = await client.list_tools()
                        self.assertEqual(
                            {t.name for t in tools.tools},
                            {
                                "find_outings",
                                "find_free_windows",
                                "find_zabiha_food",
                                "compare_outing_plans",
                                "get_school_summary",
                                "find_kids_activities",
                                "search_family_wiki",
                                "get_viewing_activity",
                                "get_display_status",
                            },
                        )
                        self.assertTrue(
                            all(
                                t.output_schema and t.annotations.read_only_hint
                                for t in tools.tools
                            )
                        )
                        result = await client.call_tool("find_free_windows", {"day": "2030-01-01"})
                        self.assertFalse(result.is_error)
                        self.assertEqual(result.structured_content["coverage"], "covered")
                        wiki = await client.read_resource("madad://wiki")
                        self.assertIn("activities", json.loads(wiki.contents[0].text))
                        hits = (
                            await client.call_tool("search_family_wiki", {"query": "building"})
                        ).structured_content
                        section = await client.read_resource(hits["hits"][0]["uri"])
                        self.assertIn("We enjoy building", section.contents[0].text)
                        self.assertNotIn("Outside this section", section.contents[0].text)
                        activity = (
                            await client.call_tool(
                                "find_kids_activities", {"available_materials": ["blocks"]}
                            )
                        ).structured_content
                        self.assertEqual(activity["activities"][0]["title"], "Build a bridge")
                        school = await client.call_tool(
                            "get_school_summary", {"student": "student"}
                        )
                        self.assertEqual(school.structured_content["student"], "Student")
                        media = (
                            await client.call_tool("get_viewing_activity", {})
                        ).structured_content
                        self.assertEqual(media["plex"]["history_status"], "sign_in_required")
                        uri = "madad://outings/latest"
                        self.assertIn(
                            uri, [str(r.uri) for r in (await client.list_resources()).resources]
                        )
                        for generation in [1, 2]:
                            snapshot.write_text(json.dumps({"generation": generation}))
                            read = await client.read_resource(uri)
                            self.assertEqual(
                                json.loads(read.contents[0].text), {"generation": generation}
                            )
                            if mode == "auto":
                                self.assertEqual((read.cache_scope, read.ttl_ms), ("private", 0))

    async def test_http_auth_origin_and_routing_headers(self):
        from mcp.server.transport_security import TransportSecuritySettings
        import madad_mcp

        token = "test-madad-bearer-token-123456"
        security = TransportSecuritySettings(allowed_hosts=["127.0.0.1:*"], allowed_origins=[])
        inner = madad_mcp.server.streamable_http_app(
            stateless_http=True, json_response=True, transport_security=security
        )
        app = madad_mcp._bearer_app(inner, token)

        async def post(headers: dict[str, str], body: dict) -> tuple[int, dict[str, str], bytes]:
            raw = json.dumps(body).encode()
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/mcp",
                "raw_path": b"/mcp",
                "query_string": b"",
                "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 18792),
            }
            sent = False
            status, resp_headers, chunks = 0, {}, []

            async def receive():
                nonlocal sent
                if sent:
                    return {"type": "http.disconnect"}
                sent = True
                return {"type": "http.request", "body": raw, "more_body": False}

            async def send(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    for k, v in message.get("headers", []):
                        resp_headers[k.decode().lower()] = v.decode()
                elif message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))

            await app(scope, receive, send)
            return status, resp_headers, b"".join(chunks)

        base = {
            "Host": "127.0.0.1:18792",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28",
            "MCP-Method": "resources/read",
        }
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "resources/read",
            "params": {
                "uri": "madad://wiki",
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        async with inner.router.lifespan_context(inner):
            # Missing / wrong bearer token -> 401 with WWW-Authenticate challenge.
            st, hdrs, _ = await post(base, payload)
            self.assertEqual(st, 401)
            self.assertEqual(hdrs.get("www-authenticate"), 'Bearer realm="madad"')
            st, _, _ = await post({**base, "Authorization": "Bearer wrong-token"}, payload)
            self.assertEqual(st, 401)
            # Browser Origin rejected even with valid token.
            st, _, _ = await post(
                {**base, "Authorization": f"Bearer {token}", "Origin": "https://evil.example"},
                payload,
            )
            self.assertEqual(st, 403)
            # Missing MCP-Name header on resources/read -> 400; with matching MCP-Name -> 200.
            st, _, _ = await post({**base, "Authorization": f"Bearer {token}"}, payload)
            self.assertEqual(st, 400)
            st, _, body = await post(
                {**base, "Authorization": f"Bearer {token}", "MCP-Name": "madad://wiki"},
                payload,
            )
            self.assertEqual(st, 200)
            self.assertIn("contents", json.loads(body)["result"])

    async def test_extensions_skills_events_and_apps(self):
        import madad_mcp
        from mcp.server.transport_security import TransportSecuritySettings

        with TemporaryDirectory() as folder:
            root = Path(folder)
            school_cfg = root / "school.json"
            school_cfg.write_text('{"students":{"Ammar":{}}}')
            school_data = root / "school_data.json"
            school_data.write_text(
                json.dumps(
                    {
                        "as_of": "2030-01-01",
                        "grades": {"courses": [{"course": "Algebra", "current": "94%"}]},
                        "assignments": {"checked_on": "2030-01-01", "upcoming": []},
                        "classroom": {
                            "checked_on": "2030-01-01",
                            "flagged_missing": [{"title": "Worksheet <1>", "course": "Algebra"}],
                        },
                    }
                )
            )
            reader = root / "school-reader"
            reader.write_text(f"#!/bin/sh\ncat '{school_data}'\n")
            reader.chmod(0o700)
            cal = root / "calendar.json"
            cal.write_text(
                json.dumps(
                    {
                        "timezone": "America/New_York",
                        "checked_at": "2030-01-01T10:00:00Z",
                        "start_date": "2030-01-01",
                        "end_date": "2030-01-02",
                        "events": [],
                    }
                )
            )
            prev_env = {k: os.environ.get(k) for k in ("MADAD_SCHOOL_CONFIG", "MADAD_SCHOOL_READER", "FAMILY_CALENDAR")}
            os.environ["MADAD_SCHOOL_CONFIG"] = str(school_cfg)
            os.environ["MADAD_SCHOOL_READER"] = str(reader)
            os.environ["FAMILY_CALENDAR"] = str(cal)
            try:
                token = "0123456789abcdef0123456789abcdef"
                security = TransportSecuritySettings(allowed_hosts=["127.0.0.1:*"], allowed_origins=[])
                starlette_app = madad_mcp.server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security)
                app = madad_mcp._bearer_app(starlette_app, token)

                async def rpc(method: str, params: dict, name: str | None = None):
                    meta = {
                        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                        "io.modelcontextprotocol/clientCapabilities": {},
                    }
                    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}}).encode()
                    headers = [
                        (b"host", b"127.0.0.1:18792"),
                        (b"authorization", f"Bearer {token}".encode()),
                        (b"content-type", b"application/json"),
                        (b"accept", b"application/json, text/event-stream"),
                        (b"mcp-protocol-version", b"2026-07-28"),
                        (b"mcp-method", method.encode()),
                    ]
                    if name:
                        headers.append((b"mcp-name", name.encode()))
                    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "path": "/mcp", "raw_path": b"/mcp", "query_string": b"", "headers": headers}
                    sent = False
                    status = 0
                    chunks = []

                    async def receive():
                        nonlocal sent
                        if not sent:
                            sent = True
                            return {"type": "http.request", "body": body, "more_body": False}
                        return {"type": "http.disconnect"}

                    async def send(msg):
                        nonlocal status
                        if msg["type"] == "http.response.start":
                            status = msg["status"]
                        elif msg["type"] == "http.response.body":
                            chunks.append(msg.get("body", b""))

                    await app(scope, receive, send)
                    return status, json.loads(b"".join(chunks))

                async with starlette_app.router.lifespan_context(starlette_app):
                    # 1. Extensions advertised via server/discover
                    st, disc = await rpc("server/discover", {})
                    self.assertEqual(st, 200)
                    exts = disc["result"]["capabilities"]["extensions"]
                    self.assertIn("io.modelcontextprotocol/skills", exts)
                    self.assertIn("io.modelcontextprotocol/events", exts)
                    self.assertIn("io.modelcontextprotocol/ui", exts)

                    # 2. Skills list, get, and resource read
                    st, sl = await rpc("skills/list", {})
                    self.assertEqual(st, 200)
                    skills = sl["result"]["skills"]
                    self.assertTrue(any(s["uri"] == "skill://madad-family/SKILL.md" for s in skills))
                    self.assertTrue(skills[0]["resources"][0]["digest"].startswith("sha256:"))
                    st, sg = await rpc("skills/get", {"uri": "skill://madad-family/SKILL.md"})
                    self.assertEqual(st, 200)
                    self.assertEqual(sg["result"]["skill"]["frontmatter"]["name"], "madad-family")
                    st, sr = await rpc("resources/read", {"uri": "skill://madad-family/SKILL.md"}, name="skill://madad-family/SKILL.md")
                    self.assertEqual(st, 200)
                    self.assertIn("Madad Family Context", sr["result"]["contents"][0]["text"])

                    # 3. Events list and poll dedupe
                    st, el = await rpc("events/list", {})
                    self.assertEqual(st, 200)
                    self.assertTrue(any(e["type"] == "school.missing_changed" for e in el["result"]["events"]))
                    st, ep1 = await rpc("events/poll", {"types": ["school.missing_changed"]})
                    self.assertEqual(st, 200)
                    ev1 = ep1["result"]["events"]
                    self.assertEqual(len(ev1), 1)
                    self.assertEqual(ev1[0]["type"], "school.missing_changed")
                    self.assertEqual(ev1[0]["data"]["student"], "Ammar")
                    cursor1 = ep1["result"]["cursor"]
                    st, ep2 = await rpc("events/poll", {"cursor": cursor1, "types": ["school.missing_changed"]})
                    self.assertEqual(st, 200)
                    self.assertEqual(ep2["result"]["events"], [])

                    # 4. MCP Apps: get_school_summary carries _meta.ui.resourceUri and ui://madad/school serves escaped HTML
                    st, tl = await rpc("tools/list", {})
                    self.assertEqual(st, 200)
                    school_tool = next(t for t in tl["result"]["tools"] if t["name"] == "get_school_summary")
                    self.assertEqual(school_tool["_meta"]["ui"]["resourceUri"], "ui://madad/school")
                    self.assertIn("outputSchema", school_tool)
                    st, ui = await rpc("resources/read", {"uri": "ui://madad/school"}, name="ui://madad/school")
                    self.assertEqual(st, 200)
                    content = ui["result"]["contents"][0]
                    self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
                    self.assertIn("Worksheet &lt;1&gt;", content["text"])
                    self.assertIn("default-src 'none'", content["text"])
            finally:
                for k, v in prev_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
