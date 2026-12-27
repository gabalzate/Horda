"""T005. Restauración física de un clúster local cerrado de La Horda."""

from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from herramientas import postgresql as pg
from kit.nucleo.envios import delivery_digest
from pruebas.relevo import DELIVERY, EVIDENCE, QUESTION, SOURCE
from pruebas.restauracion import linked_inventory

SECOND_SOURCE = b"Segunda version ficticia del mismo artefacto."


@unittest.skipUnless(find_spec("django") and find_spec("psycopg"), "Faltan Django o psycopg")
class PostgresRecoveryTests(unittest.TestCase):
    def single(self, home, sql):
        data = home / "datos"
        result = subprocess.run(
            ["postgres", "--single", "-D", data, "postgres"], cwd=home,
            input=sql.strip() + "\n", text=True, capture_output=True, timeout=30,
            env={"PATH": os.defpath, "HOME": str(home), "LC_ALL": "C"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ERROR:", result.stderr)
        self.assertFalse((data / "postmaster.pid").exists())
        return result.stdout

    def populate(self, root, *, mixed=False, second_evidence=False):
        from psycopg.sql import Literal

        if second_evidence and not mixed:
            raise ValueError("La segunda versión requiere el evento de D2")
        cluster = pg.Cluster(root)
        try:
            pg.require("postgres")
            cluster.prepare()
        except pg.Unavailable as exc:
            self.skipTest(str(exc))
        ddl = subprocess.run(
            [sys.executable, "-B", "-m", "pruebas.test_storage_postgres", root, "with-bindings"],
            cwd=pg.ROOT, env={"PATH": os.defpath}, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(ddl.returncode, 0, ddl.stderr)
        files = cluster.home / "files"
        files.mkdir(mode=0o700)
        digest = sha256(SOURCE).hexdigest()
        path = files / digest
        path.write_bytes(SOURCE)
        path.chmod(0o600)

        def insert(table, fields):
            values = ",".join(Literal(value).as_string() for value in fields.values())
            return f"INSERT INTO {table} ({','.join(fields)}) VALUES ({values});"

        receipt = "11111111-1111-1111-1111-111111111111"
        task = "22222222-2222-2222-2222-222222222222"
        evidence = dict(EVIDENCE, event_id=QUESTION["event_id"], digest=digest, size=len(SOURCE))
        delivery = dict(DELIVERY, receipt_id=receipt)
        pending = dict(task_id=task, receipt_id=receipt)
        statements = [
            "BEGIN;", ddl.stdout,
            insert("telemetria_questionevent", QUESTION),
            insert("conocimiento_evidence", evidence),
            insert("investigacion_delivery", delivery),
            insert("investigacion_task", pending),
        ]
        if mixed:
            receipt2 = "33333333-3333-3333-3333-333333333333"
            task2 = "44444444-4444-4444-4444-444444444444"
            second = dict(delivery, receipt_id=receipt2, delivery_id="D2", event_id="E2",
                          agent_id="Sol", content="Otro cálculo ficticio", tokens=200)
            statements.extend([
                insert("telemetria_questionevent", dict(QUESTION, project_id="02", event_id="E2")),
                insert("investigacion_delivery", second),
                insert("investigacion_task", dict(task_id=task2, receipt_id=receipt2)),
            ])
            if second_evidence:
                second_digest = sha256(SECOND_SOURCE).hexdigest()
                second_path = files / second_digest
                second_path.write_bytes(SECOND_SOURCE)
                second_path.chmod(0o600)
                second_version = evidence["version"] + 1
                statements.append(insert("conocimiento_evidence", dict(
                    evidence, event_id="E2", version=second_version,
                    digest=second_digest, size=len(SECOND_SOURCE))))
            # El identificador de tarea del kit se repite en las dos P17.
            for item, project, session, saved in ((delivery, "01", "S1", True), (second, "02", "S2", False)):
                binding = {k: item[k] for k in ("agent_id", "delivery_id", "event_id", "receipt_id")}
                body = dict(project_id=project, question_id="P17", session_id=session,
                            delivery_id=item["delivery_id"], text=item["content"], source_ids=[],
                            reservation_id="reserva-" + session, task_id="T1", task_version="t1",
                            target_version="V1", contribution_id="aporte", contribution_version="a1",
                            run_id="ejecucion")
                statements.append(insert("agentes_deliverybinding", dict(
                    binding, task_id="T1", session_id=session, acknowledged=saved,
                    delivery_sha256=delivery_digest(body))))
        self.single(cluster.home, "\n".join([*statements, "COMMIT;"]))
        if mixed:
            self.complete(cluster.home, task)
        return cluster.home

    def complete(self, home, task, *, rollback_claim=False):
        from psycopg.sql import Literal

        # Reproducir las dos transiciones admitidas por guard_queue en monousuario.
        uid = Literal(task).as_string()
        claim = ("BEGIN;\n"
                 "UPDATE investigacion_task SET worker_id='trabajador', lease_id=gen_random_uuid(), "
                 "claimed_at=now(), expires_at=now()+interval '1 minute' "
                 f"WHERE task_id={uid} AND result IS NULL")
        if rollback_claim:
            out = self.single(home, claim + " RETURNING task_id AS taken, "
                              "(worker_id='trabajador' AND lease_id IS NOT NULL AND claimed_at IS NOT NULL "
                              "AND expires_at > claimed_at AND result IS NULL) AS valid;\nROLLBACK;")
            self.assertEqual(re.findall(r'taken = "([^"]+)"', out), [task])
            self.assertIn('valid = "t"', out)
            return
        self.single(home, claim + ";\n"
                    "UPDATE investigacion_task t SET result=d.content, completed_at=now() "
                    "FROM investigacion_delivery d WHERE t.receipt_id=d.receipt_id "
                    f"AND t.task_id={uid} AND t.result IS NULL;\nCOMMIT;")

    def acknowledge_second(self, home):
        self.single(home, "UPDATE agentes_deliverybinding SET acknowledged = true "
                    "WHERE delivery_id = 'D2' AND agent_id = 'Sol' AND event_id = 'E2' AND NOT acknowledged;")

    def rows(self, home):
        # Conservar también fechas y todos los campos de las filas enlazadas.
        sql = """
            SELECT encode(convert_to(json_build_object(
              'events', (SELECT json_agg(q ORDER BY event_id) FROM telemetria_questionevent q),
              'evidence', (SELECT json_agg(e ORDER BY artifact_id, version) FROM conocimiento_evidence e),
              'deliveries', (SELECT json_agg(d ORDER BY receipt_id) FROM investigacion_delivery d),
              'bindings', (SELECT json_agg(b ORDER BY delivery_id) FROM agentes_deliverybinding b),
              'tasks', (SELECT json_agg(t ORDER BY task_id) FROM investigacion_task t)
            )::text, 'UTF8'),'hex') AS inventory
        """
        out = self.single(home, " ".join(sql.split()))
        records = re.findall(r'inventory = "([0-9a-f]+)"', out)
        self.assertEqual(len(records), 1, out)
        row = json.loads(bytes.fromhex(records[0]))
        for binding in row["bindings"] or ():
            delivery, = (d for d in row["deliveries"] if d["receipt_id"] == binding["receipt_id"])
            for field in ("delivery_id", "agent_id", "event_id"):
                self.assertEqual(binding[field], delivery[field])
        row.update(linked_inventory(home / "files", row["events"], row["evidence"], row["deliveries"], row["tasks"]))
        return row

    def inventory(self, home):
        row = self.rows(home)
        for key, expected in (("events", QUESTION), ("evidence", EVIDENCE), ("deliveries", DELIVERY)):
            record, = row[key]
            self.assertEqual({k: record[k] for k in expected}, expected)
        task, = row["tasks"]
        self.assertEqual(row["pendientes"], [task["task_id"]])
        for key in ("result", "completed_at", "worker_id", "lease_id", "claimed_at", "expires_at"):
            self.assertIsNone(task[key])
        files = home / "files"
        digest = sha256(SOURCE).hexdigest()
        self.assertEqual(list(files.iterdir()), [files / digest])
        content = (files / digest).read_bytes()
        self.assertEqual(content, SOURCE)
        self.assertEqual((sha256(content).hexdigest(), len(content)),
                         (row["evidence"][0]["digest"], row["evidence"][0]["size"]))
        return row

    def test_inventory_checks_files(self):
        with TemporaryDirectory(prefix="inventario-pg-") as tmp:
            home = self.populate(Path(tmp))
            files = home / "files"
            path = files / sha256(SOURCE).hexdigest()
            self.assertEqual(self.inventory(home)["archivos"], {path.name: len(SOURCE)})
            path.write_bytes(b"x" * len(SOURCE))
            with self.assertRaisesRegex(ValueError, "Huella"):
                self.inventory(home)
            path.unlink()
            with self.assertRaisesRegex(ValueError, "almacén"):
                self.inventory(home)
            path.write_bytes(SOURCE)
            (files / sha256(b"ajeno").hexdigest()).write_bytes(b"ajeno")
            with self.assertRaisesRegex(ValueError, "almacén"):
                self.inventory(home)

    def fingerprints(self, home):
        # Solo se comparan directorios cerrados, antes de arrancar el destino.
        manifest = {}
        for path in home.rglob("*"):
            self.assertFalse(path.is_symlink())
            if path.is_file():
                self.assertEqual(path.stat().st_nlink, 1)
                manifest[path.relative_to(home)] = sha256(path.read_bytes()).hexdigest()
        return manifest

    def test_cold_restore_without_source(self):
        with TemporaryDirectory(prefix="restauracion-pg-") as tmp:
            destination = Path(tmp) / "destino"
            with TemporaryDirectory(dir=tmp) as media:
                backup = Path(media) / "copia"
                with TemporaryDirectory(dir=tmp) as origin:
                    source = self.populate(Path(origin))
                    original = self.inventory(source)
                    hashes = self.fingerprints(source)
                    shutil.copytree(source, backup)
                self.assertFalse(source.exists())
                self.assertEqual(self.fingerprints(backup), hashes)
                shutil.copytree(backup, destination)
            self.assertFalse(backup.exists())
            self.assertEqual(self.fingerprints(destination), hashes)
            self.assertEqual(self.inventory(destination), original)

    def test_cold_restore_requires_unused_evidence_version(self):
        with TemporaryDirectory(prefix="restauracion-pg-versiones-") as tmp:
            backup, destination = Path(tmp) / "copia", Path(tmp) / "destino"
            with TemporaryDirectory(dir=tmp) as origin:
                source = self.populate(Path(origin), mixed=True, second_evidence=True)
                before = self.rows(source)
                first, second = before["evidence"]
                self.assertEqual(first["artifact_id"], second["artifact_id"])
                self.assertNotEqual(first["version"], second["version"])
                self.assertEqual({first["event_id"], second["event_id"]}, {QUESTION["event_id"], "E2"})
                delivery, = (d for d in before["deliveries"] if d["delivery_id"] == "D1")
                self.assertEqual(delivery["event_id"], QUESTION["event_id"])
                unused, = (e for e in before["evidence"] if e["event_id"] != delivery["event_id"])
                self.assertEqual(unused["digest"], sha256(SECOND_SOURCE).hexdigest())
                hashes = self.fingerprints(source)
                shutil.copytree(source, backup)
            self.assertFalse(source.exists())
            shutil.copytree(backup, destination)
            self.assertEqual(self.fingerprints(destination), hashes)
            self.assertEqual(self.rows(destination), before)
            (destination / "files" / unused["digest"]).unlink()
            with self.assertRaisesRegex(ValueError, "almacén"):
                self.rows(destination)
            self.assertEqual(self.fingerprints(backup), hashes)

    def test_pending_and_confirmed_survive_restore(self):
        with TemporaryDirectory(prefix="restauracion-pg-mixta-") as tmp:
            backup, destination = Path(tmp) / "copia", Path(tmp) / "destino"
            with TemporaryDirectory(dir=tmp) as origin:
                source = self.populate(Path(origin), mixed=True)
                before = self.rows(source)
                self.assertEqual([d["delivery_id"] for d in before["deliveries"]], ["D1", "D2"])
                projects = {q["event_id"]: q["project_id"] for q in before["events"]}
                self.assertEqual([(projects[b["event_id"]], b["agent_id"], b["session_id"],
                                   b["delivery_id"], b["task_id"], b["acknowledged"]) for b in before["bindings"]],
                                 [("01", "Vega", "S1", "D1", "T1", True),
                                  ("02", "Sol", "S2", "D2", "T1", False)])
                confirmed, pending = before["tasks"]
                self.assertEqual(confirmed["result"], DELIVERY["content"])
                self.assertEqual(before["pendientes"], [pending["task_id"]])
                hashes = self.fingerprints(source)
                shutil.copytree(source, backup)
            self.assertFalse(source.exists())
            shutil.copytree(backup, destination)
            self.assertEqual(self.fingerprints(destination), hashes)
            self.assertEqual(self.rows(destination), before)
            # El acuse y la finalización del cálculo son dos transiciones distintas.
            self.acknowledge_second(destination)
            first, second = before["bindings"]
            saved = dict(before, bindings=[first, dict(second, acknowledged=True)])
            self.assertEqual(self.rows(destination), saved)
            # Restaurar de nuevo entre el acuse de D2 y su cálculo.
            acknowledged = self.fingerprints(destination)
            restored = Path(tmp) / "destino-acuse"
            with TemporaryDirectory(dir=tmp) as media:
                second_backup = Path(media) / "copia-acuse"
                shutil.copytree(destination, second_backup)
                shutil.rmtree(destination)
                shutil.copytree(second_backup, restored)
            self.assertEqual(self.fingerprints(restored), acknowledged)
            self.assertEqual(self.rows(restored), saved)
            self.assertIsNone(pending["result"])
            self.complete(restored, pending["task_id"], rollback_claim=True)
            self.assertEqual(self.rows(restored), saved)
            self.complete(restored, pending["task_id"])
            after = self.rows(restored)
            self.assertEqual(after["pendientes"], [])
            self.assertEqual(after["tasks"][0], confirmed)
            self.assertEqual(after["tasks"][1]["result"], "Otro cálculo ficticio")
            for field in ("worker_id", "lease_id", "claimed_at", "expires_at", "completed_at"):
                self.assertIsNotNone(after["tasks"][1][field])
            self.assertEqual(after["bindings"], saved["bindings"])
            self.complete(restored, pending["task_id"])
            self.assertEqual(self.rows(restored), after)
            for field in ("deliveries", "events", "evidence", "enlaces", "archivos"):
                self.assertEqual(after[field], before[field])
            self.assertEqual(self.fingerprints(backup), hashes)

    def test_completed_before_ack_survives_restore(self):
        with TemporaryDirectory(prefix="restauracion-pg-acuse-tardio-") as tmp:
            backup, destination = Path(tmp) / "copia", Path(tmp) / "destino"
            with TemporaryDirectory(dir=tmp) as origin:
                source = self.populate(Path(origin), mixed=True)
                initial = self.rows(source)
                pending, = initial["pendientes"]
                self.complete(source, pending)
                before = self.rows(source)
                self.assertEqual(before["pendientes"], [])
                self.assertEqual([b["acknowledged"] for b in before["bindings"]], [True, False])
                self.assertEqual([t["result"] for t in before["tasks"]],
                                 [DELIVERY["content"], "Otro cálculo ficticio"])
                self.assertEqual(before["tasks"][0], initial["tasks"][0])
                hashes = self.fingerprints(source)
                shutil.copytree(source, backup)
            self.assertFalse(source.exists())
            shutil.copytree(backup, destination)
            self.assertEqual(self.fingerprints(destination), hashes)
            restored = self.rows(destination)
            self.assertEqual(restored, before)
            self.acknowledge_second(destination)
            first, second = restored["bindings"]
            self.assertEqual(self.rows(destination), dict(restored, bindings=[first, dict(second, acknowledged=True)]))
            self.assertEqual(self.fingerprints(backup), hashes)

    def test_interrupted_copy_is_not_valid(self):
        with TemporaryDirectory(prefix="restauracion-pg-") as tmp:
            destination = Path(tmp) / "destino"
            with TemporaryDirectory(dir=tmp) as origin:
                source = self.populate(Path(origin))
                hashes = self.fingerprints(source)
                # El clúster cerrado llegó al destino, pero se interrumpió la copia del almacén.
                shutil.copytree(source / "datos", destination / "datos")
                self.assertNotEqual(self.fingerprints(destination), hashes)
                with self.assertRaisesRegex(ValueError, "almacén"):
                    self.inventory(destination)
                with self.assertRaises(FileExistsError):
                    shutil.copytree(source, destination)
                self.assertFalse((destination / "files").exists())
                self.assertEqual(self.fingerprints(source), hashes)

    def reject_cluster(self, cluster, message):
        before = self.fingerprints(cluster.home)
        with patch.object(cluster, "_run") as run:
            for action in (cluster.connection, cluster.prepare, cluster.stop):
                with self.subTest(action=action.__name__), self.assertRaisesRegex(RuntimeError, message):
                    action()
                run.assert_not_called()
        self.assertEqual(self.fingerprints(cluster.home), before)

    def test_restored_copy_identity_is_rejected(self):
        with TemporaryDirectory(prefix="restauracion-pg-identidad-") as tmp:
            backup = Path(tmp) / "copia"
            destination = Path(tmp) / "destino"
            with TemporaryDirectory(dir=tmp) as origin:
                source = self.populate(Path(origin))
                original = self.inventory(source)
                hashes = self.fingerprints(source)
                shutil.copytree(source, backup)
            self.assertFalse(source.exists())

            # Corte tras copiar datos y marca, antes del almacén de evidencias.
            shutil.copytree(backup, pg.Cluster(destination).home, ignore=shutil.ignore_patterns("files"))
            restored = pg.Cluster(destination)
            self.assertFalse((restored.home / "files").exists())
            self.assertEqual(restored.marker.read_bytes(), (backup / "datos/la-horda").read_bytes())
            self.reject_cluster(restored, "esta copia")
            shutil.copytree(backup / "files", restored.home / "files")
            self.assertEqual(self.fingerprints(restored.home), hashes)
            self.reject_cluster(restored, "esta copia")
            # La lectura en frío comprueba los datos sin adoptar el clúster.
            self.assertEqual(self.inventory(restored.home), original)
            self.assertEqual(self.fingerprints(backup), hashes)

    def test_recovered_store_requires_own_path_marker_and_owner(self):
        with TemporaryDirectory(prefix="restauracion-pg-titular-") as tmp:
            root = Path(tmp)
            cluster = pg.Cluster(root)
            home = self.populate(root)
            original = self.inventory(home)
            backup = root / "copia"
            hashes = self.fingerprints(home)
            shutil.copytree(home, backup)
            params = cluster.connection()
            # Recuperar solo el almacén mantiene intactos ambos inodos de la marca.
            (home / "files").rename(root / "interrumpido")
            shutil.copytree(backup / "files", home / "files")
            self.assertEqual(self.fingerprints(home), hashes)
            self.assertEqual(cluster.prepare(), params)

            other = pg.Cluster(root / "otra")
            other.home.parent.mkdir()
            home.rename(other.home)
            self.reject_cluster(other, "esta copia")
            other.home.rename(home)
            self.assertEqual(cluster.connection(), params)

            # Una marca válida de otra base también debe rechazarse en la ruta propia.
            other_params = other.prepare()
            marker = cluster.marker.read_bytes()
            cluster.marker.write_bytes(other.marker.read_bytes())
            self.reject_cluster(cluster, "esta copia")
            cluster.marker.write_bytes(marker)
            self.assertEqual(cluster.connection(), params)
            self.assertEqual(other.connection(), other_params)

            lstat = Path.lstat
            for directory in (home, cluster.data):
                def foreign_owner(path):
                    info = lstat(path)
                    if path != directory:
                        return info
                    fields = list(info)
                    fields[stat.ST_UID] += 1
                    return os.stat_result(fields)

                with self.subTest(directory=directory), patch.object(Path, "lstat", foreign_owner):
                    self.reject_cluster(cluster, "directorio propio")
                self.assertEqual(cluster.connection(), params)
            self.assertEqual(self.fingerprints(home), hashes)
            self.assertEqual(self.inventory(home), original)
            self.assertEqual(self.fingerprints(backup), hashes)
