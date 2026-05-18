"""
Bridge Asterisk via AMI (Decisao 19 do DESIGN).

Responsabilidades:
  1. Conectar no AMI do Asterisk (porta 5038).
  2. Disparar Originate quando o scheduler manda
       (passa REMINDER_ID, AUDIO_FILE, ATTEMPT_NUM como variaveis).
  3. Escutar UserEvents do dialplan:
       - LembreteAtendido           -> registra attempt como atendido
       - LembreteRespostaGravada    -> dispara pipeline STT + intent
       - LembreteNaoAtendido        -> registra falha; retry pelo scheduler
  4. Processar resposta:
       - Le WAV gravado (RESPOSTAS_DIR)
       - Chama STT pra transcrever
       - Chama Claude/Ollama pra classificar intencao
       - Aplica acao OU pede confirmacao via Telegram (Decisao 12)

Esse modulo expoe `AsteriskBridge` (classe) que precisa de uma loop asyncio
ativa pra rodar. O orquestrador `main.py` inicia o bridge antes do
Telegram polling.

Decisao 25: bot roda nativo no WSL2, Asterisk tambem no WSL2 nativo.
Conexao AMI eh localhost:5038. (Em Docker seria host.docker.internal.)
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional

from panoramisk.manager import Manager

import config
import db
import intent as intent_mod
import stt_client
from logger import ErrorCategory, get_logger
from models import Canal, EventStatus, Intencao, ReminderStatus

log = get_logger("asterisk_bridge")


def _log_closed(reminder_id: int, outcome: str, **extras) -> None:
    """Emite evento terminal `reminder_closed` com summary completo do reminder.

    `outcome` resume o que aconteceu: confirmou / cancelou / reagendou /
    nao_atendeu / falhou. O Splunk usa isso como marco final pra contagem.
    """
    try:
        with db.connect() as conn:
            summary = db.reminder_summary(conn, reminder_id)
    except Exception:
        log.exception("reminder_summary_failed", reminder_id=reminder_id)
        summary = {"reminder_id": reminder_id, "summary_error": True}
    log.bind(reminder_id=reminder_id).info(
        "reminder_closed",
        outcome=outcome,
        summary=summary,
        **extras,
    )


# -----------------------------------------------------------------------------
# Estado global do bridge
# -----------------------------------------------------------------------------
class AsteriskBridge:
    def __init__(
        self,
        host: str = config.AMI_HOST,
        port: int = config.AMI_PORT,
        username: str = config.AMI_USER,
        secret: str = config.AMI_SECRET,
        ramal_destino: str = config.AMI_RAMAL_DESTINO,
        telegram_notifier=None,
    ):
        # AMI_HOST default vem do design (.env), normalmente 'host.docker.internal'
        # quando bot estava em container. Como bot agora eh nativo no WSL2,
        # se vier 'host.docker.internal' substitui pra 127.0.0.1.
        if host == "host.docker.internal":
            host = "127.0.0.1"
        self.host = host
        self.port = port
        self.username = username
        self.secret = secret
        self.ramal_destino = ramal_destino
        self.telegram_notifier = telegram_notifier  # callable(text: str) -> awaitable
        self.manager: Optional[Manager] = None
        self._connected = False

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------
    async def start(self) -> None:
        """Conecta no AMI e registra listeners."""
        if not self.secret:
            log.error("ami_secret_missing")
            raise RuntimeError("ASTERISK_AMI_SECRET nao definido no .env")

        self.manager = Manager(
            host=self.host,
            port=self.port,
            username=self.username,
            secret=self.secret,
        )

        # Listeners pros UserEvents do dialplan (extensions.conf)
        self.manager.register_event("UserEvent", self._on_user_event)

        log.info("ami_connecting", host=self.host, port=self.port)
        await self.manager.connect()
        self._connected = True
        log.info("ami_connected")

    async def stop(self) -> None:
        if self.manager and self._connected:
            self.manager.close()
            log.info("ami_closed")
        self._connected = False

    # -------------------------------------------------------------------------
    # Originate: dispara ligacao pra um reminder
    # -------------------------------------------------------------------------
    async def dispatch_call(self, reminder_id: int) -> None:
        """Faz Originate pra tocar o WAV do reminder no ramal de secretaria.

        Tipicamente acionada pelo scheduler quando bate o horario.
        """
        log_r = log.bind(reminder_id=reminder_id)

        if not self._connected:
            log_r.error(
                "dispatch_called_without_connection",
                error_category=ErrorCategory.ASTERISK,
            )
            return

        # Pega dados do reminder
        with db.connect() as conn:
            r = db.get_reminder(conn, reminder_id)
            if not r:
                log_r.warning("dispatch_reminder_not_found")
                return
            if r["status"] != ReminderStatus.PENDENTE:
                log_r.info("dispatch_skipped", status=r["status"])
                return
            n_attempts = db.count_attempts(conn, reminder_id)

        attempt_num = n_attempts + 1
        log_r = log_r.bind(event_id=r["event_id"], attempt=attempt_num)

        # Verifica se ja esgotou tentativas (Decisao 10)
        if attempt_num > config.MAX_TENTATIVAS_LIGACAO:
            log_r.warning("dispatch_max_attempts", attempts=n_attempts)
            with db.connect() as conn:
                db.mark_reminder_status(conn, reminder_id, ReminderStatus.FALHOU)
            _log_closed(reminder_id, outcome="nao_atendeu", attempts_max=n_attempts)
            if self.telegram_notifier:
                await self.telegram_notifier(
                    f"*Lembrete #{reminder_id}* nao atendido em {n_attempts} tentativas. "
                    f"Evento: _{r['evento_descricao']}_"
                )
            return

        # WAV ja foi pre-gerado no cadastro (sem extensao no Playback)
        audio_file = f"reminder_{reminder_id}"  # sem .wav: Asterisk procura .wav, .gsm, etc

        log_r.info(
            "originate_start",
            channel=self.ramal_destino,
            audio_file=audio_file,
        )

        action = {
            "Action": "Originate",
            "Channel": self.ramal_destino,
            "Context": "lembretes-out",
            "Exten": "s",
            "Priority": 1,
            "CallerID": f'"Lembrete #{reminder_id}" <lembrete>',
            "Async": "true",
            "Variable": (
                f"REMINDER_ID={reminder_id},"
                f"AUDIO_FILE={audio_file},"
                f"ATTEMPT_NUM={attempt_num}"
            ),
        }

        try:
            result = await self.manager.send_action(action)
        except Exception:
            log_r.exception(
                "originate_failed",
                error_category=ErrorCategory.ASTERISK,
            )
            return

        # Registra attempt no DB (sera atualizado quando UserEvent chegar)
        with db.connect() as conn:
            db.insert_call_attempt(
                conn,
                reminder_id=reminder_id,
                tentativa_num=attempt_num,
                canal=Canal.ASTERISK,
                atendida=False,
            )
        log_r.info("originate_response", response=str(result)[:300])

    # -------------------------------------------------------------------------
    # Listener de UserEvent
    # -------------------------------------------------------------------------
    async def _on_user_event(self, manager, message) -> None:
        """Roteia UserEvents do dialplan pros handlers especificos."""
        # panoramisk: message eh um dict-like
        event_name = message.get("UserEvent", "") or message.get("Event", "")
        # Asterisk envia "Event: UserEvent" e "UserEvent: <name>"
        # so logamos os que importam
        if event_name.startswith("Lembrete"):
            log.info("user_event_received", event=event_name, raw=str(dict(message))[:400])

        if event_name == "LembreteAtendido":
            await self._handle_atendido(message)
        elif event_name == "LembreteRespostaGravada":
            await self._handle_resposta_gravada(message)
        elif event_name == "LembreteNaoAtendido":
            await self._handle_nao_atendido(message)

    async def _handle_atendido(self, message) -> None:
        rid_str = (
            message.get("Reminder_id")
            or message.get("reminder_id")
            or message.get("Reminderid")
            or ""
        )
        try:
            rid = int(rid_str)
        except (ValueError, TypeError):
            log.warning("atendido_invalid_rid", message=str(dict(message))[:300])
            return

        with db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM call_attempts WHERE reminder_id = ? "
                "ORDER BY id DESC LIMIT 1", (rid,),
            ).fetchone()
            if row:
                db.update_call_attempt(conn, row["id"], atendida=True)
        log.info("attempt_marked_atendida", reminder_id=rid)

    async def _handle_nao_atendido(self, message) -> None:
        rid_str = message.get("Reminder_id") or message.get("reminder_id") or ""
        try:
            rid = int(rid_str)
        except (ValueError, TypeError):
            return
        log.info("call_not_answered", reminder_id=rid)
        # O scheduler fara retry. Aqui so registramos no log.
        # (Fase 2: agendar retry em +5min, ate MAX_TENTATIVAS.)

    async def _handle_resposta_gravada(self, message) -> None:
        rid_str = message.get("Reminder_id") or message.get("reminder_id") or ""
        file_path = (
            message.get("File")
            or message.get("file")
            or message.get("Filepath")
            or message.get("filepath")
            or ""
        )
        try:
            rid = int(rid_str)
        except (ValueError, TypeError):
            log.warning("resposta_invalid_rid", message=str(dict(message))[:300])
            return

        log.info("resposta_received", reminder_id=rid, file=file_path)

        # Pipeline assincrono: STT -> intent -> aplica/confirma
        asyncio.create_task(self._process_resposta(rid, Path(file_path)))

    # -------------------------------------------------------------------------
    # Pipeline da resposta gravada
    # -------------------------------------------------------------------------
    async def _process_resposta(self, reminder_id: int, audio_path: Path) -> None:
        try:
            if not audio_path.exists():
                log.error("resposta_audio_missing", reminder_id=reminder_id, path=str(audio_path))
                return

            # 1. Le o WAV
            audio_bytes = audio_path.read_bytes()

            # 2. STT (sync, rodamos em executor pra nao bloquear loop)
            log.info("resposta_stt_start", reminder_id=reminder_id, bytes=len(audio_bytes))
            loop = asyncio.get_event_loop()
            stt_result = await loop.run_in_executor(
                None, lambda: stt_client.transcribe(audio_bytes, filename=audio_path.name)
            )
            transcricao = (stt_result.get("text") or "").strip()
            log.info(
                "resposta_stt_ok", reminder_id=reminder_id, chars=len(transcricao)
            )

            # Atualiza call_attempt com transcricao
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT id FROM call_attempts WHERE reminder_id = ? "
                    "ORDER BY id DESC LIMIT 1", (reminder_id,),
                ).fetchone()
                if row:
                    db.update_call_attempt(
                        conn, row["id"],
                        audio_resposta_path=str(audio_path),
                        transcricao=transcricao,
                    )

            if not transcricao:
                log.warning("resposta_transcricao_vazia", reminder_id=reminder_id)
                if self.telegram_notifier:
                    await self.telegram_notifier(
                        f"*Lembrete #{reminder_id}*: nao consegui transcrever sua resposta. "
                        f"Por favor, responda por aqui."
                    )
                return

            # 3. Classifica intencao (sync, executor)
            with db.connect() as conn:
                rem = db.get_reminder(conn, reminder_id)
            if not rem:
                log.warning("intent_no_reminder", reminder_id=reminder_id)
                return

            evt_dt = datetime.fromisoformat(rem["evento_data_hora"])
            log.info("resposta_intent_start", reminder_id=reminder_id)
            intent_result = await loop.run_in_executor(
                None,
                lambda: intent_mod.classify(
                    texto_audio=f"Lembrete: {rem['evento_descricao']}",
                    descricao=rem["evento_descricao"],
                    data_hora_evento=evt_dt,
                    transcricao=transcricao,
                ),
            )
            log.info(
                "resposta_intent_ok",
                reminder_id=reminder_id,
                intencao=intent_result.intencao,
                confianca=intent_result.confianca,
            )

            # 4. Registra a response
            with db.connect() as conn:
                response_id = db.insert_response(
                    conn,
                    reminder_id=reminder_id,
                    texto_transcrito=transcricao,
                    intencao_claude=intent_result.intencao,
                    acao_aplicada=False,
                )

            # 5. Aplica ou confirma (Decisao 12)
            await self._apply_or_confirm(reminder_id, intent_result, response_id)

        except Exception:
            log.exception("resposta_pipeline_failed", reminder_id=reminder_id)

    async def _apply_or_confirm(
        self, reminder_id: int, intent_result, response_id: int
    ) -> None:
        # Caso confirma -> aplica direto
        if intent_result.intencao == Intencao.CONFIRMA:
            with db.connect() as conn:
                db.mark_reminder_status(conn, reminder_id, ReminderStatus.RESPONDIDO)
                db.mark_response_applied(conn, response_id)
            log.bind(reminder_id=reminder_id).info("reminder_respondido")
            _log_closed(reminder_id, outcome="confirmou", confianca=intent_result.confianca)
            if self.telegram_notifier:
                await self.telegram_notifier(
                    f"*Lembrete #{reminder_id}* confirmado. _\"{intent_result.justificativa or 'vou'}\"_"
                )
            return

        # Caso ambiguo
        if intent_result.needs_clarification:
            log.info("reminder_needs_clarification", reminder_id=reminder_id)
            if self.telegram_notifier:
                await self.telegram_notifier(
                    f"*Lembrete #{reminder_id}*: nao entendi bem sua resposta. "
                    f"Pode me dizer aqui se voce vai, vai cancelar, ou remarcar?"
                )
            return

        # Caso destrutivo (cancela/reagenda) -> pede confirmacao
        with db.connect() as conn:
            rem = db.get_reminder(conn, reminder_id)
        evt_dt = datetime.fromisoformat(rem["evento_data_hora"])
        msg = intent_mod.format_destructive_confirmation(
            rem["evento_descricao"], evt_dt, intent_result
        )
        log.info(
            "reminder_destructive_pending_confirm",
            reminder_id=reminder_id,
            intencao=intent_result.intencao,
        )
        if self.telegram_notifier:
            # Por simplicidade na Fase 1: manda a mensagem e o usuario
            # responde por texto. A confirmacao via botoes (Fase 2) sera
            # adicionada depois.
            await self.telegram_notifier(
                msg
                + f"\n\n_(Lembrete #{reminder_id}, resposta #{response_id})_"
            )
