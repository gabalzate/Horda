"""Protección de registros históricos. Conservar v1 para las migraciones publicadas."""


def append_only_v1(editor, *, table, stamp, unique, valid_sqlite="TRUE", valid_postgres="TRUE"):
    """Los nombres y condiciones son constantes de las migraciones, nunca datos del cliente."""
    name = f"protect_{table}"
    if editor.connection.vendor == "postgresql":
        editor.execute(f"""
            CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'INSERT' AND NEW.{stamp} = statement_timestamp()
                    AND ({valid_postgres}) THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'Registro histórico protegido' USING ERRCODE = '23514';
            END;
            $$
        """)
        editor.execute(f"""
            CREATE TRIGGER {name} BEFORE INSERT OR UPDATE OR DELETE
            ON {table} FOR EACH ROW EXECUTE FUNCTION {name}()
        """)
    elif editor.connection.vendor == "sqlite":
        conflicts = ["rowid = NEW.rowid"]
        for fields in unique:
            conflicts.append("(" + " AND ".join(f"{f} = NEW.{f}" for f in fields) + ")")
        invalid = f"""
            NEW.{stamp} IS NOT strftime('%Y-%m-%d %H:%M:%f', 'now')
            OR EXISTS (SELECT 1 FROM {table} WHERE {" OR ".join(conflicts)})
            OR ({valid_sqlite}) IS NOT TRUE
        """
        for action, reject in (("INSERT", invalid), ("UPDATE", "TRUE"), ("DELETE", "TRUE")):
            editor.execute(f"""
                CREATE TRIGGER {name}_{action} BEFORE {action} ON {table}
                FOR EACH ROW WHEN {reject}
                BEGIN SELECT RAISE(ABORT, 'Registro histórico protegido'); END
            """, params=None)
    else:
        raise NotImplementedError(editor.connection.vendor)


def remove_guard_v1(editor, table):
    name = f"protect_{table}"
    if editor.connection.vendor == "postgresql":
        editor.execute(f"DROP TRIGGER {name} ON {table}")
        editor.execute(f"DROP FUNCTION {name}()")
    else:
        for action in ("INSERT", "UPDATE", "DELETE"):
            editor.execute(f"DROP TRIGGER {name}_{action}")
