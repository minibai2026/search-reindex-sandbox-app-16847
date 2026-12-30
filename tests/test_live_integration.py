"""Live integration checks against real Postgres, Redis and HTTP.

These checks run when REQUIRE_LIVE_INFRA=1 or PGHOST is present,
which is the case inside the compose verify service. They use the
native pg8000 and redis drivers plus urllib.request directly, so
they verify the real wire behaviour independently of the
application modules: table shapes and persisted row counts in
Postgres, key values, TTL and command counters in Redis, and
end-to-end reads and writes through the TCP HTTP service.

Without live environment variables the class skips, so a plain
offline unit run on a developer machine stays green. With
REQUIRE_LIVE_INFRA=1 a missing variable is a failure, never a
skip, so the compose path cannot silently degrade to offline.
"""
import json
import os
import unittest
import urllib.request

REQUIRE = os.environ.get("REQUIRE_LIVE_INFRA") == "1"
LIVE = REQUIRE or bool(os.environ.get("PGHOST"))
API_BASE = os.environ.get("API_BASE_URL", "http://api:8080")


def http_json(path, payload=None, timeout=15):
    url = API_BASE.rstrip("/") + path
    if payload is None:
        request = urllib.request.Request(url, method="GET")
    else:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, json.loads(
            response.read().decode("utf-8"))


