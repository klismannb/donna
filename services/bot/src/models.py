"""
Modelos (dataclasses) das 4 tabelas do schema (Decisao 13 do DESIGN).

Usados como tipos de retorno e parametros de funcoes. As helpers em db.py
podem retornar sqlite3.Row direto pra acesso rapido, mas se precisar passar
estruturado entre modulos, instancie estes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


# --- enumeracoes (strings pra serializar facil em SQL/JSON) ------------------
class EventStatus:
    ATIVO = "ativo"
    CANCELADO = "cancelado"
    CONCLUIDO = "concluido"
    ALL = (ATIVO, CANCELADO, CONCLUIDO)


class ReminderStatus:
    PENDENTE = "pendente"
    RESPONDIDO = "respondido"
    CANCELADO = "cancelado"
    FALHOU = "falhou"  # esgotou retries sem resposta
    ALL = (PENDENTE, RESPONDIDO, CANCELADO, FALHOU)


class Canal:
    ASTERISK = "asterisk"
    TELEGRAM = "telegram"
    ALL = (ASTERISK, TELEGRAM)


class Intencao:
    CONFIRMA = "confirma"
    CANCELA = "cancela"
    REAGENDA = "reagenda"
    OUTRO = "outro"
    ALL = (CONFIRMA, CANCELA, REAGENDA, OUTRO)


# --- dataclasses -------------------------------------------------------------
@dataclass
class Event:
    id: Optional[int] = None
    descricao: str = ""
    data_hora_evento: Optional[datetime] = None
    criado_em: Optional[datetime] = None
    status: str = EventStatus.ATIVO


@dataclass
class Reminder:
    id: Optional[int] = None
    event_id: int = 0
    data_hora_disparo: Optional[datetime] = None
    antecedencia: str = ""  # ex: "24h", "2h"
    status: str = ReminderStatus.PENDENTE


@dataclass
class CallAttempt:
    id: Optional[int] = None
    reminder_id: int = 0
    tentativa_num: int = 0
    iniciada_em: Optional[datetime] = None
    atendida: bool = False
    audio_resposta_path: Optional[str] = None
    transcricao: Optional[str] = None
    canal: str = Canal.ASTERISK


@dataclass
class Response:
    id: Optional[int] = None
    reminder_id: int = 0
    texto_transcrito: str = ""
    intencao_claude: str = Intencao.OUTRO
    acao_aplicada: bool = False
    respondida_em: Optional[datetime] = None
