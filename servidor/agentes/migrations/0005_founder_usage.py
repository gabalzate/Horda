"""Una reserva del fondo de La Horda no puede contarse como cómputo donado."""
from django.db import migrations


def install(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            CREATE FUNCTION require_volunteer() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM investigacion_researchevent e
                    WHERE e.uid = NEW.reservation_id
                      AND coalesce(e.data->'founder', 'false'::jsonb) = 'false'::jsonb
                ) THEN RETURN NEW;
                END IF;
                RAISE EXCEPTION 'Se requiere una reserva voluntaria' USING ERRCODE = '23514';
            END;
            $$
        """)
        editor.execute("""CREATE TRIGGER require_volunteer BEFORE INSERT ON agentes_usagereport
                           FOR EACH ROW EXECUTE FUNCTION require_volunteer()""")
    elif editor.connection.vendor == "sqlite":
        editor.execute("""
            CREATE TRIGGER require_volunteer BEFORE INSERT ON agentes_usagereport
            WHEN NOT EXISTS (
                SELECT 1 FROM investigacion_researchevent e WHERE e.uid = NEW.reservation_id
                AND coalesce(json_type(e.data, '$.founder'), 'false') = 'false'
            )
            BEGIN SELECT RAISE(ABORT, 'Se requiere una reserva voluntaria'); END
        """)


def uninstall(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("DROP TRIGGER require_volunteer ON agentes_usagereport")
        editor.execute("DROP FUNCTION require_volunteer()")
    elif editor.connection.vendor == "sqlite":
        editor.execute("DROP TRIGGER require_volunteer")


class Migration(migrations.Migration):
    dependencies = [("agentes", "0004_founder_guard")]
    operations = [migrations.RunPython(install, uninstall)]
