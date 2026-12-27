"""Conservar el comprobante y admitir una sola finalización de una reserva."""

from django.db import migrations


# Fuera de una reserva solo se admite tomar la tarea. Dentro de ella se
# puede confirmar el resultado o adquirir otra reserva al vencer la actual.
VALID_TRANSITION = """
    OLD.result IS NULL AND NEW.task_id = OLD.task_id AND NEW.receipt_id = OLD.receipt_id
    AND NEW.lease_id IS NOT NULL AND (
        (NEW.result IS NULL AND (OLD.lease_id IS NULL OR
            (NEW.lease_id <> OLD.lease_id AND NEW.claimed_at >= OLD.expires_at)))
        OR (NEW.result IS NOT NULL AND NEW.lease_id = OLD.lease_id
            AND NEW.worker_id = OLD.worker_id AND NEW.claimed_at = OLD.claimed_at
            AND NEW.expires_at = OLD.expires_at)
    )
"""


def install(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"""
            CREATE FUNCTION guard_queue() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_TABLE_NAME = 'investigacion_task' THEN
                    IF TG_OP = 'INSERT' AND NEW.lease_id IS NULL THEN
                        RETURN NEW;
                    ELSIF TG_OP = 'UPDATE' AND ({VALID_TRANSITION}) THEN
                        RETURN NEW;
                    END IF;
                END IF;
                RAISE EXCEPTION 'Registro de cola protegido' USING ERRCODE = '23514';
            END;
            $$
        """)
        for table, actions in (("delivery", "UPDATE OR DELETE"), ("task", "INSERT OR UPDATE OR DELETE")):
            editor.execute(f"""
                CREATE TRIGGER queue_guard BEFORE {actions} ON investigacion_{table}
                FOR EACH ROW EXECUTE FUNCTION guard_queue()
            """)
    elif editor.connection.vendor == "sqlite":
        # También rechazar INSERT OR REPLACE por llave, fila o referencia.
        for table, duplicate in (
            ("delivery", "delivery_id = NEW.delivery_id OR receipt_id = NEW.receipt_id"),
            ("task", "task_id = NEW.task_id OR receipt_id = NEW.receipt_id"),
        ):
            insert = f"EXISTS (SELECT 1 FROM investigacion_{table} WHERE rowid = NEW.rowid OR {duplicate})"
            if table == "task":
                insert += " OR NEW.lease_id IS NOT NULL"
            update = f"({VALID_TRANSITION}) IS NOT TRUE" if table == "task" else "TRUE"
            for action, reject in (("INSERT", insert), ("UPDATE", update), ("DELETE", "TRUE")):
                editor.execute(f"""
                    CREATE TRIGGER queue_guard_{table}_{action} BEFORE {action} ON investigacion_{table}
                    FOR EACH ROW WHEN {reject}
                    BEGIN SELECT RAISE(ABORT, 'Registro de cola protegido'); END
                """)
    else:
        raise NotImplementedError(editor.connection.vendor)


def uninstall(apps, editor):
    if editor.connection.vendor == "postgresql":
        for table in ("delivery", "task"):
            editor.execute(f"DROP TRIGGER queue_guard ON investigacion_{table}")
        editor.execute("DROP FUNCTION guard_queue()")
    else:
        for table in ("delivery", "task"):
            for action in ("INSERT", "UPDATE", "DELETE"):
                editor.execute(f"DROP TRIGGER queue_guard_{table}_{action}")


class Migration(migrations.Migration):
    dependencies = [("investigacion", "0001_initial")]
    operations = [migrations.RunPython(install, uninstall)]
