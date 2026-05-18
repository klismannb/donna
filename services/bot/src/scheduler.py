"""
APScheduler com persistencia SQLAlchemy (Decisao 14 do DESIGN).

O scheduler:
- Persiste jobs no mesmo SQLite que os dados do app (mas em tabelas isoladas
  geradas pelo proprio APScheduler — nao colide com events/reminders).
- Sobrevive a restart do bot.
- Cada reminder pendente vira UM job agendado.

API publica:
    init_scheduler() -> AsyncIOScheduler
    schedule_reminder(reminder_id, data_hora_disparo)
    cancel_reminder_job(reminder_id)
    reschedule_reminder_job(reminder_id, nova_data)
    on_reminder_fire(reminder_id)         <-- callback acionado no horario

Pra Fase 1 o callback so loga + chama o asterisk_bridge.dispatch_call.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Callable, Optional

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger

import config
from logger import get_logger

log = get_logger("scheduler")


_scheduler: Optional[AsyncIOScheduler] = None
_fire_callback: Optional[Callable[[int], None]] = None


def init_scheduler(on_fire: Callable[[int], None]) -> AsyncIOScheduler:
    """Inicializa o scheduler global e registra o callback de disparo.

    on_fire: funcao SYNC ou ASYNC que recebe reminder_id e dispara a ligacao.
             Vai ser settada pelo orquestrador antes do scheduler subir.
    """
    global _scheduler, _fire_callback
    if _scheduler is not None:
        return _scheduler

    _fire_callback = on_fire

    # Mesmo banco SQLite do app. APScheduler cria tabelas separadas.
    jobstore_url = f"sqlite:///{config.DB_PATH}"
    config.ensure_dirs()
    jobstores = {"default": SQLAlchemyJobStore(url=jobstore_url)}

    # pytz tem lazy load que enumera ~500 timezones em /usr/share/zoneinfo
    # via os.path.exists. Em WSL+Linuxbrew demora ~10-30s no primeiro boot.
    # Pre-construimos o tzinfo aqui com log antes/depois pra usuario nao
    # achar que travou.
    log.info("pytz_warmup_start")
    import pytz
    pytz_tz = pytz.timezone(str(config.TZ))
    log.info("pytz_warmup_done", zone=str(config.TZ))

    _scheduler = AsyncIOScheduler(
        jobstores=jobstores,
        timezone=pytz_tz,
    )
    log.info("scheduler_init", jobstore=jobstore_url, tz=str(config.TZ))
    return _scheduler


async def _dispatch_async(reminder_id: int) -> None:
    """Wrapper async pra chamar o callback (que pode ser sync ou async)."""
    log.info("reminder_fired", reminder_id=reminder_id, at=datetime.now(tz=config.TZ).isoformat())
    if _fire_callback is None:
        log.error("no_fire_callback", reminder_id=reminder_id)
        return
    try:
        result = _fire_callback(reminder_id)
        if asyncio.iscoroutine(result):
            await result
    except Exception:
        log.exception("reminder_fire_failed", reminder_id=reminder_id)


def schedule_reminder(reminder_id: int, data_hora_disparo: datetime) -> None:
    """Agenda um job pra disparar o reminder no horario dado.

    Idempotente: se ja existe job com esse id, substitui.
    """
    if _scheduler is None:
        raise RuntimeError("Scheduler nao inicializado. Chame init_scheduler() primeiro.")

    job_id = _job_id(reminder_id)
    trigger = DateTrigger(run_date=data_hora_disparo)
    _scheduler.add_job(
        _dispatch_async,
        trigger=trigger,
        args=[reminder_id],
        id=job_id,
        replace_existing=True,
        misfire_grace_time=300,  # 5min de tolerancia se bot tava down
    )
    log.info(
        "reminder_scheduled",
        reminder_id=reminder_id,
        job_id=job_id,
        run_date=data_hora_disparo.isoformat(),
    )


def cancel_reminder_job(reminder_id: int) -> bool:
    """Cancela o job agendado. Retorna True se removeu, False se nao existia."""
    if _scheduler is None:
        return False
    job_id = _job_id(reminder_id)
    job = _scheduler.get_job(job_id)
    if job is None:
        return False
    _scheduler.remove_job(job_id)
    log.info("reminder_cancelled", reminder_id=reminder_id, job_id=job_id)
    return True


def reschedule_reminder_job(reminder_id: int, nova_data_hora: datetime) -> None:
    """Reagenda um job existente. Cria se nao existir."""
    schedule_reminder(reminder_id, nova_data_hora)


def list_scheduled() -> list[dict]:
    """Lista todos os jobs agendados (pra diagnostico)."""
    if _scheduler is None:
        return []
    out = []
    for job in _scheduler.get_jobs():
        out.append({
            "id": job.id,
            "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
            "args": list(job.args),
        })
    return out


def _job_id(reminder_id: int) -> str:
    return f"reminder_{reminder_id}"


# -----------------------------------------------------------------------------
# Self-test (executa um scheduler com job agendado 5s no futuro)
# -----------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    from datetime import timedelta

    async def main():
        async def fake_fire(rid: int):
            print(f"FIRED reminder {rid} at {datetime.now(tz=config.TZ).isoformat()}")

        sched = init_scheduler(fake_fire)
        sched.start()
        when = datetime.now(tz=config.TZ) + timedelta(seconds=5)
        schedule_reminder(reminder_id=99999, data_hora_disparo=when)
        print(f"Agendado pra {when.isoformat()}. Aguardando 8s...")
        print(f"Jobs no scheduler: {list_scheduled()}")
        await asyncio.sleep(8)
        print("Fim do teste.")
        sched.shutdown()

    asyncio.run(main())