@unittest.skipUnless(LIVE, "live infrastructure not configured")
class LiveIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if REQUIRE:
            for name in ("PGHOST", "REDIS_HOST", "API_BASE_URL"):
                if not os.environ.get(name):
                    raise AssertionError(
                        name + " is required when REQUIRE_LIVE_INFRA=1")
        status, cls.migrated = http_json("/migrate", {})
        assert status == 200, cls.migrated

    def pg_connection(self):
        import pg8000.dbapi

        return pg8000.dbapi.connect(
            host=os.environ["PGHOST"],
            port=int(os.environ.get("PGPORT", "5432")),
            database=os.environ.get("PGDATABASE", "search_reindex"),
            user=os.environ.get("PGUSER", "sandbox"),
            password=os.environ.get("PGPASSWORD", ""),
            timeout=10)

    def redis_client(self):
        import redis

        return redis.Redis(
            host=os.environ["REDIS_HOST"],
            port=int(os.environ.get("REDIS_PORT", "6379")),
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5)

    def test_health_probes_real_dependencies(self):
        status, payload = http_json("/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["postgres"]["configured"])
        self.assertTrue(payload["postgres"]["ok"])
        self.assertTrue(payload["redis"]["configured"])
        self.assertTrue(payload["redis"]["ok"])

    def test_migration_result_matches_contract(self):
        self.assertEqual(self.migrated["version"], 2)
        self.assertEqual(self.migrated["tokenizer"], "tok-v2")
        self.assertEqual(self.migrated["cache_namespace"], "v2")
        self.assertGreater(self.migrated["doc_count"], 0)
        self.assertTrue(self.migrated["persisted"]["persisted"])
        self.assertEqual(self.migrated["shadow"]["mismatch_count"], 0)
        self.assertTrue(self.migrated["shadow"]["ok"])
        self.assertEqual(self.migrated["state"]["serving_version"], 2)
        self.assertEqual(self.migrated["state"]["cache"], {})
        self.assertTrue(self.migrated["cache_key"].startswith("v2:"))

    def test_postgres_rows_and_table_shapes(self):
        connection = self.pg_connection()
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute("SELECT 1")
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = %s ORDER BY ordinal_position",
                ("documents",))
            columns = [row[0] for row in cursor.fetchall()]
            for expected in ("old_id", "new_id", "category",
                             "popularity", "deleted", "tokens",
                             "features"):
                self.assertIn(expected, columns)
            counts = {}
            for table in ("documents", "postings", "doc_values",
                          "feature_rows", "synonym_graph"):
                cursor.execute("SELECT count(*) FROM " + table)
                counts[table] = int(cursor.fetchone()[0])
            doc_count = self.migrated["doc_count"]
            self.assertEqual(counts["documents"], doc_count)
            self.assertEqual(counts["doc_values"], doc_count)
            self.assertEqual(counts["feature_rows"], doc_count)
            self.assertGreater(counts["postings"], doc_count)
            self.assertGreater(counts["synonym_graph"], 0)
            cursor.execute(
                "SELECT count(*) FROM segments"
                " WHERE index_version = %s", (2,))
            self.assertGreater(int(cursor.fetchone()[0]), 0)
            cursor.execute(
                "SELECT serving_version, index_checksum"
                " FROM alias_state WHERE alias_name = %s", ("search",))
            version, checksum = cursor.fetchone()
            self.assertEqual(version, 2)
            self.assertEqual(checksum, self.migrated["checksum"])
            cursor.execute(
                "SELECT min(new_id), max(new_id),"
                " count(DISTINCT new_id) FROM documents")
            low, high, distinct = cursor.fetchone()
            self.assertEqual(low, 0)
            self.assertEqual(high, doc_count - 1)
            self.assertEqual(distinct, doc_count)
            cursor.execute(
                "SELECT count(*) FROM documents WHERE deleted")
            self.assertEqual(int(cursor.fetchone()[0]), 0)
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()

    def test_redis_keys_ttl_and_command_growth(self):
        client = self.redis_client()
        try:
            self.assertTrue(client.ping())
            before = client.info("stats")["total_commands_processed"]
            status, payload = http_json("/search?q=car+road&k=5")
            self.assertEqual(status, 200)
            self.assertTrue(payload["cache_key"].startswith("v2:"))
            self.assertGreater(len(payload["hits"]), 0)
            key = "search:" + payload["cache_key"]
            raw = client.get(key)
            self.assertIsNotNone(raw)
            stored = json.loads(raw)
            self.assertEqual(stored["hits"], payload["hits"])
            ttl = client.ttl(key)
            self.assertGreater(ttl, 0)
            self.assertLessEqual(ttl, 300)
            members = client.smembers("search:v2:keys")
            self.assertIn(key, members)
            probe_key = "search:livecheck:probe"
            client.setex(probe_key, 30, "ok")
            self.assertEqual(client.get(probe_key), "ok")
            self.assertGreater(client.ttl(probe_key), 0)
            client.sadd("search:livecheck:keys", probe_key)
            self.assertIn(probe_key,
                          client.smembers("search:livecheck:keys"))
            self.assertEqual(client.delete(probe_key), 1)
            client.delete("search:livecheck:keys")
            after = client.info("stats")["total_commands_processed"]
            self.assertGreater(after, before)
        finally:
            client.close()

    def test_http_search_and_recommend_end_to_end(self):
        status, search = http_json("/search?q=autos+road&k=5")
        self.assertEqual(status, 200)
        self.assertEqual(search["cache_key"], "v2:car road")
        hits = search["hits"]
        self.assertGreater(len(hits), 0)
        scores = [hit["score"] for hit in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(score > 0 for score in scores))
        status, again = http_json("/search?q=car+car+road&k=5")
        self.assertEqual(status, 200)
        self.assertEqual(again["hits"], hits)
        status, recommend = http_json("/recommend?seed=0&k=5")
        self.assertEqual(status, 200)
        self.assertGreater(len(recommend["hits"]), 0)
        self.assertNotIn(0, [hit["doc_id"]
                              for hit in recommend["hits"]])
        status, stats = http_json("/stats")
        self.assertEqual(status, 200)
        self.assertEqual(stats["version"], 2)
        self.assertEqual(stats["stats"]["doc_count"],
                         self.migrated["doc_count"])
        self.assertEqual(
            stats["postgres_counts"]["counts"]["documents"],
            self.migrated["doc_count"])

    def test_http_summary_lists_every_module(self):
        status, summary = http_json("/summary")
        self.assertEqual(status, 200)
        for module in ("db_client", "cache_client", "http_service",
                       "migrate", "tokenizer", "storage_adapter"):
            self.assertIn(module, summary["modules"])
        routes = {(route["method"], route["path"])
                  for route in summary["probe"]["http_routes"]}
        self.assertIn(("GET", "/health"), routes)
        self.assertIn(("POST", "/migrate"), routes)


if __name__ == "__main__":
    unittest.main()
