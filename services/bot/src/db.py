"""
Schema SQLite + helpers de CRUD (Decisao 13 do DESIGN).

Convencoes:
- Soft delete: status = 'cancelado'. Nada eh deletado fisicamente.
- Datas armazenadas como TEXT ISO 8601 (sqlite3 parseia automaticamente
  com detect_types=PARSE_DECLTYPES).
- Indices criados pra queries mais comuns.

Uso CLI:
    python config.py    # mostra paths
    python db.py        # init schema + lista contagem das tabelas

Uso de codigo:
    from db import init_db, connect, insert_event
    init_db()
    with connect() as conn:
        eid = insert_event(conn, "consulta dr matheus", datetime(...))
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

import config


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS events (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  descricao        TEXT NOT NULL,
  data_hora_evento TEXT NOT NULL,
  criado_em        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  status           TEXT NOT NULL DEFAULT 'ativo'
                    CHECK (status IN ('ativo','cancelado','concluido'))
);
CREATE INDEX IF NOT EXISTS idx_events_status ON events(status);
CREATE INDEX IF NOT EXISTS idx_events_data   ON events(data_hora_evento);

CREATE TABLE IF NOT EXISTS reminders (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id          INTEGER NOT NULL REFERENCES events(id),
  data_hora_disparo TEXT NOT NULL,
  antecedencia      TEXT NOT NULL,
  status            TEXT NOT NULL DEFAULT 'pendente'
                     CHECK (status IN ('pendente','respondido','cancelado','falhou'))
);
CREATE INDEX IF NOT EXISTS idx_reminders_status  ON reminders(status);
CREATE INDEX IF NOT EXISTS idx_reminders_disparo ON reminders(data_hora_disparo);
CREATE INDEX IF NOT EXISTS idx_reminders_event   ON reminders(event_id);

CREATE TABLE IF NOT EXISTS call_attempts (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  reminder_id         INTEGER NOT NULL REFERENCES reminders(id),
  tentativa_num       INTEGER NOT NULL,
  iniciada_em         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  atendida            INTEGER NOT NULL DEFAULT 0,
  audio_resposta_path TEXT,
  transcricao         TEXT,
  canal               TEXT NOT NULL CHECK (canal IN ('asterisk','telegram'))
);
CREATE INDEX IF NOT EXISTS idx_call_attempts_reminder ON call_attempts(reminder_id);

CREATE TABLE IF NOT EXISTS responses (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  reminder_id      INTEGER NOT NULL REFERENCES reminders(id),
  texto_transcrito TEXT NOT NULL,
  intencao_claude  TEXT NOT NULL
                    CHECK (intencao_claude IN ('confirma','cancela','reagenda','outro')),
  acao_aplicada    INTEGER NOT NULL DEFAULT 0,
  respondida_em    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_responses_reminder ON responses(reminder_id);
"""


# -----------------------------------------------------------------------------
# Bootstrap
# -----------------------------------------------------------------------------
def init_db(db_path: Optional[Path] = None) -> None:
    """Cria tabelas e indices se ainda nao existirem. Idempotente."""
    db_path = db_path or config.DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


@contextmanager
def connect(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """Context manager que retorna conexao com Row factory e FK habilitadas.

    Commit automatico no fim do `with` se nao houver excecao.
    Rollback automatico em caso de excecao.
    """
    db_path = db_path or config.DB_PATH
    conn = sqlite3.connect(
        str(db_path),
        detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -----------------------------------------------------------------------------
# Events
# -----------------------------------------------------------------------------
def insert_event(
    conn: sqlite3.Connection, descricao: str, data_hora_evento: datetime
) -> int:
    cur = conn.execute(
        "INSERT INTO events (descricao, data_hora_evento) VALUES (?, ?)",
        (descricao, data_hora_evento.isoformat()),
    )
    return int(cur.lastrowid)


def get_event(conn: sqlite3.Connection, event_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM events WHERE id = ?", (event_id,)
    ).fetchone()


def cancel_event(conn: sqlite3.Connection, event_id: int) -> None:
    """Soft delete: marca event como cancelado + reminders pendentes idem."""
    conn.execute(
        "UPDATE events SET status = 'cancelado' WHERE id = ?", (event_id,)
    )
    conn.execute(
        "UPDATE reminders SET status = 'cancelado' "
        "WHERE event_id = ? AND status = 'pendente'",
        (event_id,),
    )


def reschedule_event(
    conn: sqlite3.Connection, event_id: int, nova_data_hora: datetime
) -> None:
    conn.execute(
        "UPDATE events SET data_hora_evento = ? WHERE id = ?",
        (nova_data_hora.isoformat(), event_id),
    )


# -----------------------------------------------------------------------------
# Reminders
# -----------------------------------------------------------------------------
def insert_reminder(
    conn: sqlite3.Connection,
    event_id: int,
    data_hora_disparo: datetime,
    antecedencia: str,
) -> int:
    cur = conn.execute(
        "INSERT INTO reminders (event_id, data_hora_disparo, antecedencia) "
        "VALUES (?, ?, ?)",
        (event_id, data_hora_disparo.isoformat(), antecedencia),
    )
    return int(cur.lastrowid)


def get_reminder(
    conn: sqlite3.Connection, reminder_id: int
) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT r.*, e.descricao AS evento_descricao, "
        "       e.data_hora_evento AS evento_data_hora, e.status AS evento_status "
        "FROM reminders r JOIN events e ON r.event_id = e.id "
        "WHERE r.id = ?",
        (reminder_id,),
    ).fetchone()


def list_pending_reminders(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT r.*, e.descricao AS evento_descricao, "
            "       e.data_hora_evento AS evento_data_hora "
            "FROM reminders r JOIN events e ON r.event_id = e.id "
            "WHERE r.status = 'pendente' AND e.status = 'ativo' "
            "ORDER BY r.data_hora_disparo"
        ).fetchall()
    )


