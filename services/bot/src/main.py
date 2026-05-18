"""
Orquestrador do bot (Decisao 25: roda nativo no WSL2, nao em Docker).

Sequencia:
  1. ensure_dirs() / init_db()
  2. Cria AsteriskBridge (nao conecta ainda — sera no post_init).
  3. init_scheduler com callback dispatch_call do bridge.
  4. build_application() do Telegram.
  5. post_init: conecta AMI + start scheduler.
  6. run_polling do Telegram (bloqueia).
"""
from __future__ import annotations

import asyncio
import os
import time

import config
import db
import scheduler as sched_mod
from asterisk_bridge import AsteriskBridge
from logger import get_logger
import telegram_handler

log = get_logger("bot.main")

# heartbeat interval em segundos (5min)
HEARTBEAT_INTERVAL_SEC = 300


async def _heartbeat_loop(sched, bridge) -> None:
    """Loga `bot_heartbeat` a cada HEARTBEAT_INTERVAL_SEC segundos.

    Inclui snapshot de saude: jobs agendados, tamanho do DB, conexao AMI.
    Se a Donna sumir do log do Splunk por mais de 2 ciclos (10min), eh
    sinal de problema.

    Sai limpo em CancelledError (chamado por _post_shutdown).
    """
    log.info("heartbeat_started", interval_sec=HEARTBEAT_INTERVAL_SEC)
    try:
        while True:
            try:
                # tamanho do DB
                db_size = 0
                try:
                    db_size = os.path.getsize(config.DB_PATH)
                except OSError:
                    pass

                # jobs no scheduler
                jobs = sched.get_jobs() if sched else []

                # contagem rapida de reminders
                with db.connect() as conn:
                    pendentes = conn.execute(
                        "SELECT COUNT(*) FROM reminders WHERE status = 'pendente'"
                    ).fetchone()[0]
                    respondidos = conn.execute(
                        "SELECT COUNT(*) FROM reminders WHERE status = 'respondido'"
                    ).fetchone()[0]
                    falhou = conn.execute(
                        "SELECT COUNT(*) FROM reminders WHERE status = 'falhou'"
                    ).fetchone()[0]

                log.info(
                    "bot_heartbeat",
                    uptime_sec=int(time.monotonic() - _START_TIME),
                    jobs_agendados=len(jobs),
                    next_job_in_sec=int(
                        (jobs[0].next_run_time.timestamp() - time.time())
                    ) if jobs and jobs[0].next_run_time else None,
                    db_size_kb=db_size // 1024,
                    reminders_pendentes=pendentes,
                    reminders_respondidos_total=respondidos,
                    reminders_falhou_total=falhou,
                    ami_connected=bool(getattr(bridge, "_connected", False)),
                )
            except Exception:
                log.exception("heartbeat_failed")
            await asyncio.sleep(HEARTBEAT_INTERVAL_SEC)
    except asyncio.CancelledError:
        log.info("heartbeat_cancelled")
        raise


_START_TIME = time.monotonic()


def main() -> None:
    log.info("bot_starting")

    # 1. Diretorios + DB
    config.ensure_dirs()
    log.info(
        "dirs_ready",
        data=str(config.DATA_DIR), audio=str(config.AUDIO_DIR),
        log=str(config.LOG_DIR), backup=str(config.BACKUP_DIR),
    )
    db.init_db()
    log.info("db_ready", path=str(config.DB_PATH))

    # 2. Telegram app (precisa existir antes do bridge porque o bridge
    #    chama o notifier que eh metodo do app)
    app = telegram_handler.build_application()

    async def _notify_telegram(text: str) -> None:
        """Envia mensagem pro chat autorizado (callbacks do bridge usam)."""
        if not config.TELEGRAM_CHAT_ID:
            log.warning("notify_no_chat_id")
            return
        try:
            await app.bot.send_message(
                chat_id=int(config.TELEGRAM_CHAT_ID),
                text=text,
                parse_mode="Markdown",
            )
        except Exception:
            log.exception("telegram_notify_failed")

    # 3. AsteriskBridge (instancia agora, conecta em post_init)
    bridge = AsteriskBridge(telegram_notifier=_notify_telegram)

    # 4. Scheduler com callback que delega pra bridge
    async def _on_fire(reminder_id: int) -> None:
        log.info("reminder_due", reminder_id=reminder_id)
        await bridge.dispatch_call(reminder_id)

    sched = sched_mod.init_scheduler(on_fire=_on_fire)

    # 5. post_init / post_shutdown do Telegram
    # Slot pra guardar a task do heartbeat e cancelar limpo no shutdown
    heartbeat_task: dict[str, asyncio.Task | None] = {"t": None}

    async def _post_init(app):
        try:
            await bridge.start()
        except Exception:
            log.exception("asterisk_bridge_start_failed")
            # Continua mesmo sem AMI; ligacoes simplesmente nao saem.
            # Bot funciona pra cadastro e o usuario ve no log.
        sched.start()
        log.info("scheduler_started")
        log.info("scheduler_jobs_loaded", count=len(sched.get_jobs()))
        # Inicia heartbeat (task em background; ref guardada pra cancelar no shutdown)
        heartbeat_task["t"] = asyncio.create_task(_heartbeat_loop(sched, bridge))

    async def _post_shutdown(app):
        # Cancela heartbeat ANTES do scheduler/bridge pra evitar
        # "Task was destroyed but it is pending"
        t = heartbeat_task.get("t")
        if t and not t.done():
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
            log.info("heartbeat_stopped")
        try:
            sched.shutdown(wait=False)
            log.info("scheduler_stopped")
        except Exception:
            log.exception("scheduler_shutdown_failed")
        try:
            await bridge.stop()
        except Exception:
            log.exception("bridge_shutdown_failed")

    app.post_init = _post_init
    app.post_shutdown = _post_shutdown

    # 6. Workaround Python 3.14: asyncio.get_event_loop() nao cria mais
    try:
        asyncio.get_event_loop()
    except (RuntimeError, DeprecationWarning):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        log.info("asyncio_loop_created_manually", note="Python 3.14 workaround")

    log.info("bot_ready_polling")
    # message ja cobre text/voice/audio/photo/etc — soh precisa estar na lista
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
