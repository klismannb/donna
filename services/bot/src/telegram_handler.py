"""
Handler do bot Telegram (Decisoes 4, 8, 14 do DESIGN).

Fluxo de cadastro:
  1. User manda texto natural -> /parse via Ollama -> ParseResult
  2. Bot mostra confirmacao estruturada com botoes inline:
       [ Confirmar ]  [ Cancelar ]
  3. User clica Confirmar:
       - Cria event no DB
       - Cria 1 reminder por antecedencia
       - Pre-gera WAV via TTS (Decisao 15)
       - Agenda jobs no scheduler
       - Confirma ao user com IDs
     User clica Cancelar: descarta.

Comandos:
  /start, /help    -> instrucoes
  /lista           -> proximos lembretes ativos
  /cancela <id>    -> cancela um event (soft delete + cancela jobs)

Restricoes (DESIGN secao 1):
  Single-user. Bot so responde se chat_id == TELEGRAM_CHAT_ID.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import NetworkError, TimedOut
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import asyncio
import tempfile
from pathlib import Path

import config
import db
import parser as parser_mod
import scheduler as sched_mod
import stt_client
import tts_client
from logger import ErrorCategory, get_logger
from models import EventStatus, ReminderStatus

log = get_logger("telegram_handler")


# -----------------------------------------------------------------------------
# Guard: so responde pro chat_id autorizado
# -----------------------------------------------------------------------------
def _authorized(update: Update) -> bool:
    if not config.TELEGRAM_CHAT_ID:
        log.warning("telegram_chat_id_missing", got_chat=update.effective_chat.id if update.effective_chat else None)
        return False
    expected = str(config.TELEGRAM_CHAT_ID)
    actual = str(update.effective_chat.id) if update.effective_chat else None
    return actual == expected


async def _reject(update: Update) -> None:
    if update.effective_chat:
        log.warning("unauthorized_chat", chat_id=update.effective_chat.id)
        await update.effective_chat.send_message(
            "Esse bot eh privado. Voce nao tem acesso.", parse_mode=None
        )


# -----------------------------------------------------------------------------
# Cache em memoria de cadastros pendentes de confirmacao
# Mapa: token (curto) -> dict serializado de ParseResult
# Token vai no callback_data dos botoes inline. Telegram limita callback_data a
# 64 bytes, entao nao da pra serializar o ParseResult inteiro la.
# -----------------------------------------------------------------------------
_pending: dict[str, dict] = {}


def _store_pending(parsed: parser_mod.ParseResult, raw_msg: str) -> str:
    token = f"p{len(_pending):04d}_{int(datetime.now().timestamp()) % 100000}"
    _pending[token] = {
        "descricao_completa": parsed.descricao_completa,
        "texto_audio": parsed.texto_audio,
        "data_hora_evento": parsed.data_hora_evento.isoformat(),
        "antecedencias": parsed.antecedencias,
        "ambiguidade": parsed.ambiguidade,
        "raw_msg": raw_msg,
    }
    return token


def _pop_pending(token: str) -> Optional[dict]:
    return _pending.pop(token, None)


# -----------------------------------------------------------------------------
# Comandos basicos
# -----------------------------------------------------------------------------
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return await _reject(update)
    await update.effective_chat.send_message(
        "*Oi, eu sou a Donna.*\n"
        "_Diligent, Omniscient, Native Notifying Assistant._\n\n"
        "Me manda um lembrete em texto ou audio que eu cuido do resto. "
        "Quando bater a hora, eu te ligo.\n\n"
        "*Exemplo:*\n"
        "_consulta dr matheus quinta 14 horas (padrao 24h, 2h)_\n\n"
        "*Audio:* aperte o microfone do Telegram e fale. Eu transcrevo, "
        "mostro o que ouvi, e voce confirma.\n\n"
        "*Comandos:*\n"
        "/lista — proximos lembretes\n"
        "/cancela `<id>` — cancela um evento",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await cmd_start(update, context)


async def cmd_lista(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return await _reject(update)

    with db.connect() as conn:
        rows = db.list_pending_reminders(conn)

    if not rows:
        await update.effective_chat.send_message("Nenhum lembrete pendente.")
        return

    # Agrupa por event_id
    by_event: dict[int, list] = {}
    for r in rows:
        by_event.setdefault(r["event_id"], []).append(r)

    lines = ["*Proximos lembretes ativos:*\n"]
    for event_id, reminders in sorted(by_event.items(), key=lambda kv: min(r["data_hora_disparo"] for r in kv[1])):
        first = reminders[0]
        evt_dt = datetime.fromisoformat(first["evento_data_hora"])
        lines.append(
            f"*#{event_id}* — {evt_dt.strftime('%d/%m %H:%M')}\n"
            f"  {first['evento_descricao']}\n"
            f"  Antecedencias: {', '.join(r['antecedencia'] for r in reminders)}"
        )
    lines.append("\nPra cancelar: /cancela `<id>`")
    await update.effective_chat.send_message("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def cmd_cancela(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return await _reject(update)

    args = context.args or []
    if not args or not args[0].isdigit():
        await update.effective_chat.send_message("Uso: /cancela `<id>`", parse_mode=ParseMode.MARKDOWN)
        return

    event_id = int(args[0])
    with db.connect() as conn:
        evt = db.get_event(conn, event_id)
        if not evt:
            await update.effective_chat.send_message(f"Evento #{event_id} nao encontrado.")
            return
        if evt["status"] != EventStatus.ATIVO:
            await update.effective_chat.send_message(
                f"Evento #{event_id} ja esta {evt['status']}."
            )
            return
        # Lista reminders pra cancelar jobs do scheduler
        reminder_rows = conn.execute(
            "SELECT id FROM reminders WHERE event_id = ? AND status = ?",
            (event_id, ReminderStatus.PENDENTE),
        ).fetchall()
        db.cancel_event(conn, event_id)

    # Cancela jobs, apaga WAVs e emite reminder_closed pra cada lembrete
    for r in reminder_rows:
        sched_mod.cancel_reminder_job(r["id"])
        tts_client.delete_reminder_wav(r["id"])
        # Evento terminal pra Splunk
        try:
            with db.connect() as conn:
                summary = db.reminder_summary(conn, r["id"])
            log.bind(reminder_id=r["id"], event_id=event_id).info(
                "reminder_closed",
                outcome="cancelou",
                origem="telegram_cmd",
                summary=summary,
            )
        except Exception:
            log.exception("close_log_failed", reminder_id=r["id"])

    log.info("event_cancelled", event_id=event_id, reminders=len(reminder_rows))
    await update.effective_chat.send_message(
        f"*Evento #{event_id} cancelado.* {len(reminder_rows)} lembrete(s) removido(s).",
        parse_mode=ParseMode.MARKDOWN,
    )


# -----------------------------------------------------------------------------
# Fluxo compartilhado: texto -> parser -> confirmacao
# -----------------------------------------------------------------------------
async def _process_text_intent(update: Update, placeholder, user_text: str) -> None:
    """Roda o parser no texto, mostra confirmacao com botoes.

    Reutilizada pelos handlers de texto e de voice. `placeholder` eh a
    mensagem inicial 'Processando...' que sera editada com o resultado.
    """
    if not user_text.strip():
        await placeholder.edit_text("Mensagem vazia.")
        return

    try:
        parsed = parser_mod.parse(user_text)
    except Exception as e:
        log.exception(
            "parse_failed",
            error_category=ErrorCategory.LLM,
            user_text_preview=user_text[:200],
        )
        await placeholder.edit_text(
            f"*Erro:* nao consegui entender.\n`{e}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    token = _store_pending(parsed, user_text)
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Confirmar", callback_data=f"ok:{token}"),
            InlineKeyboardButton("Cancelar", callback_data=f"no:{token}"),
        ]
    ])
    await placeholder.edit_text(
        parser_mod.format_for_confirmation(parsed),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=keyboard,
    )


# -----------------------------------------------------------------------------
# Texto livre: cadastro
# -----------------------------------------------------------------------------
async def on_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return await _reject(update)

    msg = update.message.text or ""
    if not msg.strip():
        return

    log.info("user_message", chars=len(msg))
    placeholder = await update.message.reply_text("Processando...")
    await _process_text_intent(update, placeholder, msg)


# -----------------------------------------------------------------------------
# Audio: voice messages do Telegram
# -----------------------------------------------------------------------------
async def on_voice_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """User mandou audio (voice). Baixa OGG, transcreve via STT, depois
    passa pro fluxo de parser/confirmacao igual ao texto.
    """
    if not _authorized(update):
        return await _reject(update)

    voice = update.message.voice or update.message.audio
    if not voice:
        return

    log.info(
        "user_voice_message",
        duration=getattr(voice, "duration", None),
        file_size=getattr(voice, "file_size", None),
        mime_type=getattr(voice, "mime_type", None),
    )

    placeholder = await update.message.reply_text("Transcrevendo audio...")

    # Baixa o OGG do Telegram
    try:
        tg_file = await voice.get_file()
        with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as tmp:
            ogg_path = Path(tmp.name)
        await tg_file.download_to_drive(custom_path=str(ogg_path))
        log.info("voice_downloaded", path=str(ogg_path), bytes=ogg_path.stat().st_size)
    except Exception as e:
        log.exception("voice_download_failed")
        await placeholder.edit_text(f"*Erro:* nao consegui baixar o audio.\n`{e}`",
                                    parse_mode=ParseMode.MARKDOWN)
        return

    # Transcreve via STT (faster-whisper aceita OGG via ffmpeg do container)
    try:
        loop = asyncio.get_event_loop()
        stt_result = await loop.run_in_executor(
            None,
            lambda: stt_client.transcribe_file(ogg_path),
        )
    except Exception as e:
        log.exception("voice_stt_failed")
        await placeholder.edit_text(f"*Erro no STT:*\n`{e}`", parse_mode=ParseMode.MARKDOWN)
        return
    finally:
        # remove o temp OGG
        try:
            ogg_path.unlink()
        except OSError:
            pass

    transcricao = (stt_result.get("text") or "").strip()
    log.info(
        "voice_stt_ok",
        chars=len(transcricao),
        language=stt_result.get("language"),
        duration=stt_result.get("duration"),
    )

    if not transcricao:
        await placeholder.edit_text(
            "*Nao entendi o audio.* Pode tentar de novo ou mandar por texto?",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # Mostra o que ouviu e segue pro parser
    await placeholder.edit_text(
        f"*Ouvi:* _\"{transcricao}\"_\n\nProcessando...",
        parse_mode=ParseMode.MARKDOWN,
    )
    await _process_text_intent(update, placeholder, transcricao)


# -----------------------------------------------------------------------------
# Callbacks dos botoes inline
# -----------------------------------------------------------------------------
async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return await _reject(update)

    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if ":" not in data:
        return
    action, token = data.split(":", 1)
    pending = _pop_pending(token)
    if not pending:
        await query.edit_message_text("Esse cadastro expirou ou ja foi processado.")
        return

    if action == "no":
        await query.edit_message_text("Cadastro descartado.")
        return

    if action != "ok":
        return

    # --- aplica cadastro ----------------------------------------------------
    try:
        event_id, reminder_ids = _save_event_and_reminders(pending)
    except Exception as e:
        log.exception("save_failed", token=token)
        await query.edit_message_text(f"*Erro ao salvar:* `{e}`", parse_mode=ParseMode.MARKDOWN)
        return

    # Pre-gera WAV pra cada reminder (Decisao 15)
    wav_status = []
    for rid in reminder_ids:
        try:
            tts_client.save_reminder_wav(rid, pending["texto_audio"])
            wav_status.append(f"#{rid} ok")
        except Exception as e:
            log.exception("wav_generation_failed", reminder_id=rid)
            wav_status.append(f"#{rid} FALHOU ({e})")

    # Agenda jobs
    for rid in reminder_ids:
        with db.connect() as conn:
            r = db.get_reminder(conn, rid)
        if not r:
            continue
        dt_disparo = datetime.fromisoformat(r["data_hora_disparo"])
        sched_mod.schedule_reminder(rid, dt_disparo)

    log.info("event_saved", event_id=event_id, reminders=len(reminder_ids))
    summary = (
        f"*Cadastrado!*\n\n"
        f"Evento *#{event_id}*: {pending['descricao_completa']}\n"
        f"Lembretes: {len(reminder_ids)} ({', '.join(f'#{r}' for r in reminder_ids)})\n"
        f"\n_WAVs: {', '.join(wav_status)}_"
    )
    await query.edit_message_text(summary, parse_mode=ParseMode.MARKDOWN)


def _save_event_and_reminders(pending: dict) -> tuple[int, list[int]]:
    """Persiste event + reminders. Retorna (event_id, [reminder_ids])."""
    evt_dt = datetime.fromisoformat(pending["data_hora_evento"])
    antecedencias = pending["antecedencias"]

    reminder_ids: list[int] = []
    with db.connect() as conn:
        event_id = db.insert_event(
            conn,
            descricao=pending["descricao_completa"],
            data_hora_evento=evt_dt,
        )
        for ant in antecedencias:
            disparo = evt_dt - _parse_antecedencia(ant)
            rid = db.insert_reminder(
                conn, event_id=event_id, data_hora_disparo=disparo, antecedencia=ant
            )
            reminder_ids.append(rid)
    return event_id, reminder_ids


def _parse_antecedencia(s: str) -> timedelta:
    """'24h' -> timedelta(hours=24); '30m' -> timedelta(minutes=30); '3d' -> 3 dias."""
    s = s.strip().lower()
    n = int("".join(c for c in s if c.isdigit()))
    unit = s[-1]
    if unit == "h":
        return timedelta(hours=n)
    if unit == "m":
        return timedelta(minutes=n)
    if unit == "d":
        return timedelta(days=n)
    raise ValueError(f"antecedencia invalida: {s}")


# -----------------------------------------------------------------------------
# Bootstrap
# -----------------------------------------------------------------------------
def build_application() -> Application:
    if not config.TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN nao definido no .env")

    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("lista", cmd_lista))
    app.add_handler(CommandHandler("cancela", cmd_cancela))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text_message))
    # Voice (gravacao do botao mic do Telegram) + audio (arquivo de audio enviado)
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voice_message))
    app.add_error_handler(_on_error)
    return app


async def _on_error(update, context) -> None:
    """Error handler global. Loga compacto e nao deixa stack trace poluir o output.

    Erros transitorios de rede (NetworkError, TimedOut) sao normais em
    long-polling — o updater interno do telegram retenta sozinho.
    """
    err = context.error
    if isinstance(err, (NetworkError, TimedOut)):
        log.warning(
            "telegram_network_error_transient",
            error_category=ErrorCategory.NETWORK,
            error_type=type(err).__name__,
            error_msg=str(err)[:200],
        )
        return
    log.error(
        "telegram_unexpected_error",
        error_category=ErrorCategory.TELEGRAM,
        error_type=type(err).__name__,
        error_msg=str(err)[:500],
    )