def mark_reminder_status(
    conn: sqlite3.Connection, reminder_id: int, status: str
) -> None:
    conn.execute(
        "UPDATE reminders SET status = ? WHERE id = ?", (status, reminder_id)
    )


# -----------------------------------------------------------------------------
# Call attempts
# -----------------------------------------------------------------------------
def insert_call_attempt(
    conn: sqlite3.Connection,
    reminder_id: int,
    tentativa_num: int,
    canal: str,
    atendida: bool = False,
    audio_resposta_path: Optional[str] = None,
    transcricao: Optional[str] = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO call_attempts "
        "(reminder_id, tentativa_num, atendida, audio_resposta_path, transcricao, canal) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            reminder_id,
            tentativa_num,
            int(atendida),
            audio_resposta_path,
            transcricao,
            canal,
        ),
    )
    return int(cur.lastrowid)


def update_call_attempt(
    conn: sqlite3.Connection,
    attempt_id: int,
    atendida: Optional[bool] = None,
    audio_resposta_path: Optional[str] = None,
    transcricao: Optional[str] = None,
) -> None:
    fields, values = [], []
    if atendida is not None:
        fields.append("atendida = ?")
        values.append(int(atendida))
    if audio_resposta_path is not None:
        fields.append("audio_resposta_path = ?")
        values.append(audio_resposta_path)
    if transcricao is not None:
        fields.append("transcricao = ?")
        values.append(transcricao)
    if not fields:
        return
    values.append(attempt_id)
    conn.execute(
        f"UPDATE call_attempts SET {', '.join(fields)} WHERE id = ?", values
    )


def count_attempts(conn: sqlite3.Connection, reminder_id: int) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM call_attempts WHERE reminder_id = ?",
            (reminder_id,),
        ).fetchone()[0]
    )


# -----------------------------------------------------------------------------
# Responses
# -----------------------------------------------------------------------------
def insert_response(
    conn: sqlite3.Connection,
    reminder_id: int,
    texto_transcrito: str,
    intencao_claude: str,
    acao_aplicada: bool = False,
) -> int:
    cur = conn.execute(
        "INSERT INTO responses "
        "(reminder_id, texto_transcrito, intencao_claude, acao_aplicada) "
        "VALUES (?, ?, ?, ?)",
        (reminder_id, texto_transcrito, intencao_claude, int(acao_aplicada)),
    )
    return int(cur.lastrowid)


def mark_response_applied(conn: sqlite3.Connection, response_id: int) -> None:
    conn.execute(
        "UPDATE responses SET acao_aplicada = 1 WHERE id = ?", (response_id,)
    )


# -----------------------------------------------------------------------------
# Sumario terminal de um reminder (pra log estruturado de "reminder_closed")
# -----------------------------------------------------------------------------
def reminder_summary(conn: sqlite3.Connection, reminder_id: int) -> dict:
    """Coleta um snapshot completo do lembrete pra log de fechamento.

    Inclui: dados do event, status final do reminder, todas as tentativas,
    transcricoes e intencao final. Usado pelo evento `reminder_closed` que
    eh um marco terminal no Splunk.
    """
    r = conn.execute(
        "SELECT r.*, e.descricao AS evento_descricao, "
        "       e.data_hora_evento AS evento_data_hora, "
        "       e.status AS evento_status, e.criado_em AS evento_criado_em "
        "FROM reminders r JOIN events e ON r.event_id = e.id "
        "WHERE r.id = ?",
        (reminder_id,),
    ).fetchone()
    if not r:
        return {"reminder_id": reminder_id, "found": False}

    attempts = list(conn.execute(
        "SELECT id, tentativa_num, iniciada_em, atendida, canal, "
        "       audio_resposta_path, transcricao "
        "FROM call_attempts WHERE reminder_id = ? "
        "ORDER BY tentativa_num",
        (reminder_id,),
    ).fetchall())

    responses = list(conn.execute(
        "SELECT id, texto_transcrito, intencao_claude, acao_aplicada, respondida_em "
        "FROM responses WHERE reminder_id = ? "
        "ORDER BY id",
        (reminder_id,),
    ).fetchall())

    last_resp = responses[-1] if responses else None
    return {
        "reminder_id": reminder_id,
        "event_id": r["event_id"],
        "evento_descricao": r["evento_descricao"],
        "evento_data_hora": r["evento_data_hora"],
        "evento_status": r["evento_status"],
        "evento_criado_em": r["evento_criado_em"],
        "antecedencia": r["antecedencia"],
        "data_hora_disparo": r["data_hora_disparo"],
        "status_final": r["status"],
        "attempts_total": len(attempts),
        "attempts_atendidas": sum(1 for a in attempts if a["atendida"]),
        "intencao_final": last_resp["intencao_claude"] if last_resp else None,
        "transcricao_final": last_resp["texto_transcrito"] if last_resp else None,
        "responses_count": len(responses),
    }


# -----------------------------------------------------------------------------
# CLI: init + status
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    print(f"DB path: {config.DB_PATH}")
    init_db()
    print("Schema aplicado (idempotente).")
    with connect() as conn:
        for table in ("events", "reminders", "call_attempts", "responses"):
            n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"  {table:<15} {n} row(s)")
